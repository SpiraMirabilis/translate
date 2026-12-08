"""Object-store providers: DigitalOcean Spaces vs Cloudflare R2.

No network: boto3.client and httpx.post are replaced with recorders.
"""
from types import SimpleNamespace

import pytest

import backup_spaces
import config as config_mod
import copy_object_store
import ebook_build
import spaces

R2_ENV = {
    "OBJECT_STORE": "r2",
    "SPACES_ENABLED": "1",
    "R2_ACCOUNT_ID": "acct123",
    "R2_ACCESS_KEY_ID": "rk",
    "R2_SECRET_ACCESS_KEY": "rs",
    "R2_BUCKET": "t9-media",
    "R2_PUBLIC_BASE": "https://media.example.org",
    "R2_ZONE_ID": "zone9",
}
SPACES_ENV = {
    "SPACES_ENABLED": "1",
    "BUCKET_ENDPOINT": "https://spiraspira.nyc3.digitaloceanspaces.com",
    "BUCKET_ACCESS_ID": "dk",
    "BUCKET_SECRET": "ds",
}


def cfg(env):
    return SimpleNamespace(**config_mod.object_store_settings(env=env), script_dir="/nonexistent/")


@pytest.fixture(autouse=True)
def fresh_client(monkeypatch):
    monkeypatch.setattr(spaces, "_client", None)
    monkeypatch.setattr(spaces, "_client_cfg", None)


class FakeS3:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.puts = []
        self.deleted = []
        self.listing = []

    def put_object(self, **kw):
        if hasattr(kw.get("Body"), "read"):
            kw["Body"] = kw["Body"].read()
        self.puts.append(kw)

    def delete_object(self, **kw):
        self.deleted.append(kw["Key"])

    def delete_objects(self, Bucket, Delete):
        self.deleted.extend(o["Key"] for o in Delete["Objects"])

    def get_paginator(self, _name):
        listing = self.listing
        return SimpleNamespace(paginate=lambda **kw: [
            {"Contents": [{"Key": k} for k in listing if k.startswith(kw["Prefix"])]}])


@pytest.fixture
def s3(monkeypatch):
    made = []

    def client(service, **kwargs):
        assert service == "s3"
        made.append(FakeS3(**kwargs))
        return made[-1]

    import boto3
    monkeypatch.setattr(boto3, "client", client)
    return made


@pytest.fixture
def purges(monkeypatch):
    calls = []
    monkeypatch.setenv("CF_API_EMAIL", "a@b.c")
    monkeypatch.setenv("CF_API_KEY", "k")

    def post(url, json, headers, timeout):
        calls.append((url, list(json["files"])))
        return SimpleNamespace(status_code=200, json=lambda: {"success": True}, text="")

    import httpx
    monkeypatch.setattr(httpx, "post", post)
    return calls


# ---------------------------------------------------------------- settings

def test_spaces_defaults_unchanged():
    c = cfg(SPACES_ENV)
    assert c.object_store == "spaces"
    assert c.spaces_bucket == "spiraspira"
    assert c.spaces_region == "nyc3"
    assert c.spaces_prefix == "t9"
    assert c.spaces_cdn_base == "https://spiraspira.nyc3.cdn.digitaloceanspaces.com"
    assert spaces.is_enabled(c)


def test_r2_settings_fill_the_same_attributes():
    c = cfg(R2_ENV)
    assert c.object_store == "r2"
    assert c.spaces_endpoint == "https://acct123.r2.cloudflarestorage.com"
    assert (c.spaces_access_key, c.spaces_secret_key) == ("rk", "rs")
    assert c.spaces_bucket == "t9-media"
    assert c.spaces_prefix == "t9"          # keys identical across providers
    assert c.r2_zone_id == "zone9"
    assert spaces.public_url(c, "t9/covers/1.jpg") == "https://media.example.org/t9/covers/1.jpg"


def test_unknown_provider_disables_storage_instead_of_crashing():
    c = cfg({**SPACES_ENV, "OBJECT_STORE": "s4"})
    assert not c.spaces_enabled
    assert not spaces.is_enabled(c)


# ---------------------------------------------------------------- client

def test_spaces_client_is_regional_virtual_hosted(s3):
    spaces._get_client(cfg(SPACES_ENV))
    kw = s3[-1].kwargs
    assert kw["endpoint_url"] == "https://nyc3.digitaloceanspaces.com"
    assert kw["region_name"] == "nyc3"
    assert kw["config"].s3 == {"addressing_style": "virtual"}


def test_r2_client_is_account_endpoint_path_style(s3):
    spaces._get_client(cfg(R2_ENV))
    kw = s3[-1].kwargs
    assert kw["endpoint_url"] == "https://acct123.r2.cloudflarestorage.com"
    assert kw["region_name"] == "auto"
    assert kw["config"].s3 == {"addressing_style": "path"}


