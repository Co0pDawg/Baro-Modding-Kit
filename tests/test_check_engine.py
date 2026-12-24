"""`check_engine.ps1` and the engine names `run_tests.lua` writes for it.

The checker runs against a small fixture game compiled here with PowerShell's Add-Type. It reads DLLs with
Mono.Cecil, which the game ships: set MONO_CECIL_DLL to a copy, or BAROTRAUMA_DIR to the game folder. Tests
that need Mono.Cecil, PowerShell 7, a Lua 5.2 or later, MoonSharp or the game skip without it and say why.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import SKILLS, find_lua
from test_run_moonsharp import DLL as MOONSHARP
from test_run_moonsharp import PWSH, RUNNER

CHECKER = SKILLS / "baro-lua" / "scripts" / "check_engine.ps1"
TEMPLATE = SKILLS / "baro-lua" / "templates" / "run_tests.lua"

CORE = """
namespace Barotrauma {
    public class Entity {
        public ushort ID;
        protected float speed;
        private int secret;
        internal int Hidden { get; private set; }
        public int Half { get; private set; }
        protected internal void Step() { secret++; }
        private protected void Leap() { }
        private void Hide(int a) { }
        private void Hide(string a) { }
        public void Mixed(int a) { }
        private void Mixed(string a) { }
        private event System.Action Changed;
        private class Memo { }
        internal class Note { }
        void Use() { Changed?.Invoke(); }
    }
    public class Registry<T> { public T Find(string name) => default(T); }
}
"""
GAME = """
[assembly: System.Reflection.AssemblyVersion("1.2.3.4")]
namespace Barotrauma {
    public enum CharacterTeamType { None = 0, Team1 = 1, Team2 = 2, FriendlyNPC = 3 }
    public interface INamed { string Name { get; } }
    public interface IDoctor : INamed { void Heal(); }
    public class Character : Entity {
        public static System.Collections.Generic.List<Character> CharacterList;
        public CharacterTeamType TeamID { get; set; }
        public bool IsDead;
        public event System.Action Died;
        public void Kill(int cause) { Died?.Invoke(); }
        public class Info { public string Job; }
    }
    public class Crew : Registry<Character> { }
}
"""
# Compiles the two sources in the folder given, beside the framework files their base types are in.
# Add-Type gives an assembly a random name, so Mono.Cecil puts the names of the game's files in.
BUILD = """param([string]$Folder)
$ErrorActionPreference = "Stop"
Set-Location $Folder
Add-Type -Path core.cs -OutputAssembly core.tmp.dll -OutputType Library
Add-Type -Path game.cs -OutputAssembly game.tmp.dll -OutputType Library `
    -ReferencedAssemblies ./core.tmp.dll, System.Runtime, System.Collections
Add-Type -Path Mono.Cecil.dll
$core = [Mono.Cecil.AssemblyDefinition]::ReadAssembly("$Folder/core.tmp.dll")
$game = [Mono.Cecil.AssemblyDefinition]::ReadAssembly("$Folder/game.tmp.dll")
$link = $game.MainModule.AssemblyReferences | Where-Object Name -eq $core.Name.Name
$link.Name = $core.Name.Name = "BarotraumaCore"
$game.Name.Name = "Barotrauma"
$core.Write("$Folder/BarotraumaCore.dll")
$game.Write("$Folder/Barotrauma.dll")
Copy-Item "$PSHOME/System.Runtime.dll", "$PSHOME/System.Private.CoreLib.dll" $Folder
"""


def _find_cecil() -> Path | None:
    named = os.environ.get("MONO_CECIL_DLL")
    game = os.environ.get("BAROTRAUMA_DIR")
    path = Path(named) if named else Path(game, "Mono.Cecil.dll") if game else None
    return path if path is not None and path.is_file() else None


CECIL = _find_cecil()
LUA = find_lua()
needs_pwsh = pytest.mark.skipif(
    PWSH is None, reason="PowerShell 7 (pwsh) is not installed"
)
needs_cecil = pytest.mark.skipif(
    PWSH is None or CECIL is None,
    reason="needs pwsh and Mono.Cecil.dll: set MONO_CECIL_DLL, or BAROTRAUMA_DIR to the game folder",
)
needs_lua = pytest.mark.skipif(LUA is None, reason="no Lua 5.2 or later on PATH")
needs_moonsharp = pytest.mark.skipif(
    PWSH is None or MOONSHARP is None,
    reason="needs pwsh and MoonSharp.Interpreter.dll: set MOONSHARP_DLL or install Lua For Barotrauma",
)


def _execute(*command: object) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "BAROTRAUMA_DIR"}
    return subprocess.run(
        [str(part) for part in command],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )


def _pwsh(script: Path, *args: object) -> subprocess.CompletedProcess[str]:
    return _execute(PWSH, "-NoProfile", "-NonInteractive", "-File", script, *args)


def _check(
    members: Path, game: Path, *args: object
) -> subprocess.CompletedProcess[str]:
    return _pwsh(CHECKER, "-Members", members, "-GameDir", game, *args)


def _members(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "members.txt"
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder that looks like the game's, with two small assemblies and Mono.Cecil."""
    folder = tmp_path_factory.mktemp("game")
    (folder / "core.cs").write_text(CORE, encoding="utf-8")
    (folder / "game.cs").write_text(GAME, encoding="utf-8")
    shutil.copy2(str(CECIL), folder / "Mono.Cecil.dll")
    build = folder / "build.ps1"
    build.write_text(BUILD, encoding="utf-8")
    result = _pwsh(build, folder)
    assert result.returncode == 0, result.stdout + result.stderr
    return folder


# The checker


@needs_cecil
def test_every_kind_of_member_is_found(game: Path, tmp_path: Path) -> None:
    found = {
        "Character\tIsDead": "public field System.Boolean",
        "Character\tCharacterList": "List`1<Barotrauma.Character>",
        "Character\tTeamID": "property Barotrauma.CharacterTeamType",
        "Character\tKill": "method System.Void (System.Int32 cause)",
        "Character\tDied": "event System.Action",
        "Character\tInfo": "nested type Barotrauma.Character/Info",
        "Character+Info\tJob": "field System.String",
        "Character\tID": "field System.UInt16",  # its base is in another assembly
        "Character\tToString": "method System.String ()",  # behind a type forwarder
        "Crew\tFind": "method T (System.String name)",  # from a generic base
        "Entity\tspeed": "protected field System.Single",
        "IDoctor\tName": "property System.String",  # from a parent interface
        "CharacterTeamType\tTeam2\t2": "= 2",
    }
    members = _members(tmp_path, *(f"Barotrauma.{line}" for line in found), "")
    result = _check(members, game, "-Verbose")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "game version 1.2.3.4 (Barotrauma.dll)" in result.stdout
    assert f"{len(found)} names checked, 0 missing" in result.stdout
    for line, shown in found.items():
        kind, member, *_ = line.split("\t")
        assert any(
            f"Barotrauma.{kind} {member}" in text and shown in text
            for text in result.stdout.splitlines()
        ), line


