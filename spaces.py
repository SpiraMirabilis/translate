"""
S3-compatible object storage for public media: DigitalOcean Spaces or
Cloudflare R2, chosen by OBJECT_STORE (see config.object_store_settings).

Offloads serving of covers, in-chapter illustrations, and generated EPUBs to a
bucket + CDN edge, keeping local files as the source of truth. Every
operation is a no-op (returns falsy) when the store is disabled or unconfigured, so
callers can wrap writes/deletes unconditionally and the app behaves exactly as
before in local-only mode.

Object keys mirror the local relative paths under a configurable prefix, e.g.
local `covers/39.jpg` → key `t9/covers/39.jpg` → CDN
`https://<cdn-base>/t9/covers/39.jpg`. The keys are the same on both providers,
so switching is a copy (copy_object_store.py) plus a config change.

Provider differences handled here:
  * ACL — Spaces needs `public-read` per object; R2 has no object ACLs (public
    access is the bucket's custom domain), so none is sent.
  * Endpoint/addressing — Spaces: regional host, virtual-hosted; R2:
    <account>.r2.cloudflarestorage.com, region "auto", path-style.
  * Cache — R2's custom domain sits behind Cloudflare's cache, so an object
    overwritten or deleted under the same key is purged by URL
    (purge_urls; needs R2_ZONE_ID + CF_API_EMAIL/CF_API_KEY). Versioned
    ebook keys never change content and are cached for a year.

The module keeps its old name (and the config keeps its spaces_* attribute
names) so no caller had to change when R2 arrived.
"""
import os
import hashlib
import logging
import re
import threading
from urllib.parse import urlparse

_logger = logging.getLogger("spaces")

_lock = threading.Lock()
_client = None          # cached boto3 S3 client
_client_cfg = None      # the (endpoint, key, secret, region) tuple the client was built for


def _cfg():
    """Pull Spaces config off a TranslationConfig, lazily importing it."""
    from config import TranslationConfig
    # A fresh TranslationConfig just reads already-loaded env/settings; cheap.
    return TranslationConfig()


def is_enabled(config=None):
    """True when Spaces is turned on and credentials are present."""
    c = config or _cfg()
    return bool(
        getattr(c, "spaces_enabled", False)
        and c.spaces_access_key and c.spaces_secret_key
    )


def provider(config):
    """'spaces' or 'r2'."""
    return (getattr(config, "object_store", None) or "spaces").lower()


def is_r2(config):
    return provider(config) == "r2"


def _regional_endpoint(config):
    """Return the bucket-less endpoint boto3 should target.

    Spaces: the .env BUCKET_ENDPOINT is bucket-specific
    (https://<bucket>.<region>.digitaloceanspaces.com); boto3 wants the regional
    host with the bucket passed separately. Derive it from the region, falling
    back to stripping a leading `<bucket>.` from the configured endpoint.
    R2: the account endpoint, as configured.
    """
    if is_r2(config):
        return (config.spaces_endpoint or "").strip().rstrip("/")
    region = config.spaces_region or "nyc3"
    ep = (config.spaces_endpoint or "").strip()
    if ep:
        host = urlparse(ep).netloc or ep
        prefix = f"{config.spaces_bucket}."
        if host.startswith(prefix):
            host = host[len(prefix):]
        return f"https://{host}"
    return f"https://{region}.digitaloceanspaces.com"


def make_client(config):
    """A new (uncached) boto3 S3 client for this config's provider. Raises."""
    import boto3
    from botocore.config import Config as _BotoConfig
    r2 = is_r2(config)
    if r2 and not (config.spaces_endpoint or "").strip():
        raise ValueError("R2 has no endpoint (set R2_ACCOUNT_ID or R2_ENDPOINT)")
    return boto3.client(
        "s3",
        endpoint_url=_regional_endpoint(config),
        region_name="auto" if r2 else (config.spaces_region or "nyc3"),
        aws_access_key_id=config.spaces_access_key,
        aws_secret_access_key=config.spaces_secret_key,
        config=_BotoConfig(s3={"addressing_style": "path" if r2 else "virtual"}),
    )


