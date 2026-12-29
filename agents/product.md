# Stello

Stello allows teams to publish, share and run applications locally without deploying infrastructure.

## Problem statement

Non-technical staff are agentially coding powerful tools that replace older tools, like spreadsheets. Deploying
and distributing those tools still requires infrastructure knowledge, usually in the form of a slow-moving
platform engineering team. However, many of these new tools do not require infrastructure to run. Running a
local version of a financial model, dashboard, or prototype suffices for many teams.

Stello aims to let teams build, share and use tools -- all locally, without needing to solve infrastructure deployment.

## Requirements

Stello should allow a user to list, update, and run applications written in Python or Node, using `git` to
fetch them and `mise` to install what they need. The user should only have to install `git` and stello.

Stello should allow a user to set up one or more projects. Each project has a name and corresponds to a
local `git` repository within Stello's local directory.

Stello is **stateless**: there is no "active" project and no `config.yaml`. Every command that acts on a
project names it explicitly — applications are addressed as `<project>/<app>` — so the same command always
means the same thing and stello is safe to script. The only state that matters is the project git repositories.
Stello also keeps downloaded tools and caches, which can be deleted at any time.

On Linux and Mac the local directory should be located within the user's home directory. It should
be called `~/.stello`, containing `projects/<name>/` (one git repo per project) plus the disposable `tools/` and
`cache/`. The location can be
overridden by setting the `STELLO_HOME` environment variable, which is useful for testing and for advanced
users who want to relocate the directory.

Within each Stello project (i.e. `git` repository) there MUST be a `stello.yaml` file in the root directory.
It lists the project's applications. Each application has:

- `name` - the name used to run it.
- `dir` - the working directory, relative to the repo root.
- `runtime` - the language and version: `python@<version>` or `node@<version>`.
- `run` - the command that starts the application.
- `dependencies` - optional file listing the application's packages, relative to `dir`, if it isn't the
  language's standard file.
- `tools` - optional list of other programs the application needs. Stello installs them.
- `build` - optional command that builds the application, after its packages are installed.
- `args` - optional list of parameters the application accepts. Each has a `name`, a `type`
  (`string` (default), `int`, or `bool`), and a `default`.

