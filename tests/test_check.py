import subprocess

import pytest

from stello import prepare
from stello.check import check
from stello.errors import GitError, PrepareError

PYTHON = "{name: a, dir: ., runtime: python@3.12, run: python main.py}"


@pytest.fixture
def prepared(monkeypatch):
    """Runs instead of really preparing an app. Tests can append what it should do."""
    actions = []

    def fake(copy, app, report):
        for action in actions:
            action(copy, app)

    monkeypatch.setattr(prepare, "prepare", fake)
    return actions


@pytest.fixture
def project(tmp_path, prepared):
    """Make a repo from a list of apps and files, all committed."""

    def _make(*apps, **files):
        root = tmp_path / "project"
        root.mkdir()
        _git(root, "init", "-q")
        manifest = "applications:\n" + "".join(f"  - {app}\n" for app in apps)
        _write(root, {"stello.yaml": manifest, **files})
        _commit(root)
        return root

    return _make


def _write(root, files):
    for name, body in files.items():
        (root / name).write_text(body)


def _git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True)


def _commit(root):
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qm", "x")


def _check(root):
    return check(root, lambda _: None)


def test_a_good_project(project):
    result = _check(project(PYTHON, **{"main.py": ""}))
    assert (result.ready, result.problems, result.warnings) == (["a"], [], [])


def test_works_from_a_subdirectory(project):
    root = project(PYTHON, **{"main.py": ""})
    (root / "sub").mkdir()
    assert _check(root / "sub").ready == ["a"]


def test_uncommitted_files_are_not_there_for_others(project):
    root = project(PYTHON)
    _write(root, {"main.py": ""})
    result = _check(root)
    assert result.ready == []
    assert result.problems == ["a: `run` uses main.py, which isn't committed."]
    assert "main.py" in result.warnings[0]


def test_ignored_files_are_not_there_for_others(project):
    root = project(PYTHON, **{".gitignore": "main.py\n"})
    _write(root, {"main.py": ""})
    result = _check(root)
    assert result.problems == ["a: `run` uses main.py, which isn't committed."]
    assert result.warnings == []


def test_a_script_that_does_not_exist(project):
    assert _check(project(PYTHON)).problems == ["a: `run` uses main.py, which doesn't exist."]


def test_the_build_can_create_what_run_uses(project, prepared):
    root = project("{name: a, dir: ., runtime: node@24, build: make, run: node dist.js}")
    prepared.append(lambda copy, app: (copy / "dist.js").touch())
    assert _check(root).ready == ["a"]
    assert not (root / "dist.js").exists()  # it worked on a copy


def test_the_last_commit_is_checked_not_the_working_copy(project):
    root = project(PYTHON, **{"main.py": ""})
    _write(root, {"stello.yaml": "nonsense: true"})
    result = _check(root)
    assert result.ready == ["a"]
    assert "stello.yaml" in result.warnings[0]


def test_every_app_is_checked_and_errors_name_the_authors_files(project, prepared):
    root = project(PYTHON, PYTHON.replace("name: a", "name: b"), **{"main.py": ""})

    def fail(copy, app):
        if app.name == "a":
            raise PrepareError(f"bad file {copy}/x")

    prepared.append(fail)
    result = _check(root)
    assert result.ready == ["b"]
    assert result.problems == [f"a: bad file {root.resolve()}/x"]


def test_unusable_manifests(project):
    root = project("{name: a}")
    assert str(root.resolve() / "stello.yaml") in _check(root).problems[0]
    _git(root, "rm", "-q", "--cached", "stello.yaml")
    _git(root, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qm", "x")
    assert _check(root).problems == ["stello.yaml isn't committed."]


def test_places_that_cannot_be_checked(tmp_path):
    with pytest.raises(GitError, match="isn't in a git repository"):
        _check(tmp_path)
    _git(tmp_path, "init", "-q")
    with pytest.raises(GitError, match="no commits yet"):
        _check(tmp_path)


@pytest.mark.parametrize(
    ("fields", "files", "advice"),
    [
        ("", {"requirements.txt": "x==1"}, "requirements.txt isn't used"),
        ("", {"main.py": "# /// script\n# ///\n"}, "`dependencies: main.py`"),
        ("dependencies: main.py", {"main.py": "# /// script\n# ///\n"}, None),
        ("", {"pyproject.toml": ""}, "no uv.lock is committed"),
        ("", {"pyproject.toml": "", "uv.lock": ""}, None),
        # Deliberately using the project instead of an old requirements file.
        ("", {"pyproject.toml": "", "uv.lock": "", "requirements.txt": "x"}, None),
        (
            "dependencies: r.txt",
            {"r.txt": "# note\n-r other.txt\na==1\nb>=2 # c==1\nc[x]; python_version == '3.12'\nd @ https://e/d.whl\n"},
            "exact versions for b, c,",
        ),
        ("dependencies: r.txt", {"r.txt": "a==1\n"}, None),
    ],
)
def test_python_advice(project, fields, files, advice):
    app = PYTHON.replace("}", f", {fields}}}" if fields else "}")
    result = _check(project(app, **{"main.py": "", **files}))
    assert result.problems == []
    assert [advice in line for line in result.warnings] == ([True] if advice else [])
