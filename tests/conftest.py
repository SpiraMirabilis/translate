"""Shared fixtures for the T9 test suite.

All database tests run against a throwaway SQLite file inside pytest's
tmp_path — the real /home/mdm/t9/database.db, settings.json and .env are
never touched.
"""
import os
import shutil
import sqlite3
import sys
import threading

import pytest

# Make the project root importable regardless of how pytest is invoked.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)


class FakeLogger:
    """No-op logger duck-typing the project's Logger."""

    def info(self, *args, **kwargs):
        pass

    def debug(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass

    def exception(self, *args, **kwargs):
        pass


class FakeConfig:
    """Duck-types TranslationConfig for DatabaseManager / db_backend.

    Attributes actually read on the DatabaseManager init + smoke-test path:
      - db_backend        (db_backend.create_backend)
      - script_dir        (create_backend sqlite path, _check_legacy_queue,
                           covers/illustrations dirs, epub cache dir)
      - translation_model (save_chapter default model)
      - trad_to_simp      (modules.trad_to_simp auto_enabled; getattr default
                           False, set explicitly for clarity)
      - spaces_enabled    (spaces.is_enabled inside invalidate_epub_cache)
      - debug             (simple default, defensive)
    """

    db_backend = "sqlite"
    translation_model = "test:model"
    trad_to_simp = False
    spaces_enabled = False
    debug = False

    def __init__(self, tmp_path):
        self.script_dir = str(tmp_path) + "/"


class FakeWebConfig(FakeConfig):
    """FakeConfig plus the attributes web.app.create_app (and the request
    paths exercised by the HTTP tests) read. Kept separate from FakeConfig
    so the pure-DB tests keep their minimal surface."""

    site_name = "T9 Test"
    public_site_name = "T9 Test Public"
    advice_model = "test:advice"
    debug_mode = False


# Password installed via T9_PASSWORD for the HTTP tests.
TEST_PASSWORD = "test-password-123"


@pytest.fixture(autouse=True)
def no_sqlite_path_override(monkeypatch):
    """SQLITE_PATH overrides where create_backend() puts the SQLite file; one
    left set in the shell would point every test at that (real) database."""
    monkeypatch.delenv("SQLITE_PATH", raising=False)


@pytest.fixture(autouse=True)
def isolated_start_hold(monkeypatch, tmp_path):
    """The start queue's restart hold is a file under logs/: a test holding
    the queue must never hold production's, and a real restart in progress
    must not hold every test's starts."""
    from web.services import start_queue
    monkeypatch.setattr(start_queue, "HOLD_FILE", str(tmp_path / "start_queue_hold.json"))


@pytest.fixture(autouse=True)
def no_live_footnote_scan(monkeypatch):
    """Keep the footnote scanner from making real model calls in tests.

    The module auto-enables for any zh-source book (create_book's default), so
    every save_chapter in the suite would otherwise start its worker thread and
    hit the scan model. Tests that care about the hook (see test_footnote_scan)
    re-patch ``enqueue`` themselves to capture the jobs.
    """
    from modules.footnote_scan_module import footnote_scan_worker

    monkeypatch.setattr(footnote_scan_worker, "enqueue", lambda job: None)


@pytest.fixture(autouse=True)
def no_live_jev(monkeypatch):
    """Keep chapter-conflict triage from calling the live Jev API.

    Every conflict test goes through check_chapter_conflict, which classifies
    both sides when TYPESAFE_KEY is set. Tests of the triage itself set the key
    and stub ``requests.post`` / ``chapter_triage.triage`` themselves.
    """
    monkeypatch.delenv("TYPESAFE_KEY", raising=False)
    # A live jev_model of openai:decisions would route to OPENAI_KEY instead.
    monkeypatch.setenv("JEV_MODEL", "jev-latest")


class _PooledSQLiteConnection:
    """Thin proxy around a real sqlite3.Connection that returns it to a
    per-thread idle pool on .close() instead of tearing down and re-opening
    SQLite on every DatabaseManager._conn() call."""

    __slots__ = ("_real", "_bucket", "_closed")

    def __init__(self, real: sqlite3.Connection, bucket: list):
        self._real = real
        self._bucket = bucket
        self._closed = False

    def __getattr__(self, name):
        return getattr(self._real, name)

    @property
    def row_factory(self):
        return self._real.row_factory

    @row_factory.setter
    def row_factory(self, value):
        self._real.row_factory = value

    def __enter__(self):
        self._real.__enter__()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return self._real.__exit__(exc_type, exc_val, exc_tb)

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self._real.in_transaction:
                self._real.rollback()
            self._real.row_factory = None
        except sqlite3.Error:
            try:
                self._real.close()
            except sqlite3.Error:
                pass
            return
        self._bucket.append(self._real)


@pytest.fixture(autouse=True)
def fast_sqlite_pool(monkeypatch):
    """Accelerate throwaway SQLite test DBs with a per-test thread-local
    connection pool and PRAGMA journal_mode=MEMORY / synchronous=OFF.

    Nested _conn() calls on the same thread pop distinct connections from the
    idle stack so transactions and row_factory never collide. All connections
    are closed at test teardown.
    """
    import db_backend

    tls = threading.local()
    all_conns = []
    lock = threading.Lock()

    def _pooled_get_connection(self):
        pools = getattr(tls, "pools", None)
        if pools is None:
            pools = {}
            tls.pools = pools
        bucket = pools.get(self.db_path)
        if bucket is None:
            bucket = []
            pools[self.db_path] = bucket
        if bucket:
            real = bucket.pop()
        else:
            real = sqlite3.connect(self.db_path, timeout=30.0)
            try:
                real.execute("PRAGMA journal_mode=MEMORY")
                real.execute("PRAGMA busy_timeout=30000")
                real.execute("PRAGMA synchronous=OFF")
                real.execute("PRAGMA foreign_keys=ON")
            except sqlite3.Error:
                pass
            with lock:
                all_conns.append(real)
        return _PooledSQLiteConnection(real, bucket)

    monkeypatch.setattr(db_backend.SQLiteBackend, "get_connection", _pooled_get_connection)
    yield
    with lock:
        for conn in all_conns:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        all_conns.clear()


@pytest.fixture(scope="session")
def _db_template_path(tmp_path_factory):
    """Build one pre-migrated SQLite database per worker session.

    Copying this file (~1ms) instead of re-running 43 migrations per test
    cuts DatabaseManager.__init__ from ~105ms to ~12ms.
    """
    from db_backend import SQLiteBackend
    from db.migrations import run_migrations

    tpl_dir = tmp_path_factory.mktemp("db_template")
    tpl_path = tpl_dir / "database.db"
    backend = SQLiteBackend(str(tpl_path))
    # Use a plain non-WAL connection so the template is a single self-contained
    # file with no -wal/-shm sidecars.
    conn = sqlite3.connect(str(tpl_path), timeout=30.0)
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.close()

    orig_get = backend.get_connection

    def _template_conn():
        c = sqlite3.connect(str(tpl_path), timeout=30.0)
        c.execute("PRAGMA journal_mode=MEMORY")
        c.execute("PRAGMA synchronous=OFF")
        c.execute("PRAGMA foreign_keys=ON")
        return c

    backend.get_connection = _template_conn
    try:
        run_migrations(backend, FakeLogger())
    finally:
        backend.get_connection = orig_get
    return tpl_path


def _seed_tmp_db(tmp_path, template_path):
    """Copy the pre-migrated template DB into tmp_path if not already present."""
    dst = tmp_path / "database.db"
    if not dst.exists():
        shutil.copy2(template_path, dst)


@pytest.fixture
def fake_logger():
    return FakeLogger()


@pytest.fixture
def db(tmp_path, _db_template_path):
    """DatabaseManager backed by a fresh SQLite DB in tmp_path."""
    from database import DatabaseManager

    _seed_tmp_db(tmp_path, _db_template_path)
    return DatabaseManager(FakeConfig(tmp_path), FakeLogger())


@pytest.fixture(scope="session")
def _base_web_app(tmp_path_factory, _db_template_path):
    """Build the admin FastAPI app (244 routes + Pydantic schemas) once per worker."""
    init_dir = tmp_path_factory.mktemp("web_app_init")
    _seed_tmp_db(init_dir, _db_template_path)

    prev_pw = os.environ.get("T9_PASSWORD")
    prev_pub = os.environ.get("T9_PUBLIC_LIBRARY")
    os.environ["T9_PASSWORD"] = TEST_PASSWORD
    os.environ["T9_PUBLIC_LIBRARY"] = "1"

    from web.services.view_logger import ViewLogger
    orig_start = ViewLogger.start
    ViewLogger.start = lambda self: None

    config = FakeWebConfig(init_dir)
    logger = FakeLogger()

    orig_cfg = orig_log = orig_fcfg = orig_flog = None
    if "web.app" not in sys.modules:
        import config as config_module
        import logger as logger_module
        orig_cfg = config_module.TranslationConfig
        orig_log = logger_module.Logger
        config_module.TranslationConfig = lambda: config
        logger_module.Logger = lambda cfg: logger
        if "web.app_factory" in sys.modules:
            import web.app_factory as factory_module
            orig_fcfg = factory_module.TranslationConfig
            orig_flog = factory_module.Logger
            factory_module.TranslationConfig = lambda: config
            factory_module.Logger = lambda cfg: logger

    try:
        import web.app as app_module
        return app_module.create_app(config=config, logger=logger)
    finally:
        ViewLogger.start = orig_start
        if orig_cfg is not None:
            import config as config_module
            import logger as logger_module
            config_module.TranslationConfig = orig_cfg
            logger_module.Logger = orig_log
        if orig_fcfg is not None:
            import web.app_factory as factory_module
            factory_module.TranslationConfig = orig_fcfg
            factory_module.Logger = orig_flog
        if prev_pw is None:
            os.environ.pop("T9_PASSWORD", None)
        else:
            os.environ["T9_PASSWORD"] = prev_pw
        if prev_pub is None:
            os.environ.pop("T9_PUBLIC_LIBRARY", None)
        else:
            os.environ["T9_PUBLIC_LIBRARY"] = prev_pub


@pytest.fixture(scope="session")
def _base_public_web_app(tmp_path_factory, _db_template_path):
    """Build the public-only FastAPI app once per worker."""
    init_dir = tmp_path_factory.mktemp("public_web_app_init")
    _seed_tmp_db(init_dir, _db_template_path)

    from web.services.view_logger import ViewLogger
    orig_start = ViewLogger.start
    ViewLogger.start = lambda self: None
    try:
        from web.app_factory import create_app
        return create_app(config=FakeWebConfig(init_dir), logger=FakeLogger(),
                          public_only=True)
    finally:
        ViewLogger.start = orig_start


@pytest.fixture
def web_app(tmp_path, monkeypatch, _db_template_path, _base_web_app):
    """FastAPI app from web.app.create_app wired to a tmp SQLite DB.

    Shares tmp_path with the `db` fixture, so chapters saved through `db`
    are visible to the app. Reuses the session-scoped FastAPI route table
    via rebind_app() so each test gets fresh DB/config/auth state without
    rebuilding 244 routes and Pydantic TypeAdapters.
    """
    monkeypatch.setenv("T9_PASSWORD", TEST_PASSWORD)
    monkeypatch.setenv("T9_PUBLIC_LIBRARY", "1")
    monkeypatch.delenv("T9_SECURE_COOKIE", raising=False)

    from web.services.view_logger import ViewLogger
    monkeypatch.setattr(ViewLogger, "start", lambda self: None)

    _seed_tmp_db(tmp_path, _db_template_path)
    from web.app_factory import rebind_app
    return rebind_app(_base_web_app, config=FakeWebConfig(tmp_path), logger=FakeLogger())


@pytest.fixture
def public_web_app(tmp_path, monkeypatch, _db_template_path, _base_public_web_app):
    """Public-only app (the web/public_app.py surface) on a tmp SQLite DB.

    Shares tmp_path with the `db` fixture like web_app does. settings_store
    is pointed at a tmp settings.json so the PublicGateMiddleware and
    /simple read a per-test public_library value, never the real file.
    """
    import settings_store

    monkeypatch.setenv("T9_PUBLIC_LIBRARY", "1")
    monkeypatch.setattr(settings_store, "_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings_store, "_data", None)
    monkeypatch.setattr(settings_store, "_mtime_ns", None)

    from web.services.view_logger import ViewLogger
    monkeypatch.setattr(ViewLogger, "start", lambda self: None)

    _seed_tmp_db(tmp_path, _db_template_path)
    from web.app_factory import rebind_app
    return rebind_app(_base_public_web_app, config=FakeWebConfig(tmp_path), logger=FakeLogger())


@pytest.fixture
def api_client(web_app):
    """Unauthenticated client against the test app."""
    from tests.api_client import SyncASGIClient

    return SyncASGIClient(web_app)


@pytest.fixture
def admin_client(web_app):
    """Client holding a valid admin session cookie (real login flow)."""
    from tests.api_client import SyncASGIClient
    from web.auth import reset_login_limiters

    # Per-test reset: many HTTP tests share 127.0.0.1 and would otherwise
    # exhaust the login sliding-window limiter mid-suite.
    reset_login_limiters()

    login = SyncASGIClient(web_app).post(
        "/api/auth/login", json={"password": TEST_PASSWORD})
    assert login.status_code == 200, login.text
    token = login.cookies.get("t9_session")
    assert token, "login did not set the session cookie"
    return SyncASGIClient(web_app, headers={"Cookie": f"t9_session={token}"})
