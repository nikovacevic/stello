# Stello

Share apps with your team and run them locally, with no infrastructure to deploy.

Put your Python and Node apps in a git repository. Your team installs it with one command, and
stello sets up everything the apps need: the language, packages, and other tools.

> **Early alpha.** It works, but expect rough edges and breaking changes.

**[Get started](#get-started)** · **[Build an app](#build-an-app)** ·
**[How it works](#how-it-works)** · **[Commands](#commands)**

## Get started

You need macOS or Linux, and [git](https://git-scm.com/downloads).

**1. Install stello**

```bash
curl -LsSf https://raw.githubusercontent.com/nikovacevic/stello/main/install.sh | sh
```

Then open a new terminal. ([Other ways to install](#other-ways-to-install))

**2. Install a project**

A project is a git repository containing one or more apps. Try stello's own, which has two:

```bash
stello install stello https://github.com/nikovacevic/stello.git
```

The first install takes longest, because it downloads the tools the apps need.

**3. Run an app**

```bash
stello run stello/terminal
```

This is a control panel for browsing, running, and updating your projects. There's a web version
too: `stello run stello/dashboard`.

<img width="1628" height="822" alt="The terminal control panel" src="https://github.com/user-attachments/assets/2674d3ba-f53c-4e6e-a264-622b979e6268" />

<img width="1695" height="1109" alt="The dashboard control panel" src="https://github.com/user-attachments/assets/f2761cd4-8aae-4241-8358-015d1a8bca9e" />

**Next,** install your team's project the same way, using any name you like and its git URL. Private
repositories work if you can already clone them with git.

> **Only install projects from people you trust.** Installing a project runs code from it, and its
> apps can do anything you can do on your computer.

### Other ways to install

With [uv](https://docs.astral.sh/uv/) or pipx, which is also the way to install on Linux ARM:

```bash
uv tool install stello    # or: pipx install stello
```

The latest unreleased version:

```bash
uv tool install git+https://github.com/nikovacevic/stello.git
```

If the `stello` command isn't found afterward, run `uv tool update-shell` and open a new terminal.

## Build an app

Any command-line, terminal, or web app that runs locally can be a stello app. You add one file,
`stello.yaml`, that says how to run it.

### Your first app

**1. Create a git repository with an app in it**

```bash
mkdir my-tools && cd my-tools && git init
```

Save this as `hello.py`:

```python
import argparse

parser = argparse.ArgumentParser()
parser.add_argument("--name")
parser.add_argument("--loud", action="store_true")
args = parser.parse_args()

greeting = f"Hello, {args.name}!"
print(greeting.upper() if args.loud else greeting)
```

**2. Describe it in `stello.yaml`,** at the root of the repository

```yaml
description: My team's tools.
applications:
  - name: hello
    description: Says hello.
    dir: .
    runtime: python@3.13
    run: python hello.py
    args:
      - name: name
        description: Who to greet.
        default: world
      - name: loud
        type: bool
        default: false
```

**3. Commit and check it**

```bash
git add . && git commit -m "Add hello"
stello check
```

`stello check` sets up every app from a clean copy of your last commit, which is what your users
get. It catches files you forgot to commit, missing lockfiles, and failing builds. It doesn't start
the apps.

**4. Try it as a user would**

```bash
stello install my-tools .
stello run my-tools/hello --set name=Ada --set loud=true    # HELLO, ADA!
```

To try later changes, commit them and run `stello update my-tools`.

**5. Share it.** Push the repository to GitHub or any other git host. Your team runs:

```bash
stello install my-tools <git-url>
```

When you push changes, they get them with `stello update my-tools`.

### Packages

Commit the file that lists your app's packages, and its lockfile, so everyone gets the same versions.

| Your app uses | Commit | Add to `stello.yaml` |
| --- | --- | --- |
| Python with `pyproject.toml` (recommended) | `pyproject.toml` and `uv.lock` | Nothing |
| Python with `requirements.txt` | `requirements.txt` | `dependencies: ./requirements.txt` |
| A Python script with [inline metadata](https://packaging.python.org/en/latest/specifications/inline-script-metadata/) | The script | `dependencies: ./script.py` |
| Node | `package.json` and `package-lock.json` | Nothing |

### `stello.yaml` reference

One file can describe several apps, in different languages:

```yaml
applications:
  - name: model
    dir: ./apps/model
    runtime: python@3.12
    run: python main.py
  - name: webapp
    dir: ./apps/ui
    runtime: node@22
    build: npm run build
    run: npm start --
    tools: [pandoc@3]
```

| Field | Required | What it is |
| --- | --- | --- |
| `name` | Yes | The app's name, unique in the file. |
| `dir` | Yes | The folder the app runs in, relative to the repository root. |
| `runtime` | Yes | `python@<version>` or `node@<version>`. |
| `run` | Yes | The command that starts the app. |
| `description` | No | Shown by `stello describe`. The file can also have one at the top, for the project. |
| `dependencies` | No | The file listing the app's packages, relative to `dir`, if it isn't the standard one. |
| `tools` | No | Other programs the app needs, as `<name>@<version>`, from [this list](https://mise.jdx.dev/registry.html). |
| `build` | No | A command to run after packages are installed. |
| `args` | No | Options users can set. Each has a `name`, a `default`, and optionally a `description` and a `type`: `string` (the default), `int`, or `bool`. |

- **Args become flags.** Stello adds `--name value` to your `run` command for each arg, using the
  default unless the user sets it. A `bool` adds `--name` when true and nothing when false. End an
  `npm start` command with `--`, so npm passes the flags on.
- **`build` and `run` don't use a shell,** so pipes, `&&`, and `$VARIABLES` don't work in them. Put
  those in a script.
- **Versions can be partial.** `node@22` means the newest Node 22 when stello first installs it. Use a
  full version to give everyone the same one.

## How it works

Stello is a small command-line tool that coordinates two others:

- **[git](https://git-scm.com/)** delivers the apps. A project is an ordinary clone of its
  repository, so sharing needs no server or registry beyond your git host.
- **[mise](https://mise.jdx.dev/)** installs the tools: Python, Node, and anything listed in
  `tools`. Stello downloads its own copy and keeps it separate from any mise, Python, or Node you
  already have.

```text
      Author                                      Your git host
  ┌──────────────┐           git push           ┌───────────────┐
  │ stello.yaml  │ ───────────────────────────> │  repository   │
  │ + app code   │                              └───────┬───────┘
  └──────────────┘                                      │
                                                        │ git clone, git fetch
  User's computer                                       │
  ┌─────────────────────────────────────────────────────┼─────────────┐
  │                                                     v             │
  │  ┌──────────────────┐                  ┌───────────────────────┐  │
  │  │      stello      │ ──── git ──────> │ ~/.stello/projects/   │  │
  │  │                  │                  │ app code and builds   │  │
  │  │ install, update: │                  └───────────┬───────────┘  │
  │  │   get and set up │                              │              │
  │  │                  │                              v              │
  │  │ run:             │                  ┌───────────────────────┐  │
  │  │   start the app  │ ───────────────> │      running app      │  │
  │  │                  │                  └───────────────────────┘  │
  │  │                  │                              ^              │
  │  │                  │                              │              │
  │  │                  │                  ┌───────────┴───────────┐  │
  │  │                  │ ──── mise ─────> │ ~/.stello/tools/      │  │
  │  └──────────────────┘                  │ Python, Node, uv, ... │  │
  │                                        └───────────────────────┘  │
  │                                                     ^             │
  └─────────────────────────────────────────────────────┼─────────────┘
                                                        │ downloads
                                                ┌───────┴───────┐
                                                │ tool websites │
                                                └───────────────┘
```

**`stello install`** clones the repository, then sets up each app in its `stello.yaml`:

1. mise installs the app's language and tools.
2. uv (for Python) or npm (for Node) installs its packages.
3. Its `build` command runs, if it has one.

**`stello update`** fetches the latest code and sets up whatever changed. It discards any edits you
made to the project's files under `~/.stello`.

**`stello run`** finishes any setup still needed, then hands over to the app. The app runs directly
on your computer, not in a container or a sandbox.

Everything is kept in `~/.stello`. Set `STELLO_HOME` to use another folder.

| Folder | Contents |
| --- | --- |
| `projects/` | One git clone per project |
| `tools/` | mise and the tools it installed |
| `cache/` | Downloaded packages |
| `bin/`, `lib/` | Stello itself, if you used the install script |

## Commands

| Command | What it does |
| --- | --- |
| `stello install <project> <git-url>` | Install a project and set up its apps |
| `stello apps` | List every app |
| `stello run <project>/<app>` | Run an app. Set its args with `--set name=value` |
| `stello describe <project>[/<app>]` | Show details of a project, or of an app and its args |
| `stello projects` | List projects and the version each is on |
| `stello refs <project>` | List a project's branches and tags |
| `stello update <project>` | Get the latest version. Use `--all` for every project |
| `stello update <project> --ref <ref>` | Switch to a branch, tag, or commit |
| `stello remove <project>` | Delete a project from your computer |
| `stello check` | Check a project you're writing before you share it |
| `stello clean` | Free disk space by removing tools and downloads no app needs |

A project on a branch follows that branch when you update. A project on a tag or commit stays there
until you switch it.

Run `stello <command> --help` for every option.

## Contributing

You need git and [uv](https://docs.astral.sh/uv/). From a clone of this repository:

```bash
uv run stello --help    # run stello from source
uv run pytest           # run the tests
```

See [`AGENTS.md`](https://github.com/nikovacevic/stello/blob/main/AGENTS.md) for the architecture and
conventions, [`agents/product.md`](https://github.com/nikovacevic/stello/blob/main/agents/product.md)
for the product spec, and [`RELEASE.md`](https://github.com/nikovacevic/stello/blob/main/RELEASE.md)
for building and releasing.
