"""One device login per admin process. Only the initiating tab can poll it."""
import asyncio
import re
import secrets

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from providers.base import resolve_cli
from web.services.harnesses import HARNESSES, in_container, installed

router = APIRouter(prefix="/api/harnesses/codex/login")
_task = None
_ticket = None
_state = {}


async def _login(binary, state):
    process = None
    try:
        process = await asyncio.create_subprocess_exec(
            binary, "login", "--device-auth", stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        async with asyncio.timeout(15 * 60):
            # Never return raw stdout, arbitrary URLs or errors containing secrets.
            saw_link = False
            async for raw in process.stdout:
                line = re.sub(rb"\x1b\[[0-9;]*m", b"", raw).strip()
                if line == b"https://auth.openai.com/codex/device":
                    saw_link = True
                elif saw_link and re.fullmatch(rb"[A-Z0-9]{3,6}-?[A-Z0-9]{3,6}", line):
                    state.update(code=line.decode("ascii"))
                    saw_link = False
            if await process.wait() == 0:
                state["status"] = "complete"
    except (TimeoutError, OSError, ValueError):
        pass
    finally:
        state.pop("code", None)
        if state["status"] != "complete":
            state["status"] = "failed"
        if process and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


@router.post("")
async def start(_body: dict):
    global _task, _ticket, _state
    cli = HARNESSES["codex"]
    if not in_container() or not installed(cli):
        raise HTTPException(404, "Codex is unavailable.")
    if _task and not _task.done():
        raise HTTPException(409, "A Codex login is already in progress. Wait for it to finish or expire.")
    binary = resolve_cli(cli.command, cli.env, cli.title)
    _ticket = secrets.token_urlsafe()
    _state = {"status": "waiting"}
    _task = asyncio.create_task(_login(binary, _state))
    return JSONResponse({"ticket": _ticket}, headers={"Cache-Control": "no-store"})


class Poll(BaseModel):
    ticket: str
    cancel: bool = False


@router.post("/status")
async def poll(req: Poll):
    if not in_container() or not _ticket or not secrets.compare_digest(req.ticket.encode(), _ticket.encode()):
        raise HTTPException(404, "Login unavailable.")
    if req.cancel:
        _task.cancel()
        return {"status": "cancelled"}
    return JSONResponse(_state, headers={"Cache-Control": "no-store"})
