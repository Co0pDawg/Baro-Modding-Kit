"""Tests for the baro-mod-list skill: parsing, rewrites, CLI commands, profiles, clean, backups."""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import modfiles
import modlist
import modops
import pytest
from modlistfixtures import ModLab, make_config_xml, make_separators_xml


@pytest.fixture(autouse=True)
def _no_game_dir_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's own BAROTRAUMA_DIR out of every test."""
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)


def _seed_standard(lab: ModLab) -> dict[str, str]:
    """Create a realistic multi-section install with local, workshop, DLC, twins, and unused mods."""
    k_lua = lab.add_workshop("2559634234", "LuaCsForBarotrauma")
    k_sonar = lab.add_local("SonarHotkeys", "Sonar Hotkeys")
    k_turret_ws = lab.add_workshop("3856929854", "Turret Ammo Orders")
    k_turret_loc = lab.add_local(
        "TurretAmmoOrders", "Turret Ammo Orders", workshop_id="3856929854"
    )
    k_light = lab.add_local("PurpleGrowLight", "Purple Grow Light")
    k_rat = lab.add_local(
        "The Plague Rat - H&H Updated", "The Plague Rat - H&H Updated"
    )
    k_dlc = lab.add_dlc("Home & Harbor", "Home & Harbor Expansion")
    k_extra = lab.add_local(
        "UnusedMod",
        "Unused Mod",
        extra_file=("Items/item.xml", b"<Items />"),
    )
    k_name_ws = lab.add_workshop("999000111", "Name Matched Mod")
    k_name_loc = lab.add_local("NameMatchedLocal", "Name-Matched Mod!")
    # Dot-folder and plain file that must be ignored everywhere.
    (lab.local / ".modstore").mkdir()
    (lab.local / "info.txt").write_text("not a mod", encoding="utf-8")

    lab.write_config(
        [
            (k_lua, "LuaCsForBarotrauma"),
            (k_sonar, "Sonar Hotkeys"),
            (k_turret_ws, "Turret Ammo Orders"),
            (k_light, "Purple Grow Light"),
            (k_dlc, "Home & Harbor Expansion"),
            (k_rat, "The Plague Rat - H&H Updated"),
        ]
    )
    lab.write_separators(
        [
            modfiles.Separator(
                id="11111111111111111111111111111111",
                title="Framework & Performance",
                mods=[k_lua],
            ),
            modfiles.Separator(
                id="22222222222222222222222222222222",
                title="Interface & Orders",
                after=k_lua,
                mods=[k_sonar, k_turret_ws],
            ),
            modfiles.Separator(
                id="33333333333333333333333333333333",
                title="Gear & Equipment",
                after=k_turret_ws,
                mods=[k_light],
            ),
            modfiles.Separator(
                id="44444444444444444444444444444444",
                title="DLC & Subs",
                after=k_light,
                mods=[k_dlc, k_rat],
            ),
        ]
    )
    return {
        "lua": k_lua,
        "sonar": k_sonar,
        "turret_ws": k_turret_ws,
        "turret_loc": k_turret_loc,
        "light": k_light,
        "rat": k_rat,
        "dlc": k_dlc,
        "unused": k_extra,
        "name_ws": k_name_ws,
        "name_loc": k_name_loc,
    }


def _run(
    lab: ModLab,
    *args: str,
    running: bool = False,
    writer: object = None,
) -> int:
    return modlist.main(
        [*args, *lab.base_args()],
        is_game_running=lambda: running,
        now_fn=lab.next_time,
        writer=writer,  # type: ignore[arg-type]
    )


# --- Parsing and surgical rewrite tests --------------------------------------


@pytest.mark.parametrize(
    ("bom", "eol", "trailing"),
    [
        (True, "\r\n", False),
        (False, "\n", True),
        (True, "\n", False),
        (False, "\r\n", True),
    ],
)
def test_config_player_roundtrip_preserves_every_byte(
    bom: bool, eol: str, trailing: bool
) -> None:
    pkgs = [
        (
            "LocalMods/The Plague Rat - H&H Updated/filelist.xml",
            "The Plague Rat - H&H Updated",
        ),
        ("DLC/Home & Harbor/filelist.xml", "Home & Harbor Expansion"),
        ("LocalMods/R-278 #Dugang/filelist.xml", "R-278 #Dugang"),
    ]
    raw = make_config_xml(pkgs, bom=bom, eol=eol, trailing_newline=trailing)
    doc = modfiles.parse_config_player_bytes(raw)
    assert [p.key for p in doc.packages] == [k for k, _ in pkgs]
    assert [p.comment for p in doc.packages] == [c for _, c in pkgs]
    rendered = modfiles.render_config_player(doc, doc.packages)
    assert rendered == raw


def test_config_player_rewrite_keeps_outside_bytes_identical() -> None:
    raw = (
        b"\xef\xbb\xbf<config\r\n  weird=\"a&amp;b\"   extra='keep'>\r\n"
        b"  <!-- outside comment stays -->\r\n"
        b"  <contentpackages>\r\n"
        b'    <corepackage path="Content/ContentPackages/Vanilla.xml" />\r\n'
        b"    <regularpackages>\r\n"
        b"      <!--First-->\r\n"
        b"      <package\r\n"
        b'        path="LocalMods/First/filelist.xml" />\r\n'
        b"    </regularpackages>\r\n"
        b"  </contentpackages>\r\n"
        b'  <tail a="1" />\r\n'
        b"</config>"
    )
    doc = modfiles.parse_config_player_bytes(raw)
    new_pkgs = [
        *doc.packages,
        modfiles.PackageEntry("LocalMods/Second & Co/filelist.xml", "Second & Co"),
    ]
    out = modfiles.render_config_player(doc, new_pkgs)
    assert out.startswith(
        b"\xef\xbb\xbf<config\r\n  weird=\"a&amp;b\"   extra='keep'>\r\n"
    )
    assert b"<!-- outside comment stays -->" in out
    assert out.endswith(b'  </contentpackages>\r\n  <tail a="1" />\r\n</config>')
    assert b'path="LocalMods/Second &amp; Co/filelist.xml" />' in out
    assert b"<!--Second & Co-->" in out


def test_config_player_self_closing_regularpackages() -> None:
    raw = make_config_xml([], bom=False, eol="\n", self_closing_if_empty=True)
    doc = modfiles.parse_config_player_bytes(raw)
    assert doc.packages == []
    assert modfiles.render_config_player(doc, []) == raw
    filled = modfiles.render_config_player(
        doc, [modfiles.PackageEntry("LocalMods/A/filelist.xml", "Mod A")]
    )
    reparsed = modfiles.parse_config_player_bytes(filled)
    assert [p.key for p in reparsed.packages] == ["LocalMods/A/filelist.xml"]


@pytest.mark.parametrize(
    ("bom", "eol", "trailing"), [(True, "\r\n", False), (False, "\n", True)]
)
def test_separators_roundtrip_preserves_bytes(
    bom: bool, eol: str, trailing: bool
) -> None:
    seps = [
        modfiles.Separator(
            id="aaaa",
            title="Framework & Performance",
            mods=["LocalMods/A/filelist.xml"],
        ),
        modfiles.Separator(
            id="bbbb",
            title="Subs & Stuff",
            after="LocalMods/A/filelist.xml",
            mods=["LocalMods/The Plague Rat - H&H Updated/filelist.xml"],
        ),
    ]
    raw = make_separators_xml(seps, bom=bom, eol=eol, trailing_newline=trailing)
    doc = modfiles.parse_separators_bytes(raw)
    rendered = modfiles.render_separators(
        doc.separators,
        bom=doc.bom,
        eol=doc.eol,
        trailing_newline=doc.trailing_newline,
    )
    assert rendered == raw


# --- Status, problems, twins, game-running -----------------------------------


def test_status_clean_and_json_and_twins(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    # Add an inactive key in Separators.xml: must be reported as a note, NOT a problem.
    sep_doc = modfiles.load_separators(lab.data)
    assert sep_doc is not None
    sep_doc.separators[0].mods.append("LocalMods/OldDisabled/filelist.xml")
    lab.write_separators(sep_doc.separators)

    code = _run(lab, "status", running=True)
    out = capsys.readouterr().out
    assert code == 0
    assert "Barotrauma is running" in out
    assert "Framework & Performance" in out
    assert "local twin TurretAmmoOrders" in out
    assert "Problems: none" in out
    assert "OldDisabled" in out
    assert ".modstore" not in out
    assert "info.txt" not in out
    assert "paired by name" in out  # NameMatchedLocal -> workshop 999000111

    code_json = _run(lab, "status", "--json", running=False)
    payload = json.loads(capsys.readouterr().out)
    assert code_json == 0
    assert payload["problems"] == []
    assert payload["gameRunning"] is False
    assert len(payload["enabled"]) == 6
    assert any(
        u["folder"] == "NameMatchedLocal"
        and u["workshopTwins"][0]["pairedBy"] == "name"
        for u in payload["unusedLocalMods"]
    )
    assert any(
        e["key"] == keys["turret_ws"] and e["twins"][0]["pairedBy"] == "id"
        for e in payload["enabled"]
    )


def test_status_detects_all_problem_types(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    k_a = lab.add_local("ModA", "Mod A")
    k_b = lab.add_local("ModB", "Mod B")
    k_c = lab.add_local("ModC", "Mod C")
    k_unsec_top = lab.add_local("TopMod", "Top Mod")
    k_unsec_bot = lab.add_local("OrphanMod", "Orphan Mod")
    k_missing = "LocalMods/DoesNotExist/filelist.xml"

    # Unsectioned mod ABOVE first separator is valid; test that first.
    lab.write_config([(k_unsec_top, "Top Mod"), (k_a, "Mod A"), (k_b, "Mod B")])
    lab.write_separators([modfiles.Separator(id="1", title="Sec 1", mods=[k_a, k_b])])
    assert _run(lab, "status") == 0
    capsys.readouterr()

    # Now trigger: missing filelist, non-contiguous section, out-of-order section,
    # unsectioned mod below first separator, and duplicate key.
    lab.write_config(
        [
            (k_a, "Mod A"),
            (k_b, "Mod B"),
            (k_c, "Mod C"),
            (k_unsec_bot, "Orphan Mod"),
            (k_missing, "Missing"),
            (k_a, "Mod A"),
        ]
    )
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="Sec 1", mods=[k_a, k_c]),
            modfiles.Separator(id="2", title="Sec 2", after=k_c, mods=[k_b]),
        ]
    )
    code = _run(lab, "status")
    out = capsys.readouterr().out
    assert code == 1
    assert "missing on disk" in out
    assert "duplicate enabled package" in out
    assert "not contiguous" in out
    assert "out of order" in out
    assert "no section below the first separator" in out


# --- Enable, Disable, Move, Swap ---------------------------------------------


def test_disable_and_reenable_byte_identical_and_after_repointing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    orig_cfg = (lab.game / "config_player.xml").read_bytes()
    orig_sep = (lab.sep_dir / "Separators.xml").read_bytes()

    # Dry run changes nothing.
    assert _run(lab, "disable", "Purple Grow Light") == 0
    assert (lab.game / "config_player.xml").read_bytes() == orig_cfg
    assert (lab.sep_dir / "Separators.xml").read_bytes() == orig_sep
    capsys.readouterr()

    # Apply disable: Gear & Equipment stays (now empty), DLC & Subs's after re-points to turret_ws.
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    sep_after = modfiles.load_separators(lab.data)
    assert sep_after is not None
    assert sep_after.separators[2].title == "Gear & Equipment"
    assert sep_after.separators[2].mods == []
    assert sep_after.separators[3].after == keys["turret_ws"]
    capsys.readouterr()

    # Re-enable into the now-empty section: uses its `after` and restores exact byte identity!
    assert (
        _run(
            lab, "enable", "Purple Grow Light", "--section", "Gear & Equipment", "--yes"
        )
        == 0
    )
    assert (lab.game / "config_player.xml").read_bytes() == orig_cfg
    assert (lab.sep_dir / "Separators.xml").read_bytes() == orig_sep


def test_disable_first_mod_drops_after(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "disable", "LuaCsForBarotrauma", "--yes") == 0
    sep_doc = modfiles.load_separators(lab.data)
    assert sep_doc is not None
    assert sep_doc.separators[0].mods == []
    assert sep_doc.separators[1].after is None


def test_enable_placement_modes_and_refusals(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)

    # Ambiguous local + workshop copy without flag must stop and list both.
    assert _run(lab, "enable", "Name Matched Mod") == 1
    out = capsys.readouterr().out
    assert "--local" in out and "--workshop" in out

    # Enabling a twin whose other copy is already enabled must stop and suggest swap.
    assert _run(lab, "enable", "Turret Ammo Orders", "--local") == 1
    out = capsys.readouterr().out
    assert "swap" in out

    # Default placement: bottom of list, joining last mod's section.
    assert _run(lab, "enable", "UnusedMod", "--yes") == 0
    out = capsys.readouterr().out
    assert "bottom of list" in out
    cfg = modfiles.load_config_player(lab.game)
    assert cfg.packages[-1].key == keys["unused"]
    seps = modfiles.load_separators(lab.data)
    assert seps is not None
    assert seps.separators[-1].mods[-1] == keys["unused"]

    # --before places right before anchor in anchor's section.
    assert (
        _run(
            lab,
            "enable",
            "Name Matched Mod",
            "--workshop",
            "--before",
            "Sonar Hotkeys",
            "--yes",
        )
        == 0
    )
    cfg = modfiles.load_config_player(lab.game)
    idx_ws = [p.key for p in cfg.packages].index(keys["name_ws"])
    idx_sonar = [p.key for p in cfg.packages].index(keys["sonar"])
    assert idx_ws + 1 == idx_sonar


