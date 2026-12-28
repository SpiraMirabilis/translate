"""
Shared FastAPI application factory for the two T9 web processes.

- ``create_app()``                 — the full admin app (web.app:app, port 8000):
  translation engine, job manager, WebSocket, auth, all admin API routers,
  plus the public reader surface.
- ``create_app(public_only=True)`` — the public reader app (web.public_app:app,
  port 8001): ONLY the unauthenticated public surface (/api/public/*,
  /api/health, /simple, the Library/Reader SPA routes and static assets).
  No admin routes exist in this process at all, so the reverse proxy in
  front of it needs no path whitelist, and heavy admin/translation work
  in the main process cannot slow public serving.

Both processes share the same database (MySQL; per-process pools) and the
same built frontend in web/frontend/dist. Runtime settings propagate across
processes via settings_store's mtime-based reload of settings.json.
"""
import copy
import json
import os
import re
from contextlib import asynccontextmanager
from html import escape
from typing import get_args
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.responses import RedirectResponse, HTMLResponse, JSONResponse, PlainTextResponse

import sitemap as sitemap_builder
from web import analytics, cdn_cache, seo_html
from web.services import media_urls
from config import TranslationConfig
from logger import Logger
from database import DatabaseManager

from web.services.view_logger import ViewLogger
from web.api import (health, community, public, recommendations_public, comments_public,
                     error_reports_public)

# ------------------------------------------------------------------
# HEAD support for pages
# ------------------------------------------------------------------