def test_switching_provider_rebuilds_the_cached_client(s3):
    spaces._get_client(cfg(SPACES_ENV))
    spaces._get_client(cfg(R2_ENV))
    assert len(s3) == 2


def test_r2_without_endpoint_is_unavailable(s3):
    env = {k: v for k, v in R2_ENV.items() if k != "R2_ACCOUNT_ID"}
    assert spaces._get_client(cfg(env)) is None
    assert not s3


# ---------------------------------------------------------------- put args

def test_acl_only_on_spaces():
    assert spaces.put_args(cfg(SPACES_ENV), "t9/covers/1.jpg", "image/jpeg")["ACL"] == "public-read"
    assert "ACL" not in spaces.put_args(cfg(R2_ENV), "t9/covers/1.jpg", "image/jpeg")


@pytest.mark.parametrize("key,immutable", [
    ("t9/epub/5/5-abcdef012345.epub", True),
    ("t9/azw3/5/5-abcdef012345.azw3", True),
    ("t9/covers/5_medium.webp", False),
    ("t9/illustrations/5/m1.png", False),
])
def test_cache_control_by_key(key, immutable):
    cc = spaces.put_args(cfg(R2_ENV), key, "x/y")["CacheControl"]
    assert cc == (spaces.CACHE_IMMUTABLE if immutable else spaces.CACHE_MUTABLE_PURGED)
    # Spaces' CDN is never purged, so a mutable key stays at an hour there.
    cc = spaces.put_args(cfg(SPACES_ENV), key, "x/y")["CacheControl"]
    assert cc == (spaces.CACHE_IMMUTABLE if immutable else spaces.CACHE_MUTABLE)


def test_content_disposition_ascii_and_utf8():
    assert spaces.content_disposition("My_Book.epub") == 'attachment; filename="My_Book.epub"'
    cd = spaces.content_disposition("仙逆.epub")
    assert cd.startswith('attachment; filename="')
    assert "filename*=UTF-8''%E4%BB%99%E9%80%86.epub" in cd
    cd.encode("ascii")  # S3 header values must be ASCII


def test_offload_names_the_download_after_the_book(s3, tmp_path, monkeypatch):
    c = cfg(R2_ENV)
    art = tmp_path / "7.epub"
    art.write_bytes(b"epub-bytes")
    monkeypatch.setattr(spaces, "object_size", lambda config, key: len(b"epub-bytes"))
    monkeypatch.setattr(spaces, "prune_epub_versions", lambda *a, **k: 0)
    key = ebook_build.offload(c, 7, "epub", str(art), "2026-12-01", book={"title": "Far Shore"})
    put = s3[-1].puts[-1]
    assert put["Key"] == key
    assert put["ContentDisposition"] == 'attachment; filename="Far_Shore.epub"'
    assert put["CacheControl"] == spaces.CACHE_IMMUTABLE
    assert not art.exists()


# ---------------------------------------------------------------- purge

def test_r2_overwrite_purges_the_public_url(s3, purges, tmp_path):
    f = tmp_path / "c.webp"
    f.write_bytes(b"x")
    assert spaces.upload(cfg(R2_ENV), str(f), "t9/covers/1_medium.webp")
    v = spaces.media_version(str(f))
    # The bare URL and the ?v= URL pages will now link.
    assert purges == [("https://api.cloudflare.com/client/v4/zones/zone9/purge_cache",
                       ["https://media.example.org/t9/covers/1_medium.webp",
                        f"https://media.example.org/t9/covers/1_medium.webp?v={v}"])]


def test_versioned_media_url_changes_when_the_file_is_rewritten(tmp_path):
    c = cfg(R2_ENV)
    c.script_dir = str(tmp_path)
    (tmp_path / "covers").mkdir()
    f = tmp_path / "covers" / "1_medium.webp"
    assert spaces.url_for_relpath(c, "covers/1_medium.webp", versioned=True) == \
        "https://media.example.org/t9/covers/1_medium.webp"      # no file → bare
    f.write_bytes(b"first")
    a = spaces.url_for_relpath(c, "covers/1_medium.webp", versioned=True)
    assert a.startswith("https://media.example.org/t9/covers/1_medium.webp?v=")
    assert spaces.url_for_relpath(c, "covers/1_medium.webp", versioned=True) == a
    f.write_bytes(b"second, longer")
    b = spaces.url_for_relpath(c, "covers/1_medium.webp", versioned=True)
    assert b != a and b.split("?")[0] == a.split("?")[0]
    assert spaces.url_for_relpath(c, "covers/1_medium.webp") == a.split("?")[0]


