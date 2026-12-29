import os
import subprocess
import sys
import threading
from contextlib import contextmanager

import pytest

from stello import mise, paths
from stello.errors import AppRunningError, DependencyError, PrepareError
from stello.locks import AppLocks
from stello.models import Application
from stello.prepare import _locks, is_prepared, is_running, prepare, start

LOG = "commands.log"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A git repo, with stand-ins for mise's tools that log how they were called."""
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "home"))
    log = tmp_path / LOG
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {"npm": "mkdir -p node_modules", "uv": "", "fails": "exit 4"}.items():
        script = bin_dir / name
        script.write_text(f'#!/bin/sh\necho "{name} $@" >> "{log}"\n{body}\n')
        script.chmod(0o755)
    monkeypatch.setattr(mise, "path_for", lambda tools, report: f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(mise, "where", lambda tool: tmp_path / "tools" / tool)
    monkeypatch.setattr(mise, "are_installed", lambda tools: True)

    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _commit(root)
    return root


def _git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=T", *args],
        cwd=repo, check=True,
    )


def _commit(repo):
    _git(repo, "commit", "-q", "--allow-empty", "-m", "x")


def _app(**fields):
    return Application.model_validate(
        {"name": "a", "dir": ".", "runtime": "node@22", "run": "npm start --", **fields}
    )


def _python(**fields):
    return _app(**{"runtime": "python@3.12", "run": "python m.py", **fields})


def _quiet(message):
    pass


