import hashlib
import io
import json
import tarfile

import pytest

from stello import mise, paths
from stello.errors import ToolError


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """A stello home reached through a symlink, as /tmp is on macOS."""
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "link"))
    return real.resolve()


def _install_fake(body: str) -> None:
    """Put a script where stello expects mise."""
    target = mise._executable()
    target.parent.mkdir(parents=True)
    target.write_text(f"#!/bin/sh\n{body}\n")
    target.chmod(0o755)


def test_mise_sees_only_stellos_directories(home, monkeypatch):
    monkeypatch.setenv("MISE_NODE_VERSION", "18")
    monkeypatch.setenv("MISE_GLOBAL_CONFIG_FILE", "/theirs/config.toml")
    monkeypatch.setenv("__MISE_DIFF", "state from `mise activate`")
    _install_fake("pwd; env")

    cwd, *lines = mise._run("env").stdout.splitlines()
    env = dict(line.split("=", 1) for line in lines if "=" in line)

    assert cwd.startswith(f"{home}/")
    assert "MISE_NODE_VERSION" not in env
    assert "MISE_GLOBAL_CONFIG_FILE" not in env
    assert "__MISE_DIFF" not in env
    # Real paths, not the symlink: otherwise mise searches past the ceiling.
    assert env["MISE_CEILING_PATHS"] == str(home)
    directories = {k: v for k, v in env.items() if k.startswith("MISE_") and k.endswith("_DIR")}
    assert set(directories) == {
        "MISE_DATA_DIR", "MISE_CACHE_DIR", "MISE_STATE_DIR", "MISE_CONFIG_DIR", "MISE_SYSTEM_CONFIG_DIR",
    }
    assert all(value.startswith(f"{home}/") for value in directories.values())


def test_path_for_returns_the_path_mise_reports():
    _install_fake("""echo "$@" >&2; echo '{"PATH": "/tools/bin:/usr/bin"}'""")
    assert mise.path_for(["node@22"], print) == "/tools/bin:/usr/bin"


def test_failure_names_the_tools():
    _install_fake("exit 1")
    with pytest.raises(ToolError, match="node@999, pandoc@3"):
        mise.path_for(["node@999", "pandoc@3"], print)


@pytest.fixture
def archive(monkeypatch):
    """Serve a tiny stand-in release instead of downloading the real one."""
    data = io.BytesIO()
    script = b'#!/bin/sh\necho \'{"PATH": "/from/archive"}\'\n'
    with tarfile.open(fileobj=data, mode="w:xz") as tar:
        info = tarfile.TarInfo("mise/bin/mise")
        info.size = len(script)
        tar.addfile(info, io.BytesIO(script))
    urls = []

    def fake_download(url, dest):
        urls.append(url)
        dest.write_bytes(data.getvalue())

    monkeypatch.setattr(mise, "_download", fake_download)
    monkeypatch.setattr(mise, "_platform", lambda: "linux-x64")
    monkeypatch.setitem(mise._CHECKSUMS, "linux-x64", hashlib.sha256(data.getvalue()).hexdigest())
    return urls


def test_downloads_once(archive):
    reports = []
    assert mise.path_for(["node@22"], reports.append) == "/from/archive"
    assert mise.path_for(["node@22"], reports.append) == "/from/archive"
    assert archive == [
        f"https://github.com/jdx/mise/releases/download/v{mise.VERSION}/mise-v{mise.VERSION}-linux-x64.tar.xz"
    ]
    assert len(reports) == 1


def test_rejects_a_download_with_the_wrong_checksum(archive, monkeypatch):
    monkeypatch.setitem(mise._CHECKSUMS, "linux-x64", "0" * 64)
    with pytest.raises(ToolError, match="checksum"):
        mise.path_for(["node@22"], print)
    assert list(mise._executable().parent.iterdir()) == []  # nothing left to run


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [("Darwin", "arm64", "macos-arm64"), ("Linux", "x86_64", "linux-x64"), ("Linux", "aarch64", "linux-arm64")],
)
def test_platform(monkeypatch, system, machine, expected):
    monkeypatch.setattr(mise.platform, "system", lambda: system)
    monkeypatch.setattr(mise.platform, "machine", lambda: machine)
    assert mise._platform() == expected


def test_unsupported_platform(monkeypatch):
    monkeypatch.setattr(mise.platform, "system", lambda: "Plan9")
    with pytest.raises(ToolError, match="Plan9"):
        mise._platform()


def test_prune_removes_old_versions_of_mise(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path))
    old = tmp_path / "tools" / "mise" / "2020.1.1"
    old.mkdir(parents=True)
    assert mise.prune([]) == []
    assert not old.exists()
