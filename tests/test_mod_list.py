"""Tests for the baro-mod-list skill: parsing, rewrites, CLI commands, profiles, clean, backups."""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import modfiles
import modlist
import modops
import pytest
from modlistfixtures import ModLab, make_config_xml, make_separators_xml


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


def test_backup_rotation_keeps_newest_20_and_restore(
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
    assert "TurretAmmoOrders" in out
    assert "Held by saved profiles" in out
    assert "UnusedMod" in out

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


# --- Byte-level helpers and cases the first pass missed ----------------------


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
    """The game rewrites config_player.xml as it exits, right before our check passes."""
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
    for command in ("enable", "disable", "move", "swap", "clean", "restore"):
        with pytest.raises(SystemExit):
            modlist.main([command, "--help"])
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
    ],
)
def test_clean_stops_when_a_list_entry_cannot_be_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], entry: bytes
) -> None:
    """An entry the parser skips may be an enabled mod, so no folder counts as unused."""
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
    assert "cannot tell which LocalMods folders are enabled" in listing
    assert "UnusedMod" not in listing

    assert _run(lab, "clean", "--remove", "UnusedMod", "--yes") == 1
    stops = [ln for ln in capsys.readouterr().out.splitlines() if "STOP:" in ln]
    assert len(stops) == 1
    assert "cannot tell which LocalMods folders are enabled" in stops[0]
    assert sorted(p.relative_to(lab.game) for p in lab.game.rglob("*")) == before
    assert not (lab.state / "removed").exists()