def test_move_and_swap(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)

    # Move Purple Grow Light before Sonar Hotkeys (into Interface & Orders).
    assert (
        _run(lab, "move", "Purple Grow Light", "--before", "Sonar Hotkeys", "--yes")
        == 0
    )
    cfg = modfiles.load_config_player(lab.game)
    order = [p.key for p in cfg.packages]
    assert order.index(keys["light"]) + 1 == order.index(keys["sonar"])
    seps = modfiles.load_separators(lab.data)
    assert seps is not None
    assert keys["light"] in seps.separators[1].mods
    assert keys["light"] not in seps.separators[2].mods
    capsys.readouterr()

    # Self-move is refused.
    assert _run(lab, "move", "Sonar Hotkeys", "--after", "Sonar Hotkeys") == 1
    capsys.readouterr()

    # Swap Turret Ammo Orders (workshop -> local) flips in place and updates `after` refs.
    pos_before = [p.key for p in modfiles.load_config_player(lab.game).packages].index(
        keys["turret_ws"]
    )
    assert _run(lab, "swap", "Turret Ammo Orders", "--yes") == 0
    cfg_after = modfiles.load_config_player(lab.game)
    assert cfg_after.packages[pos_before].key == keys["turret_loc"]
    seps_after = modfiles.load_separators(lab.data)
    assert seps_after is not None
    assert keys["turret_loc"] in seps_after.separators[1].mods
    assert keys["turret_ws"] not in seps_after.separators[1].mods
    assert seps_after.separators[2].after == keys["turret_loc"]
    capsys.readouterr()

    # Explicit --to local when already local is refused.
    assert _run(lab, "swap", "Turret Ammo Orders", "--to", "local") == 1
    assert "already using the local copy" in capsys.readouterr().out

    # Swap back with --to workshop.
    assert _run(lab, "swap", "Turret Ammo Orders", "--to", "workshop", "--yes") == 0
    assert (
        modfiles.load_config_player(lab.game).packages[pos_before].key
        == keys["turret_ws"]
    )


def test_edits_refused_when_separators_broken_except_profile_and_restore(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    # Save a clean profile and a clean backup via a real edit first.
    assert _run(lab, "profile", "save", "good-state", "--yes") == 0
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    assert (
        _run(
            lab, "enable", "Purple Grow Light", "--section", "Gear & Equipment", "--yes"
        )
        == 0
    )
    capsys.readouterr()

    # Corrupt separator order: swap section 0 and 1 keys.
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="First", mods=[keys["sonar"]]),
            modfiles.Separator(
                id="2", title="Second", after=keys["sonar"], mods=[keys["lua"]]
            ),
        ]
    )
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 1
    assert "repair first" in capsys.readouterr().out

    # profile apply IS exempt and repairs both files.
    assert _run(lab, "profile", "apply", "good-state", "--yes") == 0
    assert _run(lab, "status") == 0
    # Make one clean edit so the newest backup holds a clean state, then corrupt and restore latest.
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    capsys.readouterr()

    lab.write_separators(
        [modfiles.Separator(id="1", title="Broken", mods=[keys["rat"], keys["lua"]])]
    )
    assert _run(lab, "restore", "--yes") == 0
    assert _run(lab, "status") == 0


def test_missing_separators_file_is_allowed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    (lab.sep_dir / "Separators.xml").unlink()

    assert _run(lab, "status") == 0
    assert "Separators.xml not found" in capsys.readouterr().out

    # --section is refused when Separators.xml is missing.
    assert _run(lab, "enable", "UnusedMod", "--section", "Gear & Equipment") == 1
    capsys.readouterr()

    # Plain enable/disable change only config_player.xml and say so.
    assert _run(lab, "enable", "UnusedMod", "--yes") == 0
    out = capsys.readouterr().out
    assert "only config_player.xml" in out
    assert not (lab.sep_dir / "Separators.xml").exists()
    assert keys["unused"] in [
        p.key for p in modfiles.load_config_player(lab.game).packages
    ]


# --- Profiles -----------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "   ",
        "../escape",
        "a/b",
        "a\\b",
        "foo.json",
        " lead",
        "trail ",
        "CON",
        "nul",
    ],
)
def test_profile_name_validation_rejects_bad_names(bad_name: str) -> None:
    with pytest.raises(modfiles.ModListError):
        modfiles.validate_profile_name(bad_name)


def test_profile_save_list_show_apply_and_missing_filelist_stop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)

    # Dry run does not write profile.
    assert _run(lab, "profile", "save", "Campaign 1_main") == 0
    assert not (lab.state / "profiles" / "Campaign 1_main.json").exists()
    capsys.readouterr()

    assert _run(lab, "profile", "save", "Campaign 1_main", "--yes") == 0
    assert _run(lab, "profile", "list") == 0
    assert "Campaign 1_main" in capsys.readouterr().out

    assert _run(lab, "profile", "show", "Campaign 1_main") == 0
    assert "Purple Grow Light" in capsys.readouterr().out

    # Delete PurpleGrowLight's filelist.xml -> profile apply must stop.
    (lab.local / "PurpleGrowLight" / "filelist.xml").unlink()
    assert _run(lab, "profile", "apply", "Campaign 1_main", "--yes") == 1
    assert "missing on disk" in capsys.readouterr().out


# --- Backups, rotation, rollback, game-running -------------------------------


def test_backup_rotation_keeps_newest_20(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    cfg_path = lab.game / "config_player.xml"
    sep_path = lab.sep_dir / "Separators.xml"

    created: list[str] = []
    for i in range(24):
        bdir = modops.create_backup(
            lab.state, cfg_path, sep_path, reason=f"step {i}", now=lab.next_time()
        )
        created.append(bdir.name)

    backups = modops.list_backups(lab.state)
    assert len(backups) == 20
    assert [b.timestamp for b in backups] == list(reversed(created[-20:]))

    assert _run(lab, "backups", "list") == 0
    out = capsys.readouterr().out
    assert created[-1] in out
    assert created[0] not in out


def test_rollback_when_second_write_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    orig_cfg = (lab.game / "config_player.xml").read_bytes()
    orig_sep = (lab.sep_dir / "Separators.xml").read_bytes()

    calls: list[Path] = []

    def fail_on_second(path: Path, data: bytes) -> None:
        calls.append(path)
        if len(calls) == 2:
            raise OSError("simulated disk full on Separators.xml")
        modops.write_bytes_atomic(path, data)

    code = _run(lab, "disable", "Purple Grow Light", "--yes", writer=fail_on_second)
    err = capsys.readouterr().err
    assert code == 1
    assert "rolled back" in err
    assert (lab.game / "config_player.xml").read_bytes() == orig_cfg
    assert (lab.sep_dir / "Separators.xml").read_bytes() == orig_sep


def test_game_running_blocks_writes_not_reads(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    orig_cfg = (lab.game / "config_player.xml").read_bytes()

    # Reads succeed while running.
    assert _run(lab, "status", running=True) == 0
    assert _run(lab, "clean", running=True) == 0
    assert _run(lab, "profile", "list", running=True) == 0
    assert _run(lab, "backups", "list", running=True) == 0
    capsys.readouterr()

    # Writes with --yes are refused while running.
    for cmd in (
        ("disable", "Purple Grow Light", "--yes"),
        ("enable", "UnusedMod", "--yes"),
        ("move", "Purple Grow Light", "--before", "Sonar Hotkeys", "--yes"),
        ("swap", "Turret Ammo Orders", "--yes"),
        ("profile", "save", "snap", "--yes"),
        ("clean", "--remove", "UnusedMod", "--yes"),
    ):
        assert _run(lab, *cmd, running=True) == 1, cmd
        out = capsys.readouterr().out
        assert "Barotrauma is running" in out
    assert (lab.game / "config_player.xml").read_bytes() == orig_cfg
    assert (lab.local / "UnusedMod").is_dir()


def test_game_running_fails_closed_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> object:
        raise OSError("tasklist missing")

    monkeypatch.setattr(modlist.subprocess, "run", boom)
    assert modlist.game_running() is True


# --- Clean (move, junction unlink, refusals) ---------------------------------


def test_clean_list_move_and_refusals(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)

    # Save a profile that uses UnusedMod (temporarily enable it, save, disable it).
    assert _run(lab, "enable", "UnusedMod", "--yes") == 0
    assert _run(lab, "profile", "save", "uses-unused", "--yes") == 0
    assert _run(lab, "disable", "UnusedMod", "--yes") == 0
    capsys.readouterr()

    # clean list excludes UnusedMod (held by profile) and shows TurretAmmoOrders + NameMatchedLocal.
    assert _run(lab, "clean") == 0
    out = capsys.readouterr().out
    offered, held = out.split("Held by saved profiles")
    assert "TurretAmmoOrders" in offered
    assert "NameMatchedLocal" in offered
    assert "UnusedMod" not in offered
    assert "- UnusedMod: used by uses-unused" in held

    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "used by saved profile(s) uses-unused" in capsys.readouterr().out
    assert (lab.local / "UnusedMod" / "filelist.xml").is_file()

    # Dry run does not move anything.
    assert _run(lab, "clean", "--remove", "UnusedMod", "--even-if-in-profile") == 0
    assert (lab.local / "UnusedMod").is_dir()
    capsys.readouterr()

    # --even-if-in-profile --yes moves UnusedMod into <stateDir>/removed/<ts>/UnusedMod.
    assert (
        _run(lab, "clean", "--remove", "UnusedMod", "--even-if-in-profile", "--yes")
        == 0
    )
    assert not (lab.local / "UnusedMod").exists()
    removed_batches = list((lab.state / "removed").iterdir())
    assert len(removed_batches) == 1
    assert (
        removed_batches[0] / "UnusedMod" / "Items" / "item.xml"
    ).read_bytes() == b"<Items />"


@pytest.mark.parametrize(
    ("folders", "reason"),
    [
        (["PurpleGrowLight"], "currently enabled in config_player.xml"),
        (["Home & Harbor"], "not found in"),
        ([".modstore"], "dot-folders are ignored"),
        (["../Barotrauma"], "must be a direct child folder name"),
        ([".."], "must be a direct child folder name"),
        (["info.txt"], "not a folder"),
        (["UnusedMod", "UnusedMod"], "listed more than once"),
        (["UnusedMod", "PurpleGrowLight"], "currently enabled in config_player.xml"),
    ],
)
def test_clean_refusals_give_the_reason_and_move_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    folders: list[str],
    reason: str,
) -> None:
    """No profile is saved here, so the profile refusal cannot stand in for another."""
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = sorted(p.relative_to(lab.game) for p in lab.game.rglob("*"))
    assert _run(lab, "clean", "--remove", *folders, "--yes") == 1
    stops = [ln for ln in capsys.readouterr().out.splitlines() if "STOP:" in ln]
    assert len(stops) == 1
    assert reason in stops[0]
    assert sorted(p.relative_to(lab.game) for p in lab.game.rglob("*")) == before
    assert not (lab.state / "removed").exists()


def test_clean_without_a_local_mods_folder_stops(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    shutil.rmtree(lab.local)
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "LocalMods folder does not exist" in capsys.readouterr().out


@pytest.mark.skipif(os.name == "nt", reason="symlinks need rights on Windows")
def test_clean_refuses_a_symlink_to_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    (lab.local / "note").symlink_to(lab.local / "info.txt")
    assert _run(lab, "clean", "--remove", "note", "--yes") == 1
    assert "points to a file, not a folder" in capsys.readouterr().out
    assert (lab.local / "note").is_symlink()


@pytest.mark.skipif(os.name != "nt", reason="Windows directory junction test")
def test_clean_unlinks_windows_junction_leaving_target_intact(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    git_checkout = tmp_path / "git-repo" / "LinkedMod"
    git_checkout.mkdir(parents=True)
    (git_checkout / "filelist.xml").write_text(
        '<contentpackage name="Linked Mod" modversion="1.0.0" />', encoding="utf-8"
    )
    marker = git_checkout / "important.lua"
    marker.write_text("-- do not delete", encoding="utf-8")

    junc = lab.local / "LinkedMod"
    mk = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junc), str(git_checkout)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert mk.returncode == 0, mk.stdout + mk.stderr
    assert modfiles.is_junction(junc)

    assert _run(lab, "clean") == 0
    out = capsys.readouterr().out
    assert "LinkedMod" in out and "junction ->" in out

    assert _run(lab, "clean", "--remove", "LinkedMod", "--yes") == 0
    assert not os.path.lexists(junc)
    assert marker.read_text(encoding="utf-8") == "-- do not delete"
    batches = list((lab.state / "removed").iterdir())
    record = batches[0] / "LinkedMod" / "link-target.txt"
    assert record.is_file()
    assert str(git_checkout) in record.read_text(encoding="utf-8")


# --- Config file resolution --------------------------------------------------


def test_config_file_loading_and_missing_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing.json"
    code = modlist.main(
        ["status", "--config", str(missing)], is_game_running=lambda: False
    )
    assert code == 2
    assert str(missing) in capsys.readouterr().err

    lab = ModLab(tmp_path)
    _seed_standard(lab)
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "gameDir": str(lab.game),
                "dataDir": str(lab.data),
                "stateDir": str(lab.state),
            }
        ),
        encoding="utf-8",
    )
    assert (
        modlist.main(
            ["status", "--config", str(cfg_file)], is_game_running=lambda: False
        )
        == 0
    )