```yaml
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

Authors describe the application and stello picks the tools, so `uv` and `mise` never appear in a manifest.

- `runtime` and `tools` are written `<name>@<version>`, and the version is required. A partial version
  such as `node@22` means the newest matching version when stello first installs it. An exact version
  gives every user the same one.
- `tools` takes names from [mise's registry](https://mise.jdx.dev/registry.html). Mise's prefixed forms,
  such as `npm:prettier`, aren't accepted, because they would put mise's syntax in the manifest.
- `build` and `run` execute in `dir`, with the app's tools and packages available. They are split into
  arguments and executed directly, not through a shell. Pipes, `&&`, and variable expansion don't work;
  put those in a script.
- `args` are appended to `run` as flags (`--name value`, or `--name` for a true bool).
  With `npm start`, the author adds the trailing `--` so npm passes them on.
- `dependencies` must stay inside the project, like `dir`. `run` can be any command, so stello can't
  check it that way. Little is lost: a running app can already do anything the user can.

#### Dependency files

| Language | Standard file | Also accepted |
| --- | --- | --- |
| Python | `pyproject.toml`, in `dir` or the nearest parent directory within the project | A requirements file, or a script with inline metadata (PEP 723) |
| Node | `package-lock.json` | None at first |

- **`pyproject.toml` is the recommended choice for Python,** and docs should lead with it.
  `requirements.txt` is a pip convention rather than a formal standard. It is supported so authors can
  publish an existing app without converting it first.
- **Other files are never detected.** An app with an old `requirements.txt` inside a larger uv project
  should keep using that project's packages. The author must declare the file.
- **No file at all is fine.** An app whose standard file doesn't exist simply has no packages.
- **Lockfiles.** A Node app with a `package.json` must commit `package-lock.json`. Python is more
  permissive.
- **Later:** pnpm is in mise's registry, so supporting `pnpm-lock.yaml` is mostly a matter of running a
  different install command. `pylock.toml`, the standard Python lockfile (PEP 751), could also be added.
  Neither needs a new field.

Application names within a `stello.yaml` must be unique. If two or more applications share a name, Stello
should reject the manifest with an error like "ambiguous application name: {n} applications share the name
{name}" rather than guessing which one to run.

An application's `args` must match the flags its `run` command accepts: Stello appends each declared arg to
the command as a CLI flag (see `stello run`).

Stello should eventually support a developer experience, but today the developer will need to manage the
remote `git` repository manually.

Each Stello project's remote `git` repository should work from a single branch named `main`. In the future `git`
branches and tags should be supported, for things like `beta`, semantic versioning, etc.

## Commands

Stello should support the following commands. There is no active project, so every command that acts on a
project names it (or, for `update`, uses `--all`).

#### `stello install <project_name> <remote_git_url> [--ref <ref>] [--no-prepare]`

Should clone the `git` repo to the local stello directory under the given project name, then prepare every
application in it: install its tools and packages, and build it. Then a user's first `stello run` doesn't have
to wait. `--no-prepare` skips this, leaving it to the first run.

If an application can't be prepared, the project stays installed and the others are still prepared. Stello names
each one that failed and exits with an error. Running it tries again.

Preparing runs code from the project, such as npm install scripts and `build` commands. Installing a project
therefore means trusting its authors, just as running its applications does.

For example, `stello install model git@github.com:my-org/my-model.git` should clone the given `git` project into
`~/.stello/projects/model`, checking out the remote's default branch (or the branch, tag, or commit given by
`--ref`). Project names must be unique: if a project with the given name already exists, install should error
rather than overwrite it. Re-cloning the same remote under a different project name is allowed.

#### `stello remove <project_name>`

Should delete an initialized project's local clone from `~/.stello/projects`. Because this is destructive and
irreversible locally (though the project can be re-installed from its remote), it should confirm before deleting
unless `--yes`/`-y` is passed. Removing a project that isn't initialized is an error.

#### `stello projects`

Should list the names of the initialized projects, which is just the names of the directories within
`~/.stello/projects` which are valid `git` repositories.

#### `stello update <project_name>` / `stello update --all`

Should update the `git` repository for a project to the latest `main`. Project checkouts are treated as
read-only mirrors, so update should `git fetch` and then `git reset --hard origin/main` rather than `git pull`
— this avoids merge conflicts if the local working tree has drifted (e.g. from running applications in place).

`stello update <project_name>` updates that one project; `stello update --all` updates every initialized
project. `stello update` with neither a project name nor `--all` is an error (there is no active project to
default to). Combining `--all` with a project name is also an error.

After updating, it should prepare the project's applications as `stello install` does, including `--no-prepare`.
Updating while an application is running gives a warning, and the control panels ask first. Stello never replaces
the packages or build under a running application: it's set up when it next starts instead.

#### `stello apps`

Should list every application across all initialized projects, one per line as `<project>/<app>` — reading each
project's `stello.yaml` (located in the root of its `git` repository). A project whose manifest is missing or
malformed is skipped rather than aborting the whole listing, with a warning on stderr. If the manifest uses
fields this version of stello doesn't know, the warning suggests upgrading. The output doubles as the set of references
accepted by `stello run`.

#### `stello run <project>/<app> [--set <name>=<value> ...]`

Should read the named project's `stello.yaml`, find the application with the given name, and:

1. Install the application's runtime and tools, if they're missing.
2. Install its packages, if its dependencies have changed.
3. Build it, if it has a `build` command and the project's commit has changed.
4. Start it in its `dir`.

Setup progress goes to stderr, so the application's own output can be piped. The user's own Python, Node, `uv`
and `mise` setups are neither used nor changed.

The application reference is always `<project>/<app>` — there is no active project to omit it against. A
reference without exactly one `/` is an error.

Argument values start from each declared arg's `default` and are overridden by `--set <name>=<value>`. A `--set`
name that doesn't match a declared arg is an error. Values are passed to the script as CLI flags:

- `string` / `int` args are passed as `--<name> <value>`.
- `bool` args are passed as `--<name>` when true, and omitted when false.

For example, given a `model` application in the `demo` project, `stello run demo/model --set scenario=stress
--set verbose=true` runs `python main.py --scenario stress --verbose` with the application's packages available.

Python applications run whether or not they commit a `uv.lock`. Any lockfile or virtualenv churn a run leaves in
the checkout is disposable, since `stello update` discards local changes to tracked files.

#### `stello check [<path>]`

For authors, to run before publishing. Should make a temporary copy of the project as last committed, since that is
all other people get, then check its `stello.yaml` and prepare every application in the copy. `<path>` defaults to
the current directory.

- **Problems** would stop an application working for others, and make the command exit with an error: an invalid
  manifest, a missing lockfile, a failing install or build, or a `run` file that isn't committed or doesn't exist.
- **Warnings** don't: uncommitted changes, a `requirements.txt` or inline metadata that isn't declared, and Python
  packages without exact versions.

It doesn't start applications, because stello can't tell when a server or an interactive app has succeeded. It also
can't catch an application that uses a program on the author's machine without listing it in `tools`.

#### `stello clean`

Should free disk space by removing tools and downloads that no installed application needs, and say how much it
freed. Applications that were ready to run stay ready, even offline. If an application is running, clean refuses
and says which to stop. `stello remove` doesn't remove tools, since other projects may use them; `clean` does.

## Control panels

Stello ships two control-panel UIs — a Textual TUI (`terminal`) and a NiceGUI web dashboard (`dashboard`) —
that browse projects and list/launch their applications. These are **ordinary stello applications, not
built-in commands**: the stello repo is itself a stello project whose `stello.yaml` declares them, so you run
them with `stello run stello/terminal` and `stello run stello/dashboard` after initializing the stello project.
Keeping them as apps keeps the core install light (no Textual/NiceGUI dependency) and demonstrates that stello
runs *any* project's apps, including its own. In the panels, projects are just namespaces to browse — there is
no "open"/active concept.

## Future work

- **Ambient project context (not yet built).** To recover the ergonomics of a default project without
  reintroducing persisted global state, stello may later honor a `STELLO_PROJECT` environment variable (a
  per-shell, explicit, ephemeral context, like `AWS_PROFILE`) and/or let `stello run <app>` omit the project
  when exactly one project is initialized. Neither exists today; `<project>/<app>` is always required.
- **Branches and tags.** Each project's remote works from a single `main` branch today (see below); `beta`,
  semantic versions, etc. are a future concern.

## Dependencies

Users need only `git`. Stello downloads a pinned version of `mise` the first time an application runs, and uses it
to install everything else: languages, `uv`, and the programs applications list under `tools`. It is kept separate
from any `mise` the user has.
