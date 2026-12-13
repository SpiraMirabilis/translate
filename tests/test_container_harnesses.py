import asyncio
import hashlib
import io
import json
import tarfile
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException

from web.api import codex_login, harnesses, queue_api, settings_api, translation
from web.services import harnesses as downloads


@pytest.fixture
def container(monkeypatch):
    monkeypatch.setenv("T9_DOCKER", "1")
    monkeypatch.setattr(harnesses, "installed", lambda cli: False)
    monkeypatch.setattr(settings_api, "_config", SimpleNamespace(translation_model="cx:default"))


def test_local_and_unknown(monkeypatch):
    monkeypatch.delenv("T9_DOCKER", raising=False)
    assert harnesses.status() == []
    harnesses.require_models("cx:model")
    with pytest.raises(HTTPException):
        harnesses.start_install("codex", BackgroundTasks(), {})
    monkeypatch.setenv("T9_DOCKER", "1")
    with pytest.raises(HTTPException):
        harnesses.start_install("../bad", BackgroundTasks(), {})


def test_preflight_before_submission(container):
    for start, req, expected in [
        (translation.start_translation, translation.TranslateRequest(text="x"), ["codex"]),
        (queue_api.process_next, queue_api.ProcessNextRequest(
            translation_model="CC:test", cleaning_model="ag:clean"), ["agy", "claudecode"]),
        (queue_api.process_all, queue_api.ProcessAllRequest(
            translation_model="agy:test", cleaning_model="cc:clean", no_clean=True), ["agy"]),
    ]:
        for _ in range(2):
            with pytest.raises(HTTPException) as exc:
                start(req)
            assert exc.value.status_code == 409
            assert exc.value.detail["missing_harnesses"] == expected
    harnesses.require_models("claude:model", "oai:model", "codex")


def test_wrapper_is_not_an_install(container, tmp_path, monkeypatch):
    from providers import base
    monkeypatch.setattr(base, "HARNESS_DIR", str(tmp_path))
    monkeypatch.setenv("CODEX_BIN", "/usr/local/bin/codex")
    with pytest.raises(base.CLISetupError):
        base.resolve_cli("codex", "CODEX_BIN", "Codex")
    (tmp_path / "codex").touch(mode=0o755)
    assert base.resolve_cli("codex", "CODEX_BIN", "Codex") == "/usr/local/bin/codex"


def test_install_verifies_before_publishing(tmp_path, monkeypatch):
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        member = tarfile.TarInfo("package/vendor/linux/bin/codex")
        member.size = 3
        tar.addfile(member, io.BytesIO(b"cli"))
    blob = archive.getvalue()
    monkeypatch.setattr(downloads.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(downloads, "HARNESS_DIR", str(tmp_path))
    monkeypatch.setattr(downloads.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(blob))
    cli = downloads.HARNESSES["codex"]
    with pytest.raises(ValueError, match="checksum"):
        downloads.install(cli)
    assert not list(tmp_path.iterdir())
    downloads.install(cli._replace(checksums={"x64": hashlib.sha256(blob).hexdigest()}))
    assert (tmp_path / "codex").read_bytes() == b"cli"
    assert (tmp_path / "codex").stat().st_mode & 0o111


@pytest.mark.parametrize("outcome", ["success", "cancel", "failure"])
def test_private_device_code(container, monkeypatch, tmp_path, outcome):
    binary = tmp_path / "codex"
    binary.write_text(r"""#!/bin/sh
[ "$*" = "login --device-auth" ] || exit 1
echo secret-irrelevant-output >&2
printf '  \033[34mhttps://auth.openai.com/codex/device\033[0m\n'
printf '  \033[34mABCD-1234\033[0m\n'
while [ ! -f "$0.done" ]; do sleep 0.02; done
""" + ("exit 1" if outcome == "failure" else "exit 0"))
    binary.chmod(0o755)
    monkeypatch.setattr(codex_login, "installed", lambda cli: True)
    monkeypatch.setattr(codex_login, "resolve_cli", lambda *args: str(binary))

    async def run():
        response = await codex_login.start({})
        req = codex_login.Poll(**json.loads(response.body))
        with pytest.raises(HTTPException):
            await codex_login.poll(codex_login.Poll(ticket="another-tab"))
        with pytest.raises(HTTPException):
            await codex_login.start({})
        for _ in range(100):
            await asyncio.sleep(.01)
            result = await codex_login.poll(req)
            if "code" in json.loads(result.body):
                break
        assert result.headers["cache-control"] == "no-store"
        assert json.loads(result.body) == {"code": "ABCD-1234", "status": "waiting"}
        if outcome == "cancel":
            req.cancel = True
            await codex_login.poll(req)
            with pytest.raises(asyncio.CancelledError):
                await codex_login._task
        else:
            binary.with_suffix(".done").touch()
            await asyncio.wait_for(codex_login._task, 2)
        assert codex_login._state == {"status": "complete" if outcome == "success" else "failed"}

    asyncio.run(run())


def test_admin_only_install_and_prompt(web_app, admin_client, monkeypatch):
    from tests.api_client import SyncASGIClient

    monkeypatch.setenv("T9_DOCKER", "1")
    monkeypatch.delenv("CODEX_BIN", raising=False)
    downloaded = []
    monkeypatch.setattr(harnesses, "install", downloaded.append)
    monkeypatch.setattr(harnesses, "installed", lambda cli: cli in downloaded)
    guest = SyncASGIClient(web_app)
    path = "/api/harnesses"
    assert guest.get(path).status_code == 401
    assert guest.post(path + "/codex", json={}).status_code == 401
    assert guest.post(path + "/codex/login", json={}).status_code == 401
    assert not downloaded
    assert admin_client.post(path + "/codex").status_code == 422
    response = admin_client.post("/api/translate", json={"text": "x", "model": "cx:test"})
    assert response.json()["detail"]["missing_harnesses"] == ["codex"]
    for _ in range(2):
        assert admin_client.post(path + "/codex", json={}).status_code == 202
    assert downloaded == [downloads.HARNESSES["codex"]]
    assert [row["provider"] for row in admin_client.get(path).json() if row["installed"]] == ["codex"]