def test_python310_compatibility_no_path_is_junction() -> None:
    import ast

    scripts_dir = Path(modlist.__file__).resolve().parent
    for py_file in scripts_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "is_junction"
            ):
                assert (
                    isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "modfiles"
                ), f"Path.is_junction() is Python 3.12+ only: {py_file}:{node.lineno}"


# --- Byte-level helpers, unknown content, section rules ----------------------


def _files(lab: ModLab) -> tuple[bytes, bytes]:
    return (
        (lab.game / "config_player.xml").read_bytes(),
        (lab.sep_dir / "Separators.xml").read_bytes(),
    )


def _order(lab: ModLab) -> list[str]:
    return [p.key for p in modfiles.load_config_player(lab.game).packages]


def _sections(lab: ModLab) -> list[modfiles.Separator]:
    doc = modfiles.load_separators(lab.data)
    assert doc is not None
    return doc.separators


def test_separators_empty_list_is_self_closed() -> None:
    raw = b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?>\r\n<ModListSeparators />'
    doc = modfiles.parse_separators_bytes(raw)
    assert doc.separators == []
    assert modfiles.render_separators([], bom=True, eol="\r\n") == raw


@pytest.mark.parametrize(
    ("name", "old", "new", "shown"),
    [
        (
            "config_player.xml",
            "</regularpackages>",
            "<other /></regularpackages>",
            "<other",
        ),
        ("config_player.xml", "Light/filelist.xml", 'Light/filelist.xml" on="0', "on="),
        ("config_player.xml", "<regularpackages>", '<regularpackages v="2">', 'v="2"'),
        ("config_player.xml", "<!--Sonar", "<!--my note--><!--Sonar", "my note"),
        (
            "config_player.xml",
            "</regularpackages>",
            "<!--end--></regularpackages>",
            "end",
        ),
        ("Separators.xml", "<ModListSeparators>", '<ModListSeparators v="2">', "'v'"),
        (
            "Separators.xml",
            ' title="Framework',
            ' color="red" title="Framework',
            "color",
        ),
        ("Separators.xml", "</Separator>", "<Folder /></Separator>", "<Folder>"),
        ("Separators.xml", "</ModListSeparators>", "<X /></ModListSeparators>", "<X>"),
        ("Separators.xml", "<Mod key=", '<Mod pinned="1" key=', "pinned"),
        ("Separators.xml", "</Separator>", "<!--mine--></Separator>", "mine"),
        (
            "Separators.xml",
            "<ModListSeparators>",
            "<!--top--><ModListSeparators>",
            "top",
        ),
        ("Separators.xml", "</Separator>", "stray text</Separator>", "stray text"),
    ],
)
def test_content_a_rewrite_would_drop_stops_every_edit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    old: str,
    new: str,
    shown: str,
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "profile", "save", "main", "--yes") == 0
    path = (lab.game if name == "config_player.xml" else lab.sep_dir) / name
    text = path.read_bytes().decode("utf-8")
    assert old in text
    path.write_bytes(text.replace(old, new, 1).encode("utf-8"))
    before = _files(lab)
    capsys.readouterr()

    assert _run(lab, "status") == 1
    (problem,) = [ln for ln in capsys.readouterr().out.splitlines() if "PROBLEM" in ln]
    assert name in problem
    assert shown in problem
    for command in (
        ("disable", "PurpleGrowLight"),
        ("enable", "UnusedMod"),
        ("move", "SonarHotkeys", "--after", "PurpleGrowLight"),
        ("swap", "Turret Ammo Orders"),
        ("profile", "apply", "main"),
        ("profile", "save", "again"),
    ):
        assert _run(lab, *command, "--yes") == 1, command
        assert shown in capsys.readouterr().out, command
    assert _files(lab) == before


def test_restore_brings_back_unknown_content_untouched(tmp_path: Path) -> None:
    """A restore copies whole files, so nothing in them can be lost."""
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "disable", "PurpleGrowLight", "--yes") == 0
    path = lab.sep_dir / "Separators.xml"
    path.write_bytes(path.read_bytes().replace(b"<Mod key", b'<Mod new="1" key', 1))
    newer = _files(lab)
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) != newer
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) == newer


def test_separator_problem_messages_by_kind() -> None:
    a, b, c = (f"LocalMods/{n}/filelist.xml" for n in "ABC")
    packages = [modfiles.PackageEntry(k, k[10]) for k in (a, b, c)]

    def problems(*mods: list[str]) -> list[str]:
        seps = [
            modfiles.Separator(id=str(i), title=f"S{i}", mods=m)
            for i, m in enumerate(mods)
        ]
        return modfiles.check_separators(packages, seps).problems

    assert problems([a], [b, c]) == []
    assert problems([b, c]) == []  # A sits above the first separator
    assert problems([a], [b, "LocalMods/Off/filelist.xml", c]) == []
    assert ["duplicate key" in p for p in problems([a], [b, c, b])].count(True) == 1
    (orphan,) = problems([a], [b])
    assert "no section" in orphan
    assert c in orphan
    (swapped,) = problems([a], [c, b])
    assert "out of order" in swapped
    assert any("not contiguous" in p for p in problems([a, c], [b]))


def test_emptying_first_section_below_unsectioned_mod_keeps_list_valid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    top, a, b = (lab.add_local(n, n) for n in ("Top", "ModA", "ModB"))
    lab.write_config([(top, "Top"), (a, "ModA"), (b, "ModB")])
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="Sec 1", after=top, mods=[a]),
            modfiles.Separator(id="2", title="Sec 2", after=a, mods=[b]),
        ]
    )
    before = _files(lab)
    assert _run(lab, "disable", "ModA", "--yes") == 0
    assert [s.after for s in _sections(lab)] == [top, top]
    assert _run(lab, "status") == 0
    assert _run(lab, "enable", "ModA", "--section", "Sec 1", "--yes") == 0
    assert _files(lab) == before
    assert _run(lab, "move", "ModA", "--section", "Sec 1", "--yes") == 0
    assert _files(lab) == before
    capsys.readouterr()


def test_move_into_the_empty_section_right_below(tmp_path: Path) -> None:
    """The empty section's `after` names the very mod that moves into it."""
    lab = ModLab(tmp_path)
    top, a, b = (lab.add_local(n, n) for n in ("Top", "ModA", "ModB"))
    lab.write_config([(top, "Top"), (a, "ModA"), (b, "ModB")])
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="Sec 1", after=top, mods=[a]),
            modfiles.Separator(id="2", title="Sec 2", after=a),
            modfiles.Separator(id="3", title="Sec 3", after=a, mods=[b]),
        ]
    )
    assert _run(lab, "move", "ModA", "--section", "Sec 2", "--yes") == 0
    assert _order(lab) == [top, a, b]
    assert [s.mods for s in _sections(lab)] == [[], [a], [b]]
    assert [s.after for s in _sections(lab)] == [top, top, a]


@pytest.mark.parametrize("selector", ["999000111", "NameMatchedLocal"])
def test_enable_stops_when_both_copies_exist_whatever_the_selector(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], selector: str
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    assert _run(lab, "enable", selector) == 1
    out = capsys.readouterr().out
    assert keys["name_ws"] in out
    assert keys["name_loc"] in out
    assert "--local" in out
    # The full key names one copy, so it needs no flag.
    assert _run(lab, "enable", keys["name_loc"]) == 0


def test_enable_without_flag_points_at_swap_when_twin_is_enabled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    for selector in ("Turret Ammo Orders", "TurretAmmoOrders", "3856929854"):
        assert _run(lab, "enable", selector) == 1
        out = capsys.readouterr().out
        assert "already enabled" in out
        assert "swap" in out


