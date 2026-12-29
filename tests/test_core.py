import os
import subprocess
import sys
import time

import pytest

from stello import core, paths
from stello.errors import (
    ApplicationNotFoundError,
    AppRunningError,
    ArgumentError,
    PrepareError,
    UnknownFieldError,
)
from stello.launch import Launch

MANIFEST = """
applications:
  - name: hello
    dir: ./app
    runtime: python@3.12
    run: python main.py
    args:
      - name: name
        default: world
      - name: loud
        type: bool
        default: false
"""

DESCRIBED_MANIFEST = """
description: Shared team apps.
applications:
  - name: hello
    description: Greets the world.
    dir: ./app
    runtime: python@3.12
    run: python main.py
    args:
      - name: name
        description: Who to greet.
        default: world
"""


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "home"))


def test_add_project_and_list(make_origin):
    info = core.add_project("model", str(make_origin(manifest=MANIFEST)))
    assert info.name == "model"

    (only,) = core.list_projects()
    assert only.name == "model"


def test_remove_project(make_origin):
    core.add_project("model", str(make_origin(manifest=MANIFEST)))
    core.remove_project("model")
    assert core.list_projects() == []


def test_apps_for_and_find_app(make_origin):
    core.add_project("model", str(make_origin(manifest=MANIFEST)))
    assert [a.name for a in core.apps_for("model")] == ["hello"]
    assert core.find_app("model", "hello").run == "python main.py"


def test_list_all_apps_spans_projects(make_origin):
    core.add_project("a", str(make_origin(manifest=MANIFEST)))
    core.add_project("b", str(make_origin(name="o2", manifest=MANIFEST)))
    refs = {f"{project}/{app.name}" for project, app in core.list_all_apps().apps}
    assert refs == {"a/hello", "b/hello"}


def test_list_all_apps_reports_skipped_projects(make_origin):
    core.add_project("a", str(make_origin(manifest=MANIFEST)))
    core.add_project("b", str(make_origin(name="o2", manifest=MANIFEST + "    surprise: 1\n")))
    listing = core.list_all_apps()
    assert [project for project, _ in listing.apps] == ["a"]
    ((project, error),) = listing.skipped
    assert project == "b"
    assert isinstance(error, UnknownFieldError)
    assert error.fields == ["surprise"]


def test_find_app_unknown_raises(make_origin):
    core.add_project("model", str(make_origin(manifest=MANIFEST)))
    with pytest.raises(ApplicationNotFoundError):
        core.find_app("model", "ghost")


def test_run_app_tells_the_app_its_own_name(make_origin, monkeypatch):
    core.add_project("model", str(make_origin(manifest=MANIFEST)))
    monkeypatch.setattr(
        core.prepare, "start", lambda *_: Launch(["fake"], env={"PATH": "/tools"})
    )
    started = []
    monkeypatch.setattr(Launch, "replace_process", lambda self: started.append(self) or 0)
    core.run_app("model", "hello", {}, print)
    assert started[0].env == {"PATH": "/tools", "STELLO_APP": "model/hello"}


def test_is_self(monkeypatch):
    monkeypatch.setenv("STELLO_APP", "stello/terminal")
    assert core.is_self("stello", "terminal")
    assert not core.is_self("stello", "dashboard")


def test_run_command_checks_overrides_before_launching(make_origin):
    core.add_project("model", str(make_origin(manifest=MANIFEST)))
    assert core.run_command("model", "hello", {"name": "a b", "loud": "true"}) == [
        "run", "model/hello", "--set", "name=a b", "--set", "loud=true",
    ]
    with pytest.raises(ArgumentError):
        core.run_command("model", "hello", {"nope": "1"})


def test_launch_supervised_reports_setup_problems_in_the_log(make_origin):
    """Preparing happens in the child, so its errors must reach the UI through the log."""
    core.add_project("model", str(make_origin(manifest=MANIFEST)))  # has no ./app directory
    proc = core.launch_supervised("model", "hello", {})
    assert proc.wait(timeout=20) == 1
    assert "./app doesn't exist" in "\n".join(proc.lines())


