"""Tests for `modlist.py update`: Steam's metadata, the state of each mod, and the install."""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path

import modfiles
import modlist
import modops
import modupdate
import pytest
from modlistfixtures import ModLab

needs_pwsh = pytest.mark.skipif(
    shutil.which("pwsh") is None, reason="PowerShell 7 (pwsh) is not installed"
)


@pytest.fixture(autouse=True)
def _no_game_dir_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's own BAROTRAUMA_DIR out of every test."""
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)


@pytest.fixture
def lab(tmp_path: Path) -> ModLab:
    return ModLab(tmp_path)


def _copy_build(mod: modupdate.ModUpdate, dest: Path) -> None:
    """Stand in for build_install.ps1: the same files, with installtime in filelist.xml."""
    shutil.copytree(mod.download, dest, ignore=shutil.ignore_patterns(".*"))
    assert mod.item is not None
    root = ET.parse(dest / "filelist.xml").getroot()
    root.set("installtime", str(mod.item.latest_time))
    ET.ElementTree(root).write(dest / "filelist.xml", encoding="utf-8")


def _update(
    lab: ModLab,
    *args: str,
    running: Callable[[], bool] = lambda: False,
    builder: modupdate.Builder | None = _copy_build,
) -> int:
    return modlist.main(
        ["update", *args, "--workshop-dir", str(lab.steam), *lab.base_args()],
        is_game_running=running,
        now_fn=lab.next_time,
        builder=builder,
    )


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def _version(lab: ModLab, workshop_id: str) -> str:
    return modfiles.read_filelist_attrs(lab.workshop / workshop_id / "filelist.xml")[
        "modversion"
    ]


def _staging(lab: ModLab) -> Path:
    return lab.data / modupdate.STAGING_REL


def _two_behind(lab: ModLab) -> None:
    """Enable Alpha [1] and Beta [2], both with a newer download."""
    alpha = lab.add_update("1", "Alpha", old_files={"Lua/a.lua": b"old"})
    beta = lab.add_update("2", "Beta")
    lab.write_config([(alpha, "Alpha"), (beta, "Beta")])
    lab.write_separators([modfiles.Separator(id="s", title="All", mods=[alpha, beta])])


# --- Steam's metadata ---------------------------------------------------------


def test_keyvalues_with_escapes_and_nesting() -> None:
    text = '"a"\t"1"\r\n"b"\n{\n\t"c" "x \\"y\\" \\\\z\\n{"\n\t"d" { "e" { } }\n}\n'
    assert modupdate.parse_keyvalues(text) == {
        "a": "1",
        "b": {"c": 'x "y" \\z\n{', "d": {"e": {}}},
    }


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('"a" { "b" "1"', "ends too early"),
        ('"a"', "ends too early"),
        ('"a" "1" }', "too many"),
        ('"a" { "b" }', "has no value"),
        ('{ "a" "1" }', "without a name"),
        ('"a" "1" "a" "2"', "twice"),
        ('"a"\n"b', "without an end on line 2"),
        ('"a" "\\q"', "unknown escape"),
        ('"a" 1', "unexpected '1'"),
    ],
)
def test_malformed_keyvalues_stop(text: str, message: str) -> None:
    with pytest.raises(modfiles.ModListError, match=message):
        modupdate.parse_keyvalues(text)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (None, "cannot read"),
        ('"AppWorkshop" { "appid" "602960"', "ends too early"),
        ('"AppWorkshop" { "appid" "294100" }', "not about app 602960"),
        (
            '"AppWorkshop" { "appid" "602960" "WorkshopItemsInstalled" "x" }',
            "not a block",
        ),
    ],
)
def test_unusable_metadata_is_an_error_not_an_empty_list(
    lab: ModLab, capsys: pytest.CaptureFixture[str], text: str | None, message: str
) -> None:
    _two_behind(lab)
    acf = lab.write_acf()
    if text is None:
        acf.unlink()
    else:
        acf.write_text(text, encoding="utf-8")
    assert _update(lab) == 2
    assert message in capsys.readouterr().err


def test_the_workshop_folder_comes_from_flag_then_config_then_game_folder(
    lab: ModLab, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"workshopDir": str(lab.steam)}), encoding="utf-8")
    base = ["update", *lab.base_args()]
    assert modlist.main([*base, "--config", str(config)]) == 0
    missing = str(tmp_path / "nowhere")
    assert (
        modlist.main([*base, "--config", str(config), "--workshop-dir", missing]) == 2
    )
    assert missing in capsys.readouterr().err
    paths = modfiles.resolve_paths(
        game_dir=tmp_path / "steamapps" / "common" / "Barotrauma", data_dir=lab.data
    )
    assert Path(paths["workshopDir"]) == tmp_path / "steamapps" / "workshop"


# --- The state of each mod ----------------------------------------------------


