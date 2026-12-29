import pytest
from typer.testing import CliRunner

from stello import cli, core, paths
from stello.clean import CleanResult
from stello.errors import (
    ApplicationNotFoundError,
    AppRunningError,
    ArgumentError,
    PrepareError,
    ProjectExistsError,
    ProjectNotFoundError,
    StelloError,
)
from stello.launch import Launch

runner = CliRunner()

APP_MANIFEST = """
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
      - name: loud
        type: bool
        default: false
"""


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "home"))


@pytest.fixture(autouse=True)
def prepared(monkeypatch):
    """Names of the apps prepared so far, instead of really preparing them."""
    names = []
    monkeypatch.setattr(core.prepare, "prepare", lambda path, app, report: names.append(app.name))
    return names


def test_install_and_lists(make_origin):
    origin = make_origin()
    result = runner.invoke(cli.app, ["install", "model", str(origin)])
    assert result.exit_code == 0, result.output
    assert "Installed project 'model' (main)." in result.output

    listed = runner.invoke(cli.app, ["projects"])
    assert listed.exit_code == 0, listed.output
    assert "model" in listed.output
    assert "*" not in listed.output  # no active marker anymore


def test_install_at_ref(make_origin):
    origin = make_origin(branch="beta", tag="v1.0.0")
    result = runner.invoke(cli.app, ["install", "model", str(origin), "--ref", "v1.0.0"])
    assert result.exit_code == 0, result.output
    assert "Installed project 'model' (v1.0.0)." in result.output


def test_install_duplicate_errors(make_origin):
    origin = make_origin()
    runner.invoke(cli.app, ["install", "model", str(origin)])
    result = runner.invoke(cli.app, ["install", "model", str(origin)])
    assert result.exit_code != 0
    assert isinstance(result.exception, ProjectExistsError)


def test_apps_lists_project_slash_app(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=APP_MANIFEST))])
    result = runner.invoke(cli.app, ["apps"])
    assert result.exit_code == 0, result.output
    assert "model/hello" in result.output


def test_apps_warns_about_skipped_projects(make_origin):
    newer = APP_MANIFEST + "    surprise: 1\n"
    runner.invoke(cli.app, ["install", "good", str(make_origin(manifest=APP_MANIFEST))])
    runner.invoke(cli.app, ["install", "newer", str(make_origin(name="o2", manifest=newer))])
    runner.invoke(cli.app, ["install", "broken", str(make_origin(name="o3", manifest="- nope\n"))])

    result = runner.invoke(cli.app, ["apps"])
    assert result.exit_code == 0, result.output
    assert result.stdout == "good/hello\n"  # warnings must not pollute piped output
    assert "skipped project 'newer'" in result.stderr
    assert "'surprise'" in result.stderr and "upgrading stello" in result.stderr
    assert "skipped project 'broken': its stello.yaml is missing or invalid" in result.stderr


def test_apps_does_not_claim_nothing_is_installed_when_all_are_skipped(make_origin):
    runner.invoke(cli.app, ["install", "broken", str(make_origin(manifest="- nope\n"))])
    result = runner.invoke(cli.app, ["apps"])
    assert "skipped project 'broken'" in result.stderr
    assert "No applications found" not in result.stderr


def test_run_prepares_and_starts_the_app(make_origin, monkeypatch):
    captured = {}

    def fake_start(repo_root, app, args, report):
        report("Setting up...")
        captured.update(repo_root=repo_root, app=app.name, args=args)
        return Launch(["fake"])

    monkeypatch.setattr(core.prepare, "start", fake_start)
    monkeypatch.setattr(Launch, "replace_process", lambda self: 7)
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=APP_MANIFEST))])

    result = runner.invoke(cli.app, ["run", "model/hello", "--set", "name=stello", "--set", "loud=true"])
    assert result.exit_code == 7, (result.output, result.exception)
    assert captured["repo_root"].name == "model"
    assert captured["app"] == "hello"
    assert captured["args"] == ["--name", "stello", "--loud"]
    assert result.stdout == "" and "Setting up..." in result.stderr


def test_run_requires_project_slash_app(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=APP_MANIFEST))])
    result = runner.invoke(cli.app, ["run", "hello"])  # missing project
    assert result.exit_code != 0
    assert isinstance(result.exception, ArgumentError)


