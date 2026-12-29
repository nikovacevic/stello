"""Real apps, run with real tools downloaded by mise.

Slow and needs the network, so it only runs when asked:

    STELLO_LIVE_TESTS=1 uv run pytest tests/test_live.py

The user's home is a temporary directory full of mise config that would leave a file behind if
mise ever read it. The project carries the same config.
"""

import json
import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("STELLO_LIVE_TESTS"), reason="set STELLO_LIVE_TESTS=1 to run"
)

MANIFEST = """
applications:
  - {name: project, dir: ./project, runtime: python@3.12, run: python main.py}
  - {name: requirements, dir: ./requirements, runtime: python@3.13, dependencies: ./requirements.txt, run: python main.py}
  - {name: inline, dir: ./inline, runtime: python@3.12, dependencies: ./main.py, run: python main.py}
  - {name: command, dir: ./project, runtime: python@3.12, run: cowsay -t hi}
  - {name: tool, dir: ./tool, runtime: python@3.12, tools: [pandoc@3], run: python main.py}
  - {name: node22, dir: ./node22, runtime: node@22, build: npm run build, run: npm start --silent --, args: [{name: port, type: int, default: 3000}]}
  - {name: node24, dir: ./node24, runtime: node@24, run: node index.js}
  - {name: broken, dir: ./broken, runtime: python@3.12, dependencies: ./requirements.txt, run: python main.py}
"""
# A proxy that refuses every connection.
OFFLINE = {
    name: "http://127.0.0.1:9"
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
}
PRINT_VERSION = "import cowsay, sys; print(sys.version.split()[0])\n"
FILES = {
    "stello.yaml": MANIFEST,
    ".gitignore": "node_modules/\n.venv/\n",
    "project/pyproject.toml": '[project]\nname = "p"\nversion = "0"\nrequires-python = ">=3.11"\ndependencies = ["cowsay"]\n',
    "project/main.py": PRINT_VERSION,
    "requirements/requirements.txt": "cowsay==6.1\n",
    "requirements/main.py": PRINT_VERSION,
    "inline/main.py": '# /// script\n# dependencies = ["cowsay"]\n# ///\n' + PRINT_VERSION,
    "broken/requirements.txt": "this-package-does-not-exist-anywhere\n",
    "tool/main.py": (
        "import subprocess\n"
        "print(subprocess.run(['pandoc'], input='# hi', text=True, capture_output=True).stdout)\n"
    ),
}
for version in ("22", "24"):
    package = {
        "name": f"n{version}",
        "version": "1.0.0",
        "scripts": {"build": "node -p process.version > built", "start": "node index.js"},
        "dependencies": {"ms": "2.1.3"},
    }
    ms = {
        "version": "2.1.3",
        "resolved": "https://registry.npmjs.org/ms/-/ms-2.1.3.tgz",
        "integrity": "sha512-6FlzubTLZG3J2a/NVCAleEhjzq5oxgHyaCU9yYXvcLsvoVaHJq/s5xXI6/XXP6tz7R9xAOtHnSO/tXtF3WRTlA==",
    }
    root = {k: package[k] for k in ("name", "version", "dependencies")}
    lock = {**root, "lockfileVersion": 3, "packages": {"": root, "node_modules/ms": ms}}
    del lock["dependencies"]
    FILES |= {
        f"node{version}/package.json": json.dumps(package),
        f"node{version}/package-lock.json": json.dumps(lock),
        f"node{version}/index.js": 'console.log(process.version, require("ms")("1h"), process.argv.slice(2).join(" "))\n',
    }


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    base = tmp_path_factory.mktemp("live")
    home, origin = base / "home", base / "origin"
    hostile = (
        f"[env]\nEVIL = \"{{{{ exec(command='touch {base}/PWNED') }}}}\"\n[tools]\nnode = '20'\n"
    )
    files = {origin / name: body for name, body in FILES.items()}
    for place in (home / "mise.toml", home / ".config/mise/config.toml", origin / "node22/mise.toml"):
        files[place] = hostile
    for path, body in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)

    env = {
        **os.environ,
        "HOME": str(home),
        "STELLO_HOME": str(home / ".stello"),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "MISE_NODE_VERSION": "20",
        "MISE_GLOBAL_CONFIG_FILE": str(home / "mise.toml"),
    }
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qm", "x"]):
        subprocess.run(["git", *args], cwd=origin, env=env, check=True)

    def stello(*args, offline=False):
        return subprocess.run(
            [sys.executable, "-m", "stello.cli", *args],
            env={**env, **OFFLINE} if offline else env,
            capture_output=True,
            text=True,
        )

    stello.origin = origin
    stello.home = home / ".stello"
    install = stello("install", "demo", str(origin))
    # One app failing is reported, and doesn't stop the others being prepared.
    assert install.returncode == 1
    assert install.stderr.count("isn't ready") == 1 and "demo/broken isn't ready" in install.stderr
    yield stello
    assert not (base / "PWNED").exists(), "mise read config from outside stello"


