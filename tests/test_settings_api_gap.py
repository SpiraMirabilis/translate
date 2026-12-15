"""The gap checker's settings round-trip through /api/settings."""
import settings_store


def test_gap_settings_round_trip(admin_client, monkeypatch, tmp_path):
    # admin_client doesn't redirect settings_store: without this the PUT
    # writes the real settings.json (it once switched the live checker on).
    # An empty file, not a missing one: a missing file is built from
    # os.environ, where an earlier load mirrored the live values.
    path = tmp_path / "settings.json"
    path.write_text("{}")
    monkeypatch.setattr(settings_store, "_PATH", str(path))
    monkeypatch.setattr(settings_store, "_data", None)
    monkeypatch.setattr(settings_store, "_mtime_ns", None)
    body = admin_client.get("/api/settings").json()
    assert body["gap_check_enabled"] is False and body["gap_audit_days"] == 7
    r = admin_client.put("/api/settings", json={"gap_check_enabled": True, "gap_tiny_ratio": 0.25})
    assert r.status_code == 200, r.text
    body = admin_client.get("/api/settings").json()
    assert body["gap_check_enabled"] is True and body["gap_tiny_ratio"] == 0.25
    assert admin_client.put("/api/settings", json={"gap_tiny_ratio": 2}).status_code == 400
