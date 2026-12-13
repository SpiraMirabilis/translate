"""Pinned, opt-in Linux CLI downloads for the Docker admin."""
import base64
import hashlib
import os
from pathlib import Path
import platform
import shutil
import tarfile
import tempfile
from typing import NamedTuple
import urllib.request

from providers.base import CLISetupError, HARNESS_DIR, resolve_cli


class Harness(NamedTuple):
    command: str
    env: str
    title: str
    login: str
    url: str
    member: str | None
    checksums: dict[str, str]


HARNESSES = {
    "codex": Harness(
        "codex", "CODEX_BIN", "Codex", "codex login --device-auth",
        "https://registry.npmjs.org/@openai/codex/-/codex-0.170.0-linux-{arch}.tgz",
        "/bin/codex",
        {
            "x64": "sha512-6cCZJaZL17tiTAvhd1Pirt8vsV1dP8CfG94+IHygUO4m24oYLQrIInJJLyKzcMv/uUonbu1dF2JmcXhA/s5bsg==",
            "arm64": "sha512-mJLm5eia/GcukCrRfVEnYVD5dOXGE7cmpd9dJ/ixkSiKifzDAPaGq83ZEmwVhk3PxbdTPUSLRpnXZQKbNS5HoA==",
        },
    ),
    "agy": Harness(
        "agy", "AGY_BIN", "Antigravity CLI", "agy",
        "https://storage.googleapis.com/antigravity-public/antigravity-cli/"
        "1.5.12-5281398513336320/linux-{folder}/cli_linux_{arch}.tar.gz",
        "/antigravity",
        {
            "x64": "0f0cb851cdc9fbedd50432570aa6ae9c4c398b9ea3f1e23e7776f707643c5b3e",
            "arm64": "594046de1b91561f7fe16476365e3843038ecca56f5f59af45cf9d3091e43bd4",
        },
    ),
    "claudecode": Harness(
        "claude", "CLAUDE_CODE_BIN", "Claude Code", "claude auth login",
        "https://downloads.claude.ai/claude-code-releases/2.1.332/linux-{arch}/claude",
        None,
        {
            "x64": "a2df1f41bb00250992926420d0063f89b127cb81abdd284dbefb80c50ff1d026",
            "arm64": "50c305fcb8912851ce774429131d94ed6f84edbe3d8d0ed7a59dade5d893acc0",
        },
    ),
}


def in_container():
    return os.getenv("T9_DOCKER") == "1"


def installed(cli):
    try:
        return bool(shutil.which(resolve_cli(cli.command, cli.env, cli.title)))
    except CLISetupError:
        return False


def install(cli):
    arch = {"x86_64": "x64", "aarch64": "arm64"}.get(platform.machine())
    if not arch:
        raise ValueError("Only Linux x86-64 and ARM64 downloads are available.")
    url = cli.url.format(arch=arch, folder="arm" if arch == "arm64" else arch)
    checksum = cli.checksums[arch]
    npm = checksum.startswith("sha512-")
    expected = base64.b64decode(checksum[7:]) if npm else bytes.fromhex(checksum)
    digest = hashlib.sha512() if npm else hashlib.sha256()
    root = Path(HARNESS_DIR)
    root.mkdir(exist_ok=True)
    # Stream to disk, verify before opening archives, publish only a complete file.
    with tempfile.TemporaryDirectory(dir=root) as temp:
        download = Path(temp) / "download"
        with urllib.request.urlopen(url, timeout=120) as response, download.open("wb") as out:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                out.write(chunk)
        if digest.digest() != expected:
            raise ValueError("Download checksum mismatch. Installation cancelled.")
        binary = download
        if cli.member:
            binary = Path(temp) / "binary"
            with tarfile.open(download, "r|gz") as archive:
                for member in archive:
                    if member.isfile() and ("/" + member.name).endswith(cli.member):
                        with archive.extractfile(member) as source, binary.open("wb") as out:
                            shutil.copyfileobj(source, out)
                        break
                else:
                    raise ValueError("Executable missing from release archive.")
        binary.chmod(0o755)
        binary.replace(root / cli.command)