def _get_client(config):
    """Return a cached boto3 S3 client, or None if disabled/unavailable."""
    global _client, _client_cfg
    if not is_enabled(config):
        return None
    key = (provider(config), config.spaces_endpoint, config.spaces_access_key,
           config.spaces_secret_key, config.spaces_region)
    with _lock:
        if _client is not None and _client_cfg == key:
            return _client
        try:
            _client = make_client(config)
            _client_cfg = key
            return _client
        except Exception as e:
            _logger.error(f"Failed to init {provider(config)} client: {e}")
            _client = None
            return None


def key_for(config, rel_path):
    """Map a local relative path (e.g. 'covers/39.jpg') to its object key."""
    rel = (rel_path or "").lstrip("/")
    prefix = (config.spaces_prefix or "").strip("/")
    return f"{prefix}/{rel}" if prefix else rel


def public_url(config, key):
    """Build the public CDN URL for an object key."""
    base = (config.spaces_cdn_base or "").rstrip("/")
    return f"{base}/{key}" if base else None


def media_version(local_path):
    """Short version token for a local media file, from its mtime and size.

    Appended to CDN URLs as ?v=<token> (url_for_relpath(versioned=True)), so
    a replaced cover or illustration gets a new URL and no browser or edge
    copy of the old one is ever served for it. A stat, not a content hash:
    it runs per cover per payload, and originals are multi-MB PNGs. Any
    rewrite of the file (re-upload, regenerated derivative) changes it.
    None when the file is missing — the URL is then left unversioned.
    """
    try:
        st = os.stat(local_path)
    except OSError:
        return None
    import hashlib
    return hashlib.sha1(f"{st.st_mtime_ns}:{st.st_size}".encode()).hexdigest()[:10]


def versioned_url(url, local_path):
    """`url` with ?v=<media_version(local_path)>, or unchanged without one."""
    v = media_version(local_path) if url else None
    if not v:
        return url
    return f"{url}{'&' if '?' in url else '?'}v={v}"


def url_for_relpath(config, rel_path, versioned=False):
    """Convenience: CDN URL for a local relative path, or None if disabled.

    versioned=True appends ?v=<token> from the local file (media_version):
    what every page and payload links, so a replacement is a new URL. The
    bare URL stays valid (R2/Spaces ignore the query) for links we don't
    control — NovelUpdates, pasted BBCode."""
    if not is_enabled(config) or not rel_path:
        return None
    url = public_url(config, key_for(config, rel_path))
    if versioned:
        url = versioned_url(url, os.path.join(config.script_dir, rel_path))
    return url


# Versioned ebook keys (epub/<id>/<id>-<ver>.epub) never change content, so
# the edge may keep them for a year. Everything else (covers, derivatives,
# illustrations) is overwritten under a stable key:
#  - on R2 every overwrite/delete purges Cloudflare (purge_urls), so the edge
#    keeps them a year (s-maxage); browsers can't be purged, so they keep a
#    day — the longest a returning reader sees a replaced cover;
#  - on Spaces no purge runs, so an hour bounds the staleness everywhere.
# Stored per object at upload: existing objects keep their old header until
# rewritten (set_cache_headers.py).
CACHE_IMMUTABLE = "public, max-age=31536000, immutable"
CACHE_MUTABLE = "public, max-age=3600"
CACHE_MUTABLE_PURGED = "public, max-age=86400, s-maxage=31536000"


def _rel_of_key(config, key):
    prefix = (config.spaces_prefix or "").strip("/")
    if prefix and key.startswith(prefix + "/"):
        return key[len(prefix) + 1:]
    return key


