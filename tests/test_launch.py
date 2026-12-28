import subprocess
import sys

import pytest

from stello.errors import ProgramNotFoundError
from stello.launch import Launch, inherited_env


def test_run_returns_exit_code():
    assert Launch([sys.executable, "-c", "raise SystemExit(3)"]).run() == 3


def test_cwd_and_env_changes_apply(tmp_path, monkeypatch):
    monkeypatch.setenv("KEPT", "yes")
    monkeypatch.setenv("REMOVED", "no")
    code = "import os; print(os.getcwd(), *(os.environ.get(k) for k in ('KEPT', 'ADDED', 'REMOVED')))"
    launch = Launch([sys.executable, "-c", code], tmp_path, {"ADDED": "too", "REMOVED": None})
    out, _ = launch.spawn(stdout=subprocess.PIPE, text=True).communicate(timeout=10)
    assert out.split() == [str(tmp_path.resolve()), "yes", "too", "None"]


def test_replace_process_keeps_the_pid_and_exit_code(tmp_path):
    inner = "import os, sys; print(os.getpid(), os.getcwd(), os.environ['ADDED']); sys.exit(5)"
    outer = f"""
import os, sys
from pathlib import Path
from stello.launch import Launch
print(os.getpid())
Launch([sys.executable, "-c", {inner!r}], Path({str(tmp_path)!r}), {{"ADDED": "yes"}}).replace_process()
"""
    result = subprocess.run([sys.executable, "-c", outer], capture_output=True, text=True, timeout=20)
    before, after, cwd, added = result.stdout.split()
    assert result.returncode == 5
    assert before == after
    assert (cwd, added) == (str(tmp_path.resolve()), "yes")


@pytest.mark.parametrize("start", [Launch.run, Launch.spawn, Launch.replace_process])
def test_missing_program_raises(start):
    with pytest.raises(ProgramNotFoundError, match="no-such-program-xyz"):
        start(Launch(["no-such-program-xyz"]))


def test_standalone_binary_restores_the_users_library_path(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/bundled")
    assert "LD_LIBRARY_PATH" not in inherited_env()
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/theirs")
    assert inherited_env()["LD_LIBRARY_PATH"] == "/theirs"