@needs_cecil
def test_a_member_that_is_not_public_is_named_and_passes(
    game: Path, tmp_path: Path
) -> None:
    hidden = {
        "speed": "protected",
        "secret": "private",
        "Hidden": "internal",
        "Step": "protected internal",
        "Leap": "private protected",
        "Hide": "private",
        "Changed": "private",
        "Memo": "private",
        "Note": "internal",
    }
    names = [f"Barotrauma.Entity\t{name}" for name in ("ID", "Half", "Mixed", *hidden)]
    result = _check(_members(tmp_path, *names), game)
    assert result.returncode == 0, result.stdout + result.stderr
    assert [x for x in result.stdout.splitlines() if x.startswith("NOT PUBLIC")] == [
        f"NOT PUBLIC Barotrauma.Entity {name}: {how}" for name, how in hidden.items()
    ]


@needs_cecil
def test_each_missing_name_is_listed(game: Path, tmp_path: Path) -> None:
    missing = {
        "Barotrauma.Character\tTeamId": "no such member (close: TeamID",
        "Barotrauma.Character\tActiveUser": "no such member",
        "Barotrauma.Charactr\tTeamID": "no such type (close: Barotrauma.Character",
        "barotrauma.Character\tTeamID": "no such type (close: Barotrauma.Character",
        "Barotrauma.CharacterTeamType\tTeam2\t1": "= 1: the game has 2",
        "Barotrauma.CharacterTeamType\tTeam3\t3": "no such member (close: Team1, Team2",
        "Barotrauma.Character\tIsDead\t1": "= 1: not an enum value",
    }
    members = _members(tmp_path, "Barotrauma.Character\tTeamID", *missing)
    result = _check(members, game)
    assert result.returncode == 1, result.stdout + result.stderr
    lines = [x for x in result.stdout.splitlines() if x.startswith("MISSING ")]
    assert len(lines) == len(missing)
    for line, (name, why) in zip(lines, missing.items()):
        kind, member, *_ = name.split("\t")
        assert line.startswith(f"MISSING {kind} {member}") and why in line
    assert "8 names checked, 7 missing" in result.stdout