def test_workshop_mod_enabled_under_another_path_is_not_enabled_twice(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    lab.add_workshop("123", "Shared Mod")
    lab.add_local("SharedMod", "Shared Mod", workshop_id="123")
    other = "/elsewhere/WorkshopMods/Installed/123/filelist.xml"
    lab.write_config([(other, "Shared Mod")])
    lab.write_separators([modfiles.Separator(id="1", title="All", mods=[other])])
    assert _run(lab, "enable", "Shared Mod", "--workshop") == 1
    assert "already enabled" in capsys.readouterr().out
    assert _run(lab, "enable", "Shared Mod", "--local") == 1
    assert "swap" in capsys.readouterr().out


def test_enable_after_and_section_placement(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    assert _run(lab, "enable", "UnusedMod", "--after", "Sonar Hotkeys", "--yes") == 0
    assert _order(lab)[1:3] == [keys["sonar"], keys["unused"]]
    assert _sections(lab)[1].mods == [
        keys["sonar"],
        keys["unused"],
        keys["turret_ws"],
    ]
    # The end of a filled section: the next section's `after` follows the new last mod.
    args = ("enable", "Name Matched Mod", "--local", "--section", "interface & orders")
    assert _run(lab, *args, "--yes") == 0
    assert _order(lab)[3:5] == [keys["turret_ws"], keys["name_loc"]]
    assert _sections(lab)[1].mods[-1] == keys["name_loc"]
    assert _sections(lab)[2].after == keys["name_loc"]
    assert _run(lab, "status") == 0


def test_enable_drops_a_stale_separator_key_of_the_same_mod(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    seps = _sections(lab)
    seps[0].mods.append(keys["unused"])
    lab.write_separators(seps)
    args = ("enable", "UnusedMod", "--section", "Gear & Equipment", "--yes")
    assert _run(lab, *args) == 0
    assert [keys["unused"] in s.mods for s in _sections(lab)] == [
        False,
        False,
        True,
        False,
    ]


def test_move_after_and_to_section(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    before = _files(lab)
    move = ("move", "Sonar Hotkeys")
    assert _run(lab, *move, "--after", "Purple Grow Light") == 0
    plan = capsys.readouterr().out
    assert "above=LuaCsForBarotrauma | below=Turret Ammo Orders" in plan
    assert "above=Purple Grow Light | below=Home & Harbor Expansion" in plan
    assert _files(lab) == before

    assert _run(lab, *move, "--after", "Purple Grow Light", "--yes") == 0
    assert _order(lab)[2:4] == [keys["light"], keys["sonar"]]
    assert _sections(lab)[2].mods == [keys["light"], keys["sonar"]]
    assert _sections(lab)[3].after == keys["sonar"]

    assert _run(lab, *move, "--section", "Framework & Performance", "--yes") == 0
    assert _order(lab)[:2] == [keys["lua"], keys["sonar"]]
    assert _sections(lab)[1].after == keys["sonar"]
    assert _run(lab, "status") == 0

    assert _run(lab, *move, "--before", "Turret Ammo Orders", "--yes") == 0
    assert _files(lab) == before


def test_swap_of_a_pair_matched_by_name_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    args = ("enable", "Name Matched Mod", "--local", "--after", "LuaCsForBarotrauma")
    assert _run(lab, *args, "--yes") == 0
    capsys.readouterr()
    assert _run(lab, "swap", "NameMatchedLocal", "--yes") == 0
    assert "paired by name only" in capsys.readouterr().out
    assert _order(lab)[1] == keys["name_ws"]
    config = (lab.game / "config_player.xml").read_text(encoding="utf-8-sig")
    assert "<!--Name Matched Mod-->" in config
    assert "<!--Name-Matched Mod!-->" not in config
    assert _run(lab, "swap", "Purple Grow Light") == 1
    assert "no installed workshop twin" in capsys.readouterr().out


def test_selectors_stop_on_no_match_and_on_several(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    for selector in (
        "sonar hotkeys",
        "SONARHOTKEYS",
        "SonarHotkeys",
        keys["sonar"],
    ):
        assert _run(lab, "disable", selector) == 0, selector
    assert _run(lab, "disable", "3856929854") == 0
    assert _run(lab, "disable", keys["turret_ws"]) == 0
    capsys.readouterr()

    assert _run(lab, "disable", "Purple Grow Lamp") == 1
    out = capsys.readouterr().out
    assert "no enabled mod matches" in out
    assert "Purple Grow Light" in out
    assert _run(lab, "enable", "Unused Mode") == 1
    assert "Unused Mod" in capsys.readouterr().out

    lab.add_local("UnusedModCopy", "Unused Mod")
    assert _run(lab, "enable", "Unused Mod") == 1
    out = capsys.readouterr().out
    assert "matches several" in out
    assert "LocalMods/UnusedModCopy/filelist.xml" in out


@pytest.mark.parametrize(("bom", "eol"), [(True, "\r\n"), (False, "\n")])
def test_cli_edit_and_restore_keep_file_format(
    tmp_path: Path, bom: bool, eol: str
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    packages = modfiles.load_config_player(lab.game).packages
    lab.write_config([(p.key, p.comment) for p in packages], bom=bom, eol=eol)
    lab.write_separators(_sections(lab), bom=bom, eol=eol)
    before = _files(lab)

    assert _run(lab, "disable", "The Plague Rat - H&H Updated", "--yes") == 0
    entry = (
        f"      <!--The Plague Rat - H&H Updated-->{eol}      <package{eol}"
        '        path="LocalMods/The Plague Rat - H&amp;H Updated/filelist.xml" />'
        f"{eol}"
    )
    mod_line = (
        '    <Mod key="LocalMods/The Plague Rat - H&amp;H Updated/filelist.xml" />'
        f"{eol}"
    )
    assert _files(lab) == (
        before[0].replace(entry.encode(), b""),
        before[1].replace(mod_line.encode(), b""),
    )
    assert _files(lab)[0] != before[0]
    first_backup = modops.list_backups(lab.state)[-1].timestamp
    assert _run(lab, "move", "Sonar Hotkeys", "--after", keys["light"], "--yes") == 0

    assert _run(lab, "restore", first_backup) == 0
    assert _files(lab) != before
    assert _run(lab, "restore", first_backup, "--yes") == 0
    assert _files(lab) == before


def test_restore_without_a_match_and_with_no_backups(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "restore", "--yes") == 1
    assert "no backups" in capsys.readouterr().out
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    assert _run(lab, "restore", "20000101-000000", "--yes") == 1
    assert "no backup '20000101-000000'" in capsys.readouterr().out


@pytest.mark.parametrize("broken", ["config_player.xml", "Separators.xml"])
def test_restore_repairs_a_file_that_no_longer_parses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], broken: str
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = _files(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    folder = lab.game if broken == "config_player.xml" else lab.sep_dir
    (folder / broken).write_text("<half", encoding="utf-8")
    assert _run(lab, "status") == 2
    capsys.readouterr()
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) == before


def test_restore_of_a_list_with_a_problem_is_a_note_not_a_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    assert _run(lab, "profile", "save", "good", "--yes") == 0
    lab.write_separators(
        [modfiles.Separator(id="1", title="Broken", mods=[keys["rat"], keys["lua"]])]
    )
    before = _files(lab)
    assert _run(lab, "profile", "apply", "good", "--yes") == 0
    capsys.readouterr()
    assert _run(lab, "restore", "--yes") == 0
    assert "out of order" in capsys.readouterr().out
    assert _files(lab) == before


def test_restore_says_when_it_also_reverts_game_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = _files(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    capsys.readouterr()
    note = "settings changed since this backup"
    assert _run(lab, "restore") == 0
    assert note not in capsys.readouterr().out

    config = lab.game / "config_player.xml"
    config.write_bytes(config.read_bytes().replace(b'"1920"', b'"2560"'))
    assert _run(lab, "restore") == 0
    assert note in capsys.readouterr().out
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) == before


@pytest.mark.parametrize("landed", [0, 1, 2])
def test_ctrl_c_during_the_writes_puts_both_files_back(
    tmp_path: Path, landed: int
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = _files(lab)
    done: list[Path] = []

    def interrupted(path: Path, data: bytes) -> None:
        if len(done) < landed:
            modops.write_bytes_atomic(path, data)
            done.append(path)
        if len(done) == landed:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _run(lab, "disable", "Purple Grow Light", "--yes", writer=interrupted)
    assert len(done) == landed
    assert _files(lab) == before


def test_write_that_does_not_land_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)

    def lose_the_write(_path: Path, _data: bytes) -> None:
        return None

    args = ("disable", "Purple Grow Light", "--yes")
    assert _run(lab, *args, writer=lose_the_write) == 1
    captured = capsys.readouterr()
    assert "does not hold" in captured.err
    assert "verified" not in captured.out


def test_file_changed_since_it_was_read_is_not_overwritten(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The game can save config_player.xml as it exits, right before our check passes."""
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)

    def exits_now() -> bool:
        lab.write_config([(keys["lua"], "LuaCsForBarotrauma")])
        return False

    code = modlist.main(
        ["disable", "Purple Grow Light", "--yes", *lab.base_args()],
        is_game_running=exits_now,
        now_fn=lab.next_time,
    )
    assert code == 1
    assert "changed on disk" in capsys.readouterr().err
    assert _order(lab) == [keys["lua"]]


def test_separators_changed_since_they_were_read_are_not_overwritten(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Enhanced Mod List saves its own file when a separator is edited in the game."""
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    config = _files(lab)[0]

    def saves_now() -> bool:
        lab.write_separators([modfiles.Separator(id="9", title="Made in the game")])
        return False

    code = modlist.main(
        ["disable", "Purple Grow Light", "--yes", *lab.base_args()],
        is_game_running=saves_now,
        now_fn=lab.next_time,
    )
    assert code == 1
    assert "changed on disk" in capsys.readouterr().err
    assert [sep.title for sep in _sections(lab)] == ["Made in the game"]
    assert _files(lab)[0] == config


def test_failed_first_write_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = _files(lab)

    def fail(_path: Path, _data: bytes) -> None:
        raise PermissionError("locked")

    assert _run(lab, "disable", "Purple Grow Light", "--yes", writer=fail) == 1
    assert "locked" in capsys.readouterr().err
    assert _files(lab) == before


def test_commands_keep_the_newest_20_backups_and_leave_other_folders(
    tmp_path: Path,
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    mine = lab.state / "backups" / "my own copy"
    mine.mkdir(parents=True)
    for _ in range(11):
        assert _run(lab, "disable", "PurpleGrowLight", "--yes") == 0
        args = ("enable", "PurpleGrowLight", "--section", "Gear & Equipment")
        assert _run(lab, *args, "--yes") == 0
    names = [b.timestamp for b in modops.list_backups(lab.state)]
    assert len(names) == 20
    assert mine.name not in names
    assert mine.is_dir()


def test_profile_apply_restores_both_files_exactly(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    before = _files(lab)
    assert _run(lab, "profile", "save", "main", "--yes") == 0
    assert _run(lab, "disable", "LuaCsForBarotrauma", "--yes") == 0
    assert _run(lab, "swap", "Turret Ammo Orders", "--yes") == 0
    changed = _files(lab)
    assert _run(lab, "profile", "apply", "main") == 0
    assert _files(lab) == changed
    assert _run(lab, "profile", "apply", "main", "--yes") == 0
    assert _files(lab) == before
    saved = json.loads((lab.state / "profiles" / "main.json").read_text("utf-8"))
    assert saved["packages"][0] == {"key": keys["lua"], "name": "LuaCsForBarotrauma"}


def test_profile_without_separators_cannot_orphan_the_current_ones(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    seps = (lab.sep_dir / "Separators.xml").read_bytes()
    (lab.sep_dir / "Separators.xml").unlink()
    assert (
        _run(lab, "move", "Sonar Hotkeys", "--after", "PurpleGrowLight", "--yes") == 0
    )
    assert _run(lab, "profile", "save", "flat", "--yes") == 0
    (lab.sep_dir / "Separators.xml").write_bytes(seps)
    assert _run(lab, "restore", "--yes") == 0
    before = _files(lab)
    capsys.readouterr()
    assert _run(lab, "profile", "apply", "flat", "--yes") == 1
    assert "not contiguous" in capsys.readouterr().out
    assert _files(lab) == before


def test_profile_save_refuses_a_list_apply_would_reject(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    lab.write_separators(
        [modfiles.Separator(id="1", title="Broken", mods=[keys["rat"], keys["lua"]])]
    )
    assert _run(lab, "profile", "save", "bad", "--yes") == 1
    assert "repair first" in capsys.readouterr().out
    assert not (lab.state / "profiles").exists()


def test_profile_and_restore_refused_while_running(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "profile", "save", "snap", "--yes") == 0
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    before = _files(lab)
    capsys.readouterr()
    for cmd in (("profile", "apply", "snap", "--yes"), ("restore", "--yes")):
        assert _run(lab, *cmd, running=True) == 1, cmd
        assert "Barotrauma is running" in capsys.readouterr().out
    assert _files(lab) == before
    assert _run(lab, "profile", "show", "snap", running=True) == 0


@pytest.mark.parametrize(
    ("stdout", "code", "running"),
    [
        ('"Barotrauma.exe","1234"' if os.name == "nt" else "Barotrauma\n", 0, True),
        ("INFO: No tasks are running" if os.name == "nt" else "bash\n", 0, False),
        ("", 1, True),
    ],
)
def test_game_running_reads_the_process_list(
    monkeypatch: pytest.MonkeyPatch, stdout: str, code: int, running: bool
) -> None:
    def fake_run(cmd: list[str], **_kwargs: object) -> object:
        return subprocess.CompletedProcess(cmd, code, stdout=stdout, stderr="")

    monkeypatch.setattr(modlist.subprocess, "run", fake_run)
    assert modlist.game_running() is running


def test_no_flag_skips_the_running_check(capsys: pytest.CaptureFixture[str]) -> None:
    for command in (
        "enable",
        "disable",
        "move",
        "swap",
        "clean",
        "update",
        "restore",
        "profile save",
        "profile apply",
    ):
        with pytest.raises(SystemExit):
            modlist.main([*command.split(), "--help"])
        options = set(re.findall(r"--[a-z-]+", capsys.readouterr().out))
        assert options <= {
            "--help",
            "--config",
            "--game-dir",
            "--data-dir",
            "--state-dir",
            "--yes",
            "--after",
            "--before",
            "--section",
            "--local",
            "--workshop",
            "--to",
            "--remove",
            "--even-if-in-profile",
            "--json",
            "--workshop-dir",
        }


# --- Clean: names Windows bends, broken profiles, drives ---------------------


@pytest.mark.parametrize("suffix", [".", " ", ". ."])
def test_clean_refuses_names_windows_would_bend_onto_an_enabled_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], suffix: str
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    name = f"PurpleGrowLight{suffix}"
    assert _run(lab, "clean", "--remove", name, "--yes") == 1
    assert "not found" in capsys.readouterr().out
    assert (lab.local / "PurpleGrowLight" / "filelist.xml").is_file()


def test_clean_with_an_unreadable_profile_stops_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    (lab.state / "profiles").mkdir()
    (lab.state / "profiles" / "broken.json").write_text("{", encoding="utf-8")
    assert _run(lab, "clean") == 1
    assert "broken.json" in capsys.readouterr().err
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "broken.json" in capsys.readouterr().err
    assert (lab.local / "UnusedMod").is_dir()


def test_clean_list_shows_size_twin_and_nothing_enabled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    (lab.local / "UnusedMod" / "big.bin").write_bytes(b"x" * 5000)
    assert _run(lab, "clean") == 0
    out = capsys.readouterr().out
    unused = next(ln for ln in out.splitlines() if "UnusedMod" in ln)
    size = sum(f.stat().st_size for f in (lab.local / "UnusedMod").rglob("*.*"))
    assert f"{size / 1024:.1f} KB" in unused
    assert re.search(r"modified \d{4}-\d\d-\d\d", unused)
    assert "TurretAmmoOrders: Turret Ammo Orders" in out
    assert "workshop 3856929854 enabled" in out
    assert "workshop 999000111 installed by name" in out
    assert "PurpleGrowLight" not in out


def _across_drives(monkeypatch: pytest.MonkeyPatch, lab: ModLab) -> None:
    """Make a rename out of LocalMods fail the way it does between two drives."""
    real_rename = os.rename

    def rename(src: str | Path, dst: str | Path) -> None:
        if Path(src).parent == lab.local:
            raise OSError(errno.EXDEV, "different disk drive")
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", rename)


def test_clean_across_drives_copies_whole_then_clears_read_only_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LocalMods and %APPDATA% are often on two drives; git objects are read-only."""
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    pack = lab.local / "UnusedMod" / ".git" / "objects" / "pack"
    pack.parent.mkdir(parents=True)
    pack.write_bytes(b"objects")
    pack.chmod(0o444)
    _across_drives(monkeypatch, lab)
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 0
    assert not (lab.local / "UnusedMod").exists()
    (batch,) = (lab.state / "removed").iterdir()
    assert (batch / "UnusedMod/.git/objects/pack").read_bytes() == b"objects"
    assert (batch / "UnusedMod/Items/item.xml").read_bytes() == b"<Items />"


@pytest.mark.parametrize("damage", [b"<Itemz />", b"<Items", None])
def test_clean_across_drives_keeps_the_original_when_the_copy_differs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    damage: bytes | None,
) -> None:
    """Same size with other bytes, cut short, or missing: the original has to stay."""
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    real_copytree = shutil.copytree

    def copytree(src: Path, dst: Path, *args: object, **kwargs: object) -> None:
        real_copytree(src, dst, *args, **kwargs)  # type: ignore[arg-type]
        copied = Path(dst) / "Items" / "item.xml"
        if not copied.exists():
            return  # copytree calls itself for each subfolder
        if damage is None:
            copied.unlink()
        else:
            copied.write_bytes(damage)

    monkeypatch.setattr(shutil, "copytree", copytree)
    _across_drives(monkeypatch, lab)
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "the original was left in place" in capsys.readouterr().err
    original = lab.local / "UnusedMod"
    assert (original / "Items" / "item.xml").read_bytes() == b"<Items />"
    assert (original / "filelist.xml").is_file()


def _link_folder(link: Path, target: Path) -> None:
    """Make a junction on Windows and a symlink elsewhere."""
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            timeout=60,
            check=True,
        )
    else:
        link.symlink_to(target, target_is_directory=True)


def test_clean_never_enters_a_link_inside_a_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.bin").write_bytes(b"k" * 50_000)
    _link_folder(lab.local / "UnusedMod" / "linked", outside)

    assert _run(lab, "clean") == 0
    unused = next(ln for ln in capsys.readouterr().out.splitlines() if "UnusedM" in ln)
    assert "KB" not in unused  # the 50 KB behind the link is not counted

    _across_drives(monkeypatch, lab)
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "linked" in capsys.readouterr().err
    assert (lab.local / "UnusedMod" / "filelist.xml").is_file()
    assert (outside / "keep.bin").is_file()


@pytest.mark.parametrize(
    "spelling",
    [
        "{game}/LocalMods/UnusedMod/filelist.xml",
        "./LocalMods/UnusedMod/filelist.xml",
        "LocalMods//UnusedMod/filelist.xml",
        "LocalMods/PurpleGrowLight/../UnusedMod/filelist.xml",
        "LocalMods/UnusedMod/Nested/filelist.xml",
        "LocalMods/LinkToUnused/filelist.xml",
    ],
)
def test_clean_knows_an_enabled_folder_however_its_key_is_spelled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], spelling: str
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    folder = lab.local / "UnusedMod"
    (folder / "Nested").mkdir()
    (folder / "Nested" / "filelist.xml").write_bytes(
        (folder / "filelist.xml").read_bytes()
    )
    _link_folder(lab.local / "LinkToUnused", folder)
    key = spelling.format(game=lab.game.as_posix())
    lab.write_config([(key, "Unused Mod")])
    lab.write_separators([modfiles.Separator(id="1", title="All", mods=[key])])

    assert _run(lab, "status") == 0
    unused = capsys.readouterr().out.split("LocalMods not enabled")[1]
    assert "- UnusedMod:" not in unused
    assert _run(lab, "clean") == 0
    assert "- UnusedMod:" not in capsys.readouterr().out
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "currently enabled" in capsys.readouterr().out
    assert (folder / "filelist.xml").is_file()

    # A saved profile holds the folder just as well once the mod is off.
    assert _run(lab, "profile", "save", "keeps it", "--yes") == 0
    lab.write_config([])
    capsys.readouterr()
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "used by saved profile(s) keeps it" in capsys.readouterr().out
    assert (folder / "filelist.xml").is_file()


def test_enable_sees_a_local_mod_already_enabled_by_its_absolute_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    key = f"{lab.local.as_posix()}/UnusedMod/filelist.xml"
    lab.write_config([(key, "Unused Mod")])
    lab.write_separators([modfiles.Separator(id="1", title="All", mods=[key])])
    assert _run(lab, "enable", "UnusedMod", "--yes") == 1
    assert "already enabled" in capsys.readouterr().out


def test_clean_stops_cleanly_when_a_file_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    real_lstat = os.lstat

    def lstat(path: str | Path) -> os.stat_result:
        if Path(path).name == "item.xml":
            raise FileNotFoundError(errno.ENOENT, "gone", str(path))
        return real_lstat(path)

    monkeypatch.setattr(os, "lstat", lstat)
    assert _run(lab, "clean") == 1
    assert "item.xml" in capsys.readouterr().err


def test_workshop_keys_use_the_data_dir_as_given(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    lab.add_workshop("123", "Some Mod")
    given = tmp_path / "linked-data"
    _link_folder(given, lab.data)
    (mod,) = modfiles.build_catalog(lab.game, given).workshop
    assert mod.key == f"{given.as_posix()}/WorkshopMods/Installed/123/filelist.xml"


def test_clean_reports_what_was_done_when_a_later_folder_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    real_rename = os.rename

    def rename(src: str | Path, dst: str | Path) -> None:
        if Path(src).name == "NameMatchedLocal":
            raise PermissionError(errno.EACCES, "in use")
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", rename)
    args = ("clean", "--remove", "UnusedMod", "NameMatchedLocal", "--yes")
    assert _run(lab, *args) == 1
    err = capsys.readouterr().err
    assert "in use" in err
    assert "moved UnusedMod" in err
    assert (lab.local / "NameMatchedLocal" / "filelist.xml").is_file()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need rights on Windows")
def test_clean_unlinks_a_symlink_leaving_its_target(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    target = tmp_path / "checkout"
    target.mkdir()
    (target / "filelist.xml").write_text(
        '<contentpackage name="Linked" />', encoding="utf-8"
    )
    (lab.local / "Linked").symlink_to(target, target_is_directory=True)
    assert _run(lab, "clean", "--remove", "Linked", "--yes") == 0
    assert not os.path.lexists(lab.local / "Linked")
    assert (target / "filelist.xml").is_file()
    (batch,) = (lab.state / "removed").iterdir()
    record = (batch / "Linked" / "link-target.txt").read_text(encoding="utf-8")
    assert str(target) in record


def test_config_without_game_dir_names_the_file_to_create(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert modlist.main(["status"], is_game_running=lambda: False) == 2
    err = capsys.readouterr().err
    assert str(tmp_path / "baro-mod-list" / "config.json") in err
    assert "--game-dir" in err


@pytest.mark.parametrize(
    "entry",
    [
        b'<package path="LocalMods/UnusedMod/filelist.xml"><extra /></package>',
        b'<Package path="LocalMods/UnusedMod/filelist.xml" />',
        b"<!--a comment that names no mod-->",
    ],
)
def test_clean_stops_when_the_list_holds_unknown_content(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], entry: bytes
) -> None:
    """What the parser skips may be an enabled mod, so no folder counts as unused."""
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    config = lab.game / "config_player.xml"
    raw = config.read_bytes()
    assert raw.count(b"</regularpackages>") == 1
    config.write_bytes(
        raw.replace(b"</regularpackages>", entry + b"</regularpackages>")
    )
    before = sorted(p.relative_to(lab.game) for p in lab.game.rglob("*"))

    assert _run(lab, "clean") == 1
    listing = capsys.readouterr().out
    assert "something this tool does not know" in listing
    assert "cannot tell which LocalMods folders are enabled" in listing
    assert "UnusedMod" not in listing

    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    stops = [ln for ln in capsys.readouterr().out.splitlines() if "STOP:" in ln]
    assert len(stops) == 1
    assert "cannot tell which LocalMods folders are enabled" in stops[0]
    assert sorted(p.relative_to(lab.game) for p in lab.game.rglob("*")) == before
    assert not (lab.state / "removed").exists()


# --- Setup: folders, environment, unreadable files ---------------------------


def _use_default_folders(lab: ModLab, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the lab's data and state folders the ones the tool finds by itself."""
    monkeypatch.setenv("APPDATA", str(lab.root / "roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(lab.root / "local"))
    monkeypatch.setenv("HOME", str(lab.root / "home"))
    lab.data = modfiles.default_data_dir()
    lab.workshop = lab.data / "WorkshopMods" / "Installed"
    lab.sep_dir = lab.data / "ModData" / "Enhanced Mod List"
    lab.state = modfiles.default_state_dir()
    for folder in (lab.workshop, lab.sep_dir):
        folder.mkdir(parents=True)


def test_shipped_example_with_only_game_dir_set_edits_both_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = ModLab(tmp_path)
    _use_default_folders(lab, monkeypatch)
    _seed_standard(lab)
    example = Path(modlist.__file__).resolve().parent.parent / "config.example.json"
    settings = json.loads(example.read_text(encoding="utf-8"))
    settings["gameDir"] = str(lab.game)
    config = modfiles.default_config_path()
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps(settings), encoding="utf-8")

    code = modlist.main(
        ["disable", "Purple Grow Light", "--yes"],
        is_game_running=lambda: False,
        now_fn=lab.next_time,
    )
    assert code == 0
    assert [b"PurpleGrowLight" in raw for raw in _files(lab)] == [False, False]
    assert (lab.state / "backups").is_dir()


def test_default_data_dir_per_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    tail = Path("Daedalic Entertainment GmbH") / "Barotrauma"
    if os.name == "nt":
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "elsewhere"))
        assert modfiles.default_data_dir() == tmp_path / "elsewhere" / tail
        monkeypatch.delenv("LOCALAPPDATA")
        assert modfiles.default_data_dir() == tmp_path / "AppData" / "Local" / tail
    else:
        assert modfiles.default_data_dir() == tmp_path / ".local" / "share" / tail
    monkeypatch.delenv("APPDATA", raising=False)
    assert modfiles.default_state_dir() == tmp_path / ".config" / "baro-mod-list"


def test_missing_data_dir_stops_instead_of_skipping_the_separators(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = _files(lab)
    lab_data, lab.data = lab.data, tmp_path / "nowhere"
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 2
    err = capsys.readouterr().err
    assert str(tmp_path / "nowhere") in err
    assert "dataDir" in err
    lab.data = lab_data
    assert _files(lab) == before


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("{", "cannot read config"),
        ("[]", "must hold a JSON object"),
        ('{"gameDir": ""}', "gameDir must be a non-empty path"),
        ('{"gameDir": 5}', "gameDir must be a non-empty path"),
        ('{"gameDir": "x", "dataDir": " "}', "dataDir must be a non-empty path"),
    ],
)
def test_bad_config_file_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str, shown: str
) -> None:
    config = tmp_path / "config.json"
    config.write_text(text, encoding="utf-8")
    args = ["status", "--config", str(config)]
    assert modlist.main(args, is_game_running=lambda: False) == 2
    err = capsys.readouterr().err
    assert shown in err
    assert str(config) in err


def test_game_dir_comes_from_flag_then_config_then_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _use_default_folders(lab, monkeypatch)
    places = [tmp_path / name for name in ("by-variable", "by-config", "by-flag")]
    for place in places:
        place.mkdir()
        shutil.copy(lab.write_config([]), place)

    def used(*args: str) -> str:
        assert modlist.main(["status", *args], is_game_running=lambda: False) == 0
        return capsys.readouterr().out

    monkeypatch.setenv("BAROTRAUMA_DIR", str(places[0]))
    assert f"gameDir: {places[0]}\n" in used()
    config = modfiles.default_config_path()
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"gameDir": str(places[1])}), encoding="utf-8")
    assert f"gameDir: {places[1]}\n" in used()
    assert f"gameDir: {places[2]}\n" in used("--game-dir", str(places[2]))

    config.unlink()
    monkeypatch.setenv("BAROTRAUMA_DIR", "  ")
    assert modlist.main(["status"], is_game_running=lambda: False) == 2
    assert "BAROTRAUMA_DIR" in capsys.readouterr().err


@pytest.mark.parametrize("encoding", ["gb2312", "no-such-encoding"])
def test_one_filelist_with_an_unknown_encoding_does_not_stop_the_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], encoding: str
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    (lab.local / "UnusedMod" / "filelist.xml").write_text(
        f'<?xml version="1.0" encoding="{encoding}"?>\n<contentpackage name="Odd" />',
        encoding="utf-8",
    )
    assert _run(lab, "status") == 0
    err = capsys.readouterr().err
    assert "skipped unreadable" in err
    assert "UnusedMod" in err
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    assert _run(lab, "enable", "UnusedMod") == 1
    assert "no readable filelist.xml" in capsys.readouterr().out


def test_a_read_error_is_a_message_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    capsys.readouterr()

    with monkeypatch.context() as patched:

        def no_access(path: Path) -> bool:
            raise PermissionError(errno.EACCES, "denied", str(path))

        patched.setattr(modfiles, "is_junction", no_access)
        assert _run(lab, "status") == 2
        assert "denied" in capsys.readouterr().err

    real_read = Path.read_bytes

    def read_bytes(path: Path) -> bytes:
        if (lab.state / "backups") in path.parents:
            raise PermissionError(errno.EACCES, "denied", str(path))
        return real_read(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert _run(lab, "restore", "--yes") == 1
    captured = capsys.readouterr()
    assert "denied" in captured.out + captured.err


# --- The running check -------------------------------------------------------


@pytest.mark.parametrize(
    ("output", "running"),
    [
        (b"INFO: nichts wird ausgef\x81hrt\n", False),
        (b"zz\x81q.exe\nBarotrauma.exe\n", True),
    ],
)
def test_game_running_survives_bytes_that_do_not_decode(
    monkeypatch: pytest.MonkeyPatch, output: bytes, running: bool
) -> None:
    """tasklist writes the OEM code page, where the ANSI one may have no such byte."""
    real_run = subprocess.run

    def run(_cmd: list[str], **kwargs: object) -> object:
        code = f"import sys; sys.stdout.buffer.write({output!r})"
        return real_run([sys.executable, "-c", code], **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(modlist.subprocess, "run", run)
    assert modlist.game_running() is running


@pytest.mark.parametrize(
    ("listed", "running"),
    [
        ("bash\nBarotrauma\n", True),
        ("wineserver\nBarotrauma.exe\n", True),
        ("barotrauma-helper\n", False),
    ],
)
def test_game_running_off_windows_knows_proton(
    monkeypatch: pytest.MonkeyPatch, listed: str, running: bool
) -> None:
    def fake_run(cmd: list[str], **_kwargs: object) -> object:
        assert cmd[0] == "ps"
        return subprocess.CompletedProcess(cmd, 0, stdout=listed, stderr="")

    monkeypatch.setattr(modlist, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(modlist.subprocess, "run", fake_run)
    assert modlist.game_running() is running


def test_status_says_when_the_running_check_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)

    def flags() -> tuple[object, object]:
        modlist.main(["status", "--json", *lab.base_args()])
        payload = json.loads(capsys.readouterr().out)
        return payload["gameRunning"], payload["gameRunningCheckFailed"]

    def answer(code: int) -> None:
        def fake_run(cmd: list[str], **_kwargs: object) -> object:
            return subprocess.CompletedProcess(cmd, code, stdout="", stderr="")

        monkeypatch.setattr(modlist.subprocess, "run", fake_run)

    answer(0)
    assert flags() == (False, False)
    answer(1)
    assert flags() == (True, True)
    assert modlist.main(["status", *lab.base_args()]) == 0
    assert "could not check whether Barotrauma is running" in capsys.readouterr().out
    # An unknown state still blocks a write.
    before = _files(lab)
    args = ["disable", "Purple Grow Light", "--yes", *lab.base_args()]
    assert modlist.main(args) == 1
    assert _files(lab) == before


# --- What the parsers take for the mod list ----------------------------------


@pytest.mark.parametrize("gap", ["\r\n    ", " ", ""])
def test_a_commented_out_list_is_not_the_mod_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], gap: str
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    config = lab.game / "config_player.xml"
    old = '<!-- <regularpackages>\r\n<package path="x" /></regularpackages> -->'
    config.write_bytes(
        config.read_bytes().replace(
            b"    <regularpackages>", f"    {old}{gap}<regularpackages>".encode()
        )
    )
    before = _files(lab)
    assert _run(lab, "status") == 0
    assert "Mod list: 6 enabled" in capsys.readouterr().out
    assert _run(lab, "clean", "--remove", "PurpleGrowLight", "--yes") == 1

    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    assert keys["light"] not in _order(lab)
    args = ("enable", "Purple Grow Light", "--section", "Gear & Equipment", "--yes")
    assert _run(lab, *args) == 0
    assert modfiles.load_config_player(lab.game).packages[3].key == keys["light"]
    indent = gap.split("\n")[-1]
    start = f"{old}{gap}<regularpackages>\r\n{indent}  <!--LuaCsForBarotrauma-->\r\n"
    assert start.encode() in _files(lab)[0]  # indented as the block, not the comment
    head, tail = old.encode(), b"</contentpackages>"
    assert head in _files(lab)[0]
    assert _files(lab)[0].split(head)[0] == before[0].split(head)[0]
    assert _files(lab)[0].split(tail)[1] == before[0].split(tail)[1]
    if gap.startswith("\r\n"):
        assert _files(lab) == before


@pytest.mark.parametrize("block", ["regularpackages", "contentpackages"])
def test_two_real_lists_stop_every_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], block: str
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    config = lab.game / "config_player.xml"
    start = f"<{block}>".encode()
    config.write_bytes(
        config.read_bytes().replace(start, f"<{block}></{block}>".encode() + start, 1)
    )
    for command in (("status",), ("clean", "--remove", "PurpleGrowLight", "--yes")):
        assert _run(lab, *command) == 2
        assert f"more than one <{block}>" in capsys.readouterr().err
    assert (lab.local / "PurpleGrowLight").is_dir()


def test_the_selected_core_package_is_not_unused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    config = lab.game / "config_player.xml"
    vanilla = b"Content/ContentPackages/Vanilla.xml"
    assert vanilla in config.read_bytes()
    config.write_bytes(
        config.read_bytes().replace(vanilla, keys["unused"].encode("utf-8"))
    )
    assert _run(lab, "status") == 0
    out = capsys.readouterr().out
    assert "Mod list: 6 enabled" in out
    assert "- UnusedMod:" not in out
    assert _run(lab, "clean") == 0
    assert "- UnusedMod:" not in capsys.readouterr().out
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "currently enabled" in capsys.readouterr().out
    assert (lab.local / "UnusedMod").is_dir()


def test_enable_and_swap_refuse_a_core_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    for folder in ("UnusedMod", "TurretAmmoOrders"):
        filelist = lab.local / folder / "filelist.xml"
        filelist.write_bytes(
            filelist.read_bytes().replace(b" modversion", b' CorePackage="True" modv')
        )
    before = _files(lab)
    for command in (("enable", "UnusedMod"), ("swap", "Turret Ammo Orders")):
        assert _run(lab, *command, "--yes") == 1
        assert "core package; select it in the game's menu" in capsys.readouterr().out
    assert _files(lab) == before


def test_workshop_id_zero_means_not_published(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    lab.add_workshop("555", "Zero Mod")
    lab.add_local("ZeroMod", "Zero Mod", workshop_id="0")
    assert _run(lab, "enable", "Zero Mod", "--workshop", "--yes") == 0
    capsys.readouterr()
    assert _run(lab, "enable", "Zero Mod", "--local", "--yes") == 1
    out = capsys.readouterr().out
    assert "already enabled (paired by name); use 'swap'" in out


def test_status_does_not_guess_the_unused_folders_of_an_unknown_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    config = lab.game / "config_player.xml"
    odd = b'<Package path="LocalMods/UnusedMod/filelist.xml" /></regularpackages>'
    config.write_bytes(config.read_bytes().replace(b"</regularpackages>", odd))
    assert _run(lab, "status") == 1
    out = capsys.readouterr().out
    assert "LocalMods not enabled: unknown" in out
    assert "- UnusedMod:" not in out
    assert _run(lab, "status", "--json") == 1
    assert json.loads(capsys.readouterr().out)["unusedLocalMods"] is None


SEPARATORS_AS_WRITTEN_BY_THE_MOD = (
    b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?>\r\n'
    b"<ModListSeparators>\r\n"
    b'  <Separator id="0123456789abcdef0123456789abcdef" title="Tools &amp; Fixes">\r\n'
    b'    <Mod key="LocalMods/MadeUpTool/filelist.xml" />\r\n'
    b'    <Mod key="C:/Users/someone/AppData/Local/Daedalic Entertainment GmbH/'
    b'Barotrauma/WorkshopMods/Installed/1000000001/filelist.xml" />\r\n'
    b"  </Separator>\r\n"
    b'  <Separator id="123456789abcdef0123456789abcdef0" title="Nothing Yet" '
    b'after="C:/Users/someone/AppData/Local/Daedalic Entertainment GmbH/'
    b'Barotrauma/WorkshopMods/Installed/1000000001/filelist.xml" />\r\n'
    b'  <Separator id="23456789abcdef0123456789abcdef01" title="Subs" '
    b'after="C:/Users/someone/AppData/Local/Daedalic Entertainment GmbH/'
    b'Barotrauma/WorkshopMods/Installed/1000000001/filelist.xml">\r\n'
    b'    <Mod key="LocalMods/Made &amp; Up Sub/filelist.xml" />\r\n'
    b"  </Separator>\r\n"
    b"</ModListSeparators>"
)


def test_separators_are_written_in_the_shape_the_mod_writes() -> None:
    """A literal file, so the renderer is not checked against itself.

    The shape is a real Enhanced Mod List 1.0.5 file's. That file had no empty section;
    the self-closed one here is how .NET writes an element without children.
    """
    raw = SEPARATORS_AS_WRITTEN_BY_THE_MOD
    doc = modfiles.parse_separators_bytes(raw)
    assert [s.title for s in doc.separators] == [
        "Tools & Fixes",
        "Nothing Yet",
        "Subs",
    ]
    assert modfiles.render_separators(doc.separators) == raw


def test_names_with_dashes_leave_the_config_well_formed(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    for number, name in enumerate(("A -- B", "A---B", "Ends-")):
        lab.add_local(f"Dash{number}", name)
        assert _run(lab, "enable", f"Dash{number}", "--yes") == 0
    raw = (lab.game / "config_player.xml").read_bytes()
    comments = [
        node.text
        for node in ET.fromstring(
            raw, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        ).iter(ET.Comment)
    ]
    assert comments[-3:] == ["A - - B", "A- - -B", "Ends- "]
    assert _run(lab, "status") == 0


# --- Selectors that must stop ------------------------------------------------


def _refused(
    lab: ModLab, capsys: pytest.CaptureFixture[str], *command: str
) -> list[str]:
    """Run a command that has to stop, check it wrote nothing, and return the reasons."""
    before = _files(lab)
    capsys.readouterr()
    assert _run(lab, *command, "--yes") == 1, command
    assert _files(lab) == before
    return [ln for ln in capsys.readouterr().out.splitlines() if "STOP:" in ln]


def _enable_both_turret_copies(lab: ModLab) -> dict[str, str]:
    """Put both copies of one mod in the list, as only a hand edit can."""
    keys = _seed_standard(lab)
    both = [keys["turret_ws"], keys["turret_loc"]]
    lab.write_config([(k, "Turret Ammo Orders") for k in both])
    lab.write_separators([modfiles.Separator(id="1", title="All", mods=both)])
    return keys


def test_a_workshop_id_stops_when_both_copies_are_enabled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _enable_both_turret_copies(lab)
    for command in ("disable", "swap"):
        (stop,) = _refused(lab, capsys, command, "3856929854")
        assert "matches several enabled mods" in stop
        assert keys["turret_ws"] in stop
        assert keys["turret_loc"] in stop
    assert _run(lab, "disable", keys["turret_loc"], "--yes") == 0
    assert _order(lab) == [keys["turret_ws"]]


def test_a_workshop_id_of_two_installed_copies_names_neither(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    catalog = modfiles.build_catalog(lab.game, lab.data)
    mod, error = modfiles.resolve_installed_selector(catalog, "3856929854")
    assert mod is None
    assert error is not None
    assert keys["turret_ws"] in error
    assert keys["turret_loc"] in error


def test_enable_stops_say_when_the_pair_is_by_name_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    (stop,) = _refused(lab, capsys, "enable", "Name Matched Mod")
    assert "--local or --workshop" in stop
    assert "paired by name" in stop
    assert _run(lab, "enable", "Name Matched Mod", "--workshop", "--yes") == 0
    (stop,) = _refused(lab, capsys, "enable", "Name Matched Mod")
    assert "already enabled" in stop
    assert "paired by name" in stop

    (stop,) = _refused(lab, capsys, "enable", "Turret Ammo Orders")
    assert "by name" not in stop
    assert _run(lab, "disable", "Turret Ammo Orders", "--yes") == 0
    (stop,) = _refused(lab, capsys, "enable", "Turret Ammo Orders")
    assert "--local or --workshop" in stop
    assert "by name" not in stop


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (("disable", "Same Name"), "matches several enabled mods"),
        (("disable", "777"), "matches several enabled mods"),
        (("move", "Nobody", "--after", "TwinA"), "no enabled mod matches"),
        (("swap", "Nobody"), "no enabled mod matches"),
        (("enable", "Spare", "--section", "Shared"), "matches several sections"),
        (("enable", "Spare", "--section", "sha red"), "matches several sections"),
        (("enable", "Spare", "--section", "None"), "no section matches (available: "),
        (("enable", "Spare", "--section", " "), "empty section title"),
        (("enable", "Spare", "--after", "Nobody"), "--after: 'Nobody': no enabled"),
        (("enable", "Spare", "--before", "Nobody"), "--before: 'Nobody': no enabled"),
        (("move", "TwinA", "--section", "Shared"), "matches several sections"),
        (("move", "TwinA", "--after", "Nobody"), "--after: 'Nobody': no enabled"),
        (("move", "TwinA", "--before", "Nobody"), "--before: 'Nobody': no enabled"),
        (("move", "TwinA", "--before", "TwinA"), "before itself"),
    ],
)
def test_an_unclear_mod_section_or_anchor_stops(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: tuple[str, ...],
    reason: str,
) -> None:
    lab = ModLab(tmp_path)
    a, b = (
        lab.add_local(n, "Same Name", workshop_id="777") for n in ("TwinA", "TwinB")
    )
    lab.add_local("Spare", "Spare")
    lab.write_config([(a, "Same Name"), (b, "Same Name")])
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="Shared", mods=[a]),
            modfiles.Separator(id="2", title="Shared", after=a, mods=[b]),
        ]
    )
    (stop,) = _refused(lab, capsys, *command)
    assert reason in stop


