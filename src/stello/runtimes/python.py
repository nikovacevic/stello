"""Python apps. uv installs packages as part of running a command, so there's no install step.

Plain ``uv run`` is used (no ``--frozen``): apps run whether or not they ship a ``uv.lock``.
"""

from __future__ import annotations

from stello.errors import DependencyError
from stello.runtimes import Context, PackageInstall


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

    def install(self, ctx: Context) -> PackageInstall | None:
        return None

    def command(self, ctx: Context, argv: list[str]) -> list[str]:
        return ["uv", "run", *self._packages(ctx), *argv]

    def _packages(self, ctx: Context) -> list[str]:
        """The uv options that select where the app's packages are declared."""
        declared = ctx.app.dependencies
        if declared is None:
            # Search as uv would, but no higher than the project: a pyproject.toml in the
            # user's home directory has nothing to do with this app.
            directory = ctx.directory
            while True:
                if (directory / "pyproject.toml").is_file():
                    return ["--project", str(directory)]
                if directory == ctx.repo_root or directory == directory.parent:
                    return ["--no-project"]
                directory = directory.parent

        path = ctx.directory / declared
        if path.name == "pyproject.toml":
            return ["--project", str(path.parent)]
        if path.suffix in {".txt", ".in", ".py"}:
            # Without --no-project, uv would also build any project in a parent directory.
            return ["--no-project", "--with-requirements", str(path)]
        raise DependencyError(
            f"Application {ctx.app.name!r}: stello can't read Python dependencies from "
            f"{declared}. Use a pyproject.toml, a requirements .txt file, or a script with "
            "inline metadata."
        )
