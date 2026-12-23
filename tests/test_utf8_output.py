"""Every CLI prints non-ASCII names and paths through a pipe, whatever the console encoding.

The scripts run as subprocesses with piped output and with PYTHONIOENCODING and PYTHONUTF8
removed, so on Windows their streams start in the ANSI code page unless the script switches
them to UTF-8.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from conftest import MODLIST_SCRIPTS, SUB_SCRIPTS, UPDATE_SCRIPTS
from subfixtures import CLEAN_SUB, PREFABS, edit

NAME = "Ünterwasser 日本 ✓"


def _run(script: Path, *args: object, cwd: Path) -> subprocess.CompletedProcess[bytes]:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8", "BAROTRAUMA_DIR")}
    return subprocess.run(
        [sys.executable, "-I", str(script), *[str(a) for a in args]],
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
        check=False,
    )


def _folder(tmp_path: Path) -> Path:
    folder = tmp_path / "日本 folder"
    folder.mkdir()
    return folder


def test_sub_check_and_diff_print_non_ascii(tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    before = folder / "boat 日本.xml"
    after = folder / "after 日本.xml"
    before.write_text(CLEAN_SUB, encoding="utf-8")
    after.write_text(edit(CLEAN_SUB, 'name="Test Sub"', f'name="{NAME}"'), encoding="utf-8")
    (folder / "prefabs.json").write_text(json.dumps(PREFABS), encoding="utf-8")
    sub = SUB_SCRIPTS / "sub.py"

    result = _run(sub, "check", before.name, "--prefabs", "prefabs.json", cwd=folder)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert result.stdout.decode("utf-8").replace("\r\n", "\n").startswith("OK boat 日本.xml ")

    result = _run(sub, "diff", before.name, after.name, cwd=folder)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert f"  ~ Submarine.name: 'Test Sub' -> '{NAME}'" in result.stdout.decode("utf-8").replace("\r\n", "\n")

    result = _run(sub, "check", "missing 日本.xml", "--prefabs", "prefabs.json", cwd=folder)
    assert result.returncode == 2
    assert "missing 日本.xml" in result.stderr.decode("utf-8")


def test_audit_prints_non_ascii(tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    game = folder / "game"
    (game / "Content" / "ContentPackages").mkdir(parents=True)
    (game / "Content" / "ContentPackages" / "Vanilla.xml").write_text(
        '<contentpackage name="Vanilla" gameversion="1.0" />', encoding="utf-8"
    )
    mod = folder / "mod 日本"
    mod.mkdir()
    (mod / "filelist.xml").write_text(f'<contentpackage name="{NAME}" />', encoding="utf-8")
    result = _run(UPDATE_SCRIPTS / "audit.py", game, "--mod", mod, cwd=folder)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert result.stdout.decode("utf-8").replace("\r\n", "\n").startswith(f"# Mod audit report: {NAME}\n")


def test_mod_list_prints_non_ascii(tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    game, data = folder / "game", folder / "data"
    mod = game / "LocalMods" / "mod 日本"
    mod.mkdir(parents=True)
    data.mkdir()
    (mod / "filelist.xml").write_text(f'<contentpackage name="{NAME}" />', encoding="utf-8")
    (game / "config_player.xml").write_text(
        "<config>\n  <contentpackages>\n    <regularpackages />\n  </contentpackages>\n</config>", encoding="utf-8"
    )
    tool = MODLIST_SCRIPTS / "modlist.py"
    folders = ("--game-dir", game, "--data-dir", data, "--state-dir", folder / "状態")

    result = _run(tool, "enable", NAME, *folders, cwd=folder)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert f"add:       [local] {NAME}" in result.stdout.decode("utf-8")

    installed = data / "WorkshopMods" / "Installed" / "123"
    installed.mkdir(parents=True)
    (installed / "filelist.xml").write_text(f'<contentpackage name="{NAME}" />', encoding="utf-8")
    steam = folder / "創意工坊"
    steam.mkdir()
    (steam / "appworkshop_602960.acf").write_text('"AppWorkshop" { "appid" "602960" }', encoding="utf-8")
    result = _run(tool, "update", "123", *folders, "--workshop-dir", steam, cwd=folder)
    assert result.returncode == 1, result.stderr.decode("utf-8", "replace")
    assert f"STOP: {NAME} [123]: " in result.stdout.decode("utf-8")
    result = _run(tool, "update", *folders, "--workshop-dir", steam / "なし", cwd=folder)
    assert result.returncode == 2
    assert "なし" in result.stderr.decode("utf-8")

    result = _run(tool, "restore", *folders, cwd=folder)
    assert result.returncode == 1
    assert "状態" in result.stdout.decode("utf-8")

    result = _run(tool, "status", "--game-dir", folder / "なし", "--data-dir", data, cwd=folder)
    assert result.returncode == 2
    assert "なし" in result.stderr.decode("utf-8")


def test_game_version_prints_non_ascii(tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    game = folder / "game"
    (game / "Content" / "ContentPackages").mkdir(parents=True)
    (game / "Content" / "ContentPackages" / "Vanilla.xml").write_text(
        '<contentpackage name="Vanilla" gameversion="1.0" />', encoding="utf-8"
    )
    (game / "DLC" / "Pack").mkdir(parents=True)
    (game / "DLC" / "Pack" / "filelist.xml").write_text(
        f'<contentpackage name="{NAME}" modversion="2.0" />', encoding="utf-8"
    )
    state = folder / "状態.json"
    result = _run(UPDATE_SCRIPTS / "game_version.py", game, "--state", state, "--save", cwd=folder)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert f"{NAME} 2.0" in result.stdout.decode("utf-8").replace("\r\n", "\n")
    result = _run(UPDATE_SCRIPTS / "game_version.py", game, "--state", folder / "なし.json", cwd=folder)
    assert result.returncode == 2
    assert "なし.json" in result.stderr.decode("utf-8")
