"""How to start a program: the command, plus where and with what environment."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from stello.errors import ProgramNotFoundError


def inherited_env() -> dict[str, str]:
    """This process's environment, as another program should see it.

    The standalone Linux binary points ``LD_LIBRARY_PATH`` at its own bundled libraries, which
    can break the programs it starts. PyInstaller keeps the user's value alongside.
    """
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original is not None:
            env["LD_LIBRARY_PATH"] = original
    return env


@dataclass(frozen=True)
class Launch:
    """Everything needed to start a program.

    ``cwd`` of ``None`` means the caller's working directory. ``env`` holds only changes to
    the inherited environment: a value to set, or ``None`` to remove the variable.
    """

    argv: list[str]
    cwd: Path | None = None
    env: Mapping[str, str | None] = field(default_factory=dict)

    def run(self, **kwargs: Any) -> int:
        """Run to completion, returning the exit code. Stdio is inherited by default."""
        try:
            return subprocess.run(
                self.argv, cwd=self.cwd, env=self._full_env(), check=False, **kwargs
            ).returncode
        except FileNotFoundError as exc:
            raise self._not_found() from exc

    def spawn(self, **kwargs: Any) -> subprocess.Popen:
        """Start without waiting."""
        try:
            return subprocess.Popen(self.argv, cwd=self.cwd, env=self._full_env(), **kwargs)
        except FileNotFoundError as exc:
            raise self._not_found() from exc

    def replace_process(self) -> int:
        """Become this program, so signals and the exit code are its own. Doesn't return.

        Windows has no real equivalent, so there it runs to completion and returns the code.
        """
        if os.name == "nt":  # pragma: no cover
            return self.run()
        sys.stdout.flush()
        sys.stderr.flush()
        if self.cwd is not None:
            os.chdir(self.cwd)
        try:
            os.execvpe(self.argv[0], self.argv, self._full_env())
        except FileNotFoundError as exc:
            raise self._not_found() from exc

    def _full_env(self) -> dict[str, str]:
        merged = {**inherited_env(), **self.env}
        return {name: value for name, value in merged.items() if value is not None}

    def _not_found(self) -> ProgramNotFoundError:
        return ProgramNotFoundError(
            f"Could not start `{self.argv[0]}`: it isn't one of the app's packages or tools, "
            "and it isn't on your PATH."
        )
