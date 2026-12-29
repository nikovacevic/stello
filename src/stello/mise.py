"""Installing tools with mise, kept separate from any mise the user has.

Stello uses mise only to install tools and say where they are. It never runs apps through
mise, because that would load and trust the project's own mise config.

By default mise reads config from the working directory, every directory above it, and the
user's home, and that config can run code. :func:`_env` and :func:`_run` close each of those
routes. Everything stello asks of mise must go through them.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Callable, Collection, Sequence
from pathlib import Path

from stello import paths
from stello.errors import ToolError
from stello.launch import inherited_env

VERSION = "2026.12.21"

# SHA-256 of each release archive, from the release's SHASUMS256.txt. Update with VERSION.
_CHECKSUMS = {
    "linux-arm64": "b235f46599d79305e058d844a2fc4e5c08a4c2123521c88f3b81f015fad3e343",
    "linux-x64": "e8c01e000951df171ffa0b5fcdcaf730ac2975d72d1340931b9dddbf2c44319e",
    "macos-arm64": "cf6b0cb93bf6f909da32982da14389324fbec7d05184c9e4385be2bdbf137aca",
    "macos-x64": "23e443981a6c941cb702ac2c0e7c53388f44a17c6c208cc55d13e4a75676b4e8",
}
_SYSTEMS = {"Darwin": "macos", "Linux": "linux"}
_MACHINES = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}


def path_for(tools: Sequence[str], report: Callable[[str], None]) -> str:
    """The PATH that provides ``tools`` (each ``name@version``), installing any missing.

    The user's own PATH follows the tools, so ordinary system programs still resolve.
    """
    _ensure_installed(report)
    result = _run("env", "--json", *tools)
    if result.returncode != 0:
        raise ToolError(f"Could not install the tools this app needs: {', '.join(tools)}.")
    return json.loads(result.stdout)["PATH"]


def where(tool: str) -> Path:
    """The install directory of an installed ``tool``, with its version fully resolved."""
    result = _run("where", tool)
    if result.returncode != 0:
        raise ToolError(f"{tool} is not installed.")
    return Path(result.stdout.strip()).resolve()


def are_installed(tools: Sequence[str]) -> bool:
    """True if every one of ``tools`` is already installed. Never downloads anything."""
    return _executable().exists() and all(
        _run("where", tool, quiet=True).returncode == 0 for tool in tools
    )


def prune(needed: Collection[str]) -> list[str]:
    """Remove everything but the ``needed`` tools, returning what went as ``name@version``."""
    current = _executable().parent
    if current.parent.is_dir():
        for version in current.parent.iterdir():
            if version != current:
                shutil.rmtree(version, ignore_errors=True)
    if not _executable().exists():
        return []

    # `where` turns a partial version into the one apps actually get.
    found = (_run("where", tool, quiet=True) for tool in needed)
    keep = {Path(f.stdout.strip()).resolve() for f in found if f.returncode == 0}
    listing = _run("ls", "--json")
    if listing.returncode != 0:
        raise ToolError("Could not list the installed tools.")
    unused = [
        f"{name}@{version['version']}"
        for name, versions in json.loads(listing.stdout).items()
        for version in versions
        if version["installed"] and Path(version["install_path"]).resolve() not in keep
    ]
    if unused and _run("uninstall", *unused).returncode != 0:
        raise ToolError(f"Could not remove {', '.join(unused)}.")
    if not needed:
        shutil.rmtree(current.parent, ignore_errors=True)  # then nothing needs mise either
    return unused


def _home() -> Path:
    # Resolved because mise compares real paths: through a symlink, the ceiling set in _env
    # wouldn't match and mise would go on to search the user's home.
    return paths.stello_home().resolve()


def _executable() -> Path:
    return _home() / "tools" / "mise" / VERSION / "mise"


def _env() -> dict[str, str]:
    """An environment in which mise sees nothing but stello's own directories."""
    # `__MISE_*` is state left by `mise activate` in the user's shell.
    env = {
        name: value
        for name, value in inherited_env().items()
        if not name.startswith(("MISE_", "__MISE_"))
    }
    tools = _home() / "tools"
    config = str(tools / "config")
    env.update(
        MISE_DATA_DIR=str(tools / "data"),
        MISE_STATE_DIR=str(tools / "state"),
        MISE_CONFIG_DIR=config,
        MISE_SYSTEM_CONFIG_DIR=config,
        MISE_CACHE_DIR=str(_home() / "cache" / "mise"),
        MISE_CEILING_PATHS=str(_home()),
        MISE_YES="1",
    )
    return env


def _run(*args: str, quiet: bool = False) -> subprocess.CompletedProcess[str]:
    """Run mise from a neutral directory. Its progress and errors go to stderr as they happen,
    unless ``quiet``."""
    neutral = _home() / "tools" / "config"
    neutral.mkdir(parents=True, exist_ok=True)
    return subprocess.run(
        [str(_executable()), *args],
        cwd=neutral,
        env=_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL if quiet else None,
        text=True,
        check=False,
    )


def _platform() -> str:
    system, machine = platform.system(), platform.machine()
    name = f"{_SYSTEMS.get(system)}-{_MACHINES.get(machine.lower())}"
    if name not in _CHECKSUMS:
        raise ToolError(f"Stello can't install tools on this platform ({system} {machine}).")
    return name


def _ensure_installed(report: Callable[[str], None]) -> None:
    """Download, verify, and unpack mise if this version isn't already in place."""
    target = _executable()
    if target.exists():
        return
    name = _platform()
    url = (
        f"https://github.com/jdx/mise/releases/download/v{VERSION}/"
        f"mise-v{VERSION}-{name}.tar.xz"
    )
    report("Downloading mise, which stello uses to install tools (about 45 MB, once)...")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Unpacked beside the target, so the final move is atomic and a failed or concurrent
    # download can't leave a partial executable behind.
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "mise.tar.xz"
        _download(url, archive)
        with archive.open("rb") as file:
            actual = hashlib.file_digest(file, "sha256").hexdigest()
        if actual != _CHECKSUMS[name]:
            raise ToolError(
                f"The download from {url} doesn't match its expected checksum, so it was "
                "discarded. A network proxy may have altered it."
            )
        unpacked = Path(tmp) / "mise"
        with tarfile.open(archive, "r:xz") as tar:
            source = tar.extractfile("mise/bin/mise")
            assert source is not None
            with unpacked.open("wb") as out:
                shutil.copyfileobj(source, out)
        unpacked.chmod(0o755)
        os.replace(unpacked, target)


def _download(url: str, dest: Path) -> None:
    # curl first: it uses the system's proxy settings and trusted certificates, which matters
    # on company networks. Python's own certificate handling often doesn't.
    if shutil.which("curl"):
        progress = ["--progress-bar"] if sys.stderr.isatty() else ["--silent", "--show-error"]
        result = subprocess.run(
            ["curl", "--fail", "--location", "--proto", "=https", *progress, "-o", str(dest), url],
            env=inherited_env(),
            check=False,
        )
        if result.returncode != 0:
            raise ToolError(f"Could not download {url}.")
        return
    try:
        with urllib.request.urlopen(url) as response, dest.open("wb") as out:
            shutil.copyfileobj(response, out)
    except OSError as exc:
        raise ToolError(f"Could not download {url}: {exc}.") from exc