def _py(code: str) -> Launch:
    return Launch([sys.executable, "-c", code])


def _wait_until(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


# A wrapper that starts the "real" app as a child, prints its pid, and waits — the shape of
# `uv run`, `npm start`, and `go run`. `{child}` is the code the child runs.
WRAPPER = """
import subprocess, sys
child = subprocess.Popen([sys.executable, "-c", {child!r}], stdout=subprocess.PIPE, text=True)
child.stdout.readline()
print(child.pid)
{then}
"""
SLEEP = "print('ready', flush=True); import time; time.sleep(60)"
STUBBORN = "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); " + SLEEP


def _launch_wrapper(child=SLEEP, then="child.wait()"):
    proc = core.LaunchedProcess("t", _py(WRAPPER.format(child=child, then=then)))
    assert _wait_until(proc.lines)
    return proc, int(proc.lines()[0])


def test_stop_reaches_the_apps_children():
    proc, child = _launch_wrapper()
    proc.stop()
    assert _wait_until(lambda: not _alive(child))
    assert _wait_until(lambda: not proc.has_survivors())


def test_stop_reaches_children_after_the_wrapper_exits():
    proc, child = _launch_wrapper(then="")
    assert _wait_until(lambda: not proc.is_running())
    assert proc.has_survivors()
    proc.stop()
    assert _wait_until(lambda: not _alive(child))


# Passes the stop signal on and waits, as `uv run` does.
FORWARD = """
import signal
signal.signal(signal.SIGTERM, lambda *_: child.terminate())
child.wait()
"""


@pytest.mark.parametrize("stop", [core.LaunchedProcess.stop, lambda proc: core.stop_all()])
def test_stop_signals_the_app_once_when_the_wrapper_forwards(stop, tmp_path):
    log = tmp_path / "signals"
    child = f"""
import signal, sys, time
def bye(*_):
    with open({str(log)!r}, "a") as f: f.write("x")
    time.sleep(0.5)
    sys.exit(0)
signal.signal(signal.SIGTERM, bye)
print("ready", flush=True)
time.sleep(60)
"""
    proc, _ = _launch_wrapper(child=child, then=FORWARD)
    time.sleep(0.2)  # let the wrapper install its handler
    stop(proc)
    assert _wait_until(lambda: not proc.has_survivors())
    assert log.read_text() == "x"


def test_stop_after_exit_is_harmless():
    proc = core.LaunchedProcess("t", _py("pass"))
    proc.wait(timeout=10)
    proc.stop()
    assert not proc.has_survivors()


def test_stop_all_force_kills_what_ignores_the_request():
    proc, child = _launch_wrapper(child=STUBBORN)
    core.stop_all(grace=0.3)
    assert _wait_until(lambda: not _alive(child))


@pytest.mark.parametrize("ending", ["exit", "SIGHUP", "SIGTERM"])
def test_apps_stop_when_the_front_end_ends(ending):
    """A front end that quits, is told to stop, or loses its terminal must not leave its apps running."""
    end = "" if ending == "exit" else f"os.kill(os.getpid(), signal.{ending}); time.sleep(30)"
    front_end = f"""
import os, signal, sys, time
from stello import core
from stello.launch import Launch
core.stop_all_on_signals()
proc = core.LaunchedProcess("t", Launch([sys.executable, "-c", {SLEEP!r}]))
while not proc.lines(): time.sleep(0.05)
print(proc.pid, flush=True)
{end}
"""
    result = subprocess.run(
        [sys.executable, "-c", front_end], capture_output=True, text=True, timeout=20
    )
    assert result.stdout, result.stderr
    assert _wait_until(lambda: not _alive(int(result.stdout)))


def test_launched_process_captures_output():
    proc = core.LaunchedProcess("t", _py("print('alpha'); print('beta')"))
    assert proc.wait(timeout=10) == 0
    assert proc.lines() == ["alpha", "beta"]
    assert proc.is_running() is False


def test_launched_process_streams_before_exit():
    """Output must surface while the child runs, not only once it exits.

    A child whose stdout is a pipe would block-buffer its output without
    PYTHONUNBUFFERED, so a line printed (without an explicit flush) before a long
    sleep would not appear until exit — the live-log bug this guards against.
    """
    proc = core.LaunchedProcess("t", _py("print('early'); import time; time.sleep(30)"))
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and "early" not in proc.lines():
            time.sleep(0.05)
        assert proc.lines() == ["early"]
        assert proc.is_running() is True
    finally:
        proc.stop()
        proc.wait(timeout=10)


def test_update_all_returns_names(make_origin):
    core.add_project("a", str(make_origin()))
    core.add_project("b", str(make_origin(name="o2")))
    assert core.update_all() == ["a", "b"]


def test_list_projects_carries_ref(make_origin):
    core.add_project("model", str(make_origin()))
    (only,) = core.list_projects()
    assert only.ref == "main"


def test_update_project_switches_to_ref(make_origin):
    core.add_project("model", str(make_origin(branch="beta", tag="v1.0.0")))
    assert core.current_ref("model") == "main"

    core.update_project("model", ref="beta")
    assert core.current_ref("model") == "beta"

    core.update_project("model", ref="v1.0.0")
    assert core.current_ref("model") == "v1.0.0"

    # Plain update leaves a detached pin (the tag) in place.
    core.update_project("model")
    assert core.current_ref("model") == "v1.0.0"


def test_list_refs_reports_branches_tags_and_current(make_origin):
    core.add_project("model", str(make_origin(branch="beta", tag="v1.0.0")))
    listing = core.list_refs("model")
    assert listing.current == "main"
    assert listing.branches == ["beta", "main"]
    assert listing.tags == ["v1.0.0"]


def test_describe_project_returns_ref_and_manifest(make_origin):
    core.add_project("model", str(make_origin(manifest=DESCRIBED_MANIFEST)))
    ref, manifest = core.describe_project("model")
    assert ref == "main"
    assert manifest.description == "Shared team apps."
    assert [a.name for a in manifest.applications] == ["hello"]


def test_describe_app_returns_ref_and_application(make_origin):
    core.add_project("model", str(make_origin(manifest=DESCRIBED_MANIFEST)))
    ref, application = core.describe_app("model", "hello")
    assert ref == "main"
    assert application.description == "Greets the world."
    assert application.args[0].description == "Who to greet."


def test_describe_app_unknown_raises(make_origin):
    core.add_project("model", str(make_origin(manifest=DESCRIBED_MANIFEST)))
    with pytest.raises(ApplicationNotFoundError):
        core.describe_app("model", "ghost")


TWO_APPS = """
applications:
  - {name: one, dir: ., runtime: python@3.12, run: python a.py}
  - {name: two, dir: ., runtime: python@3.12, run: python b.py}
  - {name: three, dir: ., runtime: python@3.12, run: python c.py}
"""


def test_prepare_project_carries_on_past_a_failure(make_origin, monkeypatch):
    core.add_project("model", str(make_origin(manifest=TWO_APPS)))
    error = PrepareError("no")

    def fake(path, app, report):
        if app.name == "one":
            raise error
        if app.name == "two":
            raise AppRunningError("busy")

    monkeypatch.setattr(core.prepare, "prepare", fake)
    reports = []
    result = core.prepare_project("model", reports.append)
    assert result.failed == [("one", error)]
    assert result.postponed == ["two"]
    assert reports[-1] == "Preparing model/three..."


def test_install_and_update_children(monkeypatch):
    commands = []
    monkeypatch.setattr(core, "_launch_stello", lambda label, args: commands.append(args))
    core.launch_install("p", "url", "v1")
    core.launch_update("p")
    assert commands == [["install", "--ref=v1", "--", "p", "url"], ["update", "--", "p"]]