def test_run_unknown_application_errors(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=APP_MANIFEST))])
    result = runner.invoke(cli.app, ["run", "model/ghost"])
    assert result.exit_code != 0
    assert isinstance(result.exception, ApplicationNotFoundError)


def test_run_unknown_project_errors(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=APP_MANIFEST))])
    result = runner.invoke(cli.app, ["run", "ghost/hello"])
    assert result.exit_code != 0
    assert isinstance(result.exception, ProjectNotFoundError)


def test_update_requires_target(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code != 0
    assert isinstance(result.exception, ArgumentError)


def test_update_project_by_name(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    result = runner.invoke(cli.app, ["update", "model"])
    assert result.exit_code == 0, result.output
    assert "Updated 'model' (main)." in result.output


def test_update_with_ref_switches(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(branch="beta", tag="v1.0.0"))])

    result = runner.invoke(cli.app, ["update", "model", "--ref", "beta"])
    assert result.exit_code == 0, result.output
    assert "Updated 'model' (beta)." in result.output

    result = runner.invoke(cli.app, ["update", "model", "--ref", "v1.0.0"])
    assert result.exit_code == 0, result.output
    assert "Updated 'model' (v1.0.0)." in result.output


def test_update_all_with_ref_errors(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    result = runner.invoke(cli.app, ["update", "--all", "--ref", "beta"])
    assert result.exit_code != 0
    assert isinstance(result.exception, ArgumentError)


def test_projects_shows_ref(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    result = runner.invoke(cli.app, ["projects"])
    assert result.exit_code == 0, result.output
    assert "model [main]" in result.output


def test_refs_lists_and_marks_current(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(branch="beta", tag="v1.0.0"))])
    result = runner.invoke(cli.app, ["refs", "model"])
    assert result.exit_code == 0, result.output
    assert "Branches:" in result.output
    assert "* main" in result.output  # current ref marked
    assert "  beta" in result.output
    assert "Tags:" in result.output
    assert "  v1.0.0" in result.output


def test_refs_unknown_project_errors(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    result = runner.invoke(cli.app, ["refs", "ghost"])
    assert result.exit_code != 0
    assert isinstance(result.exception, ProjectNotFoundError)


def test_update_all(make_origin):
    runner.invoke(cli.app, ["install", "a", str(make_origin())])
    runner.invoke(cli.app, ["install", "b", str(make_origin(name="o2"))])
    result = runner.invoke(cli.app, ["update", "--all"])
    assert result.exit_code == 0, result.output
    assert "Updated 'a'." in result.output
    assert "Updated 'b'." in result.output


def test_update_all_with_project_name_errors(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    result = runner.invoke(cli.app, ["update", "model", "--all"])
    assert result.exit_code != 0
    assert isinstance(result.exception, ArgumentError)


def test_describe_project(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=DESCRIBED_MANIFEST))])
    result = runner.invoke(cli.app, ["describe", "model"])
    assert result.exit_code == 0, result.output
    assert "model [main]" in result.output
    assert "Shared team apps." in result.output
    assert "Applications:" in result.output
    assert "hello — Greets the world." in result.output


def test_describe_app(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=DESCRIBED_MANIFEST))])
    result = runner.invoke(cli.app, ["describe", "model/hello"])
    assert result.exit_code == 0, result.output
    assert "hello — in model [main]" in result.output
    assert "Greets the world." in result.output
    assert "dir:          ./app\n" in result.output
    assert "runtime:      python@3.12\n" in result.output
    assert "run:          python main.py\n" in result.output
    assert "prepared:     no\n" in result.output
    assert "tools:" not in result.output  # unset fields are left out
    assert "name (string, default: world) — Who to greet." in result.output
    assert "loud (bool, default: false) — (no description)" in result.output


def test_describe_missing_description_shows_placeholder(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=APP_MANIFEST))])
    result = runner.invoke(cli.app, ["describe", "model"])
    assert result.exit_code == 0, result.output
    assert "(no description)" in result.output


def test_describe_unknown_project_errors(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=DESCRIBED_MANIFEST))])
    result = runner.invoke(cli.app, ["describe", "ghost"])
    assert result.exit_code != 0
    assert isinstance(result.exception, ProjectNotFoundError)


