"""Stello's UI-agnostic service layer.

One place that orchestrates the lower-level modules (``projects``, ``git``, ``manifest``,
``run``, ``prepare``) into the operations a *front end* performs: browse projects, list and
launch applications, and update projects.

Stello is stateless: there is no active project. Every operation names the project it acts
on, so the same call always means the same thing.

Everything here is headless — it returns data or raises ``StelloError``; it never prints,
prompts, or otherwise assumes a particular UI. The CLI, the TUI, and the web control plane
are all thin views over this module, so behavior stays consistent across them.
"""

from __future__ import annotations

import atexit
import os
import signal
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from stello import check, clean, git, prepare, projects, run
from stello.errors import ApplicationNotFoundError, AppRunningError, ManifestError, StelloError
from stello.launch import Launch
from stello.manifest import find_application, load_manifest
from stello.models import Application, Manifest


@dataclass(frozen=True)
class ProjectInfo:
    """An initialized project, where it lives on disk, and the ref it's on."""

    name: str
    path: Path
    ref: str


@dataclass(frozen=True)
class RefListing:
    """The refs available for a project, and the one it's currently on."""

    current: str
    branches: list[str]
    tags: list[str]


@dataclass(frozen=True)
class AppListing:
    """Every application found, and the projects whose ``stello.yaml`` couldn't be used."""

    apps: list[tuple[str, Application]]
    skipped: list[tuple[str, ManifestError]]


@dataclass(frozen=True)
class PrepareResult:
    """What came of preparing a project's applications."""

    failed: list[tuple[str, StelloError]]  # application name, and why
    postponed: list[str]  # running, so left until they next start


# --- projects -------------------------------------------------------------

def list_projects() -> list[ProjectInfo]:
    """All initialized projects, sorted by name."""
    return [
        ProjectInfo(name, path, git.current_ref(path))
        for name in projects.list_projects()
        for path in [projects.project_path(name)]
    ]


def project_path(name: str) -> Path:
    """Path of an initialized project (raises if it isn't one)."""
    return projects.require_project(name)


def add_project(name: str, remote_url: str, ref: str | None = None) -> ProjectInfo:
    """Clone ``remote_url`` as project ``name`` (on ``ref`` if given, else the default branch)."""
    path = projects.add_project(name, remote_url, ref=ref)
    return ProjectInfo(name, path, git.current_ref(path))


def remove_project(name: str) -> None:
    """Remove an initialized project, deleting its local clone from disk."""
    projects.remove_project(name)


def current_ref(name: str) -> str:
    """The ref project ``name`` is currently on (branch, tag, or short commit)."""
    return git.current_ref(projects.require_project(name))


def list_refs(name: str) -> RefListing:
    """The branches and tags available for ``name``, plus the ref it's on."""
    path = projects.require_project(name)
    branches, tags = git.list_refs(path)
    return RefListing(git.current_ref(path), branches, tags)


# --- applications ---------------------------------------------------------

def apps_for(project: str) -> list[Application]:
    """Applications declared in ``project``'s stello.yaml."""
    return load_manifest(projects.require_project(project)).applications


def list_all_apps() -> AppListing:
    """Every application across all projects, as ``(project, application)`` pairs.

    A project whose ``stello.yaml`` is missing or malformed doesn't abort the listing; it is
    reported in ``skipped`` with its error, so front ends can say what's missing.
    """
    pairs: list[tuple[str, Application]] = []
    skipped: list[tuple[str, ManifestError]] = []
    for name in projects.list_projects():
        try:
            apps = load_manifest(projects.project_path(name)).applications
        except ManifestError as exc:
            skipped.append((name, exc))
            continue
        pairs.extend((name, app) for app in apps)
    return AppListing(pairs, skipped)


def describe_project(name: str) -> tuple[str, Manifest]:
    """A project's current ref and its parsed manifest (for ``stello describe``)."""
    path = projects.require_project(name)
    return git.current_ref(path), load_manifest(path)


def describe_app(project: str, app_name: str) -> tuple[str, Application]:
    """A project's current ref and the named application (for ``stello describe``)."""
    path = projects.require_project(project)
    return git.current_ref(path), find_app(project, app_name)


def find_app(project: str, app_name: str) -> Application:
    """The named application in ``project``, or raise ``ApplicationNotFoundError``."""
    manifest = load_manifest(projects.require_project(project))
    app = find_application(manifest, app_name)
    if app is None:
        available = ", ".join(a.name for a in manifest.applications) or "(none)"
        raise ApplicationNotFoundError(
            f"No application named {app_name!r} in project {project!r}. Available: {available}."
        )
    return app