def test_a_section_title_may_be_typed_loosely(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    args = ("enable", "UnusedMod", "--section", "gear and equipment")
    assert _run(lab, *args) == 1
    args = ("enable", "UnusedMod", "--section", "gear equipment", "--yes")
    assert _run(lab, *args) == 0
    assert _sections(lab)[2].mods == [keys["light"], keys["unused"]]


@pytest.mark.parametrize("text", [None, "<contentpackage name="])
def test_enable_refuses_a_folder_without_a_readable_filelist(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str | None
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    filelist = lab.local / "UnusedMod" / "filelist.xml"
    filelist.unlink()
    if text is not None:
        filelist.write_text(text, encoding="utf-8")
    (stop,) = _refused(lab, capsys, "enable", "UnusedMod")
    assert "no readable filelist.xml" in stop


def test_swap_refusals(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    (stop,) = _refused(lab, capsys, "swap", "Home & Harbor Expansion")
    assert "cannot be swapped" in stop

    second = lab.add_local("TurretCopy", "Turret Copy", workshop_id="3856929854")
    (stop,) = _refused(lab, capsys, "swap", keys["turret_ws"])
    assert "matches several local twins" in stop
    assert second in stop
    shutil.rmtree(lab.local / "TurretCopy")

    assert _run(lab, "swap", "Turret Ammo Orders", "--yes") == 0
    (lab.workshop / "3856929854" / "filelist.xml").unlink()
    (stop,) = _refused(lab, capsys, "swap", "TurretAmmoOrders")
    assert "has no readable filelist.xml" in stop


def test_swap_refuses_when_both_copies_are_enabled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _enable_both_turret_copies(lab)
    (stop,) = _refused(lab, capsys, "swap", keys["turret_loc"])
    assert "both copies of Turret Ammo Orders are already enabled" in stop


# --- Placement and sections --------------------------------------------------


def _headers(out: str) -> list[tuple[str, list[str]]]:
    """Return each "== header" of the status text with the mods printed under it."""
    groups: list[tuple[str, list[str]]] = []
    for line in out.splitlines():
        if line.startswith("== "):
            groups.append((line[3:], []))
        elif found := re.match(r"\s+\d+\. \[\w+\] (.+?) \[", line):
            groups[-1][1].append(found.group(1))
    return groups


def _lettered(lab: ModLab, letters: str) -> list[str]:
    """Install and enable one local mod per letter, named after it, in that order."""
    keys = [lab.add_local(letter, letter) for letter in letters]
    lab.write_config(list(zip(keys, letters)))
    return keys


def test_status_groups_the_mods_by_section(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _top, u, a, b, c = _lettered(lab, "TUABC")
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="One", after=u, mods=[a]),
            modfiles.Separator(id="2", title="Bare", after=a),
            modfiles.Separator(id="3", title="Two", after=a, mods=[b, c]),
            modfiles.Separator(id="4", title="Last", after=c),
        ]
    )
    assert _run(lab, "status") == 0
    assert _headers(capsys.readouterr().out) == [
        ("(above first separator)", ["T", "U"]),
        ("One", ["A"]),
        ("Bare (empty)", []),
        ("Two", ["B", "C"]),
        ("Last (empty)", []),
    ]
    assert _run(lab, "status", "--json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert [(m["name"], m["section"]) for m in payload["enabled"]] == [
        ("T", None),
        ("U", None),
        ("A", "One"),
        ("B", "Two"),
        ("C", "Two"),
    ]
    assert payload["sections"][1:3] == [
        {"id": "2", "title": "Bare", "after": a, "mods": []},
        {"id": "3", "title": "Two", "after": a, "mods": [b, c]},
    ]


def test_status_prints_one_header_over_mods_in_no_section(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    a = _lettered(lab, "ABC")[0]
    lab.write_separators([modfiles.Separator(id="1", title="One", mods=[a])])
    assert _run(lab, "status") == 1
    assert _headers(capsys.readouterr().out) == [
        ("One", ["A"]),
        ("(no section)", ["B", "C"]),
    ]


def test_sections_that_share_a_title_are_told_apart(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    a, b, c = _lettered(lab, "ABC")
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="New", mods=[a, b]),
            modfiles.Separator(id="2", title="New", after=b, mods=[c]),
        ]
    )
    assert _run(lab, "status") == 0
    assert _headers(capsys.readouterr().out) == [("New", ["A", "B"]), ("New", ["C"])]

    assert _run(lab, "move", "B", "--before", "C", "--yes") == 0
    assert "nothing was written" not in capsys.readouterr().out
    assert [s.mods for s in _sections(lab)] == [[a], [b, c]]
    assert _order(lab) == [a, b, c]
    assert _run(lab, "move", "B", "--before", "C", "--yes") == 0
    assert "nothing was written" in capsys.readouterr().out


