"""Freeing disk space: tools no installed app uses, and leftover downloads.

Everything here can be downloaded again, so the worst a mistake can cost is time. Even so, apps
that were ready to run stay ready.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from stello import locks, mise, paths, prepare, projects
from stello.errors import AppRunningError, ManifestError, StelloError
from stello.manifest import load_manifest
from stello.models import Application

# The one cache that apps run from: uv keeps the packages of apps without a project there.
_PACKAGE_CACHE = "uv"
_SET_ASIDE = "uv.old"


@dataclass
class CleanResult:
    removed: list[str]  # tools, as name@version
    freed: int  # bytes
    skipped: list[str] = field(default_factory=list)  # projects whose manifest is unusable
    cache_error: StelloError | None = None  # why the package cache was left as it was


def clean(report: Callable[[str], None]) -> CleanResult:
    """Remove everything downloaded that no installed app needs.

    Raises ``AppRunningError`` if any app is running, since it may be using what would go.
    """
    home = paths.stello_home().resolve()
    folders = [home / "tools", home / "cache"]
    if not any(folder.exists() for folder in folders):
        return CleanResult([], 0)

    def on_wait() -> None:
        report("Waiting for other stello commands to finish...")

    # Exclusive, so no app can be prepared or started until this is done.
    with locks.tools_lock(exclusive=True, on_wait=on_wait):
        _require_nothing_running()
        before = sum(map(_size, folders))
        apps, skipped = _installed_apps()
        report("Removing unused tools...")
        removed = mise.prune({tool for _, app in apps for tool in prepare.tools_for(app)})
        report("Removing leftover downloads...")
        cache_error = _clean_cache(home / "cache", apps, report)
        after = sum(map(_size, folders))
    return CleanResult(removed, max(0, before - after), skipped, cache_error)


def _require_nothing_running() -> None:
    running = [
        f"{name}/{app}"
        for name in projects.list_projects()
        for app in prepare.running_in(projects.project_path(name))
    ]
    if running:
        raise AppRunningError(
            f"Can't clean up while applications are running. Stop these first: {', '.join(running)}."
        )


def _installed_apps() -> tuple[list[tuple[Path, Application]], list[str]]:
    """Every installed app with its project's path, and the projects that can't be read."""
    apps, skipped = [], []
    for name in projects.list_projects():
        path = projects.project_path(name)
        try:
            apps.extend((path, app) for app in load_manifest(path).applications)
        except ManifestError:
            skipped.append(name)
    return apps, skipped


def _clean_cache(
    cache: Path, apps: list[tuple[Path, Application]], report: Callable[[str], None]
) -> StelloError | None:
    """Empty the cache, then refill it with what prepared apps run from.

    The old package cache is kept until that works, so a network failure can't leave an app
    unable to start. Returns that failure, if there was one.
    """
    packages, old = cache / _PACKAGE_CACHE, cache / _SET_ASIDE
    if cache.is_dir():
        for entry in cache.iterdir():  # includes `old`, if an earlier clean was interrupted
            if entry != packages:
                _delete(entry)
    if not packages.is_dir():
        return None

    prepared = [(path, app) for path, app in apps if prepare.is_prepared(path, app)]
    os.replace(packages, old)
    try:
        for path, app in prepared:
            prepare.refill_cache(path, app, report)
    except BaseException as exc:
        _delete(packages)
        os.replace(old, packages)
        if isinstance(exc, StelloError):
            return exc
        raise
    _delete(old)
    return None


def _delete(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def _size(folder: Path) -> int:
    """Bytes used on disk below ``folder``, counting files with several names once."""
    total, seen = 0, set()
    for parent, _, files in os.walk(folder):
        for name in files:
            try:
                info = os.lstat(os.path.join(parent, name))
            except FileNotFoundError:
                continue
            if (info.st_dev, info.st_ino) not in seen:
                seen.add((info.st_dev, info.st_ino))
                total += getattr(info, "st_blocks", 0) * 512
    return total
