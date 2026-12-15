"""Client for the chapter scraper API (stdlib only; Python 3.9+).

Copy this file into the translation pipeline. Typical flow:

    from scraper_client import ScraperClient

    sc = ScraperClient("http://127.0.0.1:8787", token=os.environ["SCRAPER_TOKEN"])

    # What's new? Read the TOC, then fetch everything after what we have.
    toc = sc.toc("https://twkan.com/book/82888.html")
    if toc["chapterCount"] > have:
        export = sc.chapters("https://twkan.com/book/82888.html", from_chapter=have + 1)
        for ch in export["chapters"]:
            ...  # ch["number"], ch["title"], ch["text"]

Both calls block until the job finishes (polling), raising ScraperError if it
fails. Use submit_* / wait / result for finer control. A job that stops on an
unsolved challenge fails; retry(job_id) resumes it where it left off.

Backfills (a whole new book) should be submitted with priority="low" (or 0): they
run when nothing higher-priority is queued and step aside between pages for higher-priority
jobs (default 100; any number or "low"=0, "normal"=100, "high"=200), so daily updates
never wait behind them. Results can be read while a
job runs, in slices, so translation can start before a backfill finishes:

    job = sc.submit_chapters(book_url, priority="low")
    done = 0
    while True:
        st = sc.status(job["id"])
        for ch in sc.iter_chapters(job["id"], start=done):
            ...                      # only chapters not seen yet
            done += 1
        if st["status"] in ("done", "failed", "cancelled"):
            break
        time.sleep(60)

(The last chapter of a running job can still be growing if the site splits
it across pages; treat it as final once the job is done.)

Any other page, through the same browser and challenge handling:

    html = sc.page("https://example.com/", wait_ms=2000).decode()
    png = sc.page("https://example.com/", format="screenshot")

Where else is this book? Search every supported site by title (any script):

    found = sc.search(["我在精神病院學斬神"], author="三九音域")
    for m in found["matches"]:       # exact-title hits: site, title, author, url
        ...                          # m["url"] goes straight to sc.toc() / sc.chapters()
    # found["sites"]: per site, status ok | blocked | failed | unsupported, and its hits

NovelUpdates (the scraper's browser holds the login; you own the workflow):

    hit = sc.nu_search(["我，死靈法師，遵紀守法", "我，死灵法师，遵纪守法"])  # trad + simp
    if hit["found"]:
        r = sc.nu_release(hit["series"]["url"], "c2", "https://our.site/necromancer/2")
        # r["status"]: submitted | exists | already_submitted | dry_run
    sc.nu_sync_group(); listed = {s["slug"] for s in sc.nu_group_series()}

Command line:
    python scraper_client.py toc <url>
    python scraper_client.py search <title> [<title> ...] [--author NAME] [--site NAME ...]
    python scraper_client.py chapters <url> [--from N] [--to N] [--max N] [-o out.json]
    python scraper_client.py page <url> [--screenshot] [--wait MS] [--viewport] [-o out]
    python scraper_client.py status <job-id> | result <job-id> | retry <job-id> | cancel <job-id>
  (reads SCRAPER_URL and SCRAPER_TOKEN from the environment)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request

FINAL = {"done", "failed", "cancelled"}


def verify_signature(secret: str, body: bytes, header: str, tolerance: float = 300) -> bool:
    """Check a json notice's X-Scraper-Signature ("t=<unix>,v1=<hex>") against
    the raw request body (before any JSON parsing). Rejects stale timestamps."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        t = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs(time.time() - t) > tolerance:
        return False
    want = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, parts.get("v1", ""))


class ScraperError(Exception):
    def __init__(self, message: str, job: dict | None = None):
        super().__init__(message)
        self.job = job