@pytest.mark.parametrize(
    ("install_time", "old", "latest_time", "state", "missing"),
    [
        ("100", "1.0", "200", "update ready", False),
        ("100", "2.0", "200", "update ready", False),  # the game goes by the time alone
        ("200", "1.0", "200", "current", False),
        ("300", "1.0", "200", "current", False),
        (None, "1.0", "200", "update ready", True),
        (None, "2.0", "200", "current", True),
        ("0", "1.0", "200", "update ready", True),
        ("soon", "2.0", "200", "current", True),
        ("2021Y 13M 20D 21HR 07MIN 29SEC UTC", "2.0", "200", "current", True),
        (
            "2021Y 02M 20D 21HR 07MIN 29SEC UTC+99999999999",
            "2.0",
            "200",
            "current",
            True,
        ),
        # The game's words for 1613855249 in Unix seconds, then with a time zone.
        ("2021Y 02M 20D 21HR 07MIN 29SEC", "2.0", "1613855250", "update ready", False),
        ("2021Y 02M 20D 21HR 07MIN 29SEC UTC", "1.0", "1613855249", "current", False),
        ("2021Y 02M 20D 23HR 07MIN 29SEC UTC+2", "1.0", "1613855249", "current", False),
        (
            *("2021Y 02M 20D 23HR 07MIN 29SEC UTC+2", "2.0", "1613855250"),
            *("update ready", False),
        ),
        (
            *("2021Y 02M 20D 15HR 37MIN 29SEC UTC-5:30", "1.0", "1613855249"),
            *("current", False),
        ),
        (
            *("2021Y 02M 20D 15HR 37MIN 29SEC UTC-5:30", "2.0", "1613855250"),
            *("update ready", False),
        ),
    ],
)
def test_state_by_install_time_then_modversion(
    lab: ModLab,
    capsys: pytest.CaptureFixture[str],
    install_time: str | None,
    old: str,
    latest_time: str,
    state: str,
    missing: bool,
) -> None:
    key = lab.add_update(
        "1", "Alpha", old=old, install_time=install_time, latest_time=latest_time
    )
    lab.write_config([(key, "Alpha")])
    assert _update(lab, "--json") == 0
    (mod,) = json.loads(capsys.readouterr().out)["mods"]
    assert (mod["state"], mod["installTimeMissing"]) == (state, missing)
    assert (mod["installedVersion"], mod["newVersion"]) == (old, "2.0")
    assert _update(lab) == 0
    out = capsys.readouterr().out
    assert ("install time missing" in out) == missing
    assert f"current: {int(state == 'current')}\n" in out


@pytest.mark.parametrize(
    ("old", "new", "state", "reason"),
    [
        ("1.9", "1.10", "update ready", None),
        ("1.2", "1.2.0", "current", None),
        ("1.2a", "1.2a", "current", None),
        ("1.10", "1.9", "unknown", "looks newer than the download"),
        ("1.2.1", "1.2", "unknown", "looks newer than the download"),
        ("1.2a", "1.2b", "unknown", "do not say which copy is newer"),
    ],
)
def test_without_an_install_time_a_copy_never_goes_back(
    lab: ModLab,
    capsys: pytest.CaptureFixture[str],
    old: str,
    new: str,
    state: str,
    reason: str | None,
) -> None:
    key = lab.add_update("1", "Alpha", old=old, new=new, install_time=None)
    lab.write_config([(key, "Alpha")])
    assert _update(lab, "--json") == 0
    (mod,) = json.loads(capsys.readouterr().out)["mods"]
    assert mod["state"] == state
    assert reason is None or reason in mod["reason"]
    assert _update(lab, "--yes") == 0
    assert _version(lab, "1") == (new if state == "update ready" else old)


