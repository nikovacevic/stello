"""Stello CLI command tree — a thin view over :mod:`stello.core`."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Optional

import typer

from stello import __version__, core, run as run_ops
from stello.errors import ArgumentError, ManifestError, StelloError, UnknownFieldError
from stello.models import Application, Arg, Manifest

app = typer.Typer(
    name="stello",
    help="Publish, share, and run applications locally — no infrastructure to deploy.",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"stello {__version__}")
        raise typer.Exit()


NoPrepare = Annotated[
    bool,
    typer.Option("--no-prepare", help="Don't set up the project's applications; do it when they first run."),
]


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version_callback, is_eager=True, help="Show the version and exit."),
    ] = False,
) -> None:
    """Stello."""


@app.command()
def install(
    project_name: Annotated[str, typer.Argument(help="Name for the new local project.")],
    remote_git_url: Annotated[str, typer.Argument(help="Remote git URL to clone.")],
    ref: Annotated[
        Optional[str],
        typer.Option("--ref", help="Start on this branch, tag, or commit instead of the default branch."),
    ] = None,
    no_prepare: NoPrepare = False,
) -> None:
    """Clone a remote git repo and install it as a new project, ready to run."""
    info = core.add_project(project_name, remote_git_url, ref=ref)
    typer.echo(f"Installed project {project_name!r} ({info.ref}).")
    if not no_prepare:
        _prepare([project_name])


@app.command()
def remove(
    project_name: Annotated[str, typer.Argument(help="Project to remove.")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip the confirmation prompt.")] = False,
) -> None:
    """Remove an initialized project, deleting its local clone."""
    path = core.project_path(project_name)  # raises ProjectNotFoundError if it isn't a project
    if not yes:
        typer.confirm(f"Remove project {project_name!r} ({path})?", abort=True)
    core.remove_project(project_name)
    typer.echo(f"Removed project {project_name!r}.")


@app.command()
def update(
    project_name: Annotated[
        Optional[str],
        typer.Argument(help="Project to update."),
    ] = None,
    ref: Annotated[
        Optional[str],
        typer.Option("--ref", help="Switch the project to this branch, tag, or commit."),
    ] = None,
    all_: Annotated[bool, typer.Option("--all", help="Update every initialized project.")] = False,
    no_prepare: NoPrepare = False,
) -> None:
    """Fetch a project (or all projects), update its checkout, and set up its applications.

    Without `--ref` a project stays on its current ref: a tracked branch advances to the
    remote tip; a pinned tag or commit stays put. With `--ref` the project switches to the
    named branch, tag, or commit.
    """
    if all_ and project_name:
        raise ArgumentError("Cannot combine --all with a project name.")
    if all_ and ref is not None:
        raise ArgumentError("`--ref` updates a single project; drop --all.")
    if not all_ and not project_name:
        raise ArgumentError("Specify a project to update, or pass --all.")

    for name in [project_name] if project_name else [info.name for info in core.list_projects()]:
        _warn_running(name)

    if all_:
        names = core.update_all()
        if not names:
            typer.echo("No projects to update.", err=True)
            return
        for name in names:
            typer.echo(f"Updated {name!r}.")
        if not no_prepare:
            _prepare(names)
        return

    assert project_name is not None
    core.update_project(project_name, ref=ref)
    typer.echo(f"Updated {project_name!r} ({core.current_ref(project_name)}).")
    if not no_prepare:
        _prepare([project_name])


def _warn(message: str) -> None:
    typer.secho(f"Warning: {message}", fg=typer.colors.YELLOW, err=True)


def _warn_running(project: str) -> None:
    try:
        running = core.running_apps(project)
    except StelloError:
        return  # the update itself will explain what's wrong
    if running:
        _warn(
            f"updating {project!r} changes files that running applications are using. "
            f"Restart afterwards: {', '.join(running)}."
        )


def _prepare(names: list[str]) -> None:
    """Set up every application in each project, exiting with an error if any failed."""
    failed = False
    for name in names:
        try:
            result = core.prepare_project(name, _report)
        except StelloError as exc:
            _warn(f"the applications in {name!r} can't be used: {exc}")
            failed = True
            continue
        for app_name in result.postponed:
            _warn(f"{name}/{app_name} is running, so it will be set up when it next starts.")
        for app_name, error in result.failed:
            _warn(f"{name}/{app_name} isn't ready: {error}")
            failed = True
    if failed:
        raise typer.Exit(1)


def _report(message: str) -> None:
    # stderr, so an app's own stdout stays clean to pipe.
    typer.echo(message, err=True)


@app.command()
def run(
    application: Annotated[
        str,
        typer.Argument(metavar="PROJECT/APP", help="Application to run, as `<project>/<app>`."),
    ],
    set_: Annotated[
        Optional[list[str]],
        typer.Option("--set", metavar="NAME=VALUE", help="Override a declared argument. Repeatable."),
    ] = None,
) -> None:
    """Run an application, first setting up anything it needs."""
    project, app_name = run_ops.parse_app_ref(application)
    overrides = run_ops.parse_overrides(set_)
    exit_code = core.run_app(project, app_name, overrides, _report)
    raise typer.Exit(exit_code)


@app.command()
def apps() -> None:
    """List every application across all projects, as `<project>/<app>`."""
    listing = core.list_all_apps()
    for project, error in listing.skipped:
        _warn_skipped(project, error)
    if not listing.apps and not listing.skipped:
        typer.echo("No applications found. Run `stello install <project_name> <remote_git_url>`.", err=True)
        return
    for project, application in listing.apps:
        typer.echo(f"{project}/{application.name}")


def _warn_skipped(project: str, error: ManifestError) -> None:
    # stderr, so `stello apps` output stays safe to pipe.
    if isinstance(error, UnknownFieldError):
        fields = ", ".join(repr(field) for field in error.fields)
        reason = f"its stello.yaml uses {fields}, which this version of stello doesn't know. Try upgrading stello"
    else:
        reason = "its stello.yaml is missing or invalid"
    _warn(f"skipped project {project!r}: {reason}. Run `stello describe {project}` for details.")


def _description(text: str | None) -> str:
    return text if text else "(no description)"


def _default(arg: Arg) -> str:
    # Show booleans as lowercase to match how they read in stello.yaml.
    if isinstance(arg.default, bool):
        return "true" if arg.default else "false"
    return str(arg.default)


def _echo_project(name: str, ref: str, manifest: Manifest) -> None:
    typer.echo(f"{name} [{ref}]")
    typer.echo(_description(manifest.description))
    typer.echo("")
    typer.echo("Applications:")
    if not manifest.applications:
        typer.echo("  (none)")
        return
    for application in manifest.applications:
        typer.echo(f"  {application.name} — {_description(application.description)}")


def _echo_app(project: str, ref: str, application: Application, prepared: bool) -> None:
    typer.echo(f"{application.name} — in {project} [{ref}]")
    typer.echo(_description(application.description))
    typer.echo("")
    fields = {
        "dir": application.dir,
        "runtime": application.runtime,
        "dependencies": application.dependencies,
        "tools": ", ".join(application.tools),
        "build": application.build,
        "run": application.run,
        "prepared": "yes" if prepared else "no",
    }
    for label, value in fields.items():
        if value:
            typer.echo(f"{label + ':':<14}{value}")
    typer.echo("")
    typer.echo("Arguments:")
    if not application.args:
        typer.echo("  (none)")
        return
    for arg in application.args:
        typer.echo(f"  {arg.name} ({arg.type.value}, default: {_default(arg)}) — {_description(arg.description)}")


@app.command()
def describe(
    target: Annotated[
        str,
        typer.Argument(metavar="PROJECT[/APP]", help="A project, or an application as `<project>/<app>`."),
    ],
) -> None:
    """Describe a project, or an application within it."""
    if "/" in target:
        project, app_name = run_ops.parse_app_ref(target)
        ref, application = core.describe_app(project, app_name)
        _echo_app(project, ref, application, core.is_prepared(project, application))
    else:
        ref, manifest = core.describe_project(target)
        _echo_project(target, ref, manifest)


@app.command()
def projects() -> None:
    """List initialized projects and the ref each is on."""
    infos = core.list_projects()
    if not infos:
        typer.echo("No projects initialized. Run `stello install <project_name> <remote_git_url>`.", err=True)
        return
    for info in infos:
        # TODO: append " (update available)" when the local HEAD is behind the remote tip.
        typer.echo(f"{info.name} [{info.ref}]")


@app.command()
def refs(
    project_name: Annotated[str, typer.Argument(help="Project whose refs to list.")],
) -> None:
    """List the branches and tags available for a project, marking the current one."""
    listing = core.list_refs(project_name)

    def _line(name: str) -> str:
        return f"* {name}" if name == listing.current else f"  {name}"

    if not listing.branches and not listing.tags:
        typer.echo(f"No branches or tags found for {project_name!r}.", err=True)
        return
    if listing.branches:
        typer.echo("Branches:")
        for name in listing.branches:
            typer.echo(_line(name))
    if listing.tags:
        typer.echo("Tags:")
        for name in listing.tags:
            typer.echo(_line(name))


@app.command()
def check(
    path: Annotated[
        Path, typer.Argument(help="The project's directory.", exists=True, file_okay=False)
    ] = Path("."),
) -> None:
    """Check a project you're writing, as last committed, before publishing it.

    Sets up every application from a clean copy, but doesn't start them.
    """
    result = core.check_project(path, _report)
    for name in result.ready:
        typer.echo(f"{name}: OK")
    for warning in result.warnings:
        _warn(warning)
    for problem in result.problems:
        typer.secho(f"Problem: {problem}", fg=typer.colors.RED, err=True)
    if result.problems:
        raise typer.Exit(1)


@app.command()
def clean() -> None:
    """Free disk space by removing downloads that no installed application needs."""
    result = core.clean_up(_report)
    for project in result.skipped:
        _warn(
            f"{project!r} has a missing or invalid stello.yaml, so any tools only it uses were "
            "removed. They'll be downloaded again if needed."
        )
    if result.cache_error is not None:
        _warn(f"kept the downloaded Python packages, because refreshing them failed: {result.cache_error}")
    for tool in result.removed:
        typer.echo(f"Removed {tool}")
    typer.echo(f"Freed {result.freed / 1_000_000:.0f} MB.")


def run_cli() -> None:
    """Console-script entrypoint: run the app, turning StelloError into a clean message."""
    try:
        app()
    except StelloError as exc:
        typer.secho(f"Error: {exc}", fg=typer.colors.RED, err=True)
        raise SystemExit(exc.exit_code)


if __name__ == "__main__":
    run_cli()
