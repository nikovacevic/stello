"""Typed models for stello's config and project manifests.

Using pydantic gives schema validation with readable errors, which matters because these
files are often written by hand or by an agent.
"""

from __future__ import annotations

import re
import shlex
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from stello.coerce import to_bool, to_int
from stello.naming import validate_name


class ArgType(str, Enum):
    """The supported declared types for an application argument."""

    STRING = "string"
    INT = "int"
    BOOL = "bool"


class Arg(BaseModel):
    """A declared argument for an application.

    ``default`` is coerced to match ``type`` so downstream argv construction is simple and
    type-consistent.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None
    type: ArgType = ArgType.STRING
    default: Any

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return validate_name(value, kind="argument")

    @model_validator(mode="after")
    def _coerce_default(self) -> "Arg":
        if self.type is ArgType.BOOL:
            self.default = to_bool(self.default)
        elif self.type is ArgType.INT:
            self.default = to_int(self.default)
        else:
            self.default = str(self.default)
        return self


#: Languages an application can be written in. Each has a module in ``stello.runtimes``.
RUNTIMES = ("node", "python")

# No ":" or "/", which keeps mise's own prefixed forms (`npm:prettier`) out of manifests.
_TOOL = re.compile(r"(?P<name>[A-Za-z0-9][\w.-]*)@(?P<version>[A-Za-z0-9][\w.+-]*)")


def _parse_tool(value: str) -> tuple[str, str]:
    match = _TOOL.fullmatch(value)
    if match is None:
        raise ValueError(f"must be written <name>@<version>, such as node@22, got {value!r}")
    return match["name"], match["version"]


def _split_command(value: str | None) -> list[str]:
    try:
        return shlex.split(value or "")
    except ValueError as exc:
        raise ValueError(f"is not a valid command ({exc}): {value!r}") from exc


class Application(BaseModel):
    """A runnable application declared in a project's stello.yaml."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None
    dir: str
    runtime: str
    dependencies: str | None = None
    tools: list[str] = []
    build: str | None = None
    run: str
    args: list[Arg] = []

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        return validate_name(value, kind="application")

    @field_validator("dir", "dependencies")
    @classmethod
    def _safe_relative_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        path = PurePosixPath(value)
        if path.is_absolute():
            raise ValueError(f"must be a relative path, got {value!r}")
        if ".." in path.parts:
            raise ValueError(f"must not contain '..', got {value!r}")
        return value

    @field_validator("runtime")
    @classmethod
    def _supported_runtime(cls, value: str) -> str:
        name, _ = _parse_tool(value)
        if name not in RUNTIMES:
            raise ValueError(f"unsupported runtime {name!r}; stello supports {', '.join(RUNTIMES)}")
        return value

    @field_validator("tools")
    @classmethod
    def _valid_tools(cls, value: list[str]) -> list[str]:
        for tool in value:
            _parse_tool(tool)
        return value

    @field_validator("build", "run")
    @classmethod
    def _valid_command(cls, value: str | None) -> str | None:
        if value is not None and not _split_command(value):
            raise ValueError("must not be empty")
        return value

    @model_validator(mode="after")
    def _unique_tools(self) -> "Application":
        seen = {self.runtime_name}
        for tool in self.tools:
            name, _ = _parse_tool(tool)
            if name in seen:
                raise ValueError(f"tool {name!r} is listed more than once, or is the runtime")
            if name == "uv" and self.runtime_name == "python":
                raise ValueError("Python apps already get uv from stello; remove it from tools")
            seen.add(name)
        return self

    @model_validator(mode="after")
    def _unique_arg_names(self) -> "Application":
        seen: set[str] = set()
        for arg in self.args:
            if arg.name in seen:
                raise ValueError(f"duplicate argument name {arg.name!r}")
            seen.add(arg.name)
        return self

    @property
    def runtime_name(self) -> str:
        return _parse_tool(self.runtime)[0]

    @property
    def run_argv(self) -> list[str]:
        """The start command, split into arguments."""
        return _split_command(self.run)

    @property
    def build_argv(self) -> list[str]:
        """The build command, split into arguments; empty if there is none."""
        return _split_command(self.build)

    def resolved_dir(self, repo_root: Path) -> Path:
        """Absolute path to the application's working directory."""
        return (repo_root / self.dir).resolve()


class Manifest(BaseModel):
    """Contents of a project's ``stello.yaml``."""

    model_config = ConfigDict(extra="forbid")

    description: str | None = None
    applications: list[Application] = []

    @model_validator(mode="after")
    def _unique_application_names(self) -> "Manifest":
        counts: dict[str, int] = {}
        for app in self.applications:
            counts[app.name] = counts.get(app.name, 0) + 1
        duplicates = {name: n for name, n in counts.items() if n > 1}
        if duplicates:
            name, n = next(iter(duplicates.items()))
            raise ValueError(
                f"ambiguous application name: {n} applications share the name {name!r}"
            )
        return self