def test_a_missing_modversion_is_the_games_default(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    key = lab.add_update("1", "Alpha", new="1.0.0", install_time=None)
    lab.add_mod_copy(lab.workshop / "1", {"name": "Alpha"})
    lab.write_config([(key, "Alpha")])
    assert _update(lab, "--json") == 0
    (mod,) = json.loads(capsys.readouterr().out)["mods"]
    assert (mod["state"], mod["installedVersion"]) == ("current", "1.0.0")
    for version in ({}, {"modversion": ""}):
        lab.add_mod_copy(lab.download("1"), {"name": "Alpha", **version})
        assert _update(lab, "--json") == 0
        (mod,) = json.loads(capsys.readouterr().out)["mods"]
        assert (mod["state"], mod["newVersion"]) == ("current", "1.0.0")


def _not_downloaded(lab: ModLab) -> None:
    lab.items["1"]["latest_manifest"] = "12"


def _no_metadata(lab: ModLab) -> None:
    del lab.items["1"]


def _never_downloaded(lab: ModLab) -> None:
    lab.items["1"].pop("manifest")


def _download_gone(lab: ModLab) -> None:
    shutil.rmtree(lab.download("1"))


def _download_unreadable(lab: ModLab) -> None:
    (lab.download("1") / "filelist.xml").write_text("<contentpackage", encoding="utf-8")


def _installed_unreadable(lab: ModLab) -> None:
    (lab.workshop / "1" / "filelist.xml").write_text("<x", encoding="utf-8")


def _game_was_copying(lab: ModLab) -> None:
    (lab.workshop / "1" / ".copying").write_bytes(b"\0")


def _not_installed(lab: ModLab) -> None:
    shutil.rmtree(lab.workshop / "1")


@pytest.mark.parametrize(
    ("change", "state", "reason"),
    [
        (_not_downloaded, "waiting for Steam", "let Steam finish downloading"),
        (_no_metadata, "unknown", "does not say what the latest version is"),
        (_never_downloaded, "unknown", "has not downloaded it"),
        (_download_gone, "unknown", "the download is missing"),
        (_download_unreadable, "unknown", "of the download cannot be read"),
        (_installed_unreadable, "unknown", "the installed filelist.xml cannot be read"),
        (_game_was_copying, "unknown", "the game did not finish installing it"),
        (_not_installed, "unknown", "the game does first installs"),
    ],
)
def test_a_mod_that_is_not_ready_is_never_installed(
    lab: ModLab,
    capsys: pytest.CaptureFixture[str],
    change: Callable[[ModLab], None],
    state: str,
    reason: str,
) -> None:
    _two_behind(lab)
    change(lab)
    lab.write_acf()
    before = _tree(lab.workshop / "1")
    assert _update(lab, "--yes") == 0  # not asked for by name
    out = capsys.readouterr().out
    assert f", {state} (" in out
    assert reason in out
    assert _tree(lab.workshop / "1") == before
    assert _version(lab, "2") == "2.0"
    assert _update(lab, "1") == 1
    assert reason in capsys.readouterr().out


# --- Which mods ---------------------------------------------------------------


def test_without_a_name_only_enabled_mods_are_looked_at(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    alpha = lab.add_update("1", "Alpha")
    lab.add_update("2", "Beta")
    local = lab.add_local("BetaLocal", "Beta", workshop_id="2")
    lab.write_config([(alpha, "Alpha"), (local, "Beta")])
    assert _update(lab) == 0
    out = capsys.readouterr().out
    assert "Alpha [1]: 1.0 -> 2.0, update ready" in out
    assert "Beta" not in out
    # By name it is the Workshop copy, though the local one is enabled.
    assert _update(lab, "beta", "2", "--yes") == 0
    assert capsys.readouterr().out.count("installed: Beta [2] 1.0 -> 2.0") == 1
    assert (_version(lab, "1"), _version(lab, "2")) == ("1.0", "2.0")


def test_an_unclear_or_unknown_name_stops_only_itself(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    lab.add_update("3", "Twin")
    lab.add_update("4", "Twin")
    lab.items["5"] = lab.items["1"]
    lab.write_acf()
    assert _update(lab, "Twin", "Nothing", "5", "Alpha", "--yes") == 1
    out = capsys.readouterr().out
    assert "STOP: 'Twin': matches several installed mods" in out
    assert "STOP: 'Nothing': no installed mod" in out
    assert "STOP: '5': no installed copy yet" in out
    assert (_version(lab, "1"), _version(lab, "2")) == ("2.0", "1.0")
    assert (_version(lab, "3"), _version(lab, "4")) == ("1.0", "1.0")


def test_a_current_mod_asked_for_by_name_is_no_problem(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    lab.write_config([(lab.add_update("1", "Alpha", install_time="200"), "Alpha")])
    assert _update(lab, "Alpha", "--yes") == 0
    assert "no update to install" in capsys.readouterr().out


# --- Refusals -----------------------------------------------------------------


def test_a_workshop_core_package_is_looked_at_too(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    core = lab.add_update("7", "Total Conversion")
    lab.add_update("8", "Not Enabled")
    config = lab.write_config([])
    text = config.read_text(encoding="utf-8")
    assert "Content/ContentPackages/Vanilla.xml" in text
    config.write_text(
        text.replace("Content/ContentPackages/Vanilla.xml", core), encoding="utf-8"
    )
    assert _update(lab, "--yes") == 0
    out = capsys.readouterr().out
    assert "installed: Total Conversion [7] 1.0 -> 2.0" in out
    assert "not enabled, so not checked: 1 " in out
    assert (_version(lab, "7"), _version(lab, "8")) == ("2.0", "1.0")


def test_unknown_content_in_the_mod_list_is_noted(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    config = lab.game / "config_player.xml"
    text = config.read_text(encoding="utf-8")
    config.write_text(
        text.replace("</regularpackages>", '<mystery path="x" /></regularpackages>'),
        encoding="utf-8",
    )
    assert _update(lab) == 0
    assert "an enabled mod may be missing here" in capsys.readouterr().out
    assert _update(lab, "Alpha") == 0
    assert "may be missing here" not in capsys.readouterr().out


def test_the_listing_works_while_the_game_runs(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    assert _update(lab, running=lambda: True) == 0
    out = capsys.readouterr().out
    assert "Alpha [1]: 1.0 -> 2.0, update ready" in out
    assert "by what Steam knew at " in out


def _nameless(lab: ModLab, monkeypatch: pytest.MonkeyPatch) -> None:
    lab.add_mod_copy(lab.download("1"), {"modversion": "2.0"})


def _wrong_size(lab: ModLab, monkeypatch: pytest.MonkeyPatch) -> None:
    lab.items["1"]["size"] = "5"
    lab.write_acf()


def _vanishing_file(lab: ModLab, monkeypatch: pytest.MonkeyPatch) -> None:
    scan = modops._scan_no_follow

    def fail(folder: Path) -> object:
        if folder == lab.workshop / "1":
            raise FileNotFoundError("gone")
        return scan(folder)

    monkeypatch.setattr(modops, "_scan_no_follow", fail)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_nameless, "the download has no name"),
        (_wrong_size, "Steam says 5, so it is not complete"),
        (_vanishing_file, "its files cannot be read (gone)"),
    ],
)
def test_a_refused_mod_does_not_stop_the_others(
    lab: ModLab,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    change: Callable[[ModLab, pytest.MonkeyPatch], None],
    reason: str,
) -> None:
    _two_behind(lab)
    change(lab, monkeypatch)
    assert _update(lab, "--yes") == 0
    assert reason in capsys.readouterr().out
    assert (_version(lab, "1"), _version(lab, "2")) == ("1.0", "2.0")
    assert _update(lab, "1", "--json") == 1
    (mod,) = json.loads(capsys.readouterr().out)["mods"]
    assert mod["refused"] is True


def test_a_download_of_the_right_size_is_installed(lab: ModLab) -> None:
    _two_behind(lab)
    files = _tree(lab.download("1")).values()
    lab.items["1"]["size"] = str(sum(map(len, files)))
    lab.write_acf()
    assert _update(lab, "1", "--yes") == 0
    assert _version(lab, "1") == "2.0"


def test_a_folder_that_is_not_named_after_an_id_is_unknown(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    lab.write_config([])
    lab.add_mod_copy(lab.workshop / "backup", {"name": "Old One"})
    lab.write_acf()
    assert _update(lab, "Old One", "--yes") == 1
    assert "the name of its folder is not a Workshop id" in capsys.readouterr().out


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


def _link_whole(lab: ModLab, folder: Path) -> None:
    target = lab.root / "elsewhere"
    os.rename(folder, target)
    _link_folder(folder, target)


def _link_inside(lab: ModLab, folder: Path) -> None:
    target = lab.root / "elsewhere"
    lab.add_mod_copy(target, {})
    _link_folder(folder / "Sub", target)


@pytest.mark.parametrize("which", ["installed", "download"])
@pytest.mark.parametrize(
    ("link", "reason"), [(_link_whole, "is a link"), (_link_inside, "a link inside")]
)
def test_links_are_refused_and_the_rest_installed(
    lab: ModLab,
    capsys: pytest.CaptureFixture[str],
    which: str,
    link: Callable[[ModLab, Path], None],
    reason: str,
) -> None:
    _two_behind(lab)
    link(lab, lab.workshop / "1" if which == "installed" else lab.download("1"))
    assert _update(lab, "--yes") == 0
    out = capsys.readouterr().out
    assert "STOP: Alpha [1]" in out
    assert reason in out
    assert (_version(lab, "1"), _version(lab, "2")) == ("1.0", "2.0")
    assert (lab.root / "elsewhere" / "filelist.xml").is_file()
    assert _update(lab, "Alpha", "--yes") == 1


@pytest.mark.parametrize(
    ("game_version", "own", "refused"),
    [
        ("0.18.2.9", "1.15.41.0", "old path fixes"),
        ("0.18.3", "1.15.41.0", "old path fixes"),  # .NET puts it below 0.18.3.0
        ("0.18.3.0", "1.15.41.0", None),
        ("soon", "1.15.41.0", None),  # the game takes its own version then
        ("soon", None, "the game's own was not found"),
    ],
)
def test_mods_for_very_old_game_versions_are_left_to_the_game(
    lab: ModLab,
    capsys: pytest.CaptureFixture[str],
    game_version: str,
    own: str | None,
    refused: str | None,
) -> None:
    lab.write_config(
        [(lab.add_update("1", "Alpha", game_version=game_version), "Alpha")]
    )
    if own is not None:
        vanilla = lab.game / "Content" / "ContentPackages" / "Vanilla.xml"
        vanilla.parent.mkdir(parents=True)
        vanilla.write_text(f'<contentpackage gameversion="{own}" />', encoding="utf-8")
    assert _update(lab, "Alpha", "--yes") == (1 if refused else 0)
    out = capsys.readouterr().out
    assert _version(lab, "1") == ("1.0" if refused else "2.0")
    if refused:
        assert refused in out


# --- Installing ---------------------------------------------------------------


def test_update_installs_in_place_and_keeps_the_old_copies(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    old = {name: _tree(lab.workshop / name) for name in ("1", "2")}
    lists = [
        (path, path.read_bytes())
        for path in (lab.game / "config_player.xml", lab.sep_dir / "Separators.xml")
    ]
    everything = _tree(lab.root)
    assert _update(lab) == 0
    assert (
        "dry run: nothing was changed (add --yes to apply)" in capsys.readouterr().out
    )
    assert _tree(lab.root) == everything

    assert _update(lab, "--yes") == 0
    out = capsys.readouterr().out
    assert "installed: Alpha [1] 1.0 -> 2.0" in out
    assert "config_player.xml and Separators.xml: unchanged" in out
    assert all(path.read_bytes() == data for path, data in lists)
    (archive,) = (lab.state / "updates").iterdir()
    assert str(archive / "1") in out
    assert {name: _tree(archive / name) for name in ("1", "2")} == old
    assert not _staging(lab).exists()

    assert _update(lab) == 0
    assert "current: 2" in capsys.readouterr().out


def test_leftover_code_is_dropped_and_other_leftovers_stay(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    old_files = {
        "Lua/gone.lua": b"stale",
        "Items/gone.XML": b"<Items />",
        "gone.cs": b"stale",
        "bin/gone.dll": b"stale",
        "config.json": b"mine",
        "Logs/run.log": b"mine",
        ".settings": b"mine",
        "both.txt": b"old",
        "place": b"in the way of a folder",
        "thing/a.txt": b"below a new file",
    }
    new_files = {
        "Lua/new.lua": b"new",
        "both.txt": b"new",
        "place/b.txt": b"new",
        "thing": b"new",
        ".git/config": b"hidden",
        ".settings": b"hidden, so the game does not install it",
    }
    key = lab.add_update("1", "Alpha", old_files=old_files, new_files=new_files)
    lab.write_config([(key, "Alpha")])
    assert _update(lab, "--json") == 0
    (mod,) = json.loads(capsys.readouterr().out)["mods"]
    dropped = {
        *("Items/gone.XML", "Lua/gone.lua", "bin/gone.dll", "gone.cs"),
        *("place", "thing/a.txt"),
    }
    assert set(mod["dropped"]) == dropped
    assert mod["kept"] == [".settings", "Logs/run.log", "config.json"]
    assert _update(lab, "--yes") == 0
    out = capsys.readouterr().out
    assert "drops 6 file(s) the new version does not have: " in out
    assert " and 1 more" in out
    assert "keeps 3 file(s)" in out
    now = _tree(lab.workshop / "1")
    del now["filelist.xml"]
    kept = {name: old_files[name] for name in mod["kept"]}
    shipped = {k: v for k, v in new_files.items() if not k.startswith(".")}
    assert now == {**kept, **shipped}
    (archive,) = (lab.state / "updates").iterdir()
    assert old_files.items() <= _tree(archive / "1").items()


@pytest.mark.skipif(
    os.name != "nt", reason="names that differ by case alone are two files"
)
def test_names_changed_by_case_alone(lab: ModLab) -> None:
    """A renamed file is no leftover, and a leftover may land in a renamed folder."""
    key = lab.add_update(
        "1",
        "Alpha",
        old_files={"Readme.txt": b"old", "Items/old.png": b"kept"},
        new_files={"readme.txt": b"new", "items/new.png": b"new"},
    )
    lab.write_config([(key, "Alpha")])
    assert _update(lab, "--yes") == 0
    now = _tree(lab.workshop / "1")
    del now["filelist.xml"]
    assert now == {
        "readme.txt": b"new",
        "items/new.png": b"new",
        "items/old.png": b"kept",
    }


@pytest.mark.parametrize("closed_checks", [0, 1, 2])
def test_the_game_is_checked_before_each_swap(
    lab: ModLab, capsys: pytest.CaptureFixture[str], closed_checks: int
) -> None:
    """Checks: one before the build, then one right before each mod."""
    _two_behind(lab)
    answers = iter([False] * closed_checks + [True] * 9)
    assert _update(lab, "--yes", running=lambda: next(answers)) == 1
    captured = capsys.readouterr()
    assert "Barotrauma is running" in captured.out + captured.err
    installed = max(closed_checks - 1, 0)
    versions = [_version(lab, "1"), _version(lab, "2")]
    assert versions == ["2.0"] * installed + ["1.0"] * (2 - installed)
    assert not _staging(lab).exists()
    assert len(list((lab.state / "updates").glob("*"))) == bool(installed)


def _fail_rename_to(
    monkeypatch: pytest.MonkeyPatch, *targets: tuple[Path, BaseException]
) -> None:
    """Make the next rename to each of these places fail; a folder may be listed again."""
    waiting = list(targets)
    real_rename = os.rename

    def rename(src: str | Path, dst: str | Path) -> None:
        for target in waiting:
            if Path(dst) == target[0]:
                waiting.remove(target)
                raise target[1]
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", rename)


def test_a_folder_in_use_says_that_nothing_changed(
    lab: ModLab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    before = _tree(lab.workshop / "1")
    real_rename = os.rename

    def rename(src: str | Path, dst: str | Path) -> None:
        if Path(src) == lab.workshop / "1":
            raise PermissionError("in use")
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", rename)
    assert _update(lab, "--yes", "--json") == 1
    captured = capsys.readouterr()
    assert "could not be moved (in use); nothing was changed" in captured.err
    assert "by hand" not in captured.err
    alpha, beta = json.loads(captured.out)["mods"]
    assert (alpha["updated"], beta["updated"]) == (False, True)
    assert "nothing was changed" in alpha["error"]
    assert _tree(lab.workshop / "1") == before


def test_ctrl_c_stops_the_run_even_when_the_old_copy_cannot_go_back(
    lab: ModLab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    place = lab.workshop / "2"
    _fail_rename_to(monkeypatch, (place, KeyboardInterrupt()), (place, OSError("no")))
    with pytest.raises(KeyboardInterrupt):
        _update(lab, "--yes", "--json")
    result = json.loads(capsys.readouterr().out)
    assert result["stopped"] == "interrupted"
    assert [mod["updated"] for mod in result["mods"]] == [True, False]
    (note,) = result["notes"]
    (old,) = _staging(lab).glob("*/old/2")
    assert str(old) in note


def test_a_failed_second_rename_puts_the_old_copy_back(
    lab: ModLab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    before = _tree(lab.workshop / "1")
    _fail_rename_to(monkeypatch, (lab.workshop / "1", PermissionError("in use")))
    assert _update(lab, "--yes") == 1
    assert "in use; the old copy was put back" in capsys.readouterr().err
    assert _tree(lab.workshop / "1") == before
    assert _version(lab, "2") == "2.0"
    assert not _staging(lab).exists()


def test_ctrl_c_between_the_renames_puts_the_old_copy_back(
    lab: ModLab, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_behind(lab)
    before = _tree(lab.workshop)
    _fail_rename_to(monkeypatch, (lab.workshop / "1", KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        _update(lab, "--yes")
    assert _tree(lab.workshop) == before
    assert not _staging(lab).exists()


def test_a_mod_that_reads_back_different_is_put_back(
    lab: ModLab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    before = _tree(lab.workshop / "1")
    real_rename = os.rename

    def rename(src: Path, dst: Path) -> None:
        real_rename(src, dst)
        if dst == lab.workshop / "1" and src.parent.name == "new":
            (dst / "filelist.xml").write_bytes(b"damaged")

    monkeypatch.setattr(os, "rename", rename)
    assert _update(lab, "--yes") == 1
    err = capsys.readouterr().err
    assert "differ from the ones that were built; the old copy was put back" in err
    assert _tree(lab.workshop / "1") == before
    assert _version(lab, "2") == "2.0"


def test_an_old_copy_that_cannot_go_back_is_kept_and_named(
    lab: ModLab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The state an interrupted run leaves: later runs say where the copy is and leave it."""
    _two_behind(lab)
    before = _tree(lab.workshop / "1")
    place = lab.workshop / "1"
    _fail_rename_to(monkeypatch, (place, OSError("first")), (place, OSError("second")))
    assert _update(lab, "--yes") == 1
    captured = capsys.readouterr()
    (old,) = _staging(lab).glob("*/old/1")
    assert f"it is at {old}, move it to {place} by hand" in captured.err
    assert _tree(old) == before

    assert _update(lab, "--yes") == 1
    out = capsys.readouterr().out
    assert "== update: STOPPED" in out
    assert f"left the old copy of 1 at {old}; nothing is installed at {place}" in out
    assert "before you start the game" in out
    assert "can be deleted" not in out
    assert f"Alpha [1]: installed ?, unknown ({modupdate.STRANDED})" in out

    assert modlist.main(["status", *lab.base_args()]) == 1
    assert f"left the old copy of 1 at {old}" in capsys.readouterr().out
    lab.write_config([(lab.add_update("2", "Beta"), "Beta")])
    assert _update(lab, "1") == 1  # not enabled now, and named by its id
    out = capsys.readouterr().out
    assert f"STOP: '1': {modupdate.STRANDED}" in out
    assert "first installs" not in out
    assert _update(lab) == 1  # also when it is not one of the mods looked at

    lab.write_acf().write_text("cut off", encoding="utf-8")
    assert _update(lab) == 2
    assert f"left the old copy of 1 at {old}" in capsys.readouterr().err
    lab.write_config([(lab.add_update("1", "Alpha"), "Alpha")])
    assert _update(lab, "--yes") == 0
    assert "a copy is installed" in capsys.readouterr().out
    assert _tree(old) == before


def test_a_half_built_staging_folder_is_reported(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    run = _staging(lab) / "20260101-000000"
    (run / "new" / "1").mkdir(parents=True)
    assert _update(lab, "--json") == 0
    (note,) = json.loads(capsys.readouterr().out)["notes"]
    assert str(run) in note
    assert "can be deleted" in note
    assert _update(lab, "--yes") == 0
    assert (run / "new" / "1").is_dir()


def test_read_only_files_do_not_keep_the_staging_folder(lab: ModLab) -> None:
    _two_behind(lab)

    def build(mod: modupdate.ModUpdate, dest: Path) -> None:
        _copy_build(mod, dest)
        (dest / "filelist.xml").chmod(0o444)
        if mod.id == "1":
            raise modfiles.ModListError("stopped halfway")

    assert _update(lab, "--yes", builder=build) == 1
    assert not _staging(lab).exists()


def _change_download(lab: ModLab) -> None:
    (lab.download("1") / "late.txt").write_bytes(b"late")


def _change_metadata(lab: ModLab) -> None:
    lab.items["1"]["latest_manifest"] = "12"
    lab.write_acf()


@pytest.mark.parametrize("change", [_change_download, _change_metadata])
def test_a_download_that_changes_during_the_build_is_not_installed(
    lab: ModLab,
    capsys: pytest.CaptureFixture[str],
    change: Callable[[ModLab], None],
) -> None:
    _two_behind(lab)

    def build(mod: modupdate.ModUpdate, dest: Path) -> None:
        _copy_build(mod, dest)
        if mod.id == "1":
            change(lab)

    assert _update(lab, "--yes", builder=build) == 1
    assert "the download changed while it was read" in capsys.readouterr().err
    assert (_version(lab, "1"), _version(lab, "2")) == ("1.0", "2.0")


def test_a_build_that_takes_too_long_does_not_stop_the_others(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)

    def build(mod: modupdate.ModUpdate, dest: Path) -> None:
        if mod.id == "1":
            raise subprocess.TimeoutExpired("pwsh", 900)
        _copy_build(mod, dest)

    assert _update(lab, "--yes", builder=build) == 1
    assert "timed out after 900 seconds; nothing was changed" in capsys.readouterr().err
    assert (_version(lab, "1"), _version(lab, "2")) == ("1.0", "2.0")


def test_a_build_that_misses_a_file_is_not_installed(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    key = lab.add_update("1", "Alpha", new_files={"a.txt": b"a"})
    lab.write_config([(key, "Alpha")])

    def build(mod: modupdate.ModUpdate, dest: Path) -> None:
        _copy_build(mod, dest)
        (dest / "a.txt").unlink()

    assert _update(lab, "--yes", builder=build) == 1
    assert "does not hold the files of the download" in capsys.readouterr().err
    assert _version(lab, "1") == "1.0"
    assert not (lab.state / "updates").exists()


def test_an_installed_copy_that_changes_meanwhile_is_left_alone(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)

    def build(mod: modupdate.ModUpdate, dest: Path) -> None:
        _copy_build(mod, dest)
        (lab.workshop / "1" / "config.json").write_bytes(b"just saved")

    assert _update(lab, "--yes", builder=build) == 1
    assert "the installed copy changed after it was read" in capsys.readouterr().err
    assert (lab.workshop / "1" / "config.json").read_bytes() == b"just saved"
    assert (_version(lab, "1"), _version(lab, "2")) == ("1.0", "2.0")


def test_old_copies_go_to_another_drive_by_the_checked_move(
    lab: ModLab, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_behind(lab)
    before = _tree(lab.workshop / "1")
    real_rename = os.rename

    def rename(src: str | Path, dst: str | Path) -> None:
        if lab.state in Path(dst).parents:
            raise OSError(errno.EXDEV, "different disk drive")
        real_rename(src, dst)

    monkeypatch.setattr(os, "rename", rename)
    assert _update(lab, "--yes") == 0
    (archive,) = (lab.state / "updates").iterdir()
    assert _tree(archive / "1") == before
    assert not _staging(lab).exists()


def test_an_old_copy_that_cannot_be_moved_stays_in_staging(
    lab: ModLab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lab.write_config([(lab.add_update("1", "Alpha"), "Alpha")])
    before = _tree(lab.workshop / "1")

    def move(source: Path, dest: Path) -> None:
        raise modfiles.ModListError("no room")

    monkeypatch.setattr(modops, "_move_folder", move)
    assert _update(lab, "--yes") == 1
    captured = capsys.readouterr()
    assert "no room" in captured.err
    (old,) = _staging(lab).glob("*/old/1")
    assert _tree(old) == before
    assert str(old) in captured.out
    assert _version(lab, "1") == "2.0"


def test_a_state_folder_that_cannot_be_made_changes_nothing(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    before = _tree(lab.workshop)
    (lab.state / "updates").write_bytes(b"a file")
    assert _update(lab, "--yes") == 1
    assert "STOP: " in capsys.readouterr().out
    assert _update(lab, "--yes", "--json") == 1
    result = json.loads(capsys.readouterr().out)
    assert result["stopped"]
    assert result["listFilesUnchanged"] is None
    assert _tree(lab.workshop) == before
    assert not _staging(lab).exists()


@pytest.mark.parametrize("name", ["config_player.xml", "Separators.xml"])
def test_a_list_file_changed_meanwhile_is_a_problem(
    lab: ModLab, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    _two_behind(lab)

    def build(mod: modupdate.ModUpdate, dest: Path) -> None:
        _copy_build(mod, dest)
        folder = lab.sep_dir if name == "Separators.xml" else lab.game
        with (folder / name).open("ab") as handle:
            handle.write(b"\n")

    assert _update(lab, "--yes", builder=build) == 1
    assert "config_player.xml or Separators.xml changed" in capsys.readouterr().out


def test_json_reports_an_install(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    assert _update(lab, "Alpha", "--yes", "--json") == 0
    result = json.loads(capsys.readouterr().out)
    (mod,) = result["mods"]
    (archive,) = (lab.state / "updates").iterdir()
    assert mod["updated"] is True
    assert mod["oldCopy"] == str(archive / "1")
    assert (result["dryRun"], result["listFilesUnchanged"]) == (False, True)


def test_without_powershell_the_listing_works_and_yes_stops(
    lab: ModLab, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _two_behind(lab)
    before = _tree(lab.root)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert _update(lab, builder=None) == 0
    assert "Alpha [1]: 1.0 -> 2.0, update ready" in capsys.readouterr().out
    assert _update(lab, "--yes", builder=None) == 1
    assert "STOP: PowerShell 7 (pwsh) was not found" in capsys.readouterr().out
    assert _tree(lab.root) == before


# --- build_install.ps1 --------------------------------------------------------


@needs_pwsh
def test_powershell_builds_what_the_game_would(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Spaces and signs in names, XML that is saved again, XML that is not valid."""
    name = "Ünter $(1) 'and' & Co"
    new_files = {
        "My $Items/a b.xml": b"<Items><!--c--><Item   a='1'/>\n\n</Items>",
        "broken.xml": b"<Items>\n<Item></Items>",
        "with dtd.XML": b'<!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>',
        "Lua/run.lua": b"print('hi')\r\n",
        ".hidden/x.lua": b"no",
        ".hidden.lua": b"no",
    }
    key = lab.add_update("1", name, new_files=new_files)
    lab.add_mod_copy(
        lab.workshop / "1", {"name": name, "installtime": "100", "altnames": "Other"}
    )
    lab.add_mod_copy(
        lab.download("1"),
        {
            "Name": f" {name} ",
            "corepackage": "True",
            "gameversion": "1.15.040.0",
            "path": "Mods/Old Folder/filelist.xml",
            "expectedhash": "AB12",
            "accentcolor": "red",
            "installtime": "7",
            "altnames": "Theirs",
        },
    )
    lab.write_config([(key, name)])
    assert _update(lab, "--yes", builder=None) == 0, capsys.readouterr().err

    now = {k: v.replace(b"\r\n", b"\n") for k, v in _tree(lab.workshop / "1").items()}
    root = ET.fromstring(now.pop("filelist.xml"))
    assert list(root.attrib.items()) == [
        ("name", name),
        ("steamworkshopid", "1"),
        ("corepackage", "true"),
        ("modversion", "1.0.0"),
        ("gameversion", "1.15.40.0"),
        ("installtime", "200"),
        ("altnames", "Old Folder"),
        ("expectedhash", "AB12"),
    ]
    assert now == {
        "My $Items/a b.xml": b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?>\n'
        b'<Items>\n  <!--c-->\n  <Item a="1" />\n</Items>',
        "broken.xml": new_files["broken.xml"],
        "with dtd.XML": new_files["with dtd.XML"],
        "Lua/run.lua": b"print('hi')\n",
    }


@needs_pwsh
def test_altnames_are_not_added_to_a_copy_without_them(lab: ModLab) -> None:
    lab.write_config([(lab.add_update("1", "Alpha"), "Alpha")])
    assert _update(lab, "--yes", builder=None) == 0
    path = lab.workshop / "1" / "filelist.xml"
    want = {
        "name": "Alpha",
        "steamworkshopid": "1",
        "corepackage": "false",
        "modversion": "2.0",
        "gameversion": "1.15.40.0",
        "installtime": "200",
    }
    assert ET.parse(path).getroot().attrib == want
    lab.add_mod_copy(path.parent, {"name": "Alpha", "altnames": "Title"})
    assert _update(lab, "--yes", builder=None) == 0
    assert ET.parse(path).getroot().attrib == {**want, "altnames": "Alpha"}


@needs_pwsh
def test_a_powershell_failure_is_reported(
    lab: ModLab, capsys: pytest.CaptureFixture[str]
) -> None:
    """Python reads a filelist.xml with a DTD; the game and the script do not."""
    lab.write_config([(lab.add_update("1", "Alpha"), "Alpha")])
    (lab.download("1") / "filelist.xml").write_text(
        '<!DOCTYPE x><contentpackage name="A" gameversion="1.0.0.0" />',
        encoding="utf-8",
    )
    before = _tree(lab.workshop)
    assert _update(lab, "--yes", builder=None) == 1
    err = capsys.readouterr().err
    assert "the filelist.xml of the download cannot be read; nothing was changed" in err
    assert _tree(lab.workshop) == before