def test_disable_and_reenable_the_first_mod_of_the_list(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = _files(lab)
    assert _run(lab, "disable", "LuaCsForBarotrauma", "--yes") == 0
    args = ("enable", "LuaCsForBarotrauma", "--section", "Framework & Performance")
    assert _run(lab, *args, "--yes") == 0
    assert _files(lab) == before


def test_enable_into_an_empty_section_without_a_usable_after(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    a, b, c = _lettered(lab, "ABC")
    spare = lab.add_local("Spare", "Spare")
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="One", mods=[a, b]),
            modfiles.Separator(id="2", title="Bare"),
            modfiles.Separator(id="3", title="Three", after=b, mods=[c]),
        ]
    )
    assert _run(lab, "enable", "Spare", "--section", "Bare", "--yes") == 0
    assert _order(lab) == [a, b, spare, c]
    assert [s.mods for s in _sections(lab)] == [[a, b], [spare], [c]]


@pytest.mark.parametrize(
    ("place", "spot"), [("--after", 1), ("--before", 0), (None, 2)]
)
def test_enable_next_to_a_mod_above_the_first_separator(
    tmp_path: Path, place: str | None, spot: int
) -> None:
    lab = ModLab(tmp_path)
    t, a = _lettered(lab, "TA")
    spare = lab.add_local("Spare", "Spare")
    lab.write_separators([modfiles.Separator(id="1", title="One", after=t, mods=[a])])
    args = (place, "T") if place else ()
    assert _run(lab, "enable", "Spare", *args, "--yes") == 0
    assert _order(lab).index(spare) == spot
    (section,) = _sections(lab)
    assert section.mods == ([a] if place else [a, spare])
    assert section.after == _order(lab)[_order(lab).index(a) - 1]
    assert _run(lab, "status") == 0


