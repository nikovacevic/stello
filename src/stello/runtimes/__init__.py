"""What stello needs to know about each language an app can be written in.

A runtime says which tools it needs, how to install an app's packages, and how to wrap a
command so it can use them. Adding a language means adding a module here and its name to
``models.RUNTIMES``; the manifest format doesn't change.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from stello.models import Application


@dataclass(frozen=True)
class Context:
    """The app being prepared, and where its pieces are on disk."""

    app: Application
    repo_root: Path
    directory: Path
    runtime_dir: Path  # where mise installed the app's runtime
    cache: Path  # stello's cache directory


@dataclass(frozen=True)
class PackageInstall:
    """A command that installs an app's packages.

    It is run again when any of ``inputs`` changes, or when ``output`` is missing.
    """

    argv: list[str]
    cwd: Path
    inputs: list[Path]
    output: Path


class Runtime(Protocol):
    #: Tools the runtime needs besides the language itself, as ``name@version``.
    extra_tools: tuple[str, ...]

    def env(self, ctx: Context) -> dict[str, str | None]:
        """Changes to the environment for everything run on the app's behalf."""
        ...

    def install(self, ctx: Context) -> PackageInstall | None:
        """How to install packages, or ``None`` if there are none or ``command`` does it."""
        ...

    def command(self, ctx: Context, argv: list[str]) -> list[str]:
        """``argv``, wrapped if needed so the app's packages are available."""
        ...


def get(name: str) -> Runtime:
    """The runtime called ``name``, which the manifest has already checked is supported."""
    from stello.runtimes.node import Node
    from stello.runtimes.python import Python

    return {"python": Python(), "node": Node()}[name]