def is_versioned_key(config, key):
    """True for the immutable, version-named ebook keys."""
    return _rel_of_key(config, key).split("/", 1)[0] in ("epub", "azw3")


def cache_control(config, key):
    if is_versioned_key(config, key):
        return CACHE_IMMUTABLE
    return CACHE_MUTABLE_PURGED if is_r2(config) else CACHE_MUTABLE


def content_disposition(download_name):
    """`attachment` header naming the download, RFC 6266: an ASCII fallback
    plus a UTF-8 filename* (S3 header values must be ASCII)."""
    from urllib.parse import quote
    import unicodedata
    name = re.sub(r'[\r\n\x00/\\"]+', "_", download_name or "").strip() or "download"
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r"[^A-Za-z0-9._ ()-]+", "_", ascii_name).strip() or "download"
    if ascii_name == name:
        return f'attachment; filename="{ascii_name}"'
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


def put_args(config, key, content_type, download_name=None):
    """Extra PutObject arguments for this provider and key."""
    args = {"ContentType": content_type, "CacheControl": cache_control(config, key)}
    if not is_r2(config):
        args["ACL"] = "public-read"       # R2 has no object ACLs
    if download_name:
        args["ContentDisposition"] = content_disposition(download_name)
    return args


def upload(config, local_path, key, content_type=None, download_name=None):
    """Upload a local file under `key` (publicly readable). Returns True on success.

    `download_name` sets Content-Disposition, so a CDN download is saved under
    that name instead of the key's basename."""
    client = _get_client(config)
    if client is None:
        return False
    if not os.path.exists(local_path):
        _logger.warning(f"Object upload skipped, missing file: {local_path}")
        return False
    if not content_type:
        import mimetypes
        content_type = mimetypes.guess_type(local_path)[0] or "application/octet-stream"
    try:
        with open(local_path, "rb") as f:
            client.put_object(
                Bucket=config.spaces_bucket, Key=key, Body=f,
                **put_args(config, key, content_type, download_name),
            )
    except Exception as e:
        _logger.error(f"{provider(config)} upload failed ({key}): {e}")
        return False
    _purge_overwritten(config, [key], local_path)
    return True


def upload_relpath(config, rel_path, content_type=None):
    """Upload the local file at script_dir/<rel_path> to its mirrored key."""
    if not is_enabled(config):
        return False
    local_path = os.path.join(config.script_dir, rel_path)
    return upload(config, local_path, key_for(config, rel_path), content_type)


def mirror_relpath(config, rel_path, content_type=None):
    """Best-effort mirror of a local media file (cover, derivative, illustration).

    Never raises: the caller's local save has already succeeded. But a failure
    is always logged with the path, because the public site links media to the
    bucket and a file that never arrived there is simply missing for readers.
    Returns True when uploaded, False when not (including storage off).
    """
    try:
        if not is_enabled(config):
            return False
        if upload_relpath(config, rel_path, content_type):
            return True
        where = f"{provider(config)} ({config.spaces_bucket})"
    except Exception as e:
        where = f"object storage ({type(e).__name__}: {e})"
    _logger.error(f"MEDIA NOT MIRRORED: {rel_path} did not reach {where}; readers "
                  f"get a broken link until it is re-uploaded "
                  f"(python3 backfill_spaces.py)")
    return False


def upload_bytes(config, data, key, content_type="application/octet-stream"):
    """Upload raw bytes under `key` (publicly readable). Returns True on success."""
    client = _get_client(config)
    if client is None:
        return False
    try:
        client.put_object(
            Bucket=config.spaces_bucket, Key=key, Body=data,
            **put_args(config, key, content_type),
        )
    except Exception as e:
        _logger.error(f"{provider(config)} upload_bytes failed ({key}): {e}")
        return False
    _purge_overwritten(config, [key])
    return True


# ---------------------------------------------------------------- cache purge

_PURGE_BATCH = 30          # URLs per purge request (the lowest plan limit)
_PURGE_TIMEOUT = 5.0