@needs_cecil
def test_a_name_that_may_be_in_an_absent_file_is_not_a_result(
    game: Path, tmp_path: Path
) -> None:
    bare = tmp_path / "bare"
    bare.mkdir()
    for name in ("Barotrauma.dll", "Mono.Cecil.dll"):
        shutil.copy2(game / name, bare)
    names = ("Barotrauma.Character\tID", "Barotrauma.Entity\tID")
    result = _check(_members(tmp_path, *names), bare)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "UNCHECKED Barotrauma.Character ID" in result.stdout
    assert "Barotrauma.Entity cannot be read" in result.stdout
    assert "UNCHECKED Barotrauma.Entity ID" in result.stdout
    assert "not in the folder: BarotraumaCore" in result.stdout


@needs_cecil
def test_server_reads_the_server_dll(game: Path, tmp_path: Path) -> None:
    server = tmp_path / "server"
    shutil.copytree(game, server)
    members = _members(tmp_path, "Barotrauma.Character\tTeamID")
    result = _check(members, server, "-Server")
    assert result.returncode == 2
    assert "DedicatedServer.dll not found" in result.stderr
    (server / "Barotrauma.dll").rename(server / "DedicatedServer.dll")
    result = _check(members, server, "-Server")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "(DedicatedServer.dll)" in result.stdout


@needs_pwsh
@pytest.mark.parametrize(
    ("lines", "message"),
    [
        ([], "names nothing to check"),
        (["", "  "], "names nothing to check"),
        (["Barotrauma.Character"], "line 1 is not"),
        (["A.B\tC", "A.B\t"], "line 2 is not"),
        (["A.B\tC\tone"], "line 1 is not"),
        (["A.B\tC\t1\t2"], "line 1 is not"),
        (["A.B C"], "line 1 is not"),
        (["A.B\tC "], "line 1 has a space around a name"),
        ([" A.B\tC"], "line 1 has a space around a name"),
        (["A.B\tC"], "Barotrauma.dll not found"),
    ],
)
def test_what_cannot_be_checked_exits_2(
    tmp_path: Path, lines: list[str], message: str
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _check(_members(tmp_path, *lines), empty)
    assert result.returncode == 2, result.stdout + result.stderr
    assert message in result.stderr


@needs_pwsh
def test_missing_arguments_exit_2(tmp_path: Path) -> None:
    result = _pwsh(CHECKER)
    assert result.returncode == 2 and "-Members" in result.stderr
    result = _pwsh(CHECKER, "-Members", tmp_path / "none.txt", "-GameDir", tmp_path)
    assert result.returncode == 2 and "members file not found" in result.stderr
    result = _pwsh(CHECKER, "-Members", _members(tmp_path, "A.B\tC"))
    assert result.returncode == 2 and "set BAROTRAUMA_DIR" in result.stderr


# run_tests.lua

TEMPLATE_NAMES = [
    "Barotrauma.Character\tCharacterList",
    "Barotrauma.Character\tIsDead",
    "Barotrauma.Character\tTeamID",
    "Barotrauma.CharacterTeamType\tFriendlyNPC\t3",
    "Barotrauma.CharacterTeamType\tNone\t0",
    "Barotrauma.CharacterTeamType\tTeam1\t1",
    "Barotrauma.CharacterTeamType\tTeam2\t2",
]


def _wrapper(tmp_path: Path, before: str) -> Path:
    """A script that runs `before`, then the template: the MoonSharp runner passes no arguments on."""
    path = tmp_path / "wrapper.lua"
    path.write_text(f'{before}\ndofile("{TEMPLATE.as_posix()}")\n', encoding="utf-8")
    return path


@needs_lua
def test_reference_lua_writes_the_engine_names(tmp_path: Path) -> None:
    out = tmp_path / "names.txt"
    result = _execute(LUA, TEMPLATE, "--engine-members", out)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip().endswith("passed, 0 failed")
    assert out.read_text(encoding="utf-8").splitlines() == TEMPLATE_NAMES
    assert (
        "engine members: 7 names; 0 objects made by clr_object without a type"
        in result.stdout
    )


@needs_lua
def test_lua_stubs_without_a_type_are_counted_and_an_empty_list_is_not_written(
    tmp_path: Path,
) -> None:
    text = TEMPLATE.read_text(encoding="utf-8")
    partly = text.replace(' }, "Barotrauma.Character")', " })")
    assert partly != text
    script = tmp_path / "run_tests.lua"
    shutil.copy2(TEMPLATE.with_name("example_mod.lua"), tmp_path)
    out = tmp_path / "names.txt"

    script.write_text(partly, encoding="utf-8")
    result = _execute(LUA, script, "--engine-members", out)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "engine members: 5 names; 9 objects made by clr_object without a type"
        in result.stdout
    )
    assert len(out.read_text(encoding="utf-8").splitlines()) == 5

    # No stub names a type: the list of the run before must not stay behind either.
    plain = partly.replace(
        ' engine_type("Barotrauma.', ' (function(_, t) return t end)("'
    )
    script.write_text(plain, encoding="utf-8")
    result = _execute(LUA, script, "--engine-members", out)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "engine members: 0 names; 9 objects" in result.stdout
    assert "nothing to write" in result.stdout
    assert not out.exists()