def _start(repo, app, args=()):
    """Start ``app`` as far as its launch description, leaving it marked as not running."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(AppLocks, "mark_running", lambda self: None)
        return start(repo, app, list(args), _quiet)


@contextmanager
def _running(repo, app):
    """Another process that has started ``app`` and is still going."""
    code = (
        "import sys, pathlib; from stello import prepare; from stello.models import Application\n"
        "app = Application.model_validate_json(sys.argv[2])\n"
        "prepare._locks(pathlib.Path(sys.argv[1]), app).mark_running()\n"
        # Become another program, as stello does, to show that the lock survives it.
        "import os; os.execvp('sh', ['sh', '-c', 'echo ready; read line'])"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", code, str(repo.resolve()), app.model_dump_json()],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    assert process.stdout.readline() == "ready\n"
    try:
        yield
    finally:
        process.communicate("\n")


def _ran(repo):
    """The commands logged since the last call."""
    log = repo.parent / LOG
    lines = log.read_text().splitlines() if log.exists() else []
    log.unlink(missing_ok=True)
    return lines


def _write_package(repo, lock="{}"):
    (repo / "package.json").write_text("{}")
    (repo / "package-lock.json").write_text(lock)


def test_node_installs_only_when_something_changed(repo):
    _write_package(repo)
    launch = _start(repo, _app(), ["--port", "3000"])
    assert launch.argv == ["npm", "start", "--", "--port", "3000"]
    assert launch.cwd == repo.resolve()
    assert _ran(repo) == ["npm ci"]

    _start(repo, _app())
    assert _ran(repo) == []

    _write_package(repo, lock='{"changed": true}')
    _start(repo, _app())
    assert _ran(repo) == ["npm ci"]

    (repo / "node_modules").rmdir()
    _start(repo, _app())
    assert _ran(repo) == ["npm ci"]

    _start(repo, _app(runtime="node@24"))
    assert _ran(repo) == ["npm ci"]


def test_apps_sharing_a_directory_share_the_install(repo):
    _write_package(repo)
    _start(repo, _app(name="a"))
    _start(repo, _app(name="b"))
    assert _ran(repo) == ["npm ci"]


def test_node_without_a_lockfile_is_refused(repo):
    (repo / "package.json").write_text("{}")
    with pytest.raises(DependencyError, match="no package-lock.json"):
        _start(repo, _app())


def test_node_without_packages_needs_no_install(repo):
    assert _start(repo, _app(run="node m.js")).argv == ["node", "m.js"]
    assert _ran(repo) == []


def test_build_runs_once_per_commit(repo):
    app = _app(build="npm run build")
    _start(repo, app)
    _start(repo, app)
    assert _ran(repo) == ["npm run build"]
    _commit(repo)
    _start(repo, app)
    assert _ran(repo) == ["npm run build"]


def test_failed_step_is_reported_and_retried(repo):
    app = _app(build="fails now")
    for _ in range(2):
        with pytest.raises(PrepareError, match=r"`fails now` failed \(exit code 4\)"):
            _start(repo, app)
    assert _ran(repo) == ["fails now", "fails now"]


def test_preparing_leaves_the_checkout_clean(repo):
    _start(repo, _app(build="npm run build"))
    (repo / "node_modules").rmdir() if (repo / "node_modules").exists() else None
    status = subprocess.run(["git", "status", "--short"], cwd=repo, capture_output=True, text=True)
    assert status.stdout == ""


def test_python_finds_pyproject_up_to_the_repo_root(repo):
    (repo / "apps").mkdir()
    (repo.parent / "pyproject.toml").touch()  # above the project, so not this app's
    app = _python(dir="./apps")
    assert _start(repo, app).argv == ["uv", "run", "--no-project", "python", "m.py"]

    root = repo.resolve()
    (repo / "pyproject.toml").touch()
    assert _start(repo, app).argv == ["uv", "run", "--project", str(root), "python", "m.py"]

    (repo / "apps" / "pyproject.toml").touch()
    assert _start(repo, app).argv[3] == str(root / "apps")


@pytest.mark.parametrize("name", ["requirements.txt", "m.py"])
def test_python_reads_a_declared_dependencies_file(repo, name):
    (repo / name).touch()
    argv = _start(repo, _python(dependencies=name), ["--x", "1"]).argv
    assert argv == [
        "uv", "run", "--no-project", "--with-requirements", str(repo.resolve() / name),
        "python", "m.py", "--x", "1",
    ]


def test_python_build_uses_the_apps_packages(repo):
    _start(repo, _python(build="python build.py"))
    assert _ran(repo) == ["uv run --no-project python build.py"]


def test_python_project_installs_once_per_commit(repo):
    (repo / "pyproject.toml").touch()
    install = f"uv run --project {repo.resolve()} python -c "
    _start(repo, _python(name="api"))
    _start(repo, _python(name="worker"))
    assert _ran(repo) == [install]
    _commit(repo)
    _start(repo, _python(name="api"))
    assert _ran(repo) == [install]


def test_python_requirements_are_cached_once_per_commit(repo):
    (repo / "r.txt").touch()
    app = _python(dependencies="r.txt")
    _start(repo, app)
    _start(repo, app)
    assert len(_ran(repo)) == 1


def test_python_environment(repo):
    env = _start(repo, _python()).env
    assert env["UV_PYTHON"].endswith("tools/python@3.12/bin/python")
    assert env["UV_PYTHON_DOWNLOADS"] == "never"
    assert env["VIRTUAL_ENV"] is None


@pytest.mark.parametrize(
    ("app", "message"),
    [
        (_python(dependencies="missing.txt"), "missing.txt doesn't exist"),
        (_python(dependencies="poetry.lock"), "can't read Python dependencies"),
        (_app(dependencies="poetry.lock"), "can't read Node dependencies"),
        (_app(dir="./missing"), "./missing doesn't exist"),
    ],
)
def test_unusable_files_are_explained(repo, app, message):
    (repo / "poetry.lock").touch()
    with pytest.raises(DependencyError, match=message):
        _start(repo, app)


def test_preparing_ahead_leaves_nothing_to_do_at_start(repo):
    _write_package(repo)
    app = _app(build="npm run build")
    assert not is_prepared(repo, app)
    prepare(repo, app, _quiet)
    assert _ran(repo) == ["npm ci", "npm run build"]
    assert is_prepared(repo, app)
    _start(repo, app)
    assert _ran(repo) == []


def test_prepared_until_something_changes(repo, monkeypatch):
    prepare(repo, _app(), _quiet)
    assert not is_prepared(repo, _app(run="node other.js"))
    monkeypatch.setattr(mise, "are_installed", lambda tools: False)
    assert not is_prepared(repo, _app())
    monkeypatch.setattr(mise, "are_installed", lambda tools: True)
    _commit(repo)
    assert not is_prepared(repo, _app())


def test_a_failed_app_is_not_prepared(repo):
    app = _app(build="fails")
    with pytest.raises(PrepareError):
        prepare(repo, app, _quiet)
    assert not is_prepared(repo, app)


def test_files_under_a_running_app_are_not_replaced(repo):
    _write_package(repo)
    a, b = _app(name="a"), _app(name="b")
    prepare(repo, a, _quiet)
    _ran(repo)
    with _running(repo, a):
        assert is_running(repo, a) and not is_running(repo, b)
        _start(repo, a)  # nothing to replace, so a second copy can start
        prepare(repo, b, _quiet)

        _write_package(repo, lock='{"changed": true}')
        for app in (a, b):
            with pytest.raises(AppRunningError, match="Stop these first: a"):
                prepare(repo, app, _quiet)
        assert _ran(repo) == []
    assert not is_running(repo, a)
    prepare(repo, b, _quiet)
    assert _ran(repo) == ["npm ci"]


def test_a_running_app_does_not_block_other_directories(repo):
    (repo / "other").mkdir()
    with _running(repo, _app(name="a", dir="./other")):
        prepare(repo, _app(name="b", build="npm run build"), _quiet)
    assert _ran(repo) == ["npm run build"]


@pytest.mark.parametrize(
    ("x", "y"),
    [
        # uv finds the pyproject.toml above both.
        (_python(name="x", dir="./x"), _python(name="y", dir="./y")),
        (_app(name="x", dependencies="y/package-lock.json"), _app(name="y", dir="./y")),
    ],
)
def test_apps_in_different_directories_can_share_packages(repo, x, y):
    (repo / "pyproject.toml").touch()
    for name in ("x", "y"):
        (repo / name).mkdir()
    _write_package(repo / "y")
    with _running(repo, x), pytest.raises(AppRunningError):
        prepare(repo, y, _quiet)


def test_setup_waits_for_another_command(repo):
    _write_package(repo)
    waiting, messages = threading.Event(), []

    def report(message):
        messages.append(message)
        if "Waiting" in message:
            waiting.set()

    app = _app()
    with _locks(repo.resolve(), app).setup(lambda: None):
        thread = threading.Thread(target=prepare, args=(repo, app, report))
        thread.start()
        assert waiting.wait(10)
        assert _ran(repo) == []
    thread.join(10)
    assert _ran(repo) == ["npm ci"]
