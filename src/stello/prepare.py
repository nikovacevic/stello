"""Getting an app ready to run: its tools, its packages, and its build.

:func:`prepare` does this ahead of time; :func:`start` does whatever is still needed and says
how to start the app. Work already done is remembered as small stamp files inside the clone's
``.git`` directory. They disappear with the project, and git never shows or resets them.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

from stello import git, mise, paths, runtimes
from stello.errors import AppRunningError, DependencyError, PrepareError
from stello.launch import Launch
from stello.locks import AppLocks, running_apps, tools_lock
from stello.models import Application

Report = Callable[[str], None]

# Progress output goes to stderr, so an app's own stdout stays clean to pipe.
_STDERR = 2


def prepare(repo_root: Path, app: Application, report: Report) -> None:
    """Do everything ``app`` needs before it can start, so that starting it is quick.

    Raises ``AppRunningError`` if that would replace files under a running app.
    """
    with _using_tools(report):
        _Setup(repo_root, app, report).prepare()


def start(repo_root: Path, app: Application, args: list[str], report: Report) -> Launch:
    """Make ``app`` ready, doing only what's needed, and return how to start it.

    The current process is marked as running the app, so it should go on to become it.
    """
    with _using_tools(report):
        return _Setup(repo_root, app, report).start(args)


def is_prepared(repo_root: Path, app: Application) -> bool:
    """True if ``app`` has been prepared as it is now, and its tools are still installed."""
    repo_root = repo_root.resolve()
    recorded = _Stamps(repo_root).match(f"prepared-{app.name}", _version(repo_root, app))
    return recorded and mise.are_installed(tools_for(app))


def is_running(repo_root: Path, app: Application) -> bool:
    """True if ``app`` was started by any stello command or control panel and is still going."""
    repo_root = repo_root.resolve()
    return _locks(repo_root, app).is_running()


def running_in(repo_root: Path) -> list[str]:
    """Names of every running app in the project, including any its manifest no longer lists."""
    return running_apps(_state_dir(repo_root.resolve()))


def refill_cache(repo_root: Path, app: Application, report: Report) -> None:
    """Download again whatever a prepared ``app`` runs from stello's cache, if anything.

    For ``stello clean``, which already holds the tools lock.
    """
    _Setup(repo_root, app, report).refill_cache()


def _using_tools(report: Report) -> AbstractContextManager[None]:
    return tools_lock(
        exclusive=False, on_wait=lambda: report("Waiting for `stello clean` to finish...")
    )


class _Setup:
    """One app's setup, in the order it has to happen."""

    def __init__(self, repo_root: Path, app: Application, report: Report) -> None:
        self.repo_root = repo_root.resolve()
        self.app = app
        self.report = report
        self.directory = app.resolved_dir(self.repo_root)
        self.runtime = runtimes.get(app.runtime_name)
        self.stamps = _Stamps(self.repo_root)
        self.locks = _locks(self.repo_root, app)

    def prepare(self) -> None:
        self._check_files()
        self._get_tools()
        with self.locks.setup(self._on_wait):
            self._set_up()

    def start(self, args: list[str]) -> Launch:
        self._check_files()
        self._get_tools()
        with self.locks.setup(self._on_wait):
            self._set_up()
            # Before the setup lock goes, so no other command can start replacing files between
            # the check it makes and this app starting.
            self.locks.mark_running()
        argv = self.runtime.command(self.ctx, [*self.app.run_argv, *args])
        return Launch(argv, self.directory, self.env)

    def refill_cache(self) -> None:
        self._get_tools()
        self._warm_up()

    def _check_files(self) -> None:
        app = self.app
        if not self.directory.is_dir():
            raise DependencyError(
                f"Application {app.name!r}: {app.dir} doesn't exist in the project."
            )
        if app.dependencies and not (self.directory / app.dependencies).is_file():
            raise DependencyError(
                f"Application {app.name!r}: its dependencies file {app.dependencies} doesn't exist."
            )

    def _get_tools(self) -> None:
        path = mise.path_for(tools_for(self.app), self.report)
        self.ctx = runtimes.Context(
            app=self.app,
            repo_root=self.repo_root,
            directory=self.directory,
            runtime_dir=mise.where(self.app.runtime),
            cache=paths.stello_home().resolve() / "cache",
        )
        self.env = {**self.runtime.env(self.ctx), "PATH": path}

    def _set_up(self) -> None:
        self._install_and_build()
        stamp, version = f"prepared-{self.app.name}", _version(self.repo_root, self.app)
        if self.stamps.match(stamp, version):
            return
        with self.stamps.update(stamp, version):
            self._warm_up()

    def _warm_up(self) -> None:
        warm_up = self.runtime.warm_up(self.ctx)
        if warm_up is not None:
            self._step(Launch(warm_up, self.directory, self.env))

    def _install_and_build(self) -> None:
        app, ctx = self.app, self.ctx
        installed = ""
        install = self.runtime.install(ctx)
        if install is not None:
            if install.inputs is None:
                changes: list[str | bytes] = [git.head_commit(self.repo_root)]
            else:
                changes = [path.read_bytes() for path in install.inputs]
            installed = _digest(str(ctx.runtime_dir), *changes)
            # Keyed by directory, not app: two apps can share one node_modules.
            stamp = f"install-{_directory_key(self.repo_root, install.cwd)}"
            missing = install.output is not None and not install.output.exists()
            if missing or not self.stamps.match(stamp, installed):
                self._require_not_running()
                self.report(f"Installing packages for {app.name}...")
                with self.stamps.update(stamp, installed):
                    self._step(Launch(install.argv, install.cwd, self.env))

        if app.build_argv:
            # A build can depend on any file, so it is redone for every new commit.
            built = _digest(
                installed,
                str(ctx.runtime_dir),
                *tools_for(app),
                *app.build_argv,
                git.head_commit(self.repo_root),
            )
            stamp = f"build-{app.name}"
            if not self.stamps.match(stamp, built):
                self._require_not_running()
                self.report(f"Building {app.name}...")
                with self.stamps.update(stamp, built):
                    self._step(
                        Launch(self.runtime.command(ctx, app.build_argv), self.directory, self.env)
                    )

    def _require_not_running(self) -> None:
        running = self.locks.running()
        if running:
            raise AppRunningError(
                f"{self.app.name!r} needs setting up again, but that would replace files that running "
                f"applications are using. Stop these first: {', '.join(running)}."
            )

    def _on_wait(self) -> None:
        self.report(f"Waiting for another stello command to finish setting up {self.app.name}...")

    def _step(self, launch: Launch) -> None:
        code = launch.run(stdout=_STDERR)
        if code != 0:
            raise PrepareError(
                f"Could not prepare {self.app.name!r}: `{' '.join(launch.argv)}` failed "
                f"(exit code {code})."
            )


