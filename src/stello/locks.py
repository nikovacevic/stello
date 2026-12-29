"""Locks that keep stello commands, and the apps they start, from disturbing each other.

Each package directory (see ``Runtime.package_dir``) has a *setup* lock, held while its packages
are installed or an app using it is built.
Each running app also holds its own *running* lock. The app inherits that lock from stello, so
it is released when the app exits, however that happens and whoever started it.

Those are files in the clone's ``.git/stello`` directory. One more, the *tools* lock, covers
everything stello has downloaded: setting up and starting apps share it, and ``stello clean``
holds it alone.

All are advisory ``flock`` locks. Windows has no equivalent, so there they do nothing.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from stello import paths

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]


class AppLocks:
    """The locks for one app. ``directory`` identifies the package directory it uses."""

    def __init__(self, folder: Path, directory: str, app: str) -> None:
        self._folder = folder
        self._directory = directory
        self._app = app

    @contextmanager
    def setup(self, on_wait: Callable[[], None]) -> Iterator[None]:
        """Hold the setup lock, calling ``on_wait`` first if another command has it."""
        with _hold(self._folder / f"setup-{self._directory}", exclusive=True, on_wait=on_wait):
            yield

    def running(self) -> list[str]:
        """Names of the running apps that use this directory. Call while holding ``setup``."""
        prefix = f"running-{self._directory}-"
        return sorted(
            path.name.removeprefix(prefix)
            for path in self._folder.glob(f"{prefix}*")
            if _is_locked(path)
        )

    def is_running(self) -> bool:
        """True if this app is running."""
        return _is_locked(self._running_path)

    def mark_running(self) -> None:
        """Hold the app's running lock for the life of this process and what it becomes."""
        fd = _open(self._running_path)
        if fcntl is not None:
            # Shared, because an app can run more than once. Waiting is momentary: only
            # _is_locked ever holds this exclusively.
            fcntl.flock(fd, fcntl.LOCK_SH)
        os.set_inheritable(fd, True)

    @property
    def _running_path(self) -> Path:
        return self._folder / f"running-{self._directory}-{self._app}"


def running_apps(folder: Path) -> list[str]:
    """Names of all running apps whose locks are in ``folder``, listed in the manifest or not."""
    # The name follows a directory key, which has no hyphens.
    return sorted(
        path.name.split("-", 2)[2] for path in folder.glob("running-*-*") if _is_locked(path)
    )


@contextmanager
def tools_lock(*, exclusive: bool, on_wait: Callable[[], None]) -> Iterator[None]:
    """Hold the lock on stello's downloaded tools and caches."""
    path = paths.stello_home() / "tools" / "lock"
    with _hold(path, exclusive=exclusive, on_wait=on_wait):
        yield


@contextmanager
def _hold(path: Path, *, exclusive: bool, on_wait: Callable[[], None]) -> Iterator[None]:
    fd = _open(path)
    try:
        if not _try_lock(fd, exclusive=exclusive):
            on_wait()
            fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)


def _open(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    return os.open(path, os.O_RDWR | os.O_CREAT, 0o644)


def _try_lock(fd: int, *, exclusive: bool = True) -> bool:
    if fcntl is None:  # pragma: no cover - Windows
        return True
    try:
        fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _is_locked(path: Path) -> bool:
    try:
        fd = os.open(path, os.O_RDWR)
    except FileNotFoundError:
        return False
    try:
        return not _try_lock(fd)
    finally:
        os.close(fd)