class HeadAsGetMiddleware:
    """Answer HEAD on every non-API path the way its GET would, minus the body.

    FastAPI's ``@app.get`` routes don't register HEAD (Starlette's plain
    ``Route`` does, FastAPI's ``APIRoute`` doesn't), so every page, sitemap
    and SPA route answered HEAD with a 405. Crawlers, sitemap validators and
    uptime monitors probe with HEAD and read that as "the URL is broken".

    The request runs as a GET and only the body is dropped, so the status
    and headers (Content-Type, Content-Length, Cache-Control, canonical
    redirects) are the GET's own. ``/api/`` and ``/ws`` are left out on
    purpose: an ebook download logs a reader view and may start a
    minutes-long build when no copy exists, and a probe must do neither.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope["method"] != "HEAD"
                or scope["path"].startswith(("/api/", "/ws"))):
            await self.app(scope, receive, send)
            return

        async def send_headers_only(message):
            if message["type"] == "http.response.body":
                # Keep more_body so the response still completes properly.
                message = {"type": "http.response.body", "body": b"",
                           "more_body": message.get("more_body", False)}
            await send(message)

        await self.app(dict(scope, method="GET"), receive, send_headers_only)


# ------------------------------------------------------------------
# Application setup
# ------------------------------------------------------------------

def _bind_app_services(ctx: dict, config=None, logger=None):
    """Initialize (or rebind, in tests) DB, services, and API routers for an app."""
    public_only = ctx["public_only"]
    config = config or TranslationConfig()
    logger = logger or Logger(config)
    entity_manager = DatabaseManager(config, logger, strict_writes=True)

    # Public surface — wired in both processes (the admin UI's Library and
    # Reader pages call /api/public/* too).
    view_logger = ViewLogger(entity_manager)
    public.init(entity_manager, config, view_logger)
    recommendations_public.init(entity_manager)
    error_reports_public.init(entity_manager)
    comments_public.init(entity_manager, config)
    community.init(entity_manager)
    health.init(entity_manager)

    if not public_only:
        entity_manager.recover_translation_claims()
        # Admin machinery — translation engine, job manager, module hooks.
        # Imported lazily so the public process never loads any of it.
        from translation_engine import TranslationEngine
        from web.services.job_manager import job_hub, job_registry, start_queue
        from web.services.web_interface import WebInterface
        from web.api import (
            translation, books, entities, queue_api, settings_api,
            dictionary_api, activity_log_api, api_calls, wordpress_api,
            recommendations_admin, reader_stats_api, comments_admin,
            error_reports_admin,
            revisions, grammar, mail_ingest, deps, footnote_candidates,
            sitemap, scrape_api, nu_api,
        )

        # Shared engine for the non-job callers (entity advice, dictionary
        # lookups, book tooling). Translation runs do NOT use it — see below.
        translator = TranslationEngine(config, logger, entity_manager)

        def make_web_interface(job, translation_model=None, advice_model=None):
            """Build a WebInterface owned by exactly one translation run.

            Per-run model overrides used to be written onto the shared config
            and restored in a finally block. That is non-reentrant: a second
            run would swap the first's model mid-chapter (and with it
            max_chars, hence the chunking), then restore the value the first
            run saw at entry. Cloning the config per job removes the race
            outright — TranslationEngine holds nothing but config/logger/db,
            so an instance per run is cheap.

            It also gives each run its own WebInterface, which is what makes
            ui.py's one-shot fields (_merge_prefix, _cleaned_translations)
            safe once more than one job can be live.
            """
            run_cfg = copy.copy(config)
            if translation_model:
                run_cfg.translation_model = translation_model
            if advice_model:
                run_cfg.advice_model = advice_model
            engine = TranslationEngine(run_cfg, logger, entity_manager)
            return WebInterface(engine, entity_manager, logger, job)

        job_hub.db_manager = entity_manager
        # Module activity summaries go through the hub so they hit the DB AND
        # broadcast live over WebSocket (plain db.add_activity_log otherwise).
        # The hub, not a job: module backfills aren't part of any translation
        # run, and routing them through one would stamp them with that job's
        # book_id rather than the book the transform actually touched.
        from modules import set_activity_notifier
        set_activity_notifier(job_hub.log_activity)

        deps.init(entity_manager)
        translation.init(make_web_interface, job_registry, entity_manager, start_queue)
        books.init(entity_manager, translator, logger)
        revisions.init(entity_manager)
        grammar.init(entity_manager, config)
        entities.init(entity_manager, translator)
        queue_api.init(entity_manager, job_registry, make_web_interface, start_queue)
        # Every start (Dashboard Translate, Queue page, MCP, scrape worker)
        # waits here for a free slot; these are what it calls to start one.
        start_queue.configure(entity_manager, {
            "queue": lambda opts: queue_api.start_now(queue_api.ProcessNextRequest(**opts)),
            "text": lambda opts: translation.start_now(translation.TranslateRequest(**opts)),
        })
        settings_api.init(config)
        settings_api.init_db(entity_manager)
        dictionary_api.init(entity_manager, translator)
        activity_log_api.init(entity_manager)
        api_calls.init(entity_manager)
        # Publishing is its own long-running task, not a translation job — it
        # broadcasts and logs through the hub directly.
        wordpress_api.init(config, entity_manager, job_hub)
        recommendations_admin.init(entity_manager)
        error_reports_admin.init(entity_manager, config)
        mail_ingest.init(entity_manager)
        reader_stats_api.init(entity_manager)
        comments_admin.init(entity_manager)
        footnote_candidates.init(entity_manager)
        sitemap.init(entity_manager, config)
        scrape_api.init(entity_manager, job_hub)
        nu_api.init(entity_manager)

        from web.auth import configure_auth
        configure_auth()

    ctx["config"] = config
    ctx["logger"] = logger
    ctx["entity_manager"] = entity_manager
    ctx["view_logger"] = view_logger
    ctx["sitemap_dir"] = sitemap_builder.resolve_output_dir(config)


def rebind_app(app: FastAPI, config=None, logger=None) -> FastAPI:
    """Rebind an existing FastAPI app (from create_app) to a fresh DB/config.

    Used by the test suite to avoid rebuilding 244 FastAPI routes and Pydantic
    TypeAdapters on every HTTP test while keeping full per-test isolation.
    """
    _bind_app_services(app.state._t9_ctx, config=config, logger=logger)
    return app


def create_app(config=None, logger=None, public_only: bool = False) -> FastAPI:
    ctx = {"public_only": public_only}
    _bind_app_services(ctx, config=config, logger=logger)

    # Flush buffered reader views on clean shutdown (best-effort; up to a few
    # seconds of views are accepted-lost on a hard kill).
    @asynccontextmanager
    async def lifespan(app):
        ctx["view_logger"].start()
        if not public_only:
            # Dispatcher thread for starts waiting on a slot (admin only).
            from web.services.job_manager import start_queue
            start_queue.start()
            # Sends queued Cloudflare Cache-Tag purges — one sender per zone,
            # because the Free plan allows 5 tag purges a minute.
            from web.services import cdn_purge
            cdn_purge.start(ctx["entity_manager"])
        yield
        ctx["view_logger"].stop()
        if not public_only:
            from web.services import cdn_purge
            cdn_purge.stop()

    if public_only:
        # No docs/openapi on the public surface — nothing to advertise.
        site = getattr(ctx["config"], "public_site_name", None) or "Public"
        app = FastAPI(title=f"{site} Reader", version="1.0.0",
                      docs_url=None, redoc_url=None, openapi_url=None,
                      lifespan=lifespan)
    else:
        app = FastAPI(title=f"{ctx['config'].site_name} Translation GUI", version="1.0.0",
                      lifespan=lifespan)
    app.state._t9_ctx = ctx

    from db.chapters_repo import ChapterConflict
    from db.queue_repo import EmptySource

    @app.exception_handler(EmptySource)
    async def empty_source(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(ChapterConflict)
    async def chapter_conflict(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": str(exc)}, status_code=409)

    if not public_only:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    # WordPress-style feed URL fallback: some RSS readers probe /?feed=rss2
    # at the site root before trying link-rel autodiscovery. Catch anywhere
    # outside /api/ and redirect to our canonical feed. The path form
    # (/feed, /feed/, /feed/rss-chapters…) is a permanent move: the old
    # WordPress site's feeds land here via www.boondollars.com, and a
    # subscriber (NovelUpdates included) should update the URL it holds.
    #
    # Fictioneer's archive-sort parameters (?post_type=fcn_story&orderby=…&
    # ago=…) are leftovers too: before the novels.boondollars.com fallback
    # learned QSD it forwarded them onto /library, and Google still recrawls
    # dozens of those URLs. The Library ignores them, so each one was a 200
    # duplicate of the Library. 301 them to the clean URL, keeping any of the
    # Library's own parameters.
    #
    # The public reader's Library lives at "/" — its one canonical URL.
    # /library on the public host is a 404 (retired 2026-12-06 with the move
    # to www.boonnovels.org): it 301'd to "/" from 2026-11, after two URLs
    # serving one page failed Search Console validation, and the old host's
    # Apache vhost now carries the legacy /library?… links to the new root.
    # Book and chapter pages keep their /library/… URLs. The admin host keeps
    # /library: its "/" is the dashboard.
    _WP_LISTING_PARAMS = frozenset(("post_type", "orderby", "order", "ago"))
    _library_home = "/" if public_only else "/library"

    class FeedRedirectMiddleware:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return
            path = scope.get("path", "")
            if not path.startswith("/api/"):
                if path == "/feed" or path.startswith("/feed/"):
                    resp = RedirectResponse("/api/public/feed.rss", status_code=301)
                    await resp(scope, receive, send)
                    return
                qs = scope.get("query_string", b"")
                if qs:
                    request = Request(scope)
                    feed = request.query_params.get("feed", "").lower()
                    if feed in ("rss", "rss2", "atom", "rdf"):
                        resp = RedirectResponse("/api/public/feed.rss", status_code=302)
                        await resp(scope, receive, send)
                        return
                    if path == "/" or (not public_only and path in ("/library", "/library/")):
                        params = request.query_params
                        if _WP_LISTING_PARAMS.intersection(params.keys()):
                            from urllib.parse import urlencode
                            kept = [(k, v) for k, v in params.multi_items()
                                    if k not in _WP_LISTING_PARAMS]
                            target = _library_home + (f"?{urlencode(kept)}" if kept else "")
                            resp = RedirectResponse(target, status_code=301)
                            await resp(scope, receive, send)
                            return
            await self.app(scope, receive, send)

    app.add_middleware(FeedRedirectMiddleware)

    # Static asset & page cache headers — added AFTER FeedRedirectMiddleware
    # so it wraps around it and stamps Cache-Control on its /feed and listing 301s.
    class CacheHeaderMiddleware:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return
            path = scope.get("path", "")

            async def send_with_cache_headers(message):
                if message["type"] == "http.response.start":
                    status = message["status"]
                    headers = MutableHeaders(scope=message)
                    # A 304 revalidates a stored 200 and its headers replace the stored
                    # ones, so it must carry the 200's policy — never the error one.
                    ok = status in (200, 304)
                    if path.startswith("/api/"):
                        # Googlebot fetches these while rendering and would otherwise
                        # index the JSON URLs themselves as thin duplicates of the
                        # pages. noindex (unlike a robots.txt Disallow) leaves them
                        # fetchable for rendering. Feeds and images are left alone.
                        if headers.get("content-type", "").startswith("application/json"):
                            headers.setdefault("X-Robots-Tag", "noindex")
                    elif path.startswith("/assets/") and ok:
                        # Vite-built assets have content hashes — cache for 1 year
                        headers["Cache-Control"] = "public, max-age=31536000, immutable"
                    elif path.startswith("/assets/"):
                        # Never let a failed asset fetch inherit the immutable header.
                        # A deploy that serves index.html before its hashed chunks land
                        # would otherwise pin the 404 in Cloudflare and mod_cache_disk
                        # for a year, and no purge of either could be trusted to stick.
                        headers["Cache-Control"] = "no-store"
                    elif status == 301 and not path.startswith(("/api/", "/ws")):
                        headers.setdefault("Cache-Control", "public, max-age=3600")
                    elif not path.startswith("/api/") and path.endswith((".ico", ".png", ".jpg", ".svg", ".webp", ".woff2", ".woff")):
                        # Other static files — cache for 1 day
                        headers["Cache-Control"] = "public, max-age=86400" if ok else "no-store"
                    elif path == "/" or (not path.startswith("/api/") and not path.startswith("/ws") and "." not in path.split("/")[-1]):
                        # SPA HTML pages — short public caching on the reader host to
                        # absorb crawler/traffic bursts (Vite keeps old hashed chunks
                        # for 30 days, and disable_content_cache turns it off live);
                        # admin host always revalidates; errors stay no-store.
                        if ok:
                            if public_only:
                                import settings_store
                                if settings_store.get("disable_content_cache", False):
                                    headers.setdefault("Cache-Control", "no-store, max-age=0")
                                else:
                                    headers.setdefault(
                                        "Cache-Control", "public, max-age=60, stale-while-revalidate=300"
                                    )
                            else:
                                headers.setdefault("Cache-Control", "no-cache")
                        else:
                            headers.setdefault("Cache-Control", "no-store")
                    if public_only:
                        # Cloudflare edge cache is opt-in per response (web/cdn_cache.py):
                        # anything under the eligible paths that set no edge policy is
                        # not stored at the edge.
                        from web import cdn_cache
                        cdn_cache.default_no_store(path, headers)
                await send(message)

            await self.app(scope, receive, send_with_cache_headers)

    app.add_middleware(CacheHeaderMiddleware)

    if not os.getenv("CF_TURNSTILE_SECRET_KEY", "").strip():
        ctx["logger"].warning(
            "=" * 62 + "\n"
            "TURNSTILE DISABLED — CF_TURNSTILE_SECRET_KEY is not set.\n"
            "Comment/recommendation spam protection is limited to rate\n"
            "limiting only. Set TURNSTILE_REQUIRED=1 to fail closed instead.\n"
            + "=" * 62
        )

    if public_only:
        # The only gate the public process needs: when the public library is
        # switched off in Settings, the whole public API disappears. The
        # setting is read live (settings_store reloads settings.json on
        # mtime change), so the admin process flipping it takes effect here
        # without a restart. /api/health stays open for the watchdog.
        class PublicGateMiddleware:
            def __init__(self, app):
                self.app = app

            async def __call__(self, scope, receive, send):
                if scope["type"] == "http":
                    path = scope.get("path", "")
                    if path.startswith("/api/public/") or path == "/simple":
                        import settings_store
                        if not settings_store.get("public_library", True):
                            resp = JSONResponse({"detail": "Not found"}, status_code=404)
                            await resp(scope, receive, send)
                            return
                await self.app(scope, receive, send)

        app.add_middleware(PublicGateMiddleware)

        # Country geoblock (Settings → Public reader). Added after the gate so
        # it is the outer layer: a blocked visitor gets the block page for
        # every path, and nothing inside rewrites its no-store header.
        class GeoblockMiddleware:
            def __init__(self, app):
                self.app = app

            async def __call__(self, scope, receive, send):
                if scope["type"] != "http":
                    await self.app(scope, receive, send)
                    return
                from web.services import geoblock
                blocked = geoblock.blocked_countries()
                if not blocked:
                    await self.app(scope, receive, send)
                    return
                path = scope.get("path", "")
                request = Request(scope)
                if (geoblock.request_country(request) in blocked
                        and not geoblock.is_exempt(path)):
                    resp = geoblock.block_response(request)
                    await resp(scope, receive, send)
                    return

                async def send_with_vary(message):
                    if message["type"] == "http.response.start":
                        headers = MutableHeaders(scope=message)
                        cc = (headers.get("Cache-Control") or "").lower()
                        if (path.startswith("/api/public/")
                                or (not geoblock.is_exempt(path)
                                    and "no-store" not in cc and "private" not in cc)):
                            # Keep Apache's disk cache / proxies from answering a blocked
                            # country with a response stored for an allowed one.
                            vary = headers.get("Vary")
                            if not vary or "cf-ipcountry" not in vary.lower():
                                headers["Vary"] = f"{vary}, CF-IPCountry" if vary else "CF-IPCountry"
                    await send(message)

                await self.app(scope, receive, send_with_vary)

        app.add_middleware(GeoblockMiddleware)

        # The SPA polls /api/auth/status on load (including on Library and
        # Reader pages). Answer it here so the poll gets a clean "not
        # authenticated" instead of a 404 — historically noisy failures on
        # this path tripped fail2ban. There is deliberately NO login
        # endpoint in this process.
        @app.get("/api/auth/status")
        async def auth_status_stub():
            import settings_store
            return JSONResponse({
                "authenticated": False,
                "auth_required": True,
                "public_library": bool(settings_store.get("public_library", True)),
                # Tells the SPA it is running on the reader process, where
                # "/" renders the Library in place instead of the admin
                # login form (the root must not redirect).
                "public_only": True,
            }, headers={"Cache-Control": "no-store"})

        # Where Cloudflare's geoblock redirect rule sends a blocked country
        # (cf_rules.py). The block happens at the edge, before the cache —
        # GeoblockMiddleware alone can't stop the edge handing a blocked
        # visitor a page it stored for someone else. Same page, same message.
        @app.get("/blocked")
        async def geoblocked_page(request: Request):
            from web.services import geoblock
            return geoblock.block_response(request)
    else:
        # Auth — must be added after CORS so CORS headers are still set on 401s
        from web.auth import AuthMiddleware, router as auth_router
        app.add_middleware(AuthMiddleware)

        # Auth routes (login/logout/status) — before other API routes
        app.include_router(auth_router)

        # Admin API routes
        from web.api import (
            translation, books, entities, queue_api, settings_api,
            dictionary_api, activity_log_api, api_calls, wordpress_api,
            recommendations_admin, reader_stats_api, comments_admin,
            error_reports_admin,
            revisions, grammar, mail_ingest, footnote_candidates, sitemap,
            scrape_api, nu_api,
        )
        app.include_router(translation.router)
        app.include_router(books.router)
        from web.api import codex_login, harnesses, studio
        app.include_router(harnesses.router)
        app.include_router(codex_login.router)
        app.include_router(studio.router)
        app.include_router(revisions.router)
        app.include_router(grammar.router)
        app.include_router(entities.router)
        app.include_router(queue_api.router)
        app.include_router(settings_api.router)
        app.include_router(dictionary_api.router)
        app.include_router(activity_log_api.router)
        app.include_router(api_calls.router)
        app.include_router(wordpress_api.router)
        app.include_router(recommendations_admin.router)
        app.include_router(error_reports_admin.router)
        app.include_router(mail_ingest.router)
        app.include_router(reader_stats_api.router)
        app.include_router(community.admin)
        app.include_router(comments_admin.router)
        app.include_router(footnote_candidates.router)
        # Sitemap generation — admin only, and absent from the public process
        # so no crawler can trigger a 38k-row build (see web/api/sitemap.py).
        app.include_router(sitemap.router)
        # Automated scraping — the worker is t9-scraper.service; these only
        # read its state and queue work for it.
        app.include_router(scrape_api.router)
        # NovelUpdates posting — the NU lane runs in the same worker.
        app.include_router(nu_api.router)

    # Public API routes — both processes
    app.include_router(health.router)
    app.include_router(public.router)
    app.include_router(recommendations_public.router)
    app.include_router(error_reports_public.router)
    app.include_router(comments_public.router)
    app.include_router(comments_public.board)
    app.include_router(community.public)

    # ------------------------------------------------------------------
    # robots.txt
    #
    # Registered here (before the SPA catch-all) so it isn't swallowed by
    # the index.html route. Served by both processes, with different bodies:
    # the admin host is disallowed wholesale, the public reader allows the
    # SPA but keeps crawlers off the generated ebook downloads.
    #
    # robots.txt matches URL paths, not rendered links, so blocking the API
    # paths is what actually protects them — the reader's download buttons
    # and /simple both point at the same /api/public/... URLs. The SPA book
    # and chapter routes stay crawlable. `*` inside a path is the widely
    # supported wildcard extension (Google/Bing/etc.); the download handlers
    # also send X-Robots-Tag as a backstop for crawlers that ignore it.
    # ------------------------------------------------------------------
    _ROBOTS_ADMIN = "User-agent: *\nDisallow: /\n"

    _ROBOTS_PUBLIC = (
        "User-agent: *\n"
        "\n"
        "# Generated ebook downloads: a crawl miss can kick off a multi-minute\n"
        "# EPUB/AZW3 build, and the files are not content we want indexed.\n"
        "Disallow: /api/public/books/*/epub\n"
        "Disallow: /api/public/books/*/azw3\n"
        "\n"
        "# Same downloads as reached from the plain-HTML book list.\n"
        "Disallow: /simple\n"
    )

    @app.get("/robots.txt", response_class=PlainTextResponse)
    async def robots_txt():
        if not public_only:
            return PlainTextResponse(_ROBOTS_ADMIN, headers={"Cache-Control": "no-store"})
        import settings_store
        if not settings_store.get("public_library", True):
            # Library switched off — the whole public surface 404s, so don't
            # invite crawling of it.
            return PlainTextResponse(_ROBOTS_ADMIN, headers={"Cache-Control": "no-store"})
        body = _ROBOTS_PUBLIC
        # Advertise the sitemap only once one exists on disk: a Sitemap: line
        # pointing at a 404 is a standing error in Search Console. The cron
        # rebuild (python3 sitemap.py) is what makes it appear.
        base = sitemap_builder.resolve_base_url(ctx["config"])
        if base and os.path.isfile(os.path.join(ctx["sitemap_dir"], "sitemap.xml")):
            body += f"\nSitemap: {base}/sitemap.xml\n"
        return PlainTextResponse(body, headers={"Cache-Control": "public, max-age=300"})

    # ------------------------------------------------------------------
    # Generated sitemap files.
    #
    # Served as plain static bytes off disk — Google only accepts a sitemap
    # it can fetch from the site itself, but generating one walks every
    # chapter row of every public book (~38k), which no crawler may trigger.
    # A cron job runs `python3 sitemap.py` (see sitemap.py::write_files,
    # which writes atomically) and this route only reads the result.
    # Registered before the SPA catch-all so /sitemap.xml isn't swallowed by
    # index.html, and before /simple for the same reason.
    # ------------------------------------------------------------------
    _sitemap_name_re = re.compile(r"^sitemap(?:-(?:core(?:-\d{1,4})?|chapters-\d{1,4}|\d{1,4}))?\.xml$")

    @app.get("/sitemap.xml", include_in_schema=False)
    @app.get("/sitemap-{part}.xml", include_in_schema=False)
    async def sitemap_file(part: str = None):
        from fastapi.responses import FileResponse
        name = "sitemap.xml" if part is None else f"sitemap-{part}.xml"
        # part comes straight off the URL: pin it to the generated shape so
        # nothing resembling a path can be assembled here.
        if not _sitemap_name_re.match(name):
            return PlainTextResponse("Not found", status_code=404)
        if not _public_catalog_allowed():
            return PlainTextResponse("Not found", status_code=404)
        path = os.path.join(ctx["sitemap_dir"], name)
        if not os.path.isfile(path):
            return PlainTextResponse("Not found", status_code=404)
        return FileResponse(path, media_type="application/xml",
                            headers={"Cache-Control": "public, max-age=3600"})

    # ------------------------------------------------------------------
    # Plain-HTML book list for primitive / e-ink browsers.
    #
    # No SPA, no JS, minimal CSS — a bare <ul> of public books linking to
    # the existing public EPUB endpoint. Registered here (before the SPA
    # catch-all below) so /simple isn't swallowed by the index.html route.
    # Lives outside /api so the auth middleware treats it as a public
    # static route; the EPUB links carry a same-host Referer, which passes
    # the public origin check.
    # ------------------------------------------------------------------
    _html_open_re = re.compile(r"<html\b[^>]*>", re.IGNORECASE)

    def _public_page(html: str) -> str:
        """Add the Google Tag Manager snippet in the public process only —
        the admin host serves the same pages and stays out of analytics.

        Also marks <html data-reader-host>: index.html's pre-paint script and
        libraryHome.js read that attribute synchronously on frame 0 (before
        /api/auth/status resolves). Check ONLY the <html> opening tag itself —
        index.html mentions "data-reader-host" in comments and JS, so a whole-
        document substring check silently skipped stamping the attribute."""
        if not public_only:
            return html
        m = _html_open_re.search(html)
        if m and "data-reader-host" not in m.group(0):
            html = html[:m.start()] + "<html data-reader-host" + m.group(0)[5:] + html[m.end():]
        return analytics.with_gtm(html)

    def _public_catalog_allowed() -> bool:
        """The same public-library gate as /api/public/*, for the pages that
        carry the catalog outside the API (/simple, the /library shell)."""
        if public_only:
            import settings_store
            return bool(settings_store.get("public_library", True))
        from web.auth import is_public_library, auth_required
        return not auth_required() or is_public_library()

    if public_only:
        @app.get("/transfer", include_in_schema=False)
        def site_transfer_page(request: Request, n: str = ""):
            """Old-domain half of the reader-state handoff (web/services/
            site_transfer.py). Served only when the request's Host is the
            previous_site_url host; the old vhost proxies just this path."""
            import settings_store
            from web.services import site_transfer
            target = site_transfer.transfer_target(
                request.headers.get("host", ""),
                settings_store.get("previous_site_url", "") or "",
                sitemap_builder.resolve_base_url(ctx["config"]) or "",
            )
            if not target:
                return HTMLResponse("<!DOCTYPE html><title>Not found</title><p>Not found.</p>",
                                    status_code=404, headers={"Cache-Control": "no-store"})
            site = settings_store.get("public_site_name", "Boonnovels") or "Boonnovels"
            return HTMLResponse(site_transfer.transfer_page(target, n, site), headers={
                "Cache-Control": "no-store", "X-Robots-Tag": "noindex"})

    @app.get("/simple", response_class=HTMLResponse)
    def simple_book_list():
        # Honour the same public-library gate as /api/public/* — otherwise
        # turning the public library off still leaks the catalog at /simple.
        if not _public_catalog_allowed():
            return HTMLResponse(
                "<!DOCTYPE html><title>Not found</title><p>Not found.</p>",
                status_code=404,
            )

        import azw3
        import settings_store
        default_site = getattr(ctx["config"], "public_site_name", None) or "Library"
        site = settings_store.get("public_site_name", default_site) or default_site
        azw3_on = azw3.is_available()  # only show the AZW3 column when we can build them

        rows = []
        for b in ctx["entity_manager"].list_books(order_by="popular"):
            if not b.get("is_public", True):
                continue
            if not b.get("published_chapter_count", 0):
                continue  # no published chapters -> ebook would 404
            bid = b["id"]
            title = escape(str(b.get("title") or "Untitled"))
            author = escape(str(b.get("author") or ""))
            count = b.get("published_chapter_count", 0)
            meta_parts = []
            if author:
                meta_parts.append(f"by {author}")
            meta_parts.append(f"{count} chapter{'s' if count != 1 else ''}")
            meta = " &mdash; ".join(meta_parts)

            cells = [
                f'<td class="title">{title}<div class="meta">{meta}</div></td>',
                f'<td class="dl"><a href="/api/public/books/{bid}/epub">EPUB</a></td>',
            ]
            if azw3_on:
                cells.append(f'<td class="dl"><a href="/api/public/books/{bid}/azw3">AZW3</a></td>')
            rows.append("<tr>" + "".join(cells) + "</tr>")

        ncols = 3 if azw3_on else 2
        if rows:
            head_cells = "<th>Title</th><th>EPUB</th>" + ("<th>AZW3</th>" if azw3_on else "")
            body = (f"<thead><tr>{head_cells}</tr></thead>\n<tbody>\n"
                    + "\n".join(rows) + "\n</tbody>")
        else:
            body = f'<tbody><tr><td colspan="{ncols}">No books available.</td></tr></tbody>'
        table = f'<table>\n{body}\n</table>'

        kinds = "EPUB &amp; AZW3 (Kindle)" if azw3_on else "EPUB"
        site_esc = escape(site)
        html = (
            "<!DOCTYPE html>\n"
            '<html lang="en">\n<head>\n'
            '<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{site_esc} &mdash; eBook Library</title>\n"
            "<style>\n"
            "body{font-family:Georgia,serif;margin:1em;max-width:44em;color:#000;background:#fff;}\n"
            "h1{font-size:1.4em;border-bottom:2px solid #000;padding-bottom:.3em;}\n"
            "table{width:100%;border-collapse:collapse;}\n"
            "th,td{text-align:left;padding:.5em .4em;border-bottom:1px solid #999;vertical-align:top;}\n"
            "th{border-bottom:2px solid #000;font-size:.9em;}\n"
            "td.title{font-size:1.05em;}\n"
            "td.dl{white-space:nowrap;}\n"
            "a{text-decoration:underline;color:#000;}\n"
            ".meta{font-size:.8em;color:#333;margin-top:.2em;}\n"
            "</style>\n</head>\n<body>\n"
            f"<h1>{site_esc} &mdash; Download eBooks</h1>\n"
            f"<p>Download books as {kinds}.</p>\n"
            f"{table}\n"
            "</body>\n</html>\n"
        )
        return HTMLResponse(_public_page(html))

    # Serve built frontend (production)
    static_dir = os.path.join(os.path.dirname(__file__), "frontend", "dist")
    if os.path.isdir(static_dir):
        from fastapi.responses import FileResponse

        index_html = os.path.join(static_dir, "index.html")
        notfound_html = os.path.join(static_dir, "404.html")

        # Serve actual static assets (JS, CSS, images, etc.)
        app.mount("/assets", StaticFiles(directory=os.path.join(static_dir, "assets")), name="static-assets")

        # Per-book RSS autodiscovery: feed readers fetch the page URL server-side
        # and don't run JS, so the React-injected <link> is invisible to them.
        # For book-detail and chapter-reader routes we splice a per-book
        # <link rel="alternate"> into the served index.html so non-JS crawlers
        # discover the book's feed.
        _book_path_re = re.compile(
            r"^(?P<kind>library/book|library/read|read)/(?P<book>\d{1,9})(?:/(?P<chapter>\d{1,9}))?/?$")
        _library_path_re = re.compile(r"^library/?$")
        _about_path_re = re.compile(r"^library/about/?$")
        # The global-feed autodiscovery tag baked into index.html. On book
        # and chapter pages it is REPLACED by the book's own feed tag, so
        # single-feed autodiscovery tools (e.g. Novel Updates) can't pick
        # the site-wide feed by mistake.
        _global_feed_re = re.compile(
            r'<link rel="alternate" type="application/rss\+xml"[^>]*href="/api/public/feed\.rss"[^>]*>')
        with open(index_html, "r", encoding="utf-8") as fh:
            _index_html_text = fh.read()

        # Route-chunk <link rel="modulepreload"> hints from Vite's manifest so
        # lazy-split public pages (Library, BookDetail, Reader, About) download
        # in parallel with the entry chunk instead of adding a waterfall hop.
        _manifest_path = os.path.join(static_dir, ".vite", "manifest.json")
        _vite_manifest = {}
        if os.path.isfile(_manifest_path):
            try:
                with open(_manifest_path, "r", encoding="utf-8") as fh:
                    _vite_manifest = json.load(fh)
            except Exception:
                _vite_manifest = {}

        def _route_preload_tags(entry_key: str) -> list[str]:
            seen = set()
            tags = []

            def visit(key):
                if key in seen or key not in _vite_manifest:
                    return
                seen.add(key)
                info = _vite_manifest[key]
                f = info.get("file")
                if f:
                    href = f"/{f.lstrip('/')}"
                    if href not in _index_html_text:
                        tags.append(f'<link rel="modulepreload" crossorigin href="{escape(href, quote=True)}" />')
                for imp in info.get("imports") or ():
                    visit(imp)

            visit(entry_key)
            return tags

        _PRELOAD_LIBRARY = _route_preload_tags("src/pages/Library.jsx")
        _PRELOAD_BOOK = _route_preload_tags("src/pages/BookDetail.jsx")
        _PRELOAD_READER = _route_preload_tags("src/pages/Reader.jsx")
        _PRELOAD_ABOUT = _route_preload_tags("src/pages/About.jsx")

        def _canonical_url(kind: str, book_id: int, chapter: int | None) -> str | None:
            """Absolute canonical URL for a reader route, or None if unknown.

            The reader is reachable at two path shapes for the same page —
            /read/{id}/{n} (what the RSS feeds link to) and
            /library/read/{id}/{n} (what the site itself links to, and what
            the sitemap lists). Without a canonical those are two URLs for
            one chapter. The /library form wins everywhere.

            Absolute, because a canonical is only useful across hosts: the
            admin host serves these same paths behind a login wall, and the
            tag points Google at the reader host either way. With no
            SITE_BASE_URL configured we emit nothing rather than guess.
            """
            base = sitemap_builder.resolve_base_url(ctx["config"])
            if not base:
                return None
            if kind == "library/book" or chapter is None:
                # A chapterless /read/{id} or /library/read/{id} lands on the
                # book (the reader picks a chapter client-side and rewrites
                # the URL), so the book page is the canonical target.
                return f"{base}/library/book/{book_id}"
            return f"{base}/library/read/{book_id}/{chapter}"

        def _with_head_tags(html: str, tags: list) -> str:
            tags = [t for t in tags if t]
            if not tags:
                return html
            return html.replace("</head>", "".join(tags) + "</head>", 1)

        def _canonical_tag(url: str | None) -> str | None:
            return f'<link rel="canonical" href="{escape(url, quote=True)}" />' if url else None

        def _index_for_discussions(path, request):
            params = request.query_params
            query = {}
            path = "/" + path.rstrip("/")
            if path == "/library/discussions":
                if re.fullmatch(r"[1-9][0-9]*", params.get("book_id", "")):
                    query["book_id"] = params["book_id"]
                elif params.get("category") in get_args(comments_public.Category):
                    query["category"] = params["category"]
            elif re.fullmatch(r"[1-9][0-9]{0,17}", params.get("post", "")):
                post = int(params["post"])
                # Resolve anonymously. For nonpublic posts leave the lookup to
                # the reader, which can supply the author's identity.
                result = comments_public.resolve_discussion_post(post)
                if result:
                    topic, _, page, _ = result
                    path = f"/library/discussions/{topic['id']}"
                    if page > 1:
                        path += f"?page={page}"
                return RedirectResponse(f"{path}#post-{post}", status_code=301)

            page = params.get("page", "")
            if re.fullmatch(r"[1-9][0-9]*", page) and page != "1":
                query["page"] = page
            if query:
                path += "?" + urlencode(query)
            base = sitemap_builder.resolve_base_url(ctx["config"])
            html = _with_head_tags(_index_html_text, [_canonical_tag(base + path if base else None)])
            site_tag = _inline_json("site-data", public.public_site_info())
            return HTMLResponse(_public_page(html.replace("</body>", site_tag + "</body>", 1)))

        def _not_found():
            if public_only and os.path.isfile(notfound_html):
                with open(notfound_html, "r", encoding="utf-8") as fh:
                    return HTMLResponse(_public_page(fh.read()), status_code=404,
                                        headers={"Cache-Control": "no-store"})
            if os.path.isfile(notfound_html):
                return FileResponse(notfound_html, status_code=404,
                                    headers={"Cache-Control": "no-store"})
            return HTMLResponse("<h1>Not found</h1>", status_code=404)

        def _site_name() -> str:
            import settings_store
            return settings_store.get("public_site_name", "Boonnovels") or "Boonnovels"

        def _redirect_with_query(target: str, request: Request | None) -> RedirectResponse:
            qs = request.url.query if request else ""
            if qs:
                target = f"{target}?{qs}"
            return RedirectResponse(target, status_code=301)

        def _index_for_book(kind: str, book_id: int, chapter: int | None,
                            request: Request | None = None):
            """index.html for a book or chapter route, with the page's real content.

            Splices in (web/seo_html.py) a <title>, a meta description, JSON-LD,
            a static #ssr block — the chapter prose with prev/next/book/library
            links, or the book page with its chapter list — plus this book's RSS
            autodiscovery tag, the canonical URL, and the exact API payload
            inline (#book-data / #chapter-data + #site-data) so React paints
            immediately without a client-side API waterfall.

            On the public host, any non-canonical spelling (legacy /read/{id}/{n},
            chapterless /read/{id} and /library/read/{id}, leading zeros, or
            trailing-slash variants) 301-redirects to the canonical URL once
            visibility is verified (private books and unpublished chapters still
            404 directly without leaking existence).
            """
            if not _public_catalog_allowed():
                return _not_found()
            em = ctx["entity_manager"]
            book = em.get_book(book_id=book_id)
            if not book or not book.get("is_public", True):
                return _not_found()
            site_name = _site_name()
            base = sitemap_builder.resolve_base_url(ctx["config"]) or None
            shaped_book = public.shape_public_book(book)
            cover_url = shaped_book.get("cover_high_url") or shaped_book.get("cover_medium_url") or shaped_book.get("cover_url")
            if chapter is not None:
                ch = em.get_chapter(book_id=book_id, chapter_number=chapter,
                                    published_only=True)
                if not ch:
                    return _not_found()
                canonical_path = f"/library/read/{book_id}/{chapter}"
                if public_only and (kind == "read" or (request and request.url.path != canonical_path)):
                    return _redirect_with_query(canonical_path, request)
                prev_ch, next_ch = em.get_adjacent_chapters(
                    book_id, chapter, published_only=True
                )
                illustrations = media_urls.illustration_map(em, book_id,
                                                            ch.get("content"),
                                                            fallback_local=True)
                page = seo_html.chapter_page(
                    book, ch, None, site_name, illustrations,
                    prev_n=prev_ch["chapter"] if prev_ch else None,
                    next_n=next_ch["chapter"] if next_ch else None,
                    base_url=base,
                    cover_url=cover_url,
                )
                # Omit raw source-language lines from inline HTML to avoid
                # shipping a third copy of the chapter on every crawl/load;
                # has_source stays True so ReaderSettings refetches on demand.
                inline_tag = _inline_json("chapter-data", {
                    "bookId": book_id,
                    "book": shaped_book,
                    "chapter": public.shape_public_chapter(
                        ch, book_id, include_untranslated=False
                    ),
                    "prev": prev_ch,
                    "next": next_ch,
                })
                # The newest published chapter counts as new whatever its age:
                # its page gains a "next" link when the next chapter goes live.
                edge = cdn_cache.edge_headers(
                    cdn_cache.chapter_ttl(ch.get("translation_date"), ch.get("published_at"),
                                          latest=next_ch is None),
                    [cdn_cache.HTML_TAG, cdn_cache.book_tag(book_id),
                     cdn_cache.chapter_tag(book_id, chapter)])
            else:
                canonical_path = f"/library/book/{book_id}"
                if public_only and (
                    kind in ("read", "library/read")
                    or (request and request.url.path != canonical_path)
                ):
                    return _redirect_with_query(canonical_path, request)
                chapters = (
                    em.list_chapter_titles(book_id, published_only=True, include_ids=True)
                    if hasattr(em, "list_chapter_titles")
                    else em.list_chapters(book_id, published_only=True)
                )
                page = seo_html.book_page(
                    book, chapters, site_name, base_url=base, cover_url=cover_url
                )
                inline_tag = _inline_json("book-data", {
                    "bookId": book_id,
                    "book": shaped_book,
                    # Compact [chapter_num, title, id] tuples keep multi-thousand-chapter
                    # book shells lean; BookDetail.jsx normalizes both shapes.
                    "chapters": [[c["chapter"], c.get("title"), c.get("id")] for c in chapters],
                })
                ttl, tags = public.book_edge(book)
                edge = cdn_cache.edge_headers(ttl, [cdn_cache.HTML_TAG, *tags])
            site_tag = _inline_json("site-data", public.public_site_info())
            title = escape(f"{book.get('title', 'Book')} — New Chapters", quote=True)
            # One feed URL per book, on its book page and every chapter page.
            # Chapter pages used to advertise a windowed ?around=N feed, which
            # handed crawlers ~76k distinct feed URLs; the endpoint still
            # accepts the parameter, nothing links to it.
            href = f"/api/public/books/{book_id}/feed.rss"
            tag = (f'<link rel="alternate" type="application/rss+xml" '
                   f'title="{title}" href="{href}" />')
            html, n = _global_feed_re.subn(tag.replace("\\", "\\\\"), _index_html_text, count=1)
            if n == 0:  # index.html lost its global tag — just add ours
                html = _with_head_tags(_index_html_text, [tag])
            head_tags = [_canonical_tag(_canonical_url(kind, book_id, chapter))]
            if chapter is not None:
                head_tags.extend(_PRELOAD_READER)
            else:
                head_tags.extend(_PRELOAD_BOOK)
                if cover_url:
                    head_tags.append(
                        f'<link rel="preload" as="image" href="{escape(cover_url, quote=True)}" fetchpriority="high" />'
                    )
            html = _with_head_tags(html, head_tags)
            html = seo_html.splice(html, page)
            html = html.replace("</body>", site_tag + inline_tag + "</body>", 1)
            return HTMLResponse(_public_page(html), headers=edge if public_only else None)

        def _index_for_about(request: Request | None = None):
            """index.html for /library/about with static SSR content and canonical."""
            if not _public_catalog_allowed():
                if public_only:
                    return _not_found()
                return HTMLResponse(_public_page(_index_html_text))
            if public_only and request and request.url.path != "/library/about":
                return _redirect_with_query("/library/about", request)
            site_info = public.public_site_info()
            base = sitemap_builder.resolve_base_url(ctx["config"]) or None
            page = seo_html.about_page(
                _site_name(),
                site_info.get("nu_forum_username", ""),
                base_url=base,
                contact_email=site_info.get("contact_email", ""),
                abuse_email=site_info.get("abuse_email", ""),
            )
            html = _with_head_tags(
                _index_html_text,
                ([_canonical_tag(f"{base}/library/about")] if base else []) + _PRELOAD_ABOUT,
            )
            html = seo_html.splice(html, page)
            html = html.replace("</body>", _inline_json("site-data", site_info) + "</body>", 1)
            return HTMLResponse(_public_page(html), headers=cdn_cache.edge_headers(
                cdn_cache.ABOUT_TTL, [cdn_cache.HTML_TAG]) if public_only else None)

        # The Library's default sort (useLocalStorage('library.sort', …) in
        # Library.jsx). Only a reader on this sort gets the inlined payload.
        _LIBRARY_DEFAULT_SORT = "trending"

        def _inline_json(element_id: str, data) -> str:
            """<script type="application/json"> safe to splice into HTML: no
            "</script>" or comment opener can survive the \\u escapes."""
            text = (json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                    .replace("<", "\\u003c").replace(">", "\\u003e")
                    .replace("&", "\\u0026"))
            return f'<script type="application/json" id="{element_id}">{text}</script>'

        def _index_for_library():
            """index.html for /library (and the public root): the static book
            list for crawlers (#ssr), plus the exact GET /api/public/books
            payload inline as #library-data, so the SPA paints the Library
            without waiting on a second request after its JS loads.

            With the public library switched off the API 404s: on the public
            host the root 404s too (avoiding a 200 soft-404); on the admin host
            the plain shell lets AuthMiddleware / the login screen take over."""
            if not _public_catalog_allowed():
                if public_only:
                    return _not_found()
                return HTMLResponse(_public_page(_index_html_text))
            payload = public.public_book_list(_LIBRARY_DEFAULT_SORT)
            payload["sort"] = _LIBRARY_DEFAULT_SORT
            base = sitemap_builder.resolve_base_url(ctx["config"]) or None
            import settings_store
            page = seo_html.library_page(payload["books"], _site_name(), base_url=base,
                                         title=settings_store.get("library_title", "") or "")
            html = _with_head_tags(
                _index_html_text,
                ([_canonical_tag(f"{base}/")] if base else []) + _PRELOAD_LIBRARY,
            )
            html = seo_html.splice(html, page)
            inlines = (
                _inline_json("site-data", public.public_site_info())
                + _inline_json("library-data", payload)
            )
            html = html.replace("</body>", inlines + "</body>", 1)
            return HTMLResponse(_public_page(html), headers=cdn_cache.edge_headers(
                cdn_cache.LIBRARY_TTL, [cdn_cache.HTML_TAG, cdn_cache.LIBRARY_TAG])
                if public_only else None)

        static_root = os.path.realpath(static_dir)

        _volatile_re = re.compile(rb'"(?:view_count|recent_views)":\d+')

        def _conditional(response, request: Request):
            """ETag + 304 for the generated pages. Crawlers revalidate with
            If-None-Match; without a validator every recrawl of an unchanged
            chapter re-downloaded and re-processed the whole page, which is
            crawl budget spent on nothing across ~76k URLs. Weak, because
            Apache and Cloudflare re-encode the body."""
            if not isinstance(response, HTMLResponse) or response.status_code != 200:
                return response
            import hashlib
            # Counters inlined for the SPA move with every reader view; a
            # validator that tracked them would never match on a recrawl.
            etag = 'W/"%s"' % hashlib.md5(_volatile_re.sub(b"", response.body)).hexdigest()
            if public.etag_matches(request.headers.get("if-none-match", ""), etag):
                from starlette.responses import Response
                not_modified = Response(status_code=304, headers={"ETag": etag})
                cdn_cache.copy_edge_headers(response.headers, not_modified.headers)
                return not_modified
            response.headers["ETag"] = etag
            return response

        # SPA catch-all: any non-API path serves index.html for client-side routing
        @app.get("/{full_path:path}")
        def serve_spa(full_path: str, request: Request):
            return _conditional(_serve_spa(full_path, request), request)

        def _serve_spa(full_path: str, request: Request):
            if public_only:
                if full_path.lower() == "index.html":
                    return _redirect_with_query("/", request)
                if full_path.lower() in ("404.html", "502.html", "503.html"):
                    return _not_found()
            if full_path.lower() == "favicon.ico" and os.path.isfile(os.path.join(static_root, "favicon.png")):
                return RedirectResponse("/favicon.png", status_code=301)
            # Serve real files (e.g. favicon.png) strictly within static_dir.
            # Reject leading slashes ("//etc/passwd") and ".." traversal.
            if full_path and not os.path.isabs(full_path) and "\x00" not in full_path:
                candidate = os.path.realpath(os.path.join(static_root, full_path))
                if candidate.startswith(static_root + os.sep) and os.path.isfile(candidate):
                    return FileResponse(candidate)
            if re.fullmatch(r"library/discussions(?:/[1-9][0-9]*)?/?", full_path):
                if not _public_catalog_allowed():
                    return _not_found()
                return _index_for_discussions(full_path, request)
            if _about_path_re.match(full_path):
                return _index_for_about(request)
            m = _book_path_re.match(full_path)
            if m:
                chapter = int(m.group("chapter")) if m.group("chapter") else None
                return _index_for_book(m.group("kind"), int(m.group("book")), chapter, request)
            if (public_only and not full_path) or (not public_only and _library_path_re.match(full_path)):
                # The public root IS the library, served in place, and is its
                # canonical URL; on the public host /library falls through to
                # the 404 below.
                return _index_for_library()
            # On the public host every valid route is matched explicitly above;
            # anything else — including unknown /library/* or /read/* paths —
            # gets a real 404 instead of a 200 empty shell (soft 404).
            if public_only:
                return _not_found()
            return FileResponse(index_html)

    # Outermost layer (added last): every middleware inside sees a GET.
    app.add_middleware(HeadAsGetMiddleware)

    return app