def tools_for(app: Application) -> list[str]:
    """Every tool ``app`` needs, as ``name@version``."""
    return [app.runtime, *runtimes.get(app.runtime_name).extra_tools, *app.tools]


def _version(repo_root: Path, app: Application) -> str:
    """Identifies what was prepared: the app as declared, at the project's current commit."""
    return _digest(app.model_dump_json(), git.head_commit(repo_root))


def _locks(repo_root: Path, app: Application) -> AppLocks:
    package_dir = runtimes.get(app.runtime_name).package_dir(
        app, app.resolved_dir(repo_root), repo_root
    )
    key = _directory_key(repo_root, package_dir)
    return AppLocks(_state_dir(repo_root), key, app.name)


def _state_dir(repo_root: Path) -> Path:
    return repo_root / ".git" / "stello"


def _directory_key(repo_root: Path, directory: Path) -> str:
    return _digest(str(directory.relative_to(repo_root)))[:16]


def _digest(*parts: str | bytes) -> str:
    """A hash of ``parts`` that also depends on where one ends and the next begins."""
    hashes = [
        hashlib.sha256(p.encode() if isinstance(p, str) else p).hexdigest() for p in parts
    ]
    return hashlib.sha256(json.dumps(hashes).encode()).hexdigest()


class _Stamps:
    def __init__(self, repo_root: Path) -> None:
        self._dir = _state_dir(repo_root)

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
