"""Container-only installation and translation preflight for the admin API."""
import os
from threading import Lock

from fastapi import APIRouter, BackgroundTasks, HTTPException

from providers import get_factory
from web.services.harnesses import HARNESSES, in_container, install, installed

router = APIRouter(prefix="/api/harnesses")
_lock = Lock()
_installing = set()
_errors = {}


@router.get("")
def status():
    if not in_container():
        return []
    with _lock:
        return [
            dict(provider=name, title=cli.title, login=f"docker compose exec -it t9 {cli.login}",
                 installed=installed(cli), installing=name in _installing, error=_errors.get(name))
            for name, cli in HARNESSES.items()
        ]


def _download(name):
    try:
        install(HARNESSES[name])
    except Exception as exc:
        with _lock:
            _errors[name] = str(exc)
    finally:
        with _lock:
            _installing.discard(name)


@router.post("/{name}", status_code=202)
def start_install(name: str, tasks: BackgroundTasks, _body: dict):
    if not in_container() or name not in HARNESSES:
        raise HTTPException(404, "Unknown container tool.")
    cli = HARNESSES[name]
    with _lock:
        if not installed(cli) and name not in _installing:
            if os.getenv(cli.env):
                raise HTTPException(409, f"Fix or unset {cli.env} before installing.")
            _errors.pop(name, None)
            _installing.add(name)
            tasks.add_task(_download, name)
    return {"provider": name}


def require_models(*specs):
    if not in_container():
        return
    factory = get_factory()
    providers = {factory._resolve_provider_name(spec.split(":", 1)[0])
                 for spec in specs if spec and ":" in spec}
    missing = [name for name, cli in HARNESSES.items() if name in providers and not installed(cli)]
    if missing:
        titles = ", ".join(HARNESSES[name].title for name in missing)
        raise HTTPException(409, detail={"missing_harnesses": missing,
                                         "message": f"Install {titles} and sign in, then try again."})


def require_translation(req):
    if in_container():
        from web.api.settings_api import _config
        model = getattr(req, "translation_model", None) or getattr(req, "model", None)
        require_models(model or _config.translation_model, None if req.no_clean else req.cleaning_model)