def test_remove_deletes_project(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    result = runner.invoke(cli.app, ["remove", "model", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Removed project 'model'." in result.output
    assert "model" not in runner.invoke(cli.app, ["projects"]).output


def test_remove_confirms_before_deleting(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    # Declining at the prompt aborts and leaves the project in place.
    result = runner.invoke(cli.app, ["remove", "model"], input="n\n")
    assert result.exit_code != 0
    assert "model [main]" in runner.invoke(cli.app, ["projects"]).output


def test_remove_confirmed_deletes(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    result = runner.invoke(cli.app, ["remove", "model"], input="y\n")
    assert result.exit_code == 0, result.output
    assert "model" not in runner.invoke(cli.app, ["projects"]).output


def test_remove_unknown_project_errors(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin())])
    result = runner.invoke(cli.app, ["remove", "ghost", "--yes"])
    assert result.exit_code != 0
    assert isinstance(result.exception, ProjectNotFoundError)


def test_describe_unknown_app_errors(make_origin):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=DESCRIBED_MANIFEST))])
    result = runner.invoke(cli.app, ["describe", "model/ghost"])
    assert result.exit_code != 0
    assert isinstance(result.exception, ApplicationNotFoundError)


def test_run_cli_reports_stello_error(monkeypatch, capsys):
    def boom():
        raise StelloError("something broke")

    monkeypatch.setattr(cli, "app", boom)
    with pytest.raises(SystemExit) as exc_info:
        cli.run_cli()
    assert exc_info.value.code == 1
    assert "something broke" in capsys.readouterr().err


def test_install_and_update_prepare_apps(make_origin, prepared):
    origin = str(make_origin(manifest=APP_MANIFEST))
    assert "Preparing model/hello..." in runner.invoke(cli.app, ["install", "model", origin]).stderr
    assert prepared == ["hello"]
    runner.invoke(cli.app, ["update", "model"])
    runner.invoke(cli.app, ["update", "--all"])
    assert prepared == ["hello"] * 3


def test_no_prepare(make_origin, prepared):
    origin = str(make_origin(manifest=APP_MANIFEST))
    for args in (["install", "model", origin], ["update", "model"], ["update", "--all"]):
        assert runner.invoke(cli.app, [*args, "--no-prepare"]).exit_code == 0
    assert prepared == []


def test_install_names_the_app_that_failed(make_origin, monkeypatch):
    def fail(path, app, report):
        raise PrepareError("npm said no")

    monkeypatch.setattr(core.prepare, "prepare", fail)
    result = runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=APP_MANIFEST))])
    assert result.exit_code == 1
    assert "model/hello isn't ready: npm said no" in result.stderr
    assert core.list_projects()[0].name == "model"  # installed all the same


def test_install_with_an_unusable_manifest_says_so(make_origin):
    result = runner.invoke(cli.app, ["install", "model", str(make_origin(manifest="nope: 1"))])
    assert result.exit_code == 1
    assert "the applications in 'model' can't be used" in result.stderr


def test_update_warns_about_running_apps(make_origin, monkeypatch):
    runner.invoke(cli.app, ["install", "model", str(make_origin(manifest=APP_MANIFEST))])

    def busy(path, app, report):
        raise AppRunningError("busy")

    monkeypatch.setattr(core.prepare, "prepare", busy)
    monkeypatch.setattr(core.prepare, "is_running", lambda path, app: True)
    result = runner.invoke(cli.app, ["update", "model"])
    assert result.exit_code == 0
    assert "Restart afterwards: hello." in result.stderr
    assert "will be set up when it next starts" in result.stderr


def test_check(make_origin):
    good = make_origin(manifest=APP_MANIFEST.replace("python main.py", "cowsay"))
    result = runner.invoke(cli.app, ["check", str(good)])
    assert result.exit_code == 0, result.stderr
    assert result.stdout == "hello: OK\n"

    bad = make_origin(name="bad", manifest=APP_MANIFEST)
    result = runner.invoke(cli.app, ["check", str(bad)])
    assert result.exit_code == 1
    assert "Problem: hello: `run` uses main.py, which doesn't exist." in result.stderr


def test_clean(monkeypatch):
    found = CleanResult(["node@20.1.0"], 200_000_000, ["odd"], PrepareError("offline"))
    monkeypatch.setattr(core.clean, "clean", lambda report: found)
    result = runner.invoke(cli.app, ["clean"])
    assert result.exit_code == 0
    assert result.stdout == "Removed node@20.1.0\nFreed 200 MB.\n"
    assert "'odd'" in result.stderr and "offline" in result.stderr