def _purge_overwritten(config, keys, local_path=None):
    """Purge mutable keys after an overwrite (a first upload of a new key
    purges a cached 404, which Cloudflare also caches).

    With `local_path` (a single key's source file) the ?v= URL for the new
    version is purged too: a payload can name that URL between the local
    write and the upload finishing, and a request in that window would cache
    the *old* object under the new version for a year."""
    keys = [k for k in keys if not is_versioned_key(config, k)]
    if not keys:
        return
    extra = []
    if local_path and len(keys) == 1:
        url = public_url(config, keys[0])
        vurl = versioned_url(url, local_path)
        if vurl and vurl != url:
            extra.append(vurl)
    purge_urls(config, keys, extra_urls=extra)


def purge_urls(config, keys, extra_urls=()):
    """Best-effort purge of these keys' public URLs from Cloudflare's cache.

    Only meaningful on R2 (served through our zone); a no-op on Spaces and
    when R2_ZONE_ID or CF_API_EMAIL/CF_API_KEY are missing. Never raises.
    Returns the number of URLs Cloudflare accepted."""
    if not is_r2(config) or not (keys or extra_urls):
        return 0
    zone = (getattr(config, "r2_zone_id", "") or "").strip()
    email = os.getenv("CF_API_EMAIL", "").strip()
    api_key = os.getenv("CF_API_KEY", "").strip()
    if not (zone and email and api_key):
        _logger.debug("R2 purge skipped: R2_ZONE_ID / CF_API_EMAIL / CF_API_KEY not set")
        return 0
    urls = [u for u in (public_url(config, k) for k in keys) if u] + list(extra_urls)
    done = 0
    try:
        import httpx
        headers = {"X-Auth-Email": email, "X-Auth-Key": api_key}
        for i in range(0, len(urls), _PURGE_BATCH):
            batch = urls[i:i + _PURGE_BATCH]
            r = httpx.post(f"https://api.cloudflare.com/client/v4/zones/{zone}/purge_cache",
                           json={"files": batch}, headers=headers, timeout=_PURGE_TIMEOUT)
            if r.status_code == 200 and r.json().get("success"):
                done += len(batch)
            else:
                _logger.warning(f"R2 cache purge failed ({r.status_code}): {r.text[:200]}")
    except Exception as e:
        _logger.warning(f"R2 cache purge failed: {e}")
    return done


class SpacesUnavailable(Exception):
    """Raised by exists() when the answer is unknown (transport/auth failure),
    as opposed to a definitive 404. Callers that would do expensive work on
    'missing' (prewarm rebuild + re-upload of every book) must not treat an
    outage as absence."""