def prepare_project(project: str, report: Callable[[str], None]) -> PrepareResult:
    """Set up every application in ``project``, so that starting one is quick.

    One application failing doesn't stop the rest. An unusable manifest raises.
    """
    path = projects.require_project(project)
    result = PrepareResult([], [])
    for app in load_manifest(path).applications:
        report(f"Preparing {project}/{app.name}...")
        try:
            prepare.prepare(path, app, report)
        except AppRunningError:
            result.postponed.append(app.name)
        except StelloError as exc:
            result.failed.append((app.name, exc))
    return result


def check_project(path: Path, report: Callable[[str], None]) -> check.CheckResult:
    """Check an author's project, as committed, before they publish it."""
    return check.check(path, report)


def clean_up(report: Callable[[str], None]) -> clean.CleanResult:
    """Remove downloaded tools and files that no installed application needs."""
    return clean.clean(report)


def is_prepared(project: str, app: Application) -> bool:
    """True if ``app`` can start without any setup."""
    return prepare.is_prepared(projects.require_project(project), app)


def running_apps(project: str) -> list[str]:
    """Names of ``project``'s running applications, however they were started."""
    path = projects.require_project(project)
    try:
        apps = load_manifest(path).applications
    except ManifestError:
        return []
    return [app.name for app in apps if prepare.is_running(path, app)]


#: Set for every running app to its own ``<project>/<app>``.
APP_ENV_VAR = "STELLO_APP"


def run_app(
    project: str, app_name: str, overrides: dict[str, str], report: Callable[[str], None]
) -> int:
    """Prepare ``app_name`` if needed, then become it (for the CLI).

    On macOS and Linux this process turns into the app, so it doesn't return. ``report``
    receives a line of text as each slow step starts.
    """
    app = find_app(project, app_name)
    args = run.resolve_args(app, overrides)
    launch = prepare.start(projects.project_path(project), app, args, report)
    env = {**launch.env, APP_ENV_VAR: f"{project}/{app_name}"}
    return replace(launch, env=env).replace_process()


def run_command(project: str, app_name: str, overrides: dict[str, str]) -> list[str]:
    """The ``stello run`` arguments that start ``app_name``, after checking they're valid."""
    run.resolve_args(find_app(project, app_name), overrides)
    settings = [part for name, value in overrides.items() for part in ("--set", f"{name}={value}")]
    return ["run", f"{project}/{app_name}", *settings]


def is_self(project: str, app_name: str) -> bool:
    """True if the current process is itself running as this application."""
    return os.environ.get(APP_ENV_VAR) == f"{project}/{app_name}"


