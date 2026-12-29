"""Checking a project before its author publishes it.

The check works on a temporary copy of what's committed, because that is all other people get.
Every app in the copy is prepared for real, which catches most of what works only on the
author's machine. Apps aren't started: stello can't tell when a server, or an app waiting for
input, has succeeded.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from stello import git, prepare, runtimes
from stello.errors import ManifestError, StelloError
from stello.manifest import MANIFEST_FILENAME, load_manifest
from stello.models import Application

# Commands whose first argument is a file to run, and what such files are called.
_INTERPRETERS = {"python", "python3", "node"}
_SCRIPT_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".ts"}


@dataclass
class CheckResult:
    """What an author should know before publishing."""

    ready: list[str] = field(default_factory=list)  # names of the apps with no problems
    problems: list[str] = field(default_factory=list)  # these would stop an app working
    warnings: list[str] = field(default_factory=list)


def check(path: Path, report: Callable[[str], None]) -> CheckResult:
    """Check the project whose repository contains ``path``, as committed at its HEAD."""
    source = git.top_level(path)
    result = CheckResult()

    uncommitted = git.uncommitted(source)
    if uncommitted:
        result.warnings.append(
            f"these uncommitted changes weren't checked, and won't be published: {_some(uncommitted)}."
        )

    with tempfile.TemporaryDirectory(prefix="stello-check-") as tmp:
        copy = Path(tmp).resolve() / "project"
        git.copy_head(source, copy)
        try:
            apps = load_manifest(copy).applications
        except ManifestError as exc:
            if not (copy / MANIFEST_FILENAME).exists() and (source / MANIFEST_FILENAME).exists():
                result.problems.append(f"{MANIFEST_FILENAME} isn't committed.")
            else:
                result.problems.append(_relocate(exc, copy, source))
            return result
        if not apps:
            result.warnings.append(f"{MANIFEST_FILENAME} doesn't list any applications.")

        # Before preparing, which can create files such as uv.lock.
        for app in apps:
            advice = runtimes.get(app.runtime_name).advice(app, app.resolved_dir(copy), copy)
            result.warnings.extend(f"{app.name}: {line}" for line in advice)

        for app in apps:
            report(f"Checking {app.name}...")
            try:
                prepare.prepare(copy, app, report)
            except StelloError as exc:
                result.problems.append(f"{app.name}: {_relocate(exc, copy, source)}")
                continue
            # After preparing, because the build may create the files `run` uses.
            missing = _missing_files(app, copy, source)
            result.problems.extend(f"{app.name}: {line}" for line in missing)
            if not missing:
                result.ready.append(app.name)
    return result


def _missing_files(app: Application, copy: Path, source: Path) -> list[str]:
    """Files named in ``run`` that people who install the project won't have."""
    here, there = app.resolved_dir(source), app.resolved_dir(copy)
    argv = app.run_argv
    problems = []
    for position, word in enumerate(argv):
        if (there / word).exists():
            continue
        if (here / word).is_file():
            problems.append(f"`run` uses {word}, which isn't committed.")
        elif (
            position == 1 and argv[0] in _INTERPRETERS and Path(word).suffix in _SCRIPT_SUFFIXES
        ):
            problems.append(f"`run` uses {word}, which doesn't exist.")
    return problems


def _relocate(error: StelloError, copy: Path, source: Path) -> str:
    """The error's message, naming the author's files rather than the temporary copy."""
    return str(error).replace(str(copy), str(source))


def _some(names: list[str], limit: int = 5) -> str:
    shown = ", ".join(names[:limit])
    return f"{shown}, and {len(names) - limit} more" if len(names) > limit else shown