@pytest.mark.parametrize(("place", "spot"), [("--after", 1), ("--before", 0)])
def test_enable_next_to_a_mod_without_separators(
    tmp_path: Path, place: str, spot: int
) -> None:
    lab = ModLab(tmp_path)
    _lettered(lab, "AB")
    spare = lab.add_local("Spare", "Spare")
    assert _run(lab, "enable", "Spare", place, "A", "--yes") == 0
    assert _order(lab).index(spare) == spot


def test_enable_into_an_empty_list_joins_the_last_section(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    lab.write_config([])
    spare = lab.add_local("Spare", "Spare")
    lab.write_separators([modfiles.Separator(id=n, title=f"S{n}") for n in ("1", "2")])
    assert _run(lab, "enable", "Spare", "--yes") == 0
    assert _order(lab) == [spare]
    assert [s.mods for s in _sections(lab)] == [[], [spare]]


def _other_spelling(key: str) -> str:
    return key.replace("/", "\\")


def test_a_stale_key_in_another_spelling_does_not_block_an_edit(
    tmp_path: Path,
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    seps = _sections(lab)
    seps[0].mods += [
        _other_spelling(keys["unused"]),
        _other_spelling(keys["turret_loc"]),
    ]
    lab.write_separators(seps)
    args = ("enable", "UnusedMod", "--section", "Gear & Equipment", "--yes")
    assert _run(lab, *args) == 0
    assert _run(lab, "swap", "Turret Ammo Orders", "--yes") == 0
    assert _sections(lab)[0].mods == [keys["lua"]]
    assert _run(lab, "status") == 0


def test_disable_drops_the_key_in_any_spelling(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    t, a = _lettered(lab, "TA")
    lab.write_separators(
        [modfiles.Separator(id="1", title="One", after=t, mods=[_other_spelling(t), a])]
    )
    assert _run(lab, "disable", "T", "--yes") == 0
    assert _sections(lab)[0].mods == [a]


# --- Profiles: refusals, plan, the replaced copy -----------------------------


@pytest.mark.parametrize("text", [None, "<contentpackage name="])
def test_a_mod_with_no_readable_filelist_blocks_profiles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str | None
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "profile", "save", "good", "--yes") == 0
    good = (lab.state / "profiles" / "good.json").read_bytes()
    filelist = lab.local / "PurpleGrowLight" / "filelist.xml"
    filelist.unlink()
    if text is not None:
        filelist.write_text(text, encoding="utf-8")
    capsys.readouterr()

    assert _run(lab, "status") == 1
    (problem,) = [ln for ln in capsys.readouterr().out.splitlines() if "PROBLEM" in ln]
    assert "PurpleGrowLight" in problem
    for command in ("save", "apply"):
        (stop,) = _refused(lab, capsys, "profile", command, "good")
        assert "PurpleGrowLight" in stop
    assert (lab.state / "profiles" / "good.json").read_bytes() == good
    assert len(list((lab.state / "profiles").iterdir())) == 1

    # Turning the broken mod off is how the list gets repaired.
    assert _run(lab, "disable", "PurpleGrowLight", "--yes") == 0
    assert _run(lab, "status") == 0


def test_profile_apply_plan_shows_the_section_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    a, b, c, d = _lettered(lab, "ABCD")
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="Kept", mods=[a, b]),
            modfiles.Separator(id="2", title="Better Name", after=b, mods=[c]),
            modfiles.Separator(id="3", title="Brand New", after=c, mods=[d]),
        ]
    )
    assert _run(lab, "profile", "save", "target", "--yes") == 0
    lab.write_separators(
        [
            modfiles.Separator(id="1", title="Kept", mods=[a]),
            modfiles.Separator(id="2", title="Old Name", after=a, mods=[b, c]),
            modfiles.Separator(id="9", title="Dropped", after=c, mods=[d]),
        ]
    )
    capsys.readouterr()
    assert _run(lab, "profile", "apply", "target") == 0
    plan = [ln.strip() for ln in capsys.readouterr().out.splitlines()]
    assert "packages:  4 -> 4 (+0 / -0)" in plan
    assert "section added:   'Brand New'" in plan
    assert "section removed: 'Dropped'" in plan
    assert "section renamed: 'Old Name' -> 'Better Name'" in plan
    assert "B: section 'Old Name' -> 'Kept'" in plan
    assert "D: section 'Dropped' -> 'Brand New'" in plan
    assert not [ln for ln in plan if ln.startswith(("A:", "C:"))]

    assert _run(lab, "profile", "apply", "target", "--yes") == 0
    capsys.readouterr()
    assert _run(lab, "profile", "apply", "target") == 0
    assert "section" not in capsys.readouterr().out.replace("3 sections", "")


def test_profile_apply_plan_never_hides_a_separator_rewrite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    (a,) = _lettered(lab, "A")
    bare = [modfiles.Separator(id=n, title=f"S{n}", after=a) for n in ("2", "3")]
    first = modfiles.Separator(id="1", title="S1", mods=[a])
    lab.write_separators([first, *bare])
    assert _run(lab, "profile", "save", "p", "--yes") == 0
    lab.write_separators([first, *reversed(bare)])
    capsys.readouterr()
    assert _run(lab, "profile", "apply", "p") == 0
    assert "order of the sections" in capsys.readouterr().out
    first.mods.append("LocalMods/Gone/filelist.xml")
    lab.write_separators([first, *bare])
    assert _run(lab, "profile", "apply", "p") == 0
    assert "only disabled mods, fallback positions" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("old", "new", "moved"),
    [
        (["A 1", "B 2", "C 3"], ["A 1", "B 9", "C 3"], False),
        (["T 1", "U 2"], ["U 2", "T 9"], True),
    ],
)
def test_profile_apply_plan_knows_a_recreated_section_by_its_title(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    old: list[str],
    new: list[str],
    moved: bool,
) -> None:
    """A section made again has a new id, which says nothing about the order."""
    lab = ModLab(tmp_path)
    lab.write_config([])

    def write(sections: list[str]) -> None:
        pairs = [text.split() for text in sections]
        lab.write_separators([modfiles.Separator(id=i, title=t) for t, i in pairs])

    write(new)
    assert _run(lab, "profile", "save", "p", "--yes") == 0
    write(old)
    capsys.readouterr()
    assert _run(lab, "profile", "apply", "p") == 0
    out = capsys.readouterr().out
    assert ("order of the sections" in out) is moved
    assert "section added" not in out


def test_saving_over_a_profile_keeps_the_replaced_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    folder = lab.state / "profiles"
    assert _run(lab, "profile", "save", "main", "--yes") == 0
    assert "main.previous.json" not in capsys.readouterr().out
    first = (folder / "main.json").read_bytes()
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    capsys.readouterr()
    assert _run(lab, "profile", "save", "main") == 0
    assert "main.previous.json" in capsys.readouterr().out
    assert not (folder / "main.previous.json").exists()
    assert _run(lab, "profile", "save", "main", "--yes") == 0
    assert (folder / "main.previous.json").read_bytes() == first
    second = (folder / "main.json").read_bytes()
    assert _run(lab, "profile", "save", "main", "--yes") == 0
    assert (folder / "main.previous.json").read_bytes() == second  # one level

    capsys.readouterr()
    assert _run(lab, "profile", "list") == 0
    out = capsys.readouterr().out
    assert "(1):" in out
    assert "previous" not in out
    assert _run(lab, "clean") == 0


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (None, "no profile named 'p'"),
        ("{", "cannot read profile"),
        ("[]", "invalid format"),
        ('{"packages": {}}', "invalid format"),
        ('{"packages": [{"name": "x"}]}', "invalid package entry"),
        ('{"packages": [], "separators": 5}', "must be a list or null"),
        ('{"packages": [], "separators": [1]}', "invalid separator entry"),
        ('{"packages": [], "separators": [{"mods": [1]}]}', "invalid separator mods"),
    ],
)
def test_a_missing_or_malformed_profile_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str | None, shown: str
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    if text is not None:
        (lab.state / "profiles").mkdir()
        (lab.state / "profiles" / "p.json").write_text(text, encoding="utf-8")
    assert _run(lab, "profile", "show", "p") == 1
    assert shown in capsys.readouterr().err
    (stop,) = _refused(lab, capsys, "profile", "apply", "p")
    assert shown in stop


def test_profile_show_with_unsectioned_mods_and_without_separators(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    t, a = _lettered(lab, "TA")
    lab.write_separators([modfiles.Separator(id="1", title="One", after=t, mods=[a])])
    assert _run(lab, "profile", "save", "grouped", "--yes") == 0
    (lab.sep_dir / "Separators.xml").unlink()
    assert _run(lab, "profile", "save", "flat", "--yes") == 0
    capsys.readouterr()

    assert _run(lab, "profile", "show", "grouped") == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        "== One",
        f"  - A ({a})",
        "== (not in any separator)",
        f"  - T ({t})",
    ]
    assert _run(lab, "profile", "show", "flat") == 0
    assert capsys.readouterr().out.splitlines()[1:] == [
        f"   1. T ({t})",
        f"   2. A ({a})",
    ]


