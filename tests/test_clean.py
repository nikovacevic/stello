import subprocess
import threading

import pytest

from stello import clean, locks, mise, paths, prepare
from stello.errors import AppRunningError, PrepareError

MANIFEST = """
applications:
  - {name: a, dir: ., runtime: python@3.12, run: python a.py, tools: [pandoc@3]}
  - {name: b, dir: ., runtime: node@24, run: node b.js}
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(home))
    monkeypatch.setattr(mise, "prune", lambda needed: [])
    monkeypatch.setattr(prepare, "is_prepared", lambda path, app: app.name == "a")
    monkeypatch.setattr(prepare, "refill_cache", lambda path, app, report: None)
    for name in ("uv", "npm", "mise", "uv.old"):
        (home / "cache" / name).mkdir(parents=True)
        (home / "cache" / name / "file").write_text("x" * 10_000)
    return home


def _install(home, name, manifest=MANIFEST):
    project = home / "projects" / name
    project.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    (project / "stello.yaml").write_text(manifest)
    return project


def _clean():
    return clean.clean(lambda _: None)


def test_keeps_tools_that_installed_apps_use(home, monkeypatch):
    _install(home, "one")
    _install(home, "broken", "nonsense: 1")
    needed = []
    monkeypatch.setattr(mise, "prune", lambda tools: needed.extend(tools) or ["node@20.0.0"])
    result = _clean()
    assert {"python@3.12", "pandoc@3", "node@24"} < set(needed)
    assert result.removed == ["node@20.0.0"]
    assert result.skipped == ["broken"]


def test_package_cache_is_refilled_for_prepared_apps(home, monkeypatch):
    _install(home, "one")
    refilled = []

    def refill(path, app, report):
        refilled.append(app.name)
        (home / "cache" / "uv").mkdir()
        (home / "cache" / "uv" / "new").touch()

    monkeypatch.setattr(prepare, "refill_cache", refill)
    result = _clean()
    assert refilled == ["a"]
    assert [p.name for p in (home / "cache").iterdir()] == ["uv"]
    assert [p.name for p in (home / "cache" / "uv").iterdir()] == ["new"]
    assert result.freed > 0 and result.cache_error is None


@pytest.mark.parametrize("error", [PrepareError("offline"), KeyboardInterrupt()])
def test_package_cache_is_restored_if_refilling_fails(home, monkeypatch, error):
    _install(home, "one")

    def refill(path, app, report):
        (home / "cache" / "uv").mkdir()
        raise error

    monkeypatch.setattr(prepare, "refill_cache", refill)
    if isinstance(error, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            _clean()
    else:
        assert _clean().cache_error is error
    assert (home / "cache" / "uv" / "file").exists()
    assert not (home / "cache" / "uv.old").exists()


def test_nothing_to_clean(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "missing"))
    assert _clean().freed == 0
    assert not (tmp_path / "missing").exists()


def test_refuses_while_an_app_is_running(home):
    project = _install(home, "one")
    # Locks conflict between open files, not processes, so holding one here is enough.
    path = project / ".git" / "stello" / "running-0123-my-old-app"
    with locks._hold(path, exclusive=False, on_wait=lambda: None):
        with pytest.raises(AppRunningError, match="one/my-old-app"):
            _clean()
    assert (home / "cache" / "npm").exists()
    _clean()
    assert not (home / "cache" / "npm").exists()


def test_waits_for_apps_being_set_up(home):
    waiting = threading.Event()
    with locks.tools_lock(exclusive=False, on_wait=lambda: None):
        with locks.tools_lock(exclusive=False, on_wait=lambda: pytest.fail("shared")):
            pass
        thread = threading.Thread(target=clean.clean, args=(lambda message: waiting.set(),))
        thread.start()
        assert waiting.wait(10)
        assert (home / "cache" / "npm").exists()
    thread.join(10)
    assert not (home / "cache" / "npm").exists()
