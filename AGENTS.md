# AGENTS.md

Guidance for agents working in the `stello` repository. For the product vision and
requirements, read [`agents/product.md`](agents/product.md) first — it is the source of
truth for *what* stello does. This file covers *how* to build it.

## What stello is

Stello is a Python CLI that lets teams publish, share, and run applications **locally** — no
infrastructure to deploy. Apps can be written in Python or Node. It wraps two tools under the hood:

- **`git`** — for fetching and updating the shared repository of applications.
- **`mise`** — for installing the tools each application needs: its language, `uv` for Python
  packages, and programs such as pandoc. Stello downloads mise itself.

The goal: builders build, users use, all locally.

## Architecture

Stello has two levels of nesting: **projects** (git repos stello manages) and, inside
each, **applications** (runnable apps declared in `stello.yaml`).

- **Home directory** — `~/.stello` on macOS and Linux. Stello owns this; the user is
  not expected to edit it by hand. It contains:
  - `projects/<name>/` — one git repo per project, cloned by `stello install`.
  - `tools/` and `cache/` — mise, what it installs, and downloads. Disposable: deleting them
    costs time, never correctness.
  - `lib/` and `bin/` — stello itself, when installed by `install.sh`: a folder per install, and a
    link to the current one. Ship a folder, never a single-file binary, which adds 3 seconds to
    every command on macOS (see `packaging/stello.spec`).
- **No global state** — stello is stateless. There is no active-project pointer and no
  `config.yaml`; every command names the project it acts on (`<project>/<app>`). The
  directory-layout logic lives in `stello.paths` (home dir, `projects/`, `STELLO_HOME`).
- **Project git repo** — cloned from a remote the user supplies (checking out the remote's
  default branch, or `stello install --ref <ref>` to start elsewhere; no particular branch
  name is required). A project tracks a single **ref** — a branch, tag, or commit — held
  as git's own HEAD, so stello keeps no separate record of it:
  - **attached HEAD (a branch)** is *tracked* — a plain `stello update` advances it to
    the remote tip.
  - **detached HEAD (a tag or commit)** is a *pin* — a plain `stello update` still fetches
    but leaves the checkout where it is.

  `stello update <project> --ref <ref>` switches to any branch, tag, or commit; a switched
  branch is attached, a tag/commit is detached. All the ref logic lives in `stello.git`.
