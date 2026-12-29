"""Node apps, with packages installed by npm from a committed lockfile."""

from __future__ import annotations

from pathlib import Path

from stello.errors import DependencyError
from stello.models import Application
from stello.runtimes import Context, PackageInstall

LOCKFILE = "package-lock.json"


class Node:
    extra_tools = ()

    def env(self, ctx: Context) -> dict[str, str | None]:
        return {
            "npm_config_cache": str(ctx.cache / "npm"),
            "npm_config_update_notifier": "false",
        }

    def package_dir(self, app: Application, directory: Path, repo_root: Path) -> Path:
        return (directory / (app.dependencies or LOCKFILE)).resolve().parent

    def advice(self, app: Application, directory: Path, repo_root: Path) -> list[str]:
        return []  # a missing lockfile is already an error

    def install(self, ctx: Context) -> PackageInstall | None:
        declared = ctx.app.dependencies
        lockfile = ctx.directory / (declared or LOCKFILE)
        if lockfile.name != LOCKFILE:
            raise DependencyError(
                f"Application {ctx.app.name!r}: stello can't read Node dependencies from "
                f"{declared}. Only {LOCKFILE} is supported."
            )
        package = lockfile.with_name("package.json")
        if not package.is_file():
            return None
        if not lockfile.is_file():
            raise DependencyError(
                f"Application {ctx.app.name!r} has a package.json but no {LOCKFILE}. Its author "
                f"needs to run `npm install` and commit the {LOCKFILE} it creates."
            )
        return PackageInstall(
            argv=["npm", "ci"],
            cwd=lockfile.parent,
            inputs=[package, lockfile],
            output=lockfile.with_name("node_modules"),
        )

    def warm_up(self, ctx: Context) -> list[str] | None:
        return None

    def command(self, ctx: Context, argv: list[str]) -> list[str]:
        return argv
