"""The old-domain half of the reader-state handoff (web/services/site_transfer.py)."""
import json
import re

import pytest

from web.services import site_transfer

OLD = "https://reader.example.com"
NEW = "https://www.example.org"


def test_normalize_origin():
    assert site_transfer.normalize_origin("") == ""
    assert site_transfer.normalize_origin(" https://Reader.Example.com/ ") == OLD
    for bad in ("reader.example.com", "ftp://x.com", "https://x.com/path", "https://x.com/?a=1",
                "https://user@x.com", "javascript:alert(1)"):
        with pytest.raises(ValueError):
            site_transfer.normalize_origin(bad)


def test_transfer_target_only_on_the_previous_host():
    assert site_transfer.transfer_target("reader.example.com", OLD, NEW) == NEW
    assert site_transfer.transfer_target("READER.example.com", OLD + "/", NEW + "/") == NEW
    # The new host, an unrelated host, or a missing setting: nothing to do.
    assert site_transfer.transfer_target("www.example.org", OLD, NEW) is None
    assert site_transfer.transfer_target("evil.com", OLD, NEW) is None
    assert site_transfer.transfer_target("reader.example.com", "", NEW) is None
    assert site_transfer.transfer_target("reader.example.com", OLD, "") is None
    # A move to the same host is no move.
    assert site_transfer.transfer_target("reader.example.com", OLD, OLD) is None


def test_page_embeds_target_and_valid_nonce_only():
    page = site_transfer.transfer_page(NEW, "abcdefghijklmnop1234", "Boon<novels>")
    cfg = json.loads(re.search(r"var cfg = (\{.*?\});", page).group(1))
    assert cfg == {"target": NEW, "nonce": "abcdefghijklmnop1234",
                   "keys": list(site_transfer.TRANSFER_KEYS)}
    assert "Boon&lt;novels&gt;" in page and "noindex" in page
    # A malformed nonce is dropped (the new site then refuses the payload).
    page = site_transfer.transfer_page(NEW, '"</script><script>alert(1)//', "x")
    cfg = json.loads(re.search(r"var cfg = (\{.*?\});", page).group(1))
    assert cfg["nonce"] == "" and "alert(1)" not in page


def test_keys_mirror_the_frontend():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "web/frontend/src/lib/siteTransfer.js").read_text()
    m = re.search(r"export const TRANSFER_KEYS = \[(.*?)\]", js)
    assert tuple(re.findall(r"'([^']+)'", m.group(1))) == site_transfer.TRANSFER_KEYS


@pytest.fixture
def pub_client(public_web_app, monkeypatch):
    from tests.api_client import SyncASGIClient
    monkeypatch.setenv("SITE_BASE_URL", NEW)
    # settings_store.update() mirrors into os.environ; pin it so it's undone.
    monkeypatch.setenv("PREVIOUS_SITE_URL", "")
    return SyncASGIClient(public_web_app)


def test_transfer_route(pub_client):
    import settings_store

    # Off until previous_site_url is set.
    assert pub_client.get("/transfer?n=abcdefghijklmnop", headers={"Host": "reader.example.com"}).status_code == 404
    settings_store.update({"previous_site_url": OLD})
    resp = pub_client.get("/transfer?n=abcdefghijklmnop", headers={"Host": "reader.example.com"})
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-robots-tag"] == "noindex"
    assert f'"target": "{NEW}"' in resp.text and '"nonce": "abcdefghijklmnop"' in resp.text
    # On the new host (or any other) it does not exist.
    assert pub_client.get("/transfer", headers={"Host": "www.example.org"}).status_code == 404
    assert pub_client.get("/transfer", headers={"Host": "evil.com"}).status_code == 404


def test_site_info_carries_previous_site_url(pub_client):
    import settings_store
    assert pub_client.get("/api/public/site_info").json()["previous_site_url"] == ""
    settings_store.update({"previous_site_url": OLD})
    assert pub_client.get("/api/public/site_info").json()["previous_site_url"] == OLD