- **`stello.yaml`** — MUST exist at the root of every project repo. It lists the
  applications in that project, and may carry an optional top-level `description`. Each
  application has a `name`, an optional `description`, a `dir` (working directory, relative to the
  repo root), a `runtime` (`python@<version>` or `node@<version>`), a `run` command, and
  optionally: `dependencies` (the file listing its packages, if not the language's standard one),
  `tools` (other programs, as `<name>@<version>`), a `build` command, and an `args` list. Each arg
  has a `name`, an optional `description`, a `type` (`string` (default), `int`, or `bool`), and a
  `default`. Descriptions are surfaced by `stello describe`. Application names within a manifest
  must be unique. See `agents/product.md` for the full rules.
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
- **Running an app** — `stello.prepare` gets the app's tools from `stello.mise`, installs packages
  and builds if anything changed, and returns a `Launch` (command, directory, environment). The
  CLI then *becomes* the app, so signals and exit codes are the app's own. Language specifics live
  in `stello.runtimes`; adding a language means adding a module there. `install` and
  `update` call the same code for every app, so a first run is quick. Stamps recording finished
  work live in the clone's `.git/stello/`, as do the locks (`stello.locks`): one held during setup,
  and one each running app holds until it exits, so setup never replaces files under it.
  A third, on `tools/`, is shared by setup and held alone by `stello clean`. Each running app gets `STELLO_APP=<project>/<app>`.

## Commands

Stello is **stateless** — there is no active project. Every command that acts on a project
names it, and applications are addressed as `<project>/<app>`.

| Command | Behavior |
| --- | --- |
| `stello install <project_name> <remote_git_url> [--ref <ref>] [--no-prepare]` | Clone the remote into `~/.stello/projects/<project_name>`, checking out its default branch (or `--ref`), then prepare every app. `--no-prepare` leaves that to the first run. |
| `stello remove <project_name> [--yes]` | Delete an initialized project's local clone. Prompts for confirmation unless `--yes`/`-y`. |
| `stello apps` | List every application across all projects, one per line as `<project>/<app>`; skip projects with a bad manifest, warning about each on stderr. |
| `stello describe <project>` | Print the project's name, description, current ref, and each application's name and description. |
| `stello describe <project>/<app>` | Print the application's name, description, the project's current ref, `dir`, `runtime`, `run` and other set fields, whether it's prepared, and its args (name, description, type, default). |
| `stello run <project>/<app> [--set NAME=VALUE ...]` | Look up `<app>` in `<project>`'s `stello.yaml`, install anything it needs, and start it in its `dir`, with declared-arg defaults overridden by `--set`. A ref without exactly one `/` is an error. |
| `stello projects` | List initialized projects, each annotated with the ref it's on: `<project> [<ref>]`. |
| `stello refs <project_name>` | List the branches and tags available on the project's remote (`git ls-remote`), marking the current one with `*`. |
| `stello update <project_name>` | Fetch, then advance the current ref (a tracked branch to its remote tip; a detached pin stays put). |
| `stello update <project_name> --ref <ref>` | Fetch, then switch the checkout to `<ref>` (a branch, tag, or commit), discarding local drift. |
| `stello update --all` | Fetch and advance the current ref of every initialized project (no `--ref`). |
| `stello check [<path>]` | For authors: set up every app from a clean copy of the last commit, and report problems (exit 1) and warnings. Doesn't start apps. |
| `stello clean` | Remove tools, caches, and old mise versions that no installed app needs. Refuses while any app is running. |

Every form of `update` then prepares the project's apps, like `install`, and takes `--no-prepare`. If any
app can't be prepared, the rest still are, and the command exits non-zero.

The control panels are **ordinary apps, not commands**: run them with `stello run
stello/terminal` and `stello run stello/dashboard` after `stello install`-ing the stello repo.

Keep command semantics aligned with `agents/product.md`; if you change behavior here,
update that file too.

## Tech stack

- **Language / packaging:** Python, managed with **`uv`**. Stello is itself a uv-managed
  project and is distributed so it can be run via uv (e.g. `uvx`). Versioning is tag-driven
  via **`hatch-vcs`** — a `v*` git tag is the single source of truth, so nothing hardcodes a
  version. See [`RELEASE.md`](RELEASE.md) for the release and publish process.
- **CLI framework:** **Typer** — use its type-hint-driven command definitions for the
  `init` / `projects` / `update` / `apps` / `run` commands.
- **Dependencies:** keep stello's own footprint small. The only external
  tool a user must have is `git`. Stello downloads a pinned `mise`, which installs the rest.
  Each application carries its own dependencies, installed at run time. The `terminal` /
  `dashboard` control panels are **ordinary stello apps** under `apps/`, not built-in
  commands — their heavy UI deps (Textual, NiceGUI) live in each app's own project, so
  they never touch the base `stello` install. The `stello` package ships no UI code.
- **Python version:** `requires-python` is floor-only (`>=3.11`) — do **not** add an upper
  cap preemptively; add `<3.X` only reactively if a real incompatibility (e.g. a lagging
  `pydantic-core` wheel) appears on a newer interpreter. `.python-version` pins a stable
  dev/CI default (3.13) for reproducibility, not prohibition. Coverage on newer Pythons
  should come from a **CI matrix across 3.11–3.14**, not from constraining what users run.
  (This governs only the interpreter Stello itself runs on; each application resolves its
  own language version with `runtime`.)

## Conventions

- Invoke external tools as subprocesses; surface their errors clearly rather than swallowing
  them. A user without `git` installed should get an actionable message.
- Only `stello.mise` may call mise. By default mise runs code from config in the project, the
  user's home, and `MISE_*` variables; that module closes each route. Never run apps through it.
- `uv` and `mise` never appear in `stello.yaml`. Authors describe the app; stello picks the tools.
- `requirements.txt` and inline-metadata apps run straight from uv's cache, so deleting that cache breaks
  them offline. `stello.clean` refills it before discarding the old one. Other caches can just go.
- Setup progress goes to stderr, so an app's own stdout stays clean to pipe.
- Never assume the home dir or a project exists — create `~/.stello` (and its
  `projects/` subdir) as needed. Fail gracefully when no project is initialized or when a
  command names a project that doesn't exist.
- Validate that a `projects/<name>` directory is a real git repo before treating it as a
  project (this is exactly what `stello projects` filters on).
- A project repo is only usable if it has a `stello.yaml` at its root — treat a missing
  or malformed `stello.yaml` as a clear, named error, not a crash.
- Don't hardcode paths; derive the config dir from the user's home directory so the
  same logic works on macOS and Linux.
- Prefer plain, scriptable output for `projects` and `apps` so they compose with other
  tools.

## Working in this repo

- Run the tests with `uv run pytest`. `STELLO_LIVE_TESTS=1 uv run pytest tests/test_live.py` also
  runs real apps with real tools; use it after changing `mise.py`, `prepare.py`, or a runtime.
  CI (`.github/workflows/test.yml`) runs both on Linux and macOS for every push.
- The `agents/` directory holds context that grows on an as-needed basis. When you
  learn something durable about the product or design, propose adding it there.
- This is an early-stage project — much is still unbuilt. When a requirement is
  ambiguous or undecided, ask rather than inventing behavior, and keep this file honest
  about what is decided vs. deferred.