class LaunchedProcess:
    """A launched application whose output is captured for live streaming.

    The app is a child of the launcher: its merged stdout/stderr is pumped into a thread-safe line buffer that
    a UI can poll, and it can be stopped.

    The app gets its own process group, because the process we start is often a wrapper
    (``uv run``, and later ``npm start``) around the real one, and may not take it down when
    stopped. The group is detached from the terminal, so Ctrl-C no longer reaches the app by
    itself; :func:`stop_all` runs at interpreter exit to end whatever is still running.
    """

    def __init__(self, label: str, launch: Launch) -> None:
        self.label = label
        # A child whose stdout is a pipe (not a TTY) defaults to block buffering, so its
        # output wouldn't surface until the buffer fills or it exits — making the live log
        # appear only once the app stops. PYTHONUNBUFFERED forces the child to flush each
        # line as it's written, so a supervising UI can stream output in real time.
        launch = replace(launch, env={**launch.env, "PYTHONUNBUFFERED": "1"})
        self._proc = launch.spawn(
            stdin=subprocess.DEVNULL,  # the terminal belongs to the supervising UI
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=True,  # ignored on Windows
        )
        _supervised.add(self)
        self._lines: list[str] = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            with self._lock:
                self._lines.append(line.rstrip("\n"))

    @property
    def pid(self) -> int:
        return self._proc.pid

    @property
    def returncode(self) -> int | None:
        return self._proc.returncode

    def is_running(self) -> bool:
        return self._proc.poll() is None

    def lines(self) -> list[str]:
        """A snapshot of the output captured so far."""
        with self._lock:
            return list(self._lines)

    def stop(self) -> None:
        """Ask the app, and any processes it started, to exit. Returns immediately.

        The first process is asked alone, because some wrappers (``uv run``) pass the signal
        on and the app would otherwise get it twice, possibly mid-cleanup. Whatever is left
        once it exits, or after a few seconds, is then asked directly.
        """
        if self.is_running():
            self._proc.terminate()
            threading.Thread(target=self._stop_leftovers, daemon=True).start()
        else:
            self._signal_group(signal.SIGTERM)

    def _stop_leftovers(self, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while self.is_running() and time.monotonic() < deadline:
            time.sleep(0.05)
        self._signal_group(signal.SIGTERM)

    def kill(self) -> None:
        """Force the app, and any processes it started, to exit."""
        self._signal_group(getattr(signal, "SIGKILL", signal.SIGTERM))

    def has_survivors(self) -> bool:
        """True while any process in the app's group is alive, even if the first has exited."""
        if self.is_running():
            return True
        return os.name != "nt" and self._signal_group(0)

    def _signal_group(self, sig: int) -> bool:
        """Signal the app's whole process group; False if there was nothing to signal."""
        if os.name == "nt":  # pragma: no cover - no process groups to signal
            self._proc.terminate()
            return True
        try:
            os.killpg(self._proc.pid, sig)  # the app leads its group, so pgid == pid
        except (ProcessLookupError, PermissionError):
            # Gone. macOS reports a group of only zombies as a permission error.
            return False
        return True

    def wait(self, timeout: float | None = None) -> int:
        """Wait for exit (and for output to drain); return the exit code."""
        code = self._proc.wait(timeout=timeout)
        self._thread.join(timeout=timeout)
        return code


# Weak, so tracking a process for exit doesn't keep its captured output in memory. A running
# app's pump thread holds a reference, so it can't drop out of the set while it matters.
_supervised: weakref.WeakSet[LaunchedProcess] = weakref.WeakSet()


def stop_all(grace: float = 3.0) -> None:
    """Stop every supervised app, force-killing any that outlast ``grace`` seconds."""
    # The same two steps as LaunchedProcess.stop, but without a thread per app: Python can't
    # start threads once the interpreter is exiting.
    remaining = [proc for proc in list(_supervised) if proc.has_survivors()]
    for proc in remaining:
        if proc.is_running():
            proc._proc.terminate()
    asked: set[LaunchedProcess] = set()
    deadline = time.monotonic() + grace
    while remaining and time.monotonic() < deadline:
        for proc in remaining:
            if proc not in asked and not proc.is_running():
                proc._signal_group(signal.SIGTERM)
                asked.add(proc)
        time.sleep(0.05)
        remaining = [proc for proc in remaining if proc.has_survivors()]
    for proc in remaining:
        proc.kill()


atexit.register(stop_all)


def stop_all_on_signals() -> None:
    """Also run :func:`stop_all` when a signal ends the front end, skipping normal exit.

    Covers the terminal closing (SIGHUP) and being asked to stop (SIGTERM). For front ends to
    call from the main thread at startup.
    """

    def _handle(signum: int, _frame: object) -> None:
        stop_all()
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    signal.signal(signal.SIGTERM, _handle)
    if hasattr(signal, "SIGHUP"):  # absent on Windows
        signal.signal(signal.SIGHUP, _handle)


def launch_supervised(project: str, app_name: str, overrides: dict[str, str]) -> LaunchedProcess:
    """Launch ``app_name`` in ``project`` as a supervised child with captured output.

    The child is ``stello run``, so preparing the app happens there: the UI isn't blocked, the
    progress shows up in the app's log, and stopping works at any point.
    """
    return _launch_stello(f"{project} · {app_name}", run_command(project, app_name, overrides))


def launch_install(name: str, remote_url: str, ref: str | None = None) -> LaunchedProcess:
    """Run ``stello install`` as a supervised child, for a UI to show its progress."""
    options = [] if ref is None else [f"--ref={ref}"]
    return _launch_stello(f"install {name}", ["install", *options, "--", name, remote_url])


def launch_update(name: str, ref: str | None = None) -> LaunchedProcess:
    """Run ``stello update`` as a supervised child, for a UI to show its progress."""
    options = [] if ref is None else [f"--ref={ref}"]
    return _launch_stello(f"update {name}", ["update", *options, "--", name])


def _launch_stello(label: str, args: list[str]) -> LaunchedProcess:
    return LaunchedProcess(label, Launch([sys.executable, "-m", "stello.cli", *args]))


# --- updates --------------------------------------------------------------

def update_project(name: str, ref: str | None = None) -> None:
    """Update one project.

    Always fetches first. With ``ref``, switches the checkout to that branch, tag, or
    commit; without it, advances the current ref (a tracked branch moves to its remote tip;
    a detached pin stays put).
    """
    path = projects.require_project(name)
    git.fetch_all(path)
    if ref is not None:
        git.checkout_ref(path, ref)
    else:
        git.advance_current(path)


def update_all() -> list[str]:
    """Update every initialized project to its current ref; return the names (in order)."""
    names = projects.list_projects()
    for name in names:
        path = projects.project_path(name)
        git.fetch_all(path)
        git.advance_current(path)
    return names
