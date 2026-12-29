"""Python apps. uv installs packages as part of running a command, so installing them ahead of
time means running a command that does nothing else.

Plain ``uv run`` is used (no ``--frozen``): apps run whether or not they ship a ``uv.lock``.
"""

from __future__ import annotations

import re
from pathlib import Path

from stello.errors import DependencyError
from stello.models import Application
from stello.runtimes import Context, PackageInstall

_DO_NOTHING = ["python", "-c", ""]


class Python:
    extra_tools = ("uv@0.14.0",)

    def env(self, ctx: Context) -> dict[str, str | None]:
        return {
            "UV_PYTHON": str(ctx.runtime_dir / "bin" / "python"),
            "UV_PYTHON_DOWNLOADS": "never",  # the app's Python comes from mise alone
            "UV_CACHE_DIR": str(ctx.cache / "uv"),
            # Set when stello itself runs inside a virtualenv; uv would warn about it.
            "VIRTUAL_ENV": None,
        }

    def package_dir(self, app: Application, directory: Path, repo_root: Path) -> Path:
        return _project_dir(app, directory, repo_root) or directory

    def advice(self, app: Application, directory: Path, repo_root: Path) -> list[str]:
        advice = []
        project = _project_dir(app, directory, repo_root)
        declared = (directory / app.dependencies).resolve() if app.dependencies else None

        if declared is None and project is None and (directory / "requirements.txt").is_file():
            advice.append(
                "requirements.txt isn't used. To install its packages, add "
                "`dependencies: ./requirements.txt`."
            )
        for word in app.run_argv:
            script = (directory / word).resolve()
            if script.suffix == ".py" and script != declared and _has_inline_metadata(script):
                advice.append(
                    f"the packages listed at the top of {word} aren't used. To install them, add "
                    f"`dependencies: {word}`."
                )

        if project is not None:
            if not _is_locked(project, repo_root):
                advice.append(
                    "no uv.lock is committed, so users may get different package versions from "
                    "you. Run `uv lock` and commit the file."
                )
        elif declared is not None and declared.suffix in {".txt", ".in"} and declared.is_file():
            unpinned = _unpinned(declared.read_text())
            if unpinned:
                advice.append(
                    f"{app.dependencies} doesn't give exact versions for {', '.join(unpinned)}, so "
                    "users may get different ones from you. Use `name==version`."
                )
        return advice

    def install(self, ctx: Context) -> PackageInstall | None:
        project = _project_dir(ctx.app, ctx.directory, ctx.repo_root)
        if project is None:
            return None
        return PackageInstall(
            argv=self.command(ctx, _DO_NOTHING),
            cwd=project,
            inputs=None,  # a project can depend on others in the repo, so any file might matter
            output=None,  # .venv, but where it goes depends on uv's settings
        )

    def warm_up(self, ctx: Context) -> list[str] | None:
        # Without a project, packages live in uv's cache, where nothing is ever replaced.
        if ctx.app.dependencies is None or self.install(ctx) is not None:
            return None
        return self.command(ctx, _DO_NOTHING)

    def command(self, ctx: Context, argv: list[str]) -> list[str]:
        return ["uv", "run", *self._packages(ctx), *argv]

    def _packages(self, ctx: Context) -> list[str]:
        """The uv options that select where the app's packages are declared."""
        project = _project_dir(ctx.app, ctx.directory, ctx.repo_root)
        if project is not None:
            return ["--project", str(project)]
        declared = ctx.app.dependencies
        if declared is None:
            return ["--no-project"]
        path = ctx.directory / declared
        if path.suffix in {".txt", ".in", ".py"}:
            # Without --no-project, uv would also build any project in a parent directory.
            return ["--no-project", "--with-requirements", str(path)]
        raise DependencyError(
            f"Application {ctx.app.name!r}: stello can't read Python dependencies from "
            f"{declared}. Use a pyproject.toml, a requirements .txt file, or a script with "
            "inline metadata."
        )


def _project_dir(app: Application, directory: Path, repo_root: Path) -> Path | None:
    """The directory of the pyproject.toml that declares the app's packages, if one does."""
    if app.dependencies is not None:
        path = (directory / app.dependencies).resolve()
        return path.parent if path.name == "pyproject.toml" else None
    # Search as uv would, but no higher than the repo: a pyproject.toml in the user's home
    # directory has nothing to do with this app.
    while True:
        if (directory / "pyproject.toml").is_file():
            return directory
        if directory == repo_root or directory == directory.parent:
            return None
        directory = directory.parent


def _has_inline_metadata(script: Path) -> bool:
    """True if ``script`` lists its packages in a PEP 723 comment."""
    if not script.is_file():
        return False
    text = script.read_text(errors="replace")
    return re.search(r"^# /// script\s*$", text, re.MULTILINE) is not None


def _is_locked(project: Path, repo_root: Path) -> bool:
    """True if there's a uv.lock for ``project``. A uv workspace keeps one at its root."""
    parents = [project, *project.parents]
    return any(
        (directory / "uv.lock").is_file()
        for directory in parents
        if directory.is_relative_to(repo_root)
    )


def _unpinned(requirements: str) -> list[str]:
    """Names of the packages listed without an exact version or URL."""
    names = []
    for line in requirements.splitlines():
        # Drop comments, and conditions such as `; python_version == "3.12"`.
        requirement = re.split(r"(?:^|\s)#|;", line)[0].strip()
        if not requirement or requirement.startswith("-") or re.search(r"==|@|://", requirement):
            continue
        name = re.match(r"[\w.-]+", requirement)
        if name:
            names.append(name.group())
    return names
