"""`run_moonsharp.ps1`: the exit code is the script's os.exit status, 1 on an error, 2 when a file is missing.

Needs PowerShell 7 (`pwsh`) and MoonSharp.Interpreter.dll: set MOONSHARP_DLL to the DLL, or install Lua For
Barotrauma, whose copy under the game's Workshop folder is used. Without them the tests skip and say why.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest

from conftest import SKILLS

RUNNER = SKILLS / "baro-lua" / "scripts" / "run_moonsharp.ps1"
PWSH = shutil.which("pwsh")


def _find_dll() -> str | None:
    named = os.environ.get("MOONSHARP_DLL")
    if named:
        return named if Path(named).is_file() else None
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidate = Path(local, "Daedalic Entertainment GmbH", "Barotrauma", "WorkshopMods", "Installed",
                         "2559634234", "Windows", "Client", "MoonSharp.Interpreter.dll")
        if candidate.is_file():
            return str(candidate)
    return None


DLL = _find_dll()
needs_pwsh = pytest.mark.skipif(PWSH is None, reason="PowerShell 7 (pwsh) is not installed")
needs_moonsharp = pytest.mark.skipif(
    PWSH is None or DLL is None,
    reason="needs pwsh and MoonSharp.Interpreter.dll: set MOONSHARP_DLL or install Lua For Barotrauma",
)


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PWSH or "pwsh", "-NoProfile", "-NonInteractive", "-File", str(RUNNER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )


def _script(tmp_path: Path, body: str) -> str:
    path = tmp_path / "script.lua"
    path.write_text(body, encoding="utf-8")
    return str(path)


@needs_moonsharp
def test_skeleton_passes() -> None:
    result = _run("-Dll", str(DLL))
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip().endswith("passed, 0 failed")


@needs_moonsharp
@pytest.mark.parametrize(
    ("body", "code"),
    [
        ('print("ok")\n', 0),
        ("os.exit(0)\n", 0),
        ("os.exit(1)\n", 1),
        ("os.exit(3)\n", 3),
        ("os.exit(true)\n", 0),
        ("os.exit(false)\n", 1),
        ("os.exit()\n", 0),
    ],
)
def test_exit_code_is_the_os_exit_status(tmp_path: Path, body: str, code: int) -> None:
    result = _run("-Dll", str(DLL), "-Script", _script(tmp_path, body))
    assert result.returncode == code, result.stdout + result.stderr


@needs_moonsharp
def test_os_exit_inside_pcall_ends_the_run(tmp_path: Path) -> None:
    body = 'print("before")\nlocal ok = pcall(function() os.exit(4) end)\nprint("after")\nos.exit(0)\n'
    result = _run("-Dll", str(DLL), "-Script", _script(tmp_path, body))
    assert result.returncode == 4, result.stdout + result.stderr
    assert result.stdout.split() == ["before"]


@needs_moonsharp
def test_an_error_exits_1(tmp_path: Path) -> None:
    result = _run("-Dll", str(DLL), "-Script", _script(tmp_path, 'print("a")\nerror("boom")\n'))
    assert result.returncode == 1
    assert "MoonSharp error:" in result.stderr and "boom" in result.stderr


@needs_pwsh
def test_missing_script_exits_2(tmp_path: Path) -> None:
    result = _run("-Dll", str(DLL or tmp_path / "x.dll"), "-Script", str(tmp_path / "missing.lua"))
    assert result.returncode == 2
    assert "Test script not found" in result.stderr


@needs_pwsh
def test_missing_dll_exits_2(tmp_path: Path) -> None:
    result = _run("-Dll", str(tmp_path / "missing.dll"), "-Script", _script(tmp_path, 'print("ok")\n'))
    assert result.returncode == 2
    assert "MoonSharp.Interpreter.dll not found" in result.stderr