class ScraperClient:
    def __init__(self, base_url: str, token: str = "", timeout: float = 30):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    # -- low level ---------------------------------------------------------
    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as res:
                return res.status, json.load(res)
        except urllib.error.HTTPError as e:
            try:
                detail = json.load(e)
            except Exception:
                detail = {"error": e.reason}
            raise ScraperError(f"{method} {path}: HTTP {e.code}: {detail.get('error') or detail}") from None

    def _get_bytes(self, path: str) -> bytes:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        req = urllib.request.Request(self.base_url + path, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as res:
                return res.read()
        except urllib.error.HTTPError as e:
            raise ScraperError(f"GET {path}: HTTP {e.code}: {e.read().decode(errors='replace')}") from None

    # -- jobs --------------------------------------------------------------
    def submit_chapters(self, url: str, from_chapter: int | None = None, to_chapter: int | None = None,
                        max_chapters: int | None = None, from_url: str | None = None,
                        delay_ms: int | None = None, priority: int | float | str | None = None,
                        engine: str | None = None, notify_url: str | None = None,
                        notify_kind: str | None = None, notify_secret: str | None = None) -> dict:
        """Queue a chapter scrape. priority is any number (higher runs first, default 100)
        or "low" (0), "normal" (100), "high" (200). notify_url also
        gets the job's "blocked" notice (notify_kind "ntfy" or "json"); notify_secret
        signs json notices (check with verify_signature) or is the ntfy token. Returns the
        job (an identical active job is returned instead, with deduped=True)."""
        body = {"url": url, "fromChapter": from_chapter, "toChapter": to_chapter,
                "maxChapters": max_chapters, "fromUrl": from_url, "delayMs": delay_ms,
                "priority": priority, "engine": engine,
                "notifyUrl": notify_url, "notifyKind": notify_kind, "notifySecret": notify_secret}
        return self._req("POST", "/jobs", {k: v for k, v in body.items() if v is not None})[1]

    def submit_toc(self, url: str, engine: str | None = None,
                   priority: int | float | str | None = None,
                   notify_url: str | None = None,
                   notify_kind: str | None = None, notify_secret: str | None = None) -> dict:
        """Queue a table-of-contents lookup."""
        body = {"url": url, "engine": engine, "priority": priority,
                "notifyUrl": notify_url, "notifyKind": notify_kind,
                "notifySecret": notify_secret}
        return self._req("POST", "/toc", {k: v for k, v in body.items() if v is not None})[1]

    def submit_page(self, url: str, format: str | None = None, wait_ms: int | None = None,
                    full_page: bool | None = None, priority: int | float | str | None = None,
                    notify_url: str | None = None, notify_kind: str | None = None,
                    notify_secret: str | None = None) -> dict:
        """Queue a fetch of any http(s) page: format "html" (default) or "screenshot"
        (PNG; full_page=False for just the window). wait_ms waits that much longer
        after load, for pages that render late."""
        body = {"url": url, "format": format, "waitMs": wait_ms, "fullPage": full_page,
                "priority": priority, "notifyUrl": notify_url, "notifyKind": notify_kind,
                "notifySecret": notify_secret}
        return self._req("POST", "/page", {k: v for k, v in body.items() if v is not None})[1]

    def page_content(self, job_id: str) -> bytes:
        """A done page job's capture: HTML bytes (UTF-8) or PNG bytes. Captures
        expire (CAPTURE_TTL_HOURS on the server); fetch them soon after the job."""
        return self._get_bytes(f"/jobs/{job_id}/result")

    def status(self, job_id: str) -> dict:
        return self._req("GET", f"/jobs/{job_id}")[1]

    def result(self, job_id: str, offset: int | None = None, limit: int | None = None) -> dict:
        """The job's export. With offset/limit, only that slice of chapters
        (chapterCount stays the total)."""
        q = "&".join(f"{k}={v}" for k, v in (("offset", offset), ("limit", limit)) if v is not None)
        return self._req("GET", f"/jobs/{job_id}/result" + (f"?{q}" if q else ""))[1]

    def iter_chapters(self, job_id: str, start: int = 0, page: int = 100):
        """Yield the job's chapters from index `start`, fetching `page` at a time."""
        offset = start
        while True:
            r = self.result(job_id, offset=offset, limit=page)
            yield from r["chapters"]
            offset += r["returned"]
            if r["returned"] < page or offset >= r["chapterCount"]:
                return

    def retry(self, job_id: str) -> dict:
        return self._req("POST", f"/jobs/{job_id}/retry")[1]

    def cancel(self, job_id: str) -> dict:
        return self._req("DELETE", f"/jobs/{job_id}")[1]

    def supported_sites(self) -> list[str]:
        """Domains the scraper handles; a URL matches if its host is one of these or a subdomain."""
        return self._req("GET", "/supported_sites")[1]

    def wait(self, job_id: str, poll: float = 15, timeout: float | None = None, on_update=None) -> dict:
        """Poll until the job finishes. Returns the final job. A blocked job
        (waiting on a human for a challenge) keeps waiting; the server fails
        it on its own challenge timeout."""
        start = time.monotonic()
        while True:
            job = self.status(job_id)
            if on_update:
                on_update(job)
            if job["status"] in FINAL:
                return job
            if timeout is not None and time.monotonic() - start > timeout:
                raise ScraperError(f"timed out waiting for job {job_id}", job)
            time.sleep(poll)

    # -- blocking conveniences ---------------------------------------------
    def chapters(self, url: str, poll: float = 15, timeout: float | None = None, on_update=None,
                 **kwargs) -> dict:
        """Scrape and return the export JSON. Raises ScraperError if the job
        fails or is cancelled (err.job holds it; its partial result is still
        available via result(job_id), and retry(job_id) resumes it)."""
        job = self.submit_chapters(url, **kwargs)
        job = self.wait(job["id"], poll=poll, timeout=timeout, on_update=on_update)
        if job["status"] != "done":
            raise ScraperError(f"job {job['id']} {job['status']}: {job.get('error', '')}", job)
        return self.result(job["id"])

    def page(self, url: str, poll: float = 2, timeout: float | None = None, **kwargs) -> bytes:
        """Fetch a page and return the capture (see submit_page for the options)."""
        job = self.submit_page(url, **kwargs)
        job = self.wait(job["id"], poll=poll, timeout=timeout)
        if job["status"] != "done":
            raise ScraperError(f"page job {job['id']} {job['status']}: {job.get('error', '')}", job)
        return self.page_content(job["id"])

    def toc(self, url: str, poll: float = 5, timeout: float | None = None, **kwargs) -> dict:
        """Read a book's TOC: chapterCount, latest, chapters[{position, number, title, url}]."""
        job = self.submit_toc(url, **kwargs)
        job = self.wait(job["id"], poll=poll, timeout=timeout)
        if job["status"] != "done":
            raise ScraperError(f"toc job {job['id']} {job['status']}: {job.get('error', '')}", job)
        return self.result(job["id"])

    def submit_search(self, names: list[str], author: str | None = None, sites: list[str] | None = None,
                      engine: str | None = None, priority: int | float | str | None = None) -> dict:
        """Queue a title search. sites: adapter names (GET /sites); default all."""
        body = {"names": names, "author": author, "sites": sites, "engine": engine, "priority": priority}
        return self._req("POST", "/search", {k: v for k, v in body.items() if v is not None})[1]

    def search(self, names: list[str], poll: float = 3, timeout: float | None = None, **kwargs) -> dict:
        """Find a book on the supported sites by its untranslated title (any script;
        the scraper converts). {matches: [{site, title, author, url}], sites: [{site,
        status, hits}]}. A challenged site is skipped (status blocked), never waited on."""
        job = self.submit_search(names, **kwargs)
        job = self.wait(job["id"], poll=poll, timeout=timeout)
        if job["status"] != "done":
            raise ScraperError(f"search job {job['id']} {job['status']}: {job.get('error', '')}", job)
        return self.result(job["id"])

    # --- NovelUpdates -------------------------------------------------------
    def _nu(self, path: str, body: dict, poll: float, timeout: float | None) -> dict:
        job = self._req("POST", path, {k: v for k, v in body.items() if v is not None})[1]
        job = self.wait(job["id"], poll=poll, timeout=timeout)
        if job["status"] != "done":
            raise ScraperError(f"nu job {job['id']} {job['status']}: {job.get('error', '')}", job)
        return self.result(job["id"])

    def nu_search(self, names: list[str], poll: float = 3, timeout: float | None = None) -> dict:
        """Is the series on NU? names: the raw title in every form (Traditional and
        Simplified). {found, series: {title, url, slug, id} | None, inOurGroup, candidates}."""
        return self._nu("/nu/search", {"names": names}, poll, timeout)

    def nu_sync_group(self, poll: float = 3, timeout: float | None = None) -> dict:
        """Re-read our group's NU page. {added: [slug], series: [...]}."""
        return self._nu("/nu/group/sync", {}, poll, timeout)

    def nu_group_series(self) -> list[dict]:
        """Our group's series as of the last sync (no browser)."""
        return self._req("GET", "/nu/group/series")[1]

    def nu_release_search(self, title: str, poll: float = 3, timeout: float | None = None) -> dict:
        """Search the add-release form's Series box, which also finds series still awaiting
        approval. {title, match: {id, title} | None, ambiguous, hits: [{id, title}]}."""
        return self._nu("/nu/release-search", {"title": title}, poll, timeout)

    def nu_release(self, series: str | None = None, release: str = "", link: str = "", date: str | None = None,
                   dry_run: bool | None = None, force: bool | None = None,
                   series_id: str | None = None, series_title: str | None = None,
                   poll: float = 3, timeout: float | None = None) -> dict:
        """Post a release: series is the NU URL or slug, or (for a series still awaiting
        approval) series_id + series_title from nu_release_search. release is NU's label
        (c12, v2c10), link our chapter URL, date MM/DD/YYYY only if released before today."""
        return self._nu("/nu/releases", {"series": series, "seriesId": series_id, "seriesTitle": series_title,
                                         "release": release, "link": link, "date": date,
                                         "dryRun": dry_run, "force": force}, poll, timeout)

    def nu_releases(self, releases: list[dict], series: str | None = None,
                    series_id: str | None = None, series_title: str | None = None,
                    dry_run: bool | None = None, force: bool | None = None,
                    poll: float = 3, timeout: float | None = None) -> dict:
        """Post up to 50 releases of one series in one job, oldest first. releases is
        [{"release": "c12", "link": ..., "date"?: "MM/DD/YYYY"}]; the series is named as for
        nu_release. Stops at the first failure: result {status: done|stopped, series,
        submitted, releases: [one entry per release]}."""
        return self._nu("/nu/releases/batch", {"series": series, "seriesId": series_id, "seriesTitle": series_title,
                                               "releases": releases, "dryRun": dry_run, "force": force}, poll, timeout)

    def nu_add_series(self, title: str, associated_names: list[str], genres: list[str],
                      poll: float = 3, timeout: float | None = None, **fields) -> dict:
        """Submit a new series (search first). associated_names: raw title first. Other
        fields as in POST /nu/series, camelCase (description, type, tags, language,
        authors, year, statusInCoo, coverUrl, dryRun, ...)."""
        return self._nu("/nu/series", {"title": title, "associatedNames": associated_names,
                                       "genres": genres, **fields}, poll, timeout)

    def nu_vocabulary(self, poll: float = 3, timeout: float | None = None) -> dict:
        """NU's genre, tag, type and language lists for new series: {genres, tags, types,
        languages}, each [{id, name}]. Cache it; it changes rarely."""
        return self._nu("/nu/vocabulary", {}, poll, timeout)

    def nu_series_info(self, series: str, poll: float = 3, timeout: float | None = None) -> dict:
        """A series page: {id, title, slug, url, associatedNames, releases (newest first)}."""
        return self._nu("/nu/series-info", {"series": series}, poll, timeout)

    def nu_associated_names(self, series: str, add: list[str] | None = None, remove: list[str] | None = None,
                            dry_run: bool | None = None, poll: float = 3, timeout: float | None = None) -> dict:
        """Add or remove Associated Names, keeping everyone else's. {status: updated |
        unchanged | dry_run, before, after, saved?, screenshot?}."""
        return self._nu("/nu/associated-names", {"series": series, "add": add, "remove": remove,
                                                 "dryRun": dry_run}, poll, timeout)

    def nu_submissions(self, limit: int = 100) -> list[dict]:
        """What we've submitted to NU, newest first."""
        return self._req("GET", f"/nu/submissions?limit={limit}")[1]


def _main(argv: list[str]) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Chapter scraper client")
    ap.add_argument("--url", default=os.environ.get("SCRAPER_URL", "http://127.0.0.1:8787"))
    ap.add_argument("--token", default=os.environ.get("SCRAPER_TOKEN", ""))
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("toc"); t.add_argument("book_url")
    c = sub.add_parser("chapters"); c.add_argument("book_url")
    c.add_argument("--from", dest="from_chapter", type=int); c.add_argument("--to", dest="to_chapter", type=int)
    c.add_argument("--max", dest="max_chapters", type=int); c.add_argument("-o", "--out")
    def _parse_priority(s: str) -> int | float | str:
        if s in ("low", "normal", "high"):
            return s
        try:
            n = float(s)
            if not math.isfinite(n):
                raise ValueError
            return int(n) if n.is_integer() else n
        except ValueError:
            raise argparse.ArgumentTypeError(f"invalid priority {s!r}: use a number or low/normal/high")

    c.add_argument("--priority", type=_parse_priority, help="number (higher runs first, default 100) or low/normal/high")
    c.add_argument("--backfill", action="store_true", help="submit with priority=low (0)")
    se = sub.add_parser("search"); se.add_argument("names", nargs="+", help="the title, in any script")
    se.add_argument("--author"); se.add_argument("--site", dest="sites", action="append", help="repeatable; default all")
    pg = sub.add_parser("page"); pg.add_argument("page_url")
    pg.add_argument("--screenshot", action="store_true"); pg.add_argument("--wait", type=int, help="ms after load")
    pg.add_argument("--viewport", action="store_true", help="screenshot only the window, not the whole page")
    pg.add_argument("-o", "--out", help="write here instead of stdout")
    for name in ("status", "result", "retry", "cancel"):
        sub.add_parser(name).add_argument("job_id")
    a = ap.parse_args(argv)

    sc = ScraperClient(a.url, a.token)
    show = lambda j: print(f"  {j['status']:9} pages={j['progress'].get('pages', 0)} "
                           f"chapters={j['progress'].get('chapters', 0)} {j['progress'].get('lastTitle', '')}"
                           + (f"  BLOCKED, solve at {j['vncUrl']}" if j.get("vncUrl") else ""), file=sys.stderr)
    try:
        if a.cmd == "page":
            data = sc.page(a.page_url, format="screenshot" if a.screenshot else None, wait_ms=a.wait,
                           full_page=False if a.viewport else None)
            if a.out:
                with open(a.out, "wb") as f:
                    f.write(data)
                print(f"wrote {len(data)} bytes to {a.out}", file=sys.stderr)
            else:
                sys.stdout.buffer.write(data)
            return 0
        if a.cmd == "toc":
            r = sc.toc(a.book_url)
            print(f"{r['chapterCount']} chapters; latest: {r['latest']}", file=sys.stderr)
            out = r
        elif a.cmd == "search":
            out = sc.search(a.names, author=a.author, sites=a.sites)
            for s in out["sites"]:
                print(f"  {s['site']:12} {s['status']:11} "
                      + (f"{s['exactCount']} exact of {len(s['hits'])}" if s["status"] == "ok" else s.get("error", "")),
                      file=sys.stderr)
        elif a.cmd == "chapters":
            priority = a.priority if a.priority is not None else ("low" if a.backfill else None)
            out = sc.chapters(a.book_url, from_chapter=a.from_chapter, to_chapter=a.to_chapter,
                              max_chapters=a.max_chapters, priority=priority,
                              on_update=show)
            if a.out:
                with open(a.out, "w", encoding="utf-8") as f:
                    json.dump(out, f, ensure_ascii=False, indent=2)
                print(f"wrote {out['chapterCount']} chapters to {a.out}", file=sys.stderr)
                return 0
        else:
            out = getattr(sc, a.cmd)(a.job_id)
    except ScraperError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    json.dump(out, sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