def exists(config, key):
    """True if an object exists at `key`, False if it definitively doesn't
    (404). Raises SpacesUnavailable when the check itself failed."""
    client = _get_client(config)
    if client is None:
        return False
    try:
        client.head_object(Bucket=config.spaces_bucket, Key=key)
        return True
    except Exception as e:
        code = None
        resp = getattr(e, "response", None)
        if isinstance(resp, dict):
            code = str(resp.get("ResponseMetadata", {}).get("HTTPStatusCode", "")) \
                or str(resp.get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchKey", "NotFound"):
            return False
        _logger.error(f"Spaces exists({key}) check failed (treating as unavailable): {e}")
        raise SpacesUnavailable(str(e)) from e


def object_size(config, key):
    """Byte size of the object at `key`, or None if it definitively doesn't
    exist (404) or Spaces is disabled. Raises SpacesUnavailable when the check
    itself failed — same contract as exists()."""
    client = _get_client(config)
    if client is None:
        return None
    try:
        head = client.head_object(Bucket=config.spaces_bucket, Key=key)
        return int(head.get("ContentLength", -1))
    except Exception as e:
        code = None
        resp = getattr(e, "response", None)
        if isinstance(resp, dict):
            code = str(resp.get("ResponseMetadata", {}).get("HTTPStatusCode", "")) \
                or str(resp.get("Error", {}).get("Code", ""))
        if code in ("404", "NoSuchKey", "NotFound"):
            return None
        _logger.error(f"Spaces object_size({key}) check failed (treating as unavailable): {e}")
        raise SpacesUnavailable(str(e)) from e


def delete(config, key):
    """Best-effort delete of an object. Returns True if the call succeeded."""
    client = _get_client(config)
    if client is None:
        return False
    try:
        client.delete_object(Bucket=config.spaces_bucket, Key=key)
    except Exception as e:
        _logger.error(f"{provider(config)} delete failed ({key}): {e}")
        return False
    purge_urls(config, [key])
    return True


def delete_relpath(config, rel_path):
    """Best-effort delete of the object mirroring a local relative path."""
    if not is_enabled(config) or not rel_path:
        return False
    return delete(config, key_for(config, rel_path))


def epub_version(book_id, modified_date):
    """Short content-version token for a book's EPUB, derived from modified_date.

    modified_date bumps on every chapter save/edit/replace/delete, so the token
    changes exactly when the EPUB's content does — giving immutable, never-stale
    versioned URLs.
    """
    raw = f"{book_id}:{modified_date or ''}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def epub_key(config, book_id, version):
    """Full object key for a versioned EPUB."""
    return key_for(config, f"epub/{book_id}/{book_id}-{version}.epub")


def prune_epub_versions(config, book_id, keep_key):
    """Delete all EPUB objects for a book except `keep_key` (best-effort)."""
    client = _get_client(config)
    if client is None:
        return 0
    key_prefix = key_for(config, f"epub/{book_id}/")
    deleted = 0
    try:
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=config.spaces_bucket, Prefix=key_prefix):
            objs = [{"Key": o["Key"]} for o in page.get("Contents", []) if o["Key"] != keep_key]
            if objs:
                client.delete_objects(Bucket=config.spaces_bucket, Delete={"Objects": objs})
                deleted += len(objs)
                purge_urls(config, [o["Key"] for o in objs])
    except Exception as e:
        _logger.error(f"Spaces prune_epub_versions failed ({key_prefix}): {e}")
    return deleted


def azw3_key(config, book_id, version):
    """Full object key for a versioned AZW3 (Kindle) file."""
    return key_for(config, f"azw3/{book_id}/{book_id}-{version}.azw3")


def prune_azw3_versions(config, book_id, keep_key):
    """Delete all AZW3 objects for a book except `keep_key` (best-effort)."""
    client = _get_client(config)
    if client is None:
        return 0
    key_prefix = key_for(config, f"azw3/{book_id}/")
    deleted = 0
    try:
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=config.spaces_bucket, Prefix=key_prefix):
            objs = [{"Key": o["Key"]} for o in page.get("Contents", []) if o["Key"] != keep_key]
            if objs:
                client.delete_objects(Bucket=config.spaces_bucket, Delete={"Objects": objs})
                deleted += len(objs)
                purge_urls(config, [o["Key"] for o in objs])
    except Exception as e:
        _logger.error(f"Spaces prune_azw3_versions failed ({key_prefix}): {e}")
    return deleted


def delete_prefix(config, rel_prefix):
    """Best-effort delete of all objects under a local relative prefix (e.g. 'illustrations/39')."""
    client = _get_client(config)
    if client is None:
        return 0
    key_prefix = key_for(config, rel_prefix.rstrip("/")) + "/"
    deleted = 0
    try:
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=config.spaces_bucket, Prefix=key_prefix):
            objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objs:
                client.delete_objects(Bucket=config.spaces_bucket, Delete={"Objects": objs})
                deleted += len(objs)
                purge_urls(config, [o["Key"] for o in objs])
    except Exception as e:
        _logger.error(f"Spaces delete_prefix failed ({key_prefix}): {e}")
    return deleted