def test_payload_cover_urls_are_versioned(tmp_path):
    from types import SimpleNamespace
    from web.services import media_urls
    c = cfg(R2_ENV)
    c.script_dir = str(tmp_path)
    (tmp_path / "covers").mkdir()
    for name in ("4.png", "4_medium.webp", "4_thumb.webp"):
        (tmp_path / "covers" / name).write_bytes(name.encode())
    urls = media_urls.cover_urls(SimpleNamespace(config=c), {"id": 4, "cover_image": "covers/4.png"})
    assert all("?v=" in u for u in urls), urls


def test_versioned_upload_is_not_purged(s3, purges, tmp_path):
    f = tmp_path / "b.epub"
    f.write_bytes(b"x")
    assert spaces.upload(cfg(R2_ENV), str(f), "t9/epub/1/1-abc.epub")
    assert purges == []


def test_spaces_never_purges(s3, purges, tmp_path):
    f = tmp_path / "c.webp"
    f.write_bytes(b"x")
    c = cfg(SPACES_ENV)
    assert spaces.upload(c, str(f), "t9/covers/1.webp")
    assert spaces.delete(c, "t9/covers/1.webp")
    assert purges == []


def test_purge_skipped_without_zone(s3, purges):
    assert spaces.purge_urls(cfg({**R2_ENV, "R2_ZONE_ID": ""}), ["t9/covers/1.jpg"]) == 0
    assert purges == []


def test_purge_batches(purges):
    keys = [f"t9/illustrations/1/{i}.png" for i in range(65)]
    assert spaces.purge_urls(cfg(R2_ENV), keys) == 65
    assert [len(files) for _url, files in purges] == [30, 30, 5]


def test_purge_failure_never_raises(monkeypatch):
    monkeypatch.setenv("CF_API_EMAIL", "a@b.c")
    monkeypatch.setenv("CF_API_KEY", "k")
    import httpx

    def boom(*a, **k):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(httpx, "post", boom)
    assert spaces.purge_urls(cfg(R2_ENV), ["t9/covers/1.jpg"]) == 0


def test_delete_prefix_purges_withdrawn_objects(s3, purges):
    c = cfg(R2_ENV)
    client = spaces._get_client(c)
    client.listing = ["t9/epub/4/4-a.epub", "t9/epub/4/4-b.epub", "t9/epub/5/5-a.epub"]
    assert spaces.delete_prefix(c, "epub/4") == 2
    assert purges[-1][1] == ["https://media.example.org/t9/epub/4/4-a.epub",
                             "https://media.example.org/t9/epub/4/4-b.epub"]


# ---------------------------------------------------------------- backups

def backup_env(monkeypatch, env):
    monkeypatch.setattr(backup_spaces, "_env", lambda k, d="": env.get(k, d))


def test_backup_spaces_conf(monkeypatch):
    backup_env(monkeypatch, {"BACKUP_BUCKET": "t9backups",
                             "BACKUP_BUCKET_ENDPOINT": "https://nyc3.digitaloceanspaces.com",
                             "BUCKET_ACCESS_ID": "dk", "BUCKET_SECRET": "ds"})
    bucket, region, endpoint, key_id, _secret, r2 = backup_spaces._conf()
    assert (bucket, region, endpoint, key_id, r2) == (
        "t9backups", "nyc3", "https://nyc3.digitaloceanspaces.com", "dk", False)
    assert backup_spaces.upload_extra_args("abc", r2)["ACL"] == "private"


def test_backup_r2_conf(monkeypatch):
    backup_env(monkeypatch, {"BACKUP_BUCKET": "t9-backups",
                             "BACKUP_BUCKET_ENDPOINT": "https://acct123.r2.cloudflarestorage.com",
                             "BACKUP_BUCKET_ACCESS_ID": "bk", "BACKUP_BUCKET_SECRET": "bs"})
    bucket, region, endpoint, key_id, _secret, r2 = backup_spaces._conf()
    assert (region, endpoint, key_id, r2) == (
        "auto", "https://acct123.r2.cloudflarestorage.com", "bk", True)
    args = backup_spaces.upload_extra_args("abc", r2)
    assert "ACL" not in args
    assert args["Metadata"] == {"sha256": "abc"}


def test_backup_r2_refuses_the_public_media_key(monkeypatch):
    backup_env(monkeypatch, {"BACKUP_BUCKET": "t9-backups",
                             "BACKUP_BUCKET_ENDPOINT": "https://acct123.r2.cloudflarestorage.com",
                             "BUCKET_ACCESS_ID": "dk", "BUCKET_SECRET": "ds"})
    with pytest.raises(SystemExit):
        backup_spaces._conf()


# ---------------------------------------------------------------- copy script

