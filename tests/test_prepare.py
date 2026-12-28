import os
import subprocess

import pytest

from stello import mise, paths
from stello.errors import DependencyError, PrepareError
from stello.models import Application
from stello.prepare import prepare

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


def _prepare(repo, app, args=()):
    return prepare(repo, app, list(args), lambda _: None)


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
    launch = _prepare(repo, _app(), ["--port", "3000"])
    assert launch.argv == ["npm", "start", "--", "--port", "3000"]
    assert launch.cwd == repo.resolve()
    assert _ran(repo) == ["npm ci"]

    _prepare(repo, _app())
    assert _ran(repo) == []

    _write_package(repo, lock='{"changed": true}')
    _prepare(repo, _app())
    assert _ran(repo) == ["npm ci"]

    (repo / "node_modules").rmdir()
    _prepare(repo, _app())
    assert _ran(repo) == ["npm ci"]

    _prepare(repo, _app(runtime="node@24"))
    assert _ran(repo) == ["npm ci"]


def test_apps_sharing_a_directory_share_the_install(repo):
    _write_package(repo)
    _prepare(repo, _app(name="a"))
    _prepare(repo, _app(name="b"))
    assert _ran(repo) == ["npm ci"]


def test_node_without_a_lockfile_is_refused(repo):
    (repo / "package.json").write_text("{}")
    with pytest.raises(DependencyError, match="no package-lock.json"):
        _prepare(repo, _app())


def test_node_without_packages_needs_no_install(repo):
    assert _prepare(repo, _app(run="node m.js")).argv == ["node", "m.js"]
    assert _ran(repo) == []


def test_build_runs_once_per_commit(repo):
    app = _app(build="npm run build")
    _prepare(repo, app)
    _prepare(repo, app)
    assert _ran(repo) == ["npm run build"]
    _commit(repo)
    _prepare(repo, app)
    assert _ran(repo) == ["npm run build"]


def test_failed_step_is_reported_and_retried(repo):
    app = _app(build="fails now")
    for _ in range(2):
        with pytest.raises(PrepareError, match=r"`fails now` failed \(exit code 4\)"):
            _prepare(repo, app)
    assert _ran(repo) == ["fails now", "fails now"]


def test_preparing_leaves_the_checkout_clean(repo):
    _prepare(repo, _app(build="npm run build"))
    (repo / "node_modules").rmdir() if (repo / "node_modules").exists() else None
    status = subprocess.run(["git", "status", "--short"], cwd=repo, capture_output=True, text=True)
    assert status.stdout == ""


def test_python_finds_pyproject_up_to_the_repo_root(repo):
    (repo / "apps").mkdir()
    (repo.parent / "pyproject.toml").touch()  # above the project, so not this app's
    app = _python(dir="./apps")
    assert _prepare(repo, app).argv == ["uv", "run", "--no-project", "python", "m.py"]

    root = repo.resolve()
    (repo / "pyproject.toml").touch()
    assert _prepare(repo, app).argv == ["uv", "run", "--project", str(root), "python", "m.py"]

    (repo / "apps" / "pyproject.toml").touch()
    assert _prepare(repo, app).argv[3] == str(root / "apps")


@pytest.mark.parametrize("name", ["requirements.txt", "m.py"])
def test_python_reads_a_declared_dependencies_file(repo, name):
    (repo / name).touch()
    argv = _prepare(repo, _python(dependencies=name), ["--x", "1"]).argv
    assert argv == [
        "uv", "run", "--no-project", "--with-requirements", str(repo.resolve() / name),
        "python", "m.py", "--x", "1",
    ]


def test_python_build_uses_the_apps_packages(repo):
    _prepare(repo, _python(build="python build.py"))
    assert _ran(repo) == ["uv run --no-project python build.py"]


def test_python_environment(repo):
    env = _prepare(repo, _python()).env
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
        _prepare(repo, app)
