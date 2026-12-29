# Proposal: managed runtimes and dependencies

**Status:** proposed, 2026-12-28. Phases 0 to 3 are built. What they decided is
in `product.md` and `AGENTS.md`; this file remains the plan for the later phases.

## Summary

Stello should run apps written in Python, Node, and later Go, and set up everything they need on the
user's machine without asking the user to do anything.

- **Git delivers the code.** This proposal changes how apps run, not how they arrive.
- **[mise](https://mise.jdx.dev) installs every tool:** languages, uv, and programs such as pandoc.
  Stello downloads mise itself and keeps it separate from the user's own setup.
- **Each language's own package manager installs packages:** uv for Python, npm for Node.
- **Stello describes and launches apps.** Every app is written the same way in `stello.yaml`, and
  neither uv nor mise appears there.

Stello has no users yet, so this replaces the current manifest format outright. There is no migration
path, and `script` goes away.

The promise covers languages, packages, and command-line tools that mise can install. It does not
cover compilers, database drivers, or services such as Postgres.

## Goals

1. A user with only `git` and stello can install a project and run its apps.
2. Two apps can need different versions of the same tool without conflict.
3. Stello never changes the user's own Python, Node, or mise setup, and is not affected by it.
4. An author can find out that an app won't work elsewhere before publishing it.

**Not goals:** sandboxing apps, managing secrets or private-registry sign-ins, replacing git,
running containers, supporting conda projects, or adding Windows support (tracked in `todo.md`).

## What authors write

```yaml
applications:
  - name: model                 # Python, uv project
    dir: ./apps/model
    runtime: python@3.12
    run: python main.py

  - name: report                # Python, requirements.txt, plus a command-line tool
    dir: ./apps/report
    runtime: python@3.12
    dependencies: ./requirements.txt
    tools: [pandoc@3]
    run: streamlit run report.py

  - name: dashboard             # Node, with a build step
    dir: ./apps/dashboard
    runtime: node@22
    build: npm run build
    run: npm start --
    args:
      - name: port
        type: int
        default: 3000
```

| Field | Question it answers | If omitted |
| --- | --- | --- |
| `runtime` | What language and version? | Required |
| `dependencies` | Which file lists the packages? Relative to `dir`. | The language's standard file (below) |
| `tools` | Which other programs does the app need? Stello installs them. | None |
| `build` | What command builds the app, after packages are installed? | No build step |
| `run` | What command starts the app? | Required |

`name`, `description`, `dir`, and `args` are unchanged.

Rules:

- `runtime` and `tools` are written `<name>@<version>`, and the version is required. A partial version
  such as `node@22` means the newest matching version when stello first installs it. An exact version
  gives every user the same one.
- `tools` takes names from [mise's registry](https://mise.jdx.dev/registry.html). Mise's prefixed forms,
  such as `npm:prettier`, aren't accepted, because they would put mise's syntax in the manifest.
- `build` and `run` execute in `dir`, with the app's tools and packages available. They are split into
  arguments and executed directly, not through a shell. Pipes, `&&`, and variable expansion don't work;
  put those in a script.
- `args` are appended to `run` in the same form as today (`--name value`, or `--name` for a true bool).
  With `npm start`, the author adds the trailing `--` so npm passes them on.
- `dependencies` must stay inside the project, like `dir`. `run` can be any command, so stello can't
  check it that way. Little is lost: a running app can already do anything the user can.

### Dependency files

| Language | Standard file | Also accepted |
| --- | --- | --- |
| Python | `pyproject.toml`, in `dir` or the nearest parent directory within the project | A requirements file, or a script with inline metadata (PEP 723) |
| Node | `package-lock.json` | None at first |

- **`pyproject.toml` is the recommended choice for Python,** and docs should lead with it.
  `requirements.txt` is a pip convention rather than a formal standard. It is supported so authors can
  publish an existing app without converting it first.
- **Other files are never detected.** An app with an old `requirements.txt` inside a larger uv project
  should keep using that project's packages. `stello check` points out a requirements file or inline
  metadata that isn't declared.
- **No file at all is fine.** An app whose standard file doesn't exist simply has no packages.
- **Lockfiles.** A Node app with a `package.json` must commit `package-lock.json`. Python is more
  permissive; `stello check` warns when versions aren't pinned.
- **Later:** pnpm is in mise's registry, so supporting `pnpm-lock.yaml` is mostly a matter of running a
  different install command. `pylock.toml`, the standard Python lockfile (PEP 751), could also be added.
  Neither needs a new field.

## How stello runs an app

1. **Get the tools.** Stello asks mise for the app's tools. For Python that is Python and uv; for Node
   it is Node; then anything in `tools`. One command, `mise env --json <tools>`, installs whatever is
   missing and returns the PATH.
2. **Install packages and build,** if anything has changed since last time.
3. **Start the app directly,** with that PATH. Mise is not involved in running it.

| Dependencies | Install packages | Start the app |
| --- | --- | --- |
| `pyproject.toml` | Part of `uv run` | `uv run --project <dir> <run>` |
| Requirements file or inline metadata | Part of `uv run` | `uv run --no-project --with-requirements <file> <run>` |
| `package-lock.json` | `npm ci` | `<run>` |

- For Python, stello points uv at mise's Python with `UV_PYTHON` and sets `UV_PYTHON_DOWNLOADS=never`,
  so there is only one source of Python. If a project's `requires-python` disagrees with `runtime`, uv
  reports the conflict.
- `--no-project` matters: without it, uv also builds the environment of any uv project in a parent
  directory.
- Stello pins the uv version it uses. Authors don't choose it.

### Keeping mise separate

By default, mise reads settings from the user's home directory and from the project, and those can run
code. Testing showed that all of the following are needed:

- **Private directories.** Set `MISE_DATA_DIR`, `MISE_CACHE_DIR`, `MISE_STATE_DIR`, `MISE_CONFIG_DIR`,
  and `MISE_SYSTEM_CONFIG_DIR` to folders in `~/.stello`.
- **A neutral working directory** inside `~/.stello`, never the project.
- **`MISE_CEILING_PATHS=~/.stello`.** Without it, mise still finds and runs a `mise.toml` in the user's
  home directory.
- **No inherited `MISE_*` variables.** Stello removes the user's before setting its own. Otherwise they
  can load the user's config or change which tools are returned.

These rules belong in one function, with tests that use hostile config files.

## Where things live

```text
~/.stello/
  bin/        stello itself (the install script already creates this)
  projects/   one git repo per project
  tools/      mise, and everything it installs
  cache/      mise, uv, and npm downloads
```

`tools/` and `cache/` are disposable: deleting them costs time, never correctness. Stello stays
stateless in the sense that matters, because a command means the same thing whatever is in them.

The record of which apps are prepared lives in each clone's `.git/stello/`, so it disappears with the
project and git ignores it.

- Each stello release pins one mise version, with a checksum for each platform. Stello verifies the
  download before using it.
- Mise is downloaded the first time an app needs it, so installing stello stays quick.
- Mise also leaves a small signature-check cache in `~/Library/Caches` on macOS, which stello doesn't
  control. It is harmless.

## Command changes

| Command | Change |
| --- | --- |
| `install`, `update` | Prepare the project's apps afterwards. `--no-prepare` skips it. |
| `run` | Prepare the app if needed, then start it. |
| `describe` | Show the new fields, and whether the app is prepared. |
| `check [<path>]` | **New.** Validate an author's project before publishing. |
| `clean` | **New.** Delete downloads and tools that no installed app uses. |

**What preparing means.** Get the tools, install the packages, then run `build` if there is one.

**When to prepare again.** Stello records a fingerprint of the tool versions and the dependency file. If
the app has a `build`, the fingerprint also includes that command and the git commit, because a build
can depend on any file. Python projects are also checked again for each commit, since they can depend on
other packages in the repo.

**When preparing fails.** The new code stays in place, stello reports each app that failed, and the
command exits non-zero. Other apps are unaffected. The next `run` tries again.

**When an app is running.** Each running app holds a lock until it exits. If preparing would replace its
packages or build, stello leaves that app until it next starts. A `run` that would do so is refused, and
names the apps to stop first.

**What `clean` does.** It removes tools no installed app declares, old versions of mise, and every cache.
Apps with a `requirements.txt` or inline metadata run from uv's cache, so clean downloads their packages
again before discarding the old cache, and keeps the old one if that fails.

**What `check` does.** It copies the committed files to a temporary directory, validates the manifest,
and prepares every app there. It catches uncommitted files, missing lockfiles, unknown tools, and
failing builds. It doesn't start apps, since stello can't know when a server or an interactive app has
succeeded. It reports a `run` file that isn't committed, but can't tell whether an imported one is
missing. It also can't catch a program that happens to be on the author's machine but isn't declared.

## Code changes for later phases

- **`runtimes/`:** a module for Go.

## Risks

- **Everything depends on mise.** If it breaks or is blocked, no app runs. It is MIT-licensed, pinned to a
  tested version, and called from one module. Replacing it would still be real work, because its
  registry is what makes `tools` possible.
- **Corporate networks.** This is the largest untested risk. Proxies, custom certificates, or blocked
  sites could stop downloads. Errors must name the URL that failed.
- **Download limits.** Mise gets some tools from GitHub, which could limit requests when many people
  share one address. Not tested.
- **Uneven tool quality.** Registry entries come from different sources. Ffmpeg, for example, comes from
  conda packages. Docs should list the tools stello has been tested with.
- **Disk use.** See the measurements below. `clean` matters more than it might seem.
- **Security.** Apps already run with the user's full access. This adds a new moment: npm install scripts
  and `build` commands run during `install` and `update`, before the user chooses to run anything.
  The README says that installing a project means trusting its authors, and `--no-prepare` skips it.
- **Packages that compile.** Some npm packages need a C compiler. Stello should show the original error
  and add a hint.
- **Updating a running app.** `npm ci` deletes `node_modules` first, which can break an app that is
  running. Locks now prevent that, and stop two commands preparing the same app at once. Two gaps remain.
  Updating still changes the app's own source files, so stello warns and the control panels ask first. And
  members of one uv workspace share packages without stello knowing, so they aren't protected from each
  other.

## What has been tested

Tested on 2026-12-28 with mise 2026.12.21 and uv 0.14.0, on an Apple silicon Mac with a fast connection:

- Python apps using a uv project and a `requirements.txt`, with mise's Python and uv
- Node 22 and Node 24 apps side by side, each with `npm ci`, a build step, and `npm start`
- Apps calling pandoc and ffmpeg
- Isolation from hostile config in the home directory, user settings, and project, and from `MISE_*`
  variables
- Looking up installed tools with no network

| | First run from nothing | Disk used |
| --- | --- | --- |
| Python app | 7 seconds | 305 MB |
| Node app | 8 seconds | 443 MB |

Mise itself is a 41 MB download that takes about 187 MB on disk, and is included in both rows. Once
prepared, the Python app started in 0.05 seconds. Ffmpeg takes a further 418 MB.

Phase 1 repeats most of these as `tests/test_live.py`, plus inline metadata. The control panels and the
standalone binary were also tried by hand with Python and Node servers.

For phase 2, `tests/test_live.py` starts every app with the network cut off, straight after `install`.

CI runs `tests/test_live.py` on Linux and macOS, each on Intel and ARM.

**Not tested:** Go and corporate networks.

## Phases

| Phase | Work | Done when |
| --- | --- | --- |
| **0. Groundwork** | Process groups, launch descriptions, warnings for skipped projects | Built |
| **1. New format and mise** | The new manifest for Python and Node, `tools`, and preparing on `run` | A machine with only git and stello runs a Python app, two Node versions, and an app that needs pandoc, on macOS and Linux. Hostile config has no effect. The control panels work in the new format. |
| **2. Preparing early** | Prepare on `install` and `update`, locks, and progress in the control panels | Built |
| **3. Authors and upkeep** | `check` and `clean` | Built |
| **4. Go** | Add the Go module | A Go app runs on a machine without Go, with little change outside its own module |

A corporate network is still untested; the steps are in [todo.md](todo.md). If mise can't be made to
work on one, revisit this design.

## Alternatives considered

- **uv for Python, mise for everything else.** Python users would download less, and Python wouldn't
  depend on mise. But stello would manage two tools in two ways, and Python apps would still need mise
  for `tools`.
- **mise runs the apps too.** Its tasks could even replace `stello.yaml`. But authors would have to learn
  mise, its [task arguments](https://mise.jdx.dev/tasks/task-arguments.html) don't document types such as
  `int`, and running a task means trusting the project's mise config, which can run code.
- **Containers.** They handle system libraries, but add a virtual machine on Mac and Windows, make local
  files and desktop apps harder, and require authors to build and host images. They remain the best
  answer for apps this proposal can't support.
- **Stello installs tools itself.** This avoids relying on mise, but means maintaining downloads,
  checksums, and platform quirks for every tool.
- **Use whatever is on the user's PATH.** Simplest to build, but it moves setup to users, which is the
  problem stello exists to remove.

## Open decisions

1. **Prepare every app on install, or only on first run?** Recommended: every app. It makes failures show
   up early, but costs disk space and time in large projects where people use one or two apps.
2. **Should Node apps without a lockfile be refused?** Recommended: yes. It is far easier to loosen later
   than to tighten.
3. **When should Go be added?** Recommended: once a real app needs it. The same applies to any further
   language.