@pytest.mark.parametrize("key,match", [
    ("t9/epub/12/12-abc.epub", ("epub", "12")),
    ("t9/azw3/3/3-abc.azw3", ("azw3", "3")),
    ("t9/covers/12.jpg", None),
])
def test_copy_script_spots_ebooks(key, match):
    m = copy_object_store.EBOOK_KEY_RE.search(key)
    assert (m.groups() if m else None) == match


# ---------------------------------------------------------------- mirror_relpath

def media_cfg(tmp_path, env=R2_ENV):
    c = cfg(env)
    c.script_dir = str(tmp_path)
    (tmp_path / "covers").mkdir()
    (tmp_path / "covers" / "7_medium.webp").write_bytes(b"x")
    return c


def test_mirror_uploads_and_stays_quiet(s3, purges, tmp_path, caplog):
    c = media_cfg(tmp_path)
    assert spaces.mirror_relpath(c, "covers/7_medium.webp") is True
    assert s3[0].puts[0]["Key"] == "t9/covers/7_medium.webp"
    assert "NOT MIRRORED" not in caplog.text


def test_mirror_off_is_a_silent_noop(s3, tmp_path, caplog):
    c = media_cfg(tmp_path, {**R2_ENV, "SPACES_ENABLED": "0"})
    assert spaces.mirror_relpath(c, "covers/7_medium.webp") is False
    assert s3 == [] and "NOT MIRRORED" not in caplog.text


def test_mirror_logs_a_failed_put_with_the_path(s3, purges, tmp_path, caplog, monkeypatch):
    def refuse(self, **kw):
        raise RuntimeError("InvalidAccessKeyId")
    monkeypatch.setattr(FakeS3, "put_object", refuse)
    c = media_cfg(tmp_path)
    assert spaces.mirror_relpath(c, "covers/7_medium.webp") is False
    assert "InvalidAccessKeyId" in caplog.text            # spaces.upload's own error
    assert "MEDIA NOT MIRRORED: covers/7_medium.webp" in caplog.text
    assert "r2 (t9-media)" in caplog.text


def test_mirror_never_raises(monkeypatch, tmp_path, caplog):
    def boom(*a, **k):
        raise ValueError("bad config")
    monkeypatch.setattr(spaces, "upload_relpath", boom)
    c = media_cfg(tmp_path)
    assert spaces.mirror_relpath(c, "covers/7_medium.webp") is False
    assert "MEDIA NOT MIRRORED: covers/7_medium.webp" in caplog.text
    assert "ValueError: bad config" in caplog.text


def test_cover_derivative_failure_is_logged(s3, purges, tmp_path, caplog, monkeypatch):
    """A derivative is generated locally, its upload fails, and the failure
    must be visible — this path used to swallow it."""
    import cover_images
    from PIL import Image
    def refuse(self, **kw):
        raise RuntimeError("NoSuchBucket")
    monkeypatch.setattr(FakeS3, "put_object", refuse)
    c = cfg(R2_ENV)
    c.script_dir = str(tmp_path)
    (tmp_path / "covers").mkdir()
    Image.new("RGB", (600, 900)).save(tmp_path / "covers" / "9.png")
    path = cover_images.ensure_derivative(c, {"id": 9, "cover_image": "covers/9.png"}, "medium")
    assert path and path.endswith("covers/9_medium.webp")   # local copy still made
    assert "MEDIA NOT MIRRORED: covers/9_medium.webp" in caplog.text


def test_replaced_cover_regenerates_derivatives(s3, purges, tmp_path):
    """Replacing a cover writes the same path (covers/9.png → covers/9.png),
    so generate_all must rebuild derivatives that already exist — it used to
    keep serving the first upload's medium/thumb (book 193, 2026-12-08)."""
    import cover_images
    from PIL import Image
    c = cfg(R2_ENV)
    c.script_dir = str(tmp_path)
    (tmp_path / "covers").mkdir()
    book = {"id": 9, "cover_image": "covers/9.png"}
    Image.new("RGB", (600, 900), (255, 0, 0)).save(tmp_path / "covers" / "9.png")
    cover_images.generate_all(c, book)
    Image.new("RGB", (600, 900), (0, 0, 255)).save(tmp_path / "covers" / "9.png")
    cover_images.generate_all(c, book)
    for kind in ("medium", "thumb"):
        with Image.open(tmp_path / "covers" / f"9_{kind}.webp") as im:
            r, g, b = im.convert("RGB").getpixel((5, 5))
        assert b > 200 and r < 50, kind
    assert not list((tmp_path / "covers").glob("*.tmp"))
    # A plain ensure_derivative still leaves an existing file alone.
    before = (tmp_path / "covers" / "9_medium.webp").stat().st_mtime_ns
    cover_images.ensure_derivative(c, book, "medium")
    assert (tmp_path / "covers" / "9_medium.webp").stat().st_mtime_ns == before