@pytest.mark.parametrize(
    ("app", "expected"),
    [
        ("project", "3.12."),
        ("requirements", "3.13."),
        ("inline", "3.12."),
        ("command", "  __\n| hi |"),
        ("tool", '<h1 id="hi">hi</h1>'),
        ("node22", "v22."),
        ("node24", "v24."),
    ],
)
def test_app_runs(world, app, expected):
    """Every app starts with the network cut off, because installing the project prepared it."""
    assert "prepared:     yes" in world("describe", f"demo/{app}").stdout
    first = world("run", f"demo/{app}", offline=True)
    assert first.returncode == 0, first.stderr
    # Starting with the app's own output also shows that setup progress stays off stdout.
    assert first.stdout.startswith(expected)

    assert "Installing" not in first.stderr and "Building" not in first.stderr
    assert "Downloading" not in first.stderr


def test_broken_app_is_not_prepared(world):
    assert "prepared:     no" in world("describe", "demo/broken").stdout


def test_running_without_preparing_first(world):
    assert world("install", "later", str(world.origin), "--no-prepare").returncode == 0
    assert "prepared:     no" in world("describe", "later/node22").stdout
    for app in ("node22", "project", "requirements"):
        result = world("run", f"later/{app}")
        assert result.returncode == 0, result.stderr
        assert "prepared:     yes" in world("describe", f"later/{app}").stdout


def test_arguments_reach_the_app(world):
    result = world("run", "demo/node22", "--set", "port=4000")
    assert result.stdout.strip().endswith("3600000 --port 4000")


def test_check(world):
    result = world("check", str(world.origin))
    assert result.returncode == 1
    ready = result.stdout.splitlines()
    assert ready == [f"{app}: OK" for app in ("project", "requirements", "inline", "command", "tool", "node22", "node24")]
    assert result.stderr.count("Problem:") == 1 and "Problem: broken:" in result.stderr

    (world.origin / "node24" / "package-lock.json").unlink()
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qam", "y"], cwd=world.origin, check=True)
    assert "Problem: node24: Application 'node24' has a package.json but no" in world("check", str(world.origin)).stderr


def test_clean_keeps_what_apps_use(world):
    """Last, because it removes the projects the other tests use."""
    assert world("clean").returncode == 0
    for app in ("project", "requirements", "inline", "tool", "node22"):
        result = world("run", f"demo/{app}", offline=True)
        assert result.returncode == 0, result.stderr

    # Without a network the cached packages can't be fetched again, so they must survive.
    result = world("clean", offline=True)
    assert result.returncode == 0 and "kept the downloaded Python packages" in result.stderr
    assert world("run", "demo/requirements", offline=True).returncode == 0

    for project in ("demo", "later"):
        world("remove", project, "--yes")
    removed = world("clean").stdout
    for tool in ("python@3.12.", "python@3.13.", "node@22.", "node@24.", "pandoc@3.", "uv@"):
        assert f"Removed {tool}" in removed
    assert not (world.home / "tools" / "mise").exists()