@needs_lua
def test_lua_stub_enum_values_must_be_whole_numbers(tmp_path: Path) -> None:
    text = TEMPLATE.read_text(encoding="utf-8")
    broken = text.replace("Team1 = 1", "Team1 = 1.5", 1)
    assert broken != text
    script = tmp_path / "run_tests.lua"
    script.write_text(broken, encoding="utf-8")
    result = _execute(LUA, script)
    assert result.returncode != 0
    assert "CharacterTeamType.Team1 is not a whole number: 1.5" in result.stderr


@needs_moonsharp
def test_moonsharp_writes_the_same_engine_names(tmp_path: Path) -> None:
    out = tmp_path / "names.txt"
    script = _wrapper(
        tmp_path,
        f'arg = {{ [0] = "{TEMPLATE.as_posix()}", "--engine-members", "{out.as_posix()}" }}',
    )
    result = _pwsh(RUNNER, "-Dll", MOONSHARP, "-Script", script)
    assert result.returncode == 0, result.stdout + result.stderr
    assert out.read_text(encoding="utf-8").splitlines() == TEMPLATE_NAMES


@needs_cecil
def test_the_template_names_pass_the_checker(game: Path, tmp_path: Path) -> None:
    result = _check(_members(tmp_path, *TEMPLATE_NAMES), game)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("missing", ["pack", "unpack"])
@pytest.mark.parametrize(
    "interpreter",
    [
        pytest.param("lua", marks=needs_lua),
        pytest.param("moonsharp", marks=needs_moonsharp),
    ],
)
def test_a_lua_without_table_pack_stops_with_exit_2(
    tmp_path: Path, interpreter: str, missing: str
) -> None:
    """What Lua 5.1 does, on any Lua: the functions decide, not _VERSION."""
    script = _wrapper(tmp_path, f"table.{missing} = nil")
    if interpreter == "lua":
        result = _execute(LUA, script)
    else:
        result = _pwsh(RUNNER, "-Dll", MOONSHARP, "-Script", script)
    assert result.returncode == 2, result.stdout + result.stderr
    assert result.stdout == ""
    [line] = result.stderr.splitlines()
    assert "needs Lua 5.2 or later" in line and "full path of a newer lua" in line


@pytest.mark.skipif(
    PWSH is None or not os.environ.get("BAROTRAUMA_DIR"),
    reason="needs pwsh and the installed game: set BAROTRAUMA_DIR",
)
def test_the_installed_game(tmp_path: Path) -> None:
    installed = Path(os.environ["BAROTRAUMA_DIR"])
    result = _check(_members(tmp_path, *TEMPLATE_NAMES), installed)
    assert result.returncode == 0, result.stdout + result.stderr
    members = _members(tmp_path, "Barotrauma.Items.Components.Turret\tActiveUser")
    result = _check(members, installed)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "MISSING Barotrauma.Items.Components.Turret ActiveUser" in result.stdout
