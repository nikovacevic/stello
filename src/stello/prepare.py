"""Getting an app ready to run: its tools, its packages, and its build.

Work already done is remembered as small stamp files inside the clone's ``.git`` directory.
They disappear with the project, and git never shows or resets them.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from stello import git, mise, paths, runtimes
from stello.errors import DependencyError, PrepareError
from stello.launch import Launch
from stello.models import Application

# Progress output goes to stderr, so an app's own stdout stays clean to pipe.
_STDERR = 2


def prepare(
    repo_root: Path, app: Application, args: list[str], report: Callable[[str], None]
) -> Launch:
    """Make ``app`` ready to run, doing only what's needed, and return how to start it."""
    repo_root = repo_root.resolve()
    directory = app.resolved_dir(repo_root)
    if not directory.is_dir():
        raise DependencyError(f"Application {app.name!r}: {app.dir} doesn't exist in the project.")
    if app.dependencies and not (directory / app.dependencies).is_file():
        raise DependencyError(
            f"Application {app.name!r}: its dependencies file {app.dependencies} doesn't exist."
        )

    runtime = runtimes.get(app.runtime_name)
    tools = [app.runtime, *runtime.extra_tools, *app.tools]
    path = mise.path_for(tools, report)
    ctx = runtimes.Context(
        app=app,
        repo_root=repo_root,
        directory=directory,
        runtime_dir=mise.where(app.runtime),
        cache=paths.stello_home().resolve() / "cache",
    )
    env = {**runtime.env(ctx), "PATH": path}
    stamps = _Stamps(repo_root)

    installed = ""
    install = runtime.install(ctx)
    if install is not None:
        installed = _digest(str(ctx.runtime_dir), *[p.read_bytes() for p in install.inputs])
        # Keyed by directory, not app: two apps can share one node_modules.
        stamp = f"install-{_digest(str(install.cwd.relative_to(repo_root)))[:16]}"
        if not install.output.exists() or not stamps.match(stamp, installed):
            report(f"Installing packages for {app.name}...")
            with stamps.update(stamp, installed):
                _step(app, Launch(install.argv, install.cwd, env))

    if app.build_argv:
        # A build can depend on any file, so it is redone for every new commit.
        built = _digest(
            installed, str(ctx.runtime_dir), *tools, *app.build_argv, git.head_commit(repo_root)
        )
        stamp = f"build-{app.name}"
        if not stamps.match(stamp, built):
            report(f"Building {app.name}...")
            with stamps.update(stamp, built):
                _step(app, Launch(runtime.command(ctx, app.build_argv), directory, env))

    return Launch(runtime.command(ctx, [*app.run_argv, *args]), directory, env)


def _step(app: Application, launch: Launch) -> None:
    code = launch.run(stdout=_STDERR)
    if code != 0:
        raise PrepareError(
            f"Could not prepare {app.name!r}: `{' '.join(launch.argv)}` failed (exit code {code})."
        )


def _digest(*parts: str | bytes) -> str:
    """A hash of ``parts`` that also depends on where one ends and the next begins."""
    hashes = [
        hashlib.sha256(p.encode() if isinstance(p, str) else p).hexdigest() for p in parts
    ]
    return hashlib.sha256(json.dumps(hashes).encode()).hexdigest()


class _Stamps:
    def __init__(self, repo_root: Path) -> None:
        self._dir = repo_root / ".git" / "stello"

    def match(self, name: str, digest: str) -> bool:
        try:
            return (self._dir / name).read_text() == digest
        except OSError:
            return False

    def update(self, name: str, digest: str) -> "_Update":
        return _Update(self._dir / name, digest)


class _Update:
    """Clears a stamp, and writes the new one only if the work inside succeeds."""

    def __init__(self, path: Path, digest: str) -> None:
        self._path, self._digest = path, digest

    def __enter__(self) -> None:
        self._path.unlink(missing_ok=True)

    def __exit__(self, exc_type: object, *_: object) -> None:
        if exc_type is None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(self._digest)