def test_profile_with_separators_applies_without_the_separator_mod(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    assert _run(lab, "profile", "save", "main", "--yes") == 0
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    (lab.sep_dir / "Separators.xml").unlink()
    capsys.readouterr()
    assert _run(lab, "profile", "apply", "main", "--yes") == 0
    assert "only config_player.xml will be changed" in capsys.readouterr().out
    assert keys["light"] in _order(lab)
    assert not (lab.sep_dir / "Separators.xml").exists()


# --- Files that change between the plan and the write ------------------------


@pytest.mark.parametrize(
    ("command", "changed"),
    [
        (("clean", "--remove", "UnusedMod"), "config_player.xml"),
        (("profile", "save", "late"), "config_player.xml"),
        (("profile", "save", "late"), "Separators.xml"),
    ],
)
def test_clean_and_profile_save_notice_the_games_exit_save(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: tuple[str, ...],
    changed: str,
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)

    def exits_now() -> bool:
        if changed == "config_player.xml":
            lab.write_config([(keys["unused"], "Unused Mod")])
        else:
            lab.write_separators([])
        return False

    code = modlist.main(
        [*command, "--yes", *lab.base_args()],
        is_game_running=exits_now,
        now_fn=lab.next_time,
    )
    assert code == 1
    err = capsys.readouterr().err
    assert "changed on disk" in err
    assert changed in err
    assert (lab.local / "UnusedMod").is_dir()
    assert list(lab.state.rglob("*.json")) == []


@pytest.mark.parametrize("when", ["during the copy", "after its digest"])
@pytest.mark.parametrize("name", ["late.txt", "Items/item.xml"])
def test_clean_across_drives_keeps_what_was_written_meanwhile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    when: str,
    name: str,
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    source = lab.local / "UnusedMod"
    for path in source.rglob("*.xml"):
        os.utime(path, (1_700_000_000, 1_700_000_000))
    real_copytree, real_digests = shutil.copytree, modops._digests

    def copytree(src: Path, dst: Path, *args: object, **kwargs: object) -> None:
        real_copytree(src, dst, *args, **kwargs)  # type: ignore[arg-type]
        if when == "during the copy" and Path(src) == source:
            (source / name).write_bytes(b"<Later />")

    def digests(folder: Path, names: object) -> dict[str, str]:
        found = real_digests(folder, names)  # type: ignore[arg-type]
        if when == "after its digest" and folder == source:
            (source / name).write_bytes(b"<Later />")
        return found

    monkeypatch.setattr(shutil, "copytree", copytree)
    monkeypatch.setattr(modops, "_digests", digests)
    _across_drives(monkeypatch, lab)
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "the original was left in place" in capsys.readouterr().err
    assert (source / name).read_bytes() == b"<Later />"
    assert (source / "filelist.xml").is_file()


def test_clean_across_drives_says_when_the_original_could_not_be_cleared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)

    def rmtree(path: Path) -> None:
        raise PermissionError(errno.EACCES, "in use", str(path))

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    _across_drives(monkeypatch, lab)
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    err = capsys.readouterr().err
    assert "copied whole to" in err
    assert "could not be cleared" in err
    (batch,) = (lab.state / "removed").iterdir()
    assert (batch / "UnusedMod/Items/item.xml").read_bytes() == b"<Items />"


# --- Writes that fail half way, and what is said afterwards ------------------


def test_success_names_only_the_files_that_were_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    assert (
        "verified: 5 enabled packages, "
        "config_player.xml and Separators.xml read back as written"
    ) in capsys.readouterr().out
    (lab.sep_dir / "Separators.xml").unlink()
    assert _run(lab, "disable", "Sonar Hotkeys", "--yes") == 0
    assert (
        "verified: 4 enabled packages, config_player.xml read back as written"
    ) in capsys.readouterr().out


def test_a_failed_rollback_names_the_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = _files(lab)

    def writer(path: Path, data: bytes) -> None:
        if path.name == "Separators.xml":
            raise OSError("disk full")
        path.write_bytes(data)

    def no_write(_path: Path, _data: bytes) -> None:
        raise OSError("still full")

    monkeypatch.setattr(modops, "write_bytes_atomic", no_write)
    assert _run(lab, "disable", "Purple Grow Light", "--yes", writer=writer) == 1
    err = capsys.readouterr().err
    (backup,) = modops.list_backups(lab.state)
    assert "disk full" in err
    assert "rollback failed (still full)" in err
    assert str(backup.path) in err
    assert (backup.path / "config_player.xml").read_bytes() == before[0]


def test_rollback_removes_a_file_that_was_not_there_before(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    config = (lab.game / "config_player.xml").read_bytes()
    separators = lab.sep_dir / "Separators.xml"
    separators.unlink()

    def interrupted(path: Path, data: bytes) -> None:
        modops.write_bytes_atomic(path, data)
        if path == separators:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _run(lab, "restore", "--yes", writer=interrupted)
    assert not separators.exists()
    assert (lab.game / "config_player.xml").read_bytes() == config


def test_a_check_that_fails_after_the_write_says_the_write_landed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    keys = _seed_standard(lab)
    real_catalog = modfiles.build_catalog
    calls: list[Path] = []

    def build_catalog(game_dir: Path, data_dir: Path) -> modfiles.ModCatalog:
        calls.append(game_dir)
        if len(calls) == 2:
            raise PermissionError(errno.EACCES, "denied", str(data_dir))
        return real_catalog(game_dir, data_dir)

    monkeypatch.setattr(modfiles, "build_catalog", build_catalog)
    assert _run(lab, "swap", "Turret Ammo Orders", "--yes") == 1
    err = capsys.readouterr().err
    assert keys["turret_loc"] in _order(lab)
    (backup,) = modops.list_backups(lab.state)
    assert "were written" in err
    assert "denied" in err
    assert str(backup.path) in err
    assert "status" in err


def test_restore_of_the_config_alone_leaves_a_damaged_separators_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    separators = lab.sep_dir / "Separators.xml"
    separators.unlink()
    config = (lab.game / "config_player.xml").read_bytes()
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    separators.write_text("<half", encoding="utf-8")
    capsys.readouterr()
    assert _run(lab, "restore", "--yes") == 0
    out = capsys.readouterr().out
    assert "note: " in out
    assert "is not valid XML" in out
    assert (lab.game / "config_player.xml").read_bytes() == config
    assert separators.read_text(encoding="utf-8") == "<half"


# --- Backups: which one, whose, in what order --------------------------------


def test_restore_and_pruning_keep_to_this_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab, other = ModLab(tmp_path / "mine"), ModLab(tmp_path / "other")
    other.state = lab.state
    for one in (lab, other):
        _seed_standard(one)
    before = _files(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    changed = _files(lab)
    for _ in range(5):
        other.next_time()
    assert _run(other, "disable", "Sonar Hotkeys", "--yes") == 0
    theirs, mine = (b.timestamp for b in modops.list_backups(lab.state))

    (stop,) = _refused(lab, capsys, "restore", theirs)
    assert "another install" in stop
    assert str(other.game) in stop
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) == before
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) == changed

    for _ in range(modops.MAX_BACKUPS + 3):
        modops.create_backup(
            other.state,
            other.game / "config_player.xml",
            other.sep_dir / "Separators.xml",
            reason="fill",
            now=other.next_time(),
        )
    names = [b.timestamp for b in modops.list_backups(lab.state)]
    assert mine in names
    assert len(names) == modops.MAX_BACKUPS + 3  # this install's three stay
    capsys.readouterr()
    assert _run(lab, "backups", "list") == 0
    lines = capsys.readouterr().out.splitlines()[1:]
    assert sum("other install" in ln for ln in lines) == modops.MAX_BACKUPS


def test_a_backup_that_does_not_say_whose_it_is_is_never_picked_unasked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = _files(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    (backup,) = modops.list_backups(lab.state)
    (backup.path / "meta.json").write_text("{", encoding="utf-8")
    (stop,) = _refused(lab, capsys, "restore")
    assert "no backup" in stop
    assert _run(lab, "restore", backup.timestamp, "--yes") == 0
    assert "does not say which install" in capsys.readouterr().out
    assert _files(lab) == before


def test_restore_of_a_deleted_config_and_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    before = _files(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    (lab.game / "config_player.xml").unlink()
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) == before
    capsys.readouterr()

    assert _run(lab, "backups", "list") == 0
    newest, oldest = capsys.readouterr().out.splitlines()[1:]
    assert "[Separators.xml]" in newest
    assert "[config_player.xml, Separators.xml]" in oldest
    without_config = modops.list_backups(lab.state)[0].timestamp
    (stop,) = _refused(lab, capsys, "restore", without_config)
    assert "is missing config_player.xml" in stop
    assert _run(lab, "restore", "--yes") == 0
    assert f"skipped {without_config}" in capsys.readouterr().out
    assert _files(lab) == before


@pytest.mark.parametrize("name", ["config_player.xml", "Separators.xml"])
def test_restore_refuses_a_damaged_backup(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    (backup,) = modops.list_backups(lab.state)
    (backup.path / name).write_text("<half", encoding="utf-8")
    (stop,) = _refused(lab, capsys, "restore")
    assert f"{name} invalid" in stop


def test_backups_in_the_repeated_daylight_saving_hour_keep_their_order(
    tmp_path: Path,
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)

    def disable(mod: str, at: str) -> None:
        code = modlist.main(
            ["disable", mod, "--yes", *lab.base_args()],
            is_game_running=lambda: False,
            now_fn=lambda: datetime.fromisoformat(at),
        )
        assert code == 0

    disable("Purple Grow Light", "2026-11-01T01:50:00-04:00")
    between = _files(lab)
    disable("Sonar Hotkeys", "2026-11-01T01:10:00-05:00")  # 20 minutes later
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) == between


def test_pruning_never_takes_the_backup_just_made(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    config, separators = lab.game / "config_player.xml", lab.sep_dir / "Separators.xml"
    times = [lab.next_time() for _ in range(modops.MAX_BACKUPS + 1)]
    made = [
        modops.create_backup(lab.state, config, separators, reason="r", now=now)
        for now in (*times[1:], times[0])  # the clock was set back before the last one
    ]
    assert made[-1].is_dir()
    assert not made[0].exists()
    assert len(modops.list_backups(lab.state)) == modops.MAX_BACKUPS


def test_two_writes_in_one_second_make_two_backups(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    now = lab.next_time()
    lab.next_time = lambda: now  # type: ignore[method-assign]
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    between = _files(lab)
    assert _run(lab, "disable", "Sonar Hotkeys", "--yes") == 0
    second, first = (b.timestamp for b in modops.list_backups(lab.state))
    assert second == f"{first}-01"
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) == between


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_a_write_keeps_the_mode_of_the_file(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    paths = (lab.game / "config_player.xml", lab.sep_dir / "Separators.xml")
    for path, mode in zip(paths, (0o644, 0o664)):
        path.chmod(mode)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    assert [path.stat().st_mode & 0o777 for path in paths] == [0o644, 0o664]


def test_backups_sort_by_when_they_were_made_not_by_folder_name(
    tmp_path: Path,
) -> None:
    """Early versions named the folder in local time, which can lie ahead of UTC."""
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    assert _run(lab, "disable", "Purple Grow Light", "--yes") == 0
    (old,) = modops.list_backups(lab.state)
    early = old.path.with_name("20990101-000000")
    old.path.rename(early)
    before_second = _files(lab)
    assert _run(lab, "disable", "Sonar Hotkeys", "--yes") == 0
    _newest, oldest = modops.list_backups(lab.state)
    assert oldest.path == early
    assert _run(lab, "restore", "--yes") == 0
    assert _files(lab) == before_second

    config, seps = lab.game / "config_player.xml", lab.sep_dir / "Separators.xml"
    made = modops.create_backup(
        lab.state, config, seps, reason="fill", now=lab.next_time(), keep=2
    )
    left = [b.path for b in modops.list_backups(lab.state)]
    assert left[0] == made
    assert len(left) == 2
    assert early not in left


def test_a_backup_without_a_readable_time_sorts_by_its_name(tmp_path: Path) -> None:
    lab = ModLab(tmp_path)
    names = [
        "20260102-000000",
        "20260101-000000-01",
        "20260101-000000",
        "20269999-000000",
    ]
    for name in names:
        folder = lab.state / "backups" / name
        folder.mkdir(parents=True)
        (folder / "meta.json").write_text('{"createdAt": "soon"}', encoding="utf-8")
    assert [b.timestamp for b in modops.list_backups(lab.state)] == names


def test_a_backup_knows_its_install_however_the_path_is_spelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    monkeypatch.chdir(lab.game.parent)
    modops.create_backup(
        lab.state,
        Path(lab.game.name) / "config_player.xml",
        lab.sep_dir / "Separators.xml",
        reason="relative",
        now=lab.next_time(),
    )
    monkeypatch.chdir(tmp_path.parent)
    (backup,) = modops.list_backups(lab.state)
    assert backup.is_of(lab.game / "config_player.xml")
    alias = tmp_path / "alias"
    _link_folder(alias, lab.game)
    assert backup.is_of(alias / "config_player.xml")


def test_clean_across_drives_stops_at_a_link_added_during_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    _seed_standard(lab)
    source, outside = lab.local / "UnusedMod", tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    real_digests = modops._digests

    def digests(folder: Path, names: object) -> dict[str, str]:
        if folder == source:
            _link_folder(source / "late", outside)
        return real_digests(folder, names)  # type: ignore[arg-type]

    monkeypatch.setattr(modops, "_digests", digests)
    _across_drives(monkeypatch, lab)
    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    assert "changed while it was copied" in capsys.readouterr().err
    assert (source / "filelist.xml").is_file()
    assert (outside / "keep.txt").read_text("utf-8") == "keep"


def test_profile_apply_plan_shows_moves_into_and_out_of_no_section(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lab = ModLab(tmp_path)
    a, b, c = _lettered(lab, "ABC")
    lab.write_separators([modfiles.Separator(id="1", title="S", after=a, mods=[b, c])])
    assert _run(lab, "profile", "save", "target", "--yes") == 0
    lab.write_config([(a, "A"), (b, "B")])  # C is off, so it is an added mod
    lab.write_separators([modfiles.Separator(id="1", title="S", mods=[a, b])])
    capsys.readouterr()

    def section_lines() -> list[str]:
        lines = (ln.strip() for ln in capsys.readouterr().out.splitlines())
        return [ln for ln in lines if re.match(r"[ABC]: section ", ln)]

    assert _run(lab, "profile", "apply", "target") == 0
    (out_of,) = section_lines()
    assert out_of.startswith("A: section 'S' -> ")

    assert _run(lab, "profile", "save", "all in S", "--yes") == 0
    assert _run(lab, "profile", "apply", "target", "--yes") == 0
    capsys.readouterr()
    assert _run(lab, "profile", "apply", "all in S") == 0
    (into,) = section_lines()
    assert into.startswith("A: section ")
    assert into.endswith(" -> 'S'")
