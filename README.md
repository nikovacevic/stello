# Stello

Publish, share, and run applications locally — no infrastructure to deploy.

Stello lets teams clone, update, and run each other's Python and Node apps from a single
command line, entirely on the local machine. It installs whatever each app needs, so users
don't have to.

## Status

Early alpha — but it works! You can install stello, initialize and upgrade projects,
and run applications. Expect rough edges and breaking changes.

## Getting started

### Install

The quickest way — a standalone binary, with no prerequisites:

```bash
curl -LsSf https://raw.githubusercontent.com/nikovacevic/stello/main/install.sh | sh
```

Already have Python tooling? Install from PyPI instead:

```bash
uv tool install stello    # or: pipx install stello
```

Or build the latest straight from source (this route needs `git` and `uv`):

```bash
uv tool install git+https://github.com/nikovacevic/stello.git
```

> **You also need [`git`](https://git-scm.com/),** which stello uses to fetch projects. Everything
> else an app needs — Python, Node, packages, and other tools — stello installs along with
> the project, kept separate from your own setup.

Run `stello` for a list of commands:

```bash
stello

 Usage: stello [OPTIONS] COMMAND [ARGS]...

 Publish, share, and run applications locally — no infrastructure to deploy.

╭─ Options ────────────────────────────────────────────────────────────────────────────────────────────╮
│ --version          Show the version and exit.                                                        │
│ --help             Show this message and exit.                                                       │
╰──────────────────────────────────────────────────────────────────────────────────────────────────────╯
╭─ Commands ───────────────────────────────────────────────────────────────────────────────────────────╮
│ install   Clone a remote git repo and install it as a new project, ready to run.                     │
│ remove    Remove an initialized project, deleting its local clone.                                   │
│ update    Fetch a project (or all projects), update its checkout, and set up its applications.       │
│ run       Run an application, first setting up anything it needs.                                    │
│ apps      List every application across all projects, as `<project>/<app>`.                          │
│ projects  List initialized projects and the ref each is on.                                          │
│ refs      List the branches and tags available for a project, marking the current one.               │
│ check     Check a project you're writing, as last committed, before publishing it.                   │
│ clean     Free disk space by removing downloads that no installed application needs.                 │
╰──────────────────────────────────────────────────────────────────────────────────────────────────────╯
```

If you installed from PyPI or source and the `stello` command isn't found afterward, add
uv's bin dir to your PATH and try again (the standalone install script handles this for you):

```bash
uv tool update-shell
```

After `stello` is installed, the first step is to install a project:

```bash
stello install <project> <git_remote_url|local_git_directory> [--ref <branch|tag|commit>]
```

This also sets up every app in the project: its language, packages, and build. That runs code from
the project, so only install projects from people you trust. Add `--no-prepare` to leave the setup
until you first run each app.

The project simply needs a `stello.yaml` file at its root, which describes one or more applications:

```yaml
description: The team's shared models.   # optional
applications:
  - name: model
    description: Forecasts revenue.       # optional
    dir: ./apps/model            # working directory
    runtime: python@3.12         # language and version
    run: python main.py          # start command
    args:
      - name: scenario
        description: Which scenario to run.  # optional
        type: string
        default: base
      - name: verbose
        type: bool
        default: false
  - name: webapp
    dir: ./apps/ui
    runtime: node@22
    build: npm run build         # optional
    run: npm start --
    tools: [pandoc@3]            # optional: other programs the app needs
```

Python apps list their packages in a `pyproject.toml`, and Node apps in a `package.json` with a
committed `package-lock.json`. To use a `requirements.txt`, or a script with inline metadata, add
`dependencies: ./requirements.txt` (or the script's path).

Descriptions are optional at every level and are surfaced by `stello describe`.

Before you publish a project, commit your work and check it:

```bash
stello check
```

This sets up every app from a clean copy, the way your users will get it. It catches problems such as
files you forgot to commit, missing lockfiles, and builds that fail.

From there, you can list apps and run one:

```bash
stello apps
```
```bash
stello run <project>/<application>
```

To pick up updates, as authors push to the underlying project repo, simply run update:

```bash
stello update <project>
```

Tools and downloads add up over time. To remove the ones your installed apps don't need:

```bash
stello clean
```

We recommend starting by installing the `stello` repo itself, which contains two control planes.

### Run Stello Control Planes on Stello

Stello has two control planes:
1. `stello/terminal`, a [Textual](https://textual.textualize.io/) TUI
2. `stello/dashboard`, a [NiceGUI](https://nicegui.io/) web UI

Both browse your projects and list/launch their apps. Both are stello apps, declared in this repo's `stello.yaml` file, so
you can either stick to the super-light CLI, or run one (or both) of the control planes with ease.

The terminal TUI also manages projects with single keys: `u` updates the highlighted project, `i` installs a new one from
a remote URL (with an optional ref), `r` removes the highlighted project, and `f` lists its branches and tags to switch
between them.

```bash
stello install stello https://github.com/nikovacevic/stello.git
stello run stello/terminal
```

<img width="1628" height="822" alt="stello-terminal" src="https://github.com/user-attachments/assets/2674d3ba-f53c-4e6e-a264-622b979e6268" />

```bash
stello run stello/dashboard
```

<img width="1695" height="1109" alt="stello-dashboard" src="https://github.com/user-attachments/assets/f2761cd4-8aae-4241-8358-015d1a8bca9e" />

Enjoy the control planes. But as a reminder, everything the panels do (and more) is available directly on the CLI:

```bash
stello run <project>/<app>         # run an app
stello apps                        # list every app, as <project>/<app>
stello describe <project>/<app>    # describe an app

stello projects                    # list projects and the ref each is on
stello install <name> <git_url>    # install a new project from a git repo
stello describe <project>          # describe a project (or an app: <project>/<app>)
stello update <project>            # fetch and update a project (stays on current ref)
stello remove <project>            # install a new project from a git repo
```

## Development

Run from a source checkout without installing:

```bash
uv run stello --help
```

The `terminal` and `dashboard` apps reuse stello's own library, and each app's uv project
depends on stello via a `../..` path source — so once cloned into `~/.stello/projects/stello`,
they build stello from that clone, not from your dev checkout.

### Building

Build the sdist and wheel with uv — no virtualenv or extra tooling required:

```bash
uv build
```

The version is derived from git tags by `hatch-vcs`, so build from a checkout that has the
tags present (a shallow clone without them resolves to a `0.0.0`-style dev version).

If you'd rather build without uv — for example on an externally-managed machine (PEP 668)
where you can't install into the system Python — do it inside a standard virtual environment.
A `python3 -m venv` already bundles pip, so you only add the `build` frontend:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip build
python3 -m build
```

To cut a release and publish to PyPI, see [`RELEASE.md`](RELEASE.md).

See [`agents/product.md`](agents/product.md) for the product spec and
[`AGENTS.md`](AGENTS.md) for development guidance.
