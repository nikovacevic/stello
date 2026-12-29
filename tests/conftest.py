import os
import subprocess

import pytest

from stello import mise


def _git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=Test", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture(autouse=True)
def isolated_git_config(monkeypatch):
    """Ignore the developer's own git config, which may, for example, sign every commit."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)


@pytest.fixture(autouse=True)
def no_downloads(monkeypatch):
    """Keep tests off the network. The live tests run stello in another process."""

    def refuse(url, dest):
        raise AssertionError(f"a test tried to download {url}")

    monkeypatch.setattr(mise, "_download", refuse)


@pytest.fixture
def make_origin(tmp_path):
    """Factory for a local git repo with a `main` branch and a stello.yaml.

    Pass ``tag`` to tag the initial commit, and ``branch`` to add a second branch with its
    own commit — useful for exercising ref switching.
    """

    def _make(name="origin", manifest="applications: []\n", tag=None, branch=None):
        path = tmp_path / name
        path.mkdir()
        _git(path, "init", "-b", "main")
        (path / "stello.yaml").write_text(manifest)
        _git(path, "add", "-A")
        _git(path, "commit", "-m", "init")
        if tag is not None:
            _git(path, "tag", tag)
        if branch is not None:
            _git(path, "checkout", "-b", branch)
            (path / "stello.yaml").write_text(f"applications: []  # {branch}\n")
            _git(path, "commit", "-am", branch)
            _git(path, "checkout", "main")
        return path

    return _make
