"""Each skill folder works alone: copied elsewhere, its scripts run in isolated mode from any folder."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from conftest import SKILLS
from subfixtures import CLEAN_SUB, PREFABS

LUA = shutil.which("lua") or shutil.which("lua5.2")


def _copy(skill: str, tmp_path: Path) -> Path:
    dest = tmp_path / "copied" / skill
    shutil.copytree(SKILLS / skill, dest, ignore=shutil.ignore_patterns("__pycache__"))
    return dest


def _run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "BAROTRAUMA_DIR"}
    return subprocess.run(
        [sys.executable, "-I", str(script), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_sub_edit_runs_alone(tmp_path: Path) -> None:
    skill = _copy("baro-sub-edit", tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert _run(skill / "scripts" / "sub.py", "--help", cwd=elsewhere).returncode == 0
    (elsewhere / "boat.xml").write_text(CLEAN_SUB, encoding="utf-8")
    (elsewhere / "prefabs.json").write_text(json.dumps(PREFABS), encoding="utf-8")
    result = _run(skill / "scripts" / "sub.py", "check", "boat.xml", "--prefabs", "prefabs.json", cwd=elsewhere)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith("OK boat.xml")


def test_update_mod_runs_alone(tmp_path: Path) -> None:
    skill = _copy("baro-update-mod", tmp_path)
    for name in ("audit.py", "game_version.py"):
        result = _run(skill / "scripts" / name, "--help", cwd=tmp_path)
        assert result.returncode == 0, result.stderr


def test_mod_list_runs_alone(tmp_path: Path) -> None:
    skill = _copy("baro-mod-list", tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    assert (
        _run(skill / "scripts" / "modlist.py", "--help", cwd=elsewhere).returncode == 0
    )
    game = elsewhere / "game"
    data = elsewhere / "data"
    state = elsewhere / "state"
    (game / "LocalMods" / "Alpha").mkdir(parents=True)
    data.mkdir()
    (game / "LocalMods" / "Alpha" / "filelist.xml").write_text(
        '<contentpackage name="Alpha" modversion="1.0.0" />', encoding="utf-8"
    )
    (game / "config_player.xml").write_text(
        "<config>\n  <contentpackages>\n    <regularpackages>\n"
        '      <!--Alpha-->\n      <package\n        path="LocalMods/Alpha/filelist.xml" />\n'
        "    </regularpackages>\n  </contentpackages>\n</config>",
        encoding="utf-8",
    )
    result = _run(
        skill / "scripts" / "modlist.py",
        "status",
        "--game-dir",
        str(game),
        "--data-dir",
        str(data),
        "--state-dir",
        str(state),
        cwd=elsewhere,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Alpha" in result.stdout


def test_mod_list_update_runs_alone(tmp_path: Path) -> None:
    """It finds Steam's folder from the game's own place in the library."""
    skill = _copy("baro-mod-list", tmp_path)
    assert (skill / "scripts" / "build_install.ps1").is_file()
    steamapps = tmp_path / "library" / "steamapps"
    game = steamapps / "common" / "Barotrauma"
    installed = tmp_path / "data" / "WorkshopMods" / "Installed" / "123"
    download = steamapps / "workshop" / "content" / "602960" / "123"
    for folder in (game, installed, download):
        folder.mkdir(parents=True)
    (installed / "filelist.xml").write_text(
        '<contentpackage name="Alpha" modversion="1.0" installtime="100" />', encoding="utf-8"
    )
    (download / "filelist.xml").write_text(
        '<contentpackage name="Alpha" modversion="2.0" gameversion="1.0.0.0" />', encoding="utf-8"
    )
    (steamapps / "workshop" / "appworkshop_602960.acf").write_text(
        '"AppWorkshop" { "appid" "602960" "WorkshopItemsInstalled" { "123" { "manifest" "9" } } '
        '"WorkshopItemDetails" { "123" { "latest_manifest" "9" "latest_timeupdated" "200" } } }',
        encoding="utf-8",
    )
    (game / "config_player.xml").write_text(
        "<config><contentpackages><regularpackages /></contentpackages></config>", encoding="utf-8"
    )
    result = _run(
        skill / "scripts" / "modlist.py",
        *("update", "123", "--game-dir", str(game), "--data-dir", str(tmp_path / "data")),
        *("--state-dir", str(tmp_path / "state")),
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Alpha [123]: 1.0 -> 2.0, update ready" in result.stdout


def test_skill_scripts_import_nothing_from_other_skills() -> None:
    names = {p.stem for p in SKILLS.glob("*/scripts/*.py")}
    for path in SKILLS.glob("*/scripts/*.py"):
        own = {p.stem for p in path.parent.glob("*.py")}
        text = path.read_text(encoding="utf-8")
        for other in names - own:
            # Whole module names only: `import subprocess` is not an import of `sub`.
            assert not re.search(rf"^\s*(?:import|from) {re.escape(other)}\b", text, re.MULTILINE), (path, other)


@pytest.mark.skipif(LUA is None, reason="no lua on PATH")
def test_lua_templates_run_alone(tmp_path: Path) -> None:
    skill = _copy("baro-lua", tmp_path)
    result = subprocess.run(
        [str(LUA), str(skill / "templates" / "run_tests.lua")], cwd=tmp_path, capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
