"""`publish.py` and `layout.py`: selectors, draft picking, tags, limits, LocalMods matching and the after-steps."""

from __future__ import annotations

import builtins
import io
import json
import os
import random
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import layout
import publish
import pytest
import screens
from conftest import PUBLISH_SCRIPTS
from workshopfixtures import GAME_VERSION, Desk


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    return Desk(tmp_path)


def _plan(
    desk: Desk, selector: str, overrides: publish.Overrides | None = None
) -> publish.Plan:
    return publish.plan_mod(
        desk.config, selector, layout.local_mods(desk.local), GAME_VERSION, overrides
    )


def _new_mod(desk: Desk) -> None:
    desk.draft(
        "18 Supply Lines", "18 Supply Lines - description (Gameplay mechanics, QOL).txt"
    )
    desk.draft(
        "18 Supply Lines", "18 Supply Lines - change note.txt", "First release.\r\n"
    )
    desk.preview("18 Supply Lines.png")
    desk.mod("SupplyLines", "Supply Lines", "0.1.0")
    desk.record("18")


def _update_mod(desk: Desk) -> None:
    desk.draft(
        "14 Assigned Suits",
        "14 Assigned Suits - change note 1.0.1.txt",
        "1.0.1: fixes.\r\n",
    )
    desk.draft("14 Assigned Suits", "14 Assigned Suits - description 1.0.1.txt")
    desk.draft(
        "14 Assigned Suits", "14 Assigned Suits - description (QOL).txt", where="done"
    )
    desk.mod("AssignedSuits", "Assigned Suits", "1.0.1", "3855798324")
    desk.record("14")


# Selectors


def test_selector_number_and_name(desk: Desk) -> None:
    desk.draft("10 Health Slot", "10 Health Slot - change note.txt", where="done")
    assert layout.resolve_selector(desk.text, "10").prefix == "10 Health Slot"
    assert layout.resolve_selector(desk.text, "health slot").prefix == "10 Health Slot"
    assert layout.resolve_selector(desk.text, "10").name == "Health Slot"


def test_selector_letter_picks_the_package(desk: Desk) -> None:
    desk.draft("06 EK Utility", "06d EK Engineering Arm - change note 1.2.1.txt")
    desk.draft("06 EK Utility", "06a EK Utility base - change note.txt", where="done")
    mod = layout.resolve_selector(desk.text, "06d")
    assert (mod.prefix, mod.name) == ("06d EK Engineering Arm", "EK Engineering Arm")
    assert [d.path.name for d in mod.drafts] == [
        "06d EK Engineering Arm - change note 1.2.1.txt"
    ]
    assert layout.resolve_selector(desk.text, "06A").prefix == "06a EK Utility base"


def test_selector_without_letter_in_a_lettered_folder_stops(desk: Desk) -> None:
    desk.draft("05 Ammo Boxes", "05a Ammo Boxes - change note.txt")
    desk.draft("05 Ammo Boxes", "05b Ammo Boxes HH - change note.txt")
    with pytest.raises(layout.LayoutError, match="several packages"):
        layout.resolve_selector(desk.text, "05")
    with pytest.raises(layout.LayoutError, match="no c package"):
        layout.resolve_selector(desk.text, "05c")


def test_selector_matching_two_folders_or_none_stops(desk: Desk) -> None:
    (desk.text / "07 One").mkdir()
    (desk.text / "07 Two").mkdir()
    with pytest.raises(layout.LayoutError, match="several folders"):
        layout.resolve_selector(desk.text, "7")
    with pytest.raises(layout.LayoutError, match="no folder"):
        layout.resolve_selector(desk.text, "99")


def test_parse_draft_kinds() -> None:
    d = layout.parse_draft(
        Path("23 Mod - A - description, 30 modules (Outpost, QOL).txt")
    )
    assert d is not None and (d.prefix, d.version, d.tags) == (
        "23 Mod - A",
        None,
        "Outpost, QOL",
    )
    d = layout.parse_draft(Path("16 Sub - description 1.1.1 (Submarine).txt"))
    assert d is not None and (d.version, d.tags) == ("1.1.1", "Submarine")
    d = layout.parse_draft(Path("12 Locker - Descendant - change note.txt"))
    assert d is not None and (d.prefix, d.version, d.tags) == (
        "12 Locker - Descendant",
        None,
        None,
    )
    d = layout.parse_draft(Path("06d EK Arm - in-game checks 1.0.7.md"))
    assert d is not None and (d.prefix, d.letter, d.kind, d.version, d.tags) == (
        "06d EK Arm",
        "d",
        "in-game checks",
        "1.0.7",
        None,
    )
    assert layout.parse_draft(Path("06d EK Arm - in-game checks 1.0.7.txt")) is None
    assert layout.parse_draft(Path("06d EK Arm - in-game checks.md")) is None
    assert layout.parse_draft(Path("17 Mod - change log.txt")) is None
    assert layout.parse_draft(Path("UPDATE 02 Hold Fire - change note.txt")) is None


# Draft picking


def test_new_mod_plan(desk: Desk) -> None:
    _new_mod(desk)
    plan = _plan(desk, "18")
    assert plan.ok, plan.problems
    assert plan.new and plan.version == "0.1.0" and plan.title == "Supply Lines"
    assert plan.description is not None and plan.description.name.endswith(
        "(Gameplay mechanics, QOL).txt"
    )
    assert plan.tags == ["gameplay mechanics", "qol"]
    assert plan.preview == desk.previews / "18 Supply Lines.png"
    assert plan.visibility == "public"


def test_update_plan_keeps_tags_preview_and_visibility(desk: Desk) -> None:
    _update_mod(desk)
    desk.draft("14 Assigned Suits", "14 Assigned Suits - change note.txt", "old\r\n")
    plan = _plan(desk, "14")
    assert plan.ok, plan.problems
    assert plan.workshop_id == "3855798324"
    assert (
        plan.change_note is not None
        and plan.change_note.name == "14 Assigned Suits - change note 1.0.1.txt"
    )
    assert (plan.tags, plan.preview, plan.visibility) == (None, None, None)
    assert "not used: 14 Assigned Suits - change note.txt" in plan.warnings


def test_update_description_is_optional_and_tags_come_from_its_name(desk: Desk) -> None:
    desk.draft("14 Suits", "14 Suits - change note 1.0.1.txt")
    desk.mod("Suits", "Suits", "1.0.1", "1")
    desk.record("14")
    plan = _plan(desk, "14")
    assert plan.ok and plan.description is None and plan.tags is None
    desk.draft("14 Suits", "14 Suits - description 1.0.1 (Item, qol).txt")
    desk.preview("14 Suits - 1.0.1.png")
    plan = _plan(desk, "14")
    assert plan.ok and plan.tags == ["item", "qol"]
    assert plan.preview == desk.previews / "14 Suits - 1.0.1.png"


def test_update_version_mismatch_stops(desk: Desk) -> None:
    desk.draft("14 Suits", "14 Suits - change note 1.0.0.txt")
    desk.mod("Suits", "Suits", "1.0.1", "1")
    plan = _plan(desk, "14")
    assert not plan.ok
    assert (
        "version mismatch: change note for 1.0.0 but filelist modversion is 1.0.1"
        in plan.problems
    )


def test_update_already_in_done_stops(desk: Desk) -> None:
    desk.draft("10 Slot", "10 Slot - change note 1.1.1.txt", where="done")
    desk.mod("Slot", "Slot", "1.1.1", "3855123434")
    plan = _plan(desk, "10")
    assert any("already in done/" in p for p in plan.problems)


def test_several_candidates_stop_and_overrides_resolve(desk: Desk) -> None:
    folder = "23 Modules"
    desk.draft(folder, "23 Modules - description (Outpost, QOL).txt")
    chosen = desk.draft(
        folder, "23 Modules - description, 30 modules (Outpost, QOL).txt"
    )
    desk.draft(folder, "23 Modules - change note.txt")
    note = desk.draft(folder, "23 Modules - change note, 30 modules.txt")
    desk.preview("23 Modules.png")
    desk.mod("Modules", "Modules", "0.1.0")
    desk.record("23")
    plan = _plan(desk, "23")
    assert sum("several description files fit" in p for p in plan.problems) == 1
    assert sum("several change note files fit" in p for p in plan.problems) == 1
    plan = _plan(desk, "23", publish.Overrides(description=chosen, change_note=note))
    assert plan.ok, plan.problems
    assert plan.tags == ["outpost", "qol"]


def test_new_mod_without_preview_or_change_note_stops(desk: Desk) -> None:
    desk.draft("18 Lines", "18 Lines - description (QOL).txt")
    desk.mod("Lines", "Lines", "0.1.0")
    problems = _plan(desk, "18").problems
    assert any(p.startswith("no change note draft") for p in problems)
    assert any(p.startswith("no preview") for p in problems)


def test_game_running_stops_every_mod(desk: Desk) -> None:
    _new_mod(desk)
    plan = publish.plan_mod(
        desk.config,
        "18",
        layout.local_mods(desk.local),
        GAME_VERSION,
        None,
        game_is_running=True,
    )
    assert plan.problems == ["Barotrauma is running: close the game before publishing"]


# Tags and limits


def test_map_tags() -> None:
    assert publish.map_tags("Gameplay  mechanics, QOL, qol, Client-Side") == (
        ["gameplay mechanics", "qol", "client-side"],
        [],
    )
    assert publish.map_tags("Item, Sub, UPDATE ON STEAM") == (
        ["item"],
        ["Sub", "UPDATE ON STEAM"],
    )


def test_unknown_tag_stops(desk: Desk) -> None:
    _new_mod(desk)
    plan = _plan(desk, "18", publish.Overrides(tags="QOL, Shiny"))
    assert plan.tags == ["qol"]
    assert any(p.startswith("unknown tag(s): Shiny") for p in plan.problems)


@pytest.mark.parametrize(("lines", "ok"), [(80, True), (81, False)])
def test_description_limit_counts_crlf(desk: Desk, lines: int, ok: bool) -> None:
    _new_mod(desk)
    # 98 characters + CRLF = 100 bytes a line: 80 lines is exactly 8000 bytes, 81 is over.
    body = ("x" * 98 + "\r\n") * lines
    desk.draft(
        "18 Supply Lines",
        "18 Supply Lines - description (Gameplay mechanics, QOL).txt",
        body,
    )
    plan = _plan(desk, "18")
    assert plan.description_bytes == lines * 100
    assert plan.ok is ok


def test_bom_is_not_counted(tmp_path: Path) -> None:
    path = tmp_path / "d.txt"
    path.write_bytes(b"\xef\xbb\xbfab\r\n")
    assert publish.text_bytes(path) == b"ab\r\n"


def test_large_preview_stops(desk: Desk) -> None:
    _new_mod(desk)
    desk.preview(
        "18 Supply Lines.png", b"\x89PNG\r\n\x1a\n" + b"\0" * screens.MAX_IMAGE_BYTES
    )
    assert any("Steam needs it under" in p for p in _plan(desk, "18").problems)


# LocalMods matching


def test_local_mods_match_by_id_then_loose_name(desk: Desk) -> None:
    desk.mod("PlagueRat", "The Plague Rat - H&amp;H Updated", "1.0.0")
    desk.mod("Copy1", "Slot", "1.1.1", "77")
    desk.mod("Copy2", "Slot", "1.1.1", "88")
    mods = layout.local_mods(desk.local)
    assert [
        m.folder.name
        for m in layout.match_local_mod(mods, "the plague rat: H&H updated")
    ] == ["PlagueRat"]
    assert [m.folder.name for m in layout.match_local_mod(mods, "Slot")] == [
        "Copy1",
        "Copy2",
    ]
    assert [
        m.folder.name for m in layout.match_local_mod(mods, "Slot", known_id="88")
    ] == ["Copy2"]
    assert [
        m.folder.name for m in layout.match_local_mod(mods, "Renamed", known_id="77")
    ] == ["Copy1"]


def test_ambiguous_or_missing_local_mod_stops_with_candidates(desk: Desk) -> None:
    desk.draft("06 EK", "06d EK Engineering Arm - change note 1.2.1.txt")
    desk.mod("EKUtilityArm", "EK Utility H&amp;H - Engineering Arm", "1.2.1", "5")
    plan = _plan(desk, "06d")
    assert plan.problems == [
        (
            "no LocalMods package is named 'EK Engineering Arm'; near matches: "
            "EKUtilityArm (EK Utility H&H - Engineering Arm); pass --mod-dir"
        )
    ]
    desk.record("06d", package=desk.local / "EKUtilityArm")
    plan = _plan(desk, "06d", publish.Overrides(mod_dir=desk.local / "EKUtilityArm"))
    assert plan.ok, plan.problems
    desk.draft("10 Slot", "10 Slot - change note 1.1.1.txt")
    desk.mod("A", "Slot", "1.1.1", "9")
    desk.mod("B", "Slot", "1.1.1", "9")
    problems = _plan(desk, "10").problems
    assert len(problems) == 1 and problems[0].startswith(
        "several LocalMods packages match 'Slot'"
    )


def test_recorded_id_picks_between_same_named_packages(desk: Desk) -> None:
    desk.draft("10 Slot", "10 Slot - change note 1.1.1.txt")
    desk.mod("A", "Slot", "1.1.1", "8")
    desk.mod("B", "Slot", "1.1.1", "9")
    folder = desk.shots / "10 Slot"
    folder.mkdir()
    (folder / ".published.json").write_text(
        json.dumps({"workshopId": "9", "images": []}), encoding="utf-8"
    )
    desk.record("10", package=desk.local / "B")
    plan = _plan(desk, "10")
    assert plan.ok, plan.problems
    assert plan.local is not None and plan.local.folder.name == "B"


# Job and after-steps


def test_job_json_shape(desk: Desk) -> None:
    _update_mod(desk)
    plan = _plan(desk, "14")
    job = publish.build_job(plan, [desk.root / "g.jpg"])
    assert sorted(job) == sorted(
        [
            "localModDir", "workshopId", "title", "descriptionFile", "changeNoteFile", "tags",
            "previewFile", "galleryFiles", "visibility", "gameVersion", "modVersion", "language",
        ]
    )  # fmt: skip
    assert (
        job["workshopId"] == "3855798324"
        and job["tags"] is None
        and job["visibility"] is None
    )
    assert job["galleryFiles"] == [str(desk.root / "g.jpg")]
    assert (job["gameVersion"], job["modVersion"], job["language"]) == (
        GAME_VERSION,
        "1.0.1",
        "english",
    )
    assert json.loads(json.dumps(job)) == job


def test_filelist_rewrite_keeps_other_attributes_and_bytes(tmp_path: Path) -> None:
    path = tmp_path / "filelist.xml"
    original = (
        '\ufeff<?xml version="1.0" encoding="utf-8"?>\r\n<!-- note <x> -->\r\n'
        '<contentpackage name="DA(V) Sub &amp; Co" modversion="1.1.0" corepackage="False" '
        'gameversion="1.15.34.1" altnames="Old" expectedhash="abc" installtime="1" AccentColor="{R:1}">\r\n'
        '  <Submarine file="%ModDir%/a.sub" />\r\n</contentpackage>\r\n'
    )
    path.write_bytes(original.encode("utf-8"))
    publish.rewrite_local_filelist(path, "3855047566", "1.1.1", GAME_VERSION)
    assert path.read_bytes().decode("utf-8") == original.replace(
        'modversion="1.1.0"', 'modversion="1.1.1"'
    ).replace('gameversion="1.15.34.1"', f'gameversion="{GAME_VERSION}"').replace(
        ' expectedhash="abc" installtime="1"', ""
    ).replace(
        'AccentColor="{R:1}">', 'AccentColor="{R:1}" steamworkshopid="3855047566">'
    )


def test_move_to_done(desk: Desk) -> None:
    used = desk.draft("14 Suits", "14 Suits - change note 1.0.1.txt")
    clash = desk.draft("14 Suits", "14 Suits - description 1.0.1.txt")
    desk.draft("14 Suits", "14 Suits - description 1.0.1.txt", "older", where="done")
    lines = publish.move_to_done([used, clash], desk.text / "14 Suits")
    assert lines == [
        "moved 14 Suits - change note 1.0.1.txt to done/",
        "left 14 Suits - description 1.0.1.txt: done/ already has a file of that name",
    ]
    assert (
        (desk.text / "14 Suits" / "done" / used.name).is_file()
        and not used.exists()
        and clash.exists()
    )


def test_publish_one_runs_the_after_steps(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    shots = desk.shots / "18 Supply Lines"
    shots.mkdir()
    (shots / "20261215-120000.jpg").write_bytes(b"\xff\xd8\xff" + b"1" * 10)
    plan = _plan(desk, "18")
    assert plan.ok, plan.problems
    calls: list[list[str]] = []
    jobs: list[dict[str, Any]] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        jobs.append(json.loads(Path(args[2]).read_text(encoding="utf-8")))
        return {
            "ok": True,
            "workshopId": "42",
            "created": True,
            "needsLegalAgreement": True,
            "result": "k_EResultOK",
        }

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.publish_one(
        plan, desk.root / "fake.exe", datetime(2026, 12, 15, 12, 0)
    )
    out = capsys.readouterr().out
    assert f"published: {publish.ITEM_URL.format('42')}" in out
    assert (
        "Steam hides the item until you accept the Workshop legal agreement: open the link above."
        in out
    )
    assert [c[0] for c in calls] == ["publish"]
    assert calls[0][-2:] == ["--timeout-minutes", "60"]
    assert jobs[0]["workshopId"] is None and jobs[0]["galleryFiles"] == [
        str((shots / "20261215-120000.jpg").resolve())
    ]
    attrs = layout.filelist_attrs(desk.local / "SupplyLines" / "filelist.xml")
    assert (attrs["steamworkshopid"], attrs["modversion"], attrs["gameversion"]) == (
        "42",
        "0.1.0",
        GAME_VERSION,
    )
    assert sorted(
        p.name for p in (desk.text / "18 Supply Lines" / "done").iterdir()
    ) == [
        "18 Supply Lines - change note.txt",
        "18 Supply Lines - description (Gameplay mechanics, QOL).txt",
        "18 Supply Lines - in-game checks 0.1.0.md",
    ]
    record = screens.load_published(shots)
    assert record["workshopId"] == "42" and [i["file"] for i in record["images"]] == [
        "20261215-120000.jpg"
    ]
    assert (desk.previews / "18 Supply Lines.png").is_file()


def test_failed_upload_changes_nothing(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    _update_mod(desk)
    before = (desk.local / "AssignedSuits" / "filelist.xml").read_bytes()
    plan = _plan(desk, "14")
    results = iter(
        [
            {"ok": True, "item": {"metadata": "gameversion=1;modversion=1.0.0"}},
            {"ok": False, "workshopId": "3855798324", "result": "k_EResultTimeout"},
        ]
    )
    monkeypatch.setattr(publish, "run_uploader", lambda exe, args: next(results))
    assert not publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    assert (desk.local / "AssignedSuits" / "filelist.xml").read_bytes() == before
    assert not (
        desk.text
        / "14 Assigned Suits"
        / "done"
        / "14 Assigned Suits - change note 1.0.1.txt"
    ).exists()


def test_published_version_from_metadata() -> None:
    assert (
        publish.published_version(
            {"item": {"metadata": "gameversion=1.15.38.1;modversion=1.1.1"}}
        )
        == "1.1.1"
    )
    assert publish.published_version({"item": {"metadata": ""}}) is None


def test_dry_run_cli(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    _update_mod(desk)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: pytest.fail("dry run called the uploader"),
    )
    code = publish.main(["18", "14", "99", "--config", str(desk.config_path)])
    out = capsys.readouterr().out
    assert code == 1
    assert "== 18 Supply Lines: READY" in out and "== 14 Assigned Suits: READY" in out
    assert "== 99: STOPPED" in out
    assert "dry run: 2 of 3 ready; nothing was uploaded" in out


def test_overrides_need_one_selector(desk: Desk) -> None:
    with pytest.raises(SystemExit):
        publish.main(["18", "14", "--tags", "QOL", "--config", str(desk.config_path)])


def _created_but_failed(desk: Desk, record_id: bool) -> Any:
    """A fake uploader that creates item 42, optionally records it locally, then fails."""
    filelist = desk.local / "SupplyLines" / "filelist.xml"

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        if record_id:
            publish.rewrite_local_filelist(filelist, "42", "0.1.0", GAME_VERSION)
        return {
            "ok": False,
            "created": True,
            "workshopId": "42",
            "result": "k_EResultTimeout",
        }

    return fake


def test_failed_first_upload_prints_a_full_retry(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    plan = _plan(desk, "18")
    monkeypatch.setattr(publish, "run_uploader", _created_but_failed(desk, True))
    assert not publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    out = capsys.readouterr().out
    assert "Item 42 was created and its id written to filelist.xml" in out
    for flag in (
        f'--description "{plan.description.resolve()}"' if plan.description else "",
        f'--change-note "{plan.change_note.resolve()}"' if plan.change_note else "",
        f'--preview "{plan.preview.resolve()}"' if plan.preview else "",
        '--tags "gameplay mechanics, qol"',
        "--visibility public",
    ):
        assert flag in out
    assert not (desk.text / "18 Supply Lines" / "done").exists()
    record = screens.load_published(desk.shots / "18 Supply Lines")
    assert (record["workshopId"], record["pending"]) == ("42", True)


def test_failed_first_upload_not_recorded_says_so(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    plan = _plan(desk, "18")
    monkeypatch.setattr(publish, "run_uploader", _created_but_failed(desk, False))
    assert not publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    out = capsys.readouterr().out
    filelist = desk.local / "SupplyLines" / "filelist.xml"
    assert (
        f'Item 42 was created but NOT recorded: add steamworkshopid="42" to {filelist}'
        in out
    )
    assert "To retry" not in out
    # The next dry run refuses to make a second item.
    assert any(
        p.startswith("published as item 42 per .published.json")
        for p in _plan(desk, "18").problems
    )


def test_uploader_crash_after_create_keeps_the_id(tmp_path: Path) -> None:
    fake = tmp_path / "fake_uploader.py"
    fake.write_text(
        "import sys\n"
        "print('created Workshop item 4242', file=sys.stderr, flush=True)\n"
        "print('Setting breakpad minidump AppID = 602960')\n"
        "sys.exit(3)\n",
        encoding="utf-8",
    )
    result = publish.run_uploader(Path(sys.executable), ["-I", str(fake)])
    assert result["ok"] is False and result["created"] is True
    assert result["workshopId"] == "4242"
    assert "exited 3 without a result line" in result["error"]


def test_uploader_result_line_is_read_after_other_output(tmp_path: Path) -> None:
    fake = tmp_path / "fake_uploader.py"
    fake.write_text(
        "import sys\n"
        "print('Setting breakpad minidump AppID = 602960')\n"
        'print(\'{"ok": true, "workshopId": "5", "created": false}\')\n',
        encoding="utf-8",
    )
    assert publish.run_uploader(Path(sys.executable), ["-I", str(fake)]) == {
        "ok": True,
        "workshopId": "5",
        "created": False,
    }


def _readonly(path: Path) -> Any:
    """Make writing `path` fail on this OS: the file on Windows, its folder elsewhere."""
    target = path if os.name == "nt" else path.parent
    old = target.stat().st_mode
    target.chmod(stat.S_IREAD | (stat.S_IEXEC if target.is_dir() else 0))
    return lambda: target.chmod(old)


def test_after_step_failure_runs_the_others_and_reports(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _update_mod(desk)
    shots = desk.shots / "14 Assigned Suits"
    shots.mkdir()
    (shots / "a.jpg").write_bytes(b"\xff\xd8\xff" + b"1" * 10)
    plan = _plan(desk, "14")
    results = iter(
        [
            {"ok": True, "item": {"title": "Assigned Suits"}},
            {"ok": True, "workshopId": "3855798324"},
        ]
    )
    monkeypatch.setattr(publish, "run_uploader", lambda exe, args: next(results))
    filelist = desk.local / "AssignedSuits" / "filelist.xml"
    before = filelist.read_bytes()
    restore = _readonly(filelist)
    try:
        assert not publish.publish_one(
            plan, desk.root / "fake.exe", datetime(2026, 12, 15)
        )
    finally:
        restore()
    out = capsys.readouterr().out
    assert f"UPLOADED item 3855798324, but updating {filelist} failed" in out
    assert filelist.read_bytes() == before
    assert not (filelist.parent / ".filelist.xml.tmp").exists()
    assert not (filelist.parent / "filelist.xml.tmp").exists()
    assert [i["file"] for i in screens.load_published(shots)["images"]] == ["a.jpg"]
    assert (
        desk.text
        / "14 Assigned Suits"
        / "done"
        / "14 Assigned Suits - change note 1.0.1.txt"
    ).is_file()


def test_published_id_without_filelist_id_stops(desk: Desk) -> None:
    _new_mod(desk)
    folder = desk.shots / "18 Supply Lines"
    folder.mkdir()
    (folder / ".published.json").write_text(
        json.dumps({"workshopId": "999", "images": []}), encoding="utf-8"
    )
    problems = _plan(desk, "18").problems
    assert len(problems) == 1
    assert 'add steamworkshopid="999"' in problems[0]
    assert str(desk.local / "SupplyLines" / "filelist.xml") in problems[0]
    assert "delete" in problems[0] and "--mod-dir" not in problems[0]


def test_done_history_without_filelist_id_stops(desk: Desk) -> None:
    _new_mod(desk)
    desk.draft("18 Supply Lines", "18 Supply Lines - change note.txt", where="done")
    problems = _plan(desk, "18").problems
    assert len(problems) == 1 and problems[0].startswith(
        "done/ already holds published text"
    )
    assert "add steamworkshopid to" in problems[0] and "--mod-dir" not in problems[0]


@pytest.mark.parametrize("tags", ["", " , "])
def test_empty_tag_list_stops(desk: Desk, tags: str) -> None:
    _new_mod(desk)
    plan = _plan(desk, "18", publish.Overrides(tags=tags))
    assert plan.problems == [
        "empty tag list: name at least one tag (the game never sends an empty set)"
    ]


def test_empty_parentheses_in_the_name_stop(desk: Desk) -> None:
    desk.draft("14 Suits", "14 Suits - change note 1.0.1.txt")
    desk.draft("14 Suits", "14 Suits - description 1.0.1 ().txt")
    desk.mod("Suits", "Suits", "1.0.1", "1")
    assert any(p.startswith("empty tag list") for p in _plan(desk, "14").problems)


def test_update_check_failure_stops_unless_pending(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _update_mod(desk)
    calls: list[str] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        if args[0] == "check":
            return {"ok": False, "error": "k_EResultFileNotFound"}
        return {"ok": True, "workshopId": "3855798324"}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert not publish.publish_one(
        _plan(desk, "14"), desk.root / "fake.exe", datetime(2026, 12, 15)
    )
    assert calls == ["check"]
    assert "STOP: cannot read item 3855798324" in capsys.readouterr().out
    folder = desk.shots / "14 Assigned Suits"
    screens.record_published(
        folder, "3855798324", [], datetime(2026, 12, 15), pending=True
    )
    plan = _plan(desk, "14")
    assert plan.pending
    assert publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    assert calls == ["check", "check", "publish"]
    assert "going on, as its first upload never finished" in capsys.readouterr().out
    assert screens.load_published(folder)["pending"] is False


def test_title_change_is_reported(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _update_mod(desk)
    results = iter(
        [
            {"ok": True, "item": {"title": "Old Name"}},
            {"ok": True, "workshopId": "3855798324"},
        ]
    )
    monkeypatch.setattr(publish, "run_uploader", lambda exe, args: next(results))
    assert publish.publish_one(
        _plan(desk, "14"), desk.root / "fake.exe", datetime(2026, 12, 15)
    )
    assert (
        "warning: the Workshop title was 'Old Name'; it is now 'Assigned Suits'"
        in capsys.readouterr().out
    )


def test_other_screenshot_folder_with_the_number_is_named(desk: Desk) -> None:
    desk.draft("06 EK", "06d EK Arm - change note 1.2.1.txt")
    desk.mod("Arm", "EK Arm", "1.2.1", "5")
    (desk.shots / "06 EK").mkdir()
    (desk.shots / "06d EK Arm").mkdir()
    (desk.shots / "07 Other").mkdir()
    warnings = _plan(desk, "06d").warnings
    assert warnings == [
        f"screenshots in {desk.shots / '06 EK'} are not used; this mod's gallery folder is {desk.shots / '06d EK Arm'}"
    ]


def test_duplicate_selectors_are_refused(desk: Desk) -> None:
    with pytest.raises(SystemExit):
        publish.main(["14", "14", "--config", str(desk.config_path)])


@pytest.mark.parametrize("second", ["supply lines", "18 Supply Lines"])
def test_number_and_name_for_one_mod_publish_once(
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    second: str,
) -> None:
    _new_mod(desk)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[str] = []

    def fake_publish(
        plan: Any, exe: Path, now: Any, timeout_minutes: float = 60.0
    ) -> bool:
        calls.append(plan.selector)
        return True

    monkeypatch.setattr(publish, "publish_one", fake_publish)
    code = publish.main(["18", second, "--yes", "--config", str(desk.config_path)])
    assert code == 1
    assert len(calls) == 1
    assert "same mod as selector '18'" in capsys.readouterr().out


def test_yes_rechecks_the_game_before_each_upload(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    answers = iter([False, True])
    monkeypatch.setattr(publish, "game_running", lambda: next(answers))
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: pytest.fail("uploaded while the game ran"),
    )
    assert publish.main(["18", "--yes", "--config", str(desk.config_path)]) == 1
    assert "STOP: Barotrauma is running" in capsys.readouterr().out


# Review-fix coverage: strict UTF-8, parity, unreadable gallery, path resolution, batch safety,
# ownership/timeout/repeats, validation branches, format_plan, game_running, --only-check-steam,
# overrides, layout error paths.


@pytest.mark.parametrize("with_bom", [False, True])
def test_invalid_utf8_description_and_change_note_stop(
    desk: Desk, with_bom: bool
) -> None:
    _new_mod(desk)
    prefix = b"\xef\xbb\xbf" if with_bom else b""
    bad = prefix + b"curly \x92 quote\r\n"
    desc = (
        desk.text
        / "18 Supply Lines"
        / "18 Supply Lines - description (Gameplay mechanics, QOL).txt"
    )
    note = desk.text / "18 Supply Lines" / "18 Supply Lines - change note.txt"
    desc.write_bytes(bad)
    note.write_bytes(bad)
    problems = _plan(desk, "18").problems
    assert f"{desc} is not UTF-8 (save it as UTF-8)" in problems
    assert f"{note} is not UTF-8 (save it as UTF-8)" in problems


def test_unreadable_gallery_image_stops_plan_and_only_fails_that_mod(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("PIL.Image")
    _new_mod(desk)
    _update_mod(desk)
    shots = desk.shots / "18 Supply Lines"
    shots.mkdir()
    bad_img = shots / "empty.jpg"
    bad_img.write_bytes(b"")
    plan = _plan(desk, "18")
    assert not plan.ok
    assert any("unreadable gallery image" in p for p in plan.problems)
    # Even if publish_one runs with a corrupted gallery file, prepare's OSError fails only that mod.
    plan.problems.clear()
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: pytest.fail("uploader called for unreadable gallery"),
    )
    assert not publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    assert "STOP:" in capsys.readouterr().out


def test_truncated_large_jpeg_stops_the_dry_run(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    image_mod = pytest.importorskip("PIL.Image")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    _new_mod(desk)
    noise = random.Random(7).randbytes(1600 * 1200 * 3)
    buffer = io.BytesIO()
    image_mod.frombytes("RGB", (1600, 1200), noise).save(
        buffer, format="JPEG", quality=95
    )
    data = buffer.getvalue()
    assert len(data) >= screens.MAX_IMAGE_BYTES
    shots = desk.shots / "18 Supply Lines"
    shots.mkdir()
    cut = data[: len(data) * 6 // 10]
    assert len(cut) >= screens.MAX_IMAGE_BYTES  # still needs a shrink, so it is decoded
    (shots / "cut.jpg").write_bytes(cut)
    assert publish.main(["18", "--config", str(desk.config_path)]) == 1
    out = capsys.readouterr().out
    assert "== 18 Supply Lines: STOPPED" in out
    assert f"unreadable gallery image {shots / 'cut.jpg'}" in out


def test_relative_paths_resolved_from_another_cwd(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    _new_mod(desk)
    work = desk.root / "other-cwd"
    work.mkdir()
    rel_desc = work / "rel-desc.txt"
    rel_note = work / "rel-note.txt"
    rel_prev = work / "rel-prev.png"
    rel_desc.write_text("Desc.\r\n", encoding="utf-8")
    rel_note.write_text("Note.\r\n", encoding="utf-8")
    rel_prev.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    rel_mod = work / "RelMod"
    rel_mod.mkdir()
    (rel_mod / "filelist.xml").write_text(
        '<contentpackage name="Supply Lines" modversion="0.1.0" />', encoding="utf-8"
    )
    desk.record("18", package=rel_mod)
    monkeypatch.chdir(work)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    seen_jobs: list[dict[str, Any]] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        seen_jobs.append(json.loads(Path(args[2]).read_text(encoding="utf-8")))
        return {"ok": True, "workshopId": "77", "created": True}

    monkeypatch.setattr(publish, "run_uploader", fake)
    code = publish.main(
        [
            "18",
            "--yes",
            "--config",
            str(desk.config_path),
            "--description",
            "rel-desc.txt",
            "--change-note",
            "rel-note.txt",
            "--preview",
            "rel-prev.png",
            "--mod-dir",
            "RelMod",
        ]
    )
    assert code == 0
    job = seen_jobs[0]
    assert job["localModDir"] == str(rel_mod.resolve())
    assert job["descriptionFile"] == str(rel_desc.resolve())
    assert job["changeNoteFile"] == str(rel_note.resolve())
    assert job["previewFile"] == str(rel_prev.resolve())
    # retry_hint also resolves relative paths directly.
    plan = publish.Plan(
        selector="18",
        description=Path("rel-desc.txt"),
        change_note=Path("rel-note.txt"),
        preview=Path("rel-prev.png"),
    )
    hint = publish.retry_hint(plan, "77")
    assert str(rel_desc.resolve()) in hint
    assert str(rel_note.resolve()) in hint
    assert str(rel_prev.resolve()) in hint


def test_relative_config_folders_give_absolute_job_paths(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    _new_mod(desk)
    shots = desk.shots / "18 Supply Lines"
    shots.mkdir()
    (shots / "a.jpg").write_bytes(b"\xff\xd8\xff" + b"1" * 10)
    config = json.loads(desk.config_path.read_text(encoding="utf-8"))
    config.update(
        localMods="Barotrauma/LocalMods",
        textRoot="Workshop Text",
        previewRoot="Workshop Previews",
        screenshotRoot="Workshop Screenshots",
    )
    desk.config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.chdir(desk.root)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    jobs: list[dict[str, Any]] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        jobs.append(json.loads(Path(args[2]).read_text(encoding="utf-8")))
        return {"ok": True, "workshopId": "77", "created": True}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.main(["18", "--yes", "--config", "config.json"]) == 0
    job = jobs[0]
    assert job["localModDir"] == str((desk.local / "SupplyLines").resolve())
    text = (desk.text / "18 Supply Lines").resolve()
    assert job["descriptionFile"] == str(
        text / "18 Supply Lines - description (Gameplay mechanics, QOL).txt"
    )
    assert job["changeNoteFile"] == str(text / "18 Supply Lines - change note.txt")
    assert job["previewFile"] == str((desk.previews / "18 Supply Lines.png").resolve())
    assert job["galleryFiles"] == [str((shots / "a.jpg").resolve())]


def test_main_unexpected_exception_fails_only_that_mod(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    _update_mod(desk)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    published: list[str] = []

    def flaky(
        plan: publish.Plan, exe: Path, now: datetime, timeout_minutes: float = 60.0
    ) -> bool:
        if plan.selector == "18":
            raise RuntimeError("disk vanished")
        published.append(plan.selector)
        return True

    monkeypatch.setattr(publish, "publish_one", flaky)
    code = publish.main(["18", "14", "--yes", "--config", str(desk.config_path)])
    out = capsys.readouterr().out
    assert code == 1
    assert "FAILED: unexpected error: disk vanished" in out
    assert published == ["14"]


def test_rewrite_local_filelist_write_failure_cleans_dot_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "filelist.xml"
    path.write_text(
        '<contentpackage name="Mod" modversion="1.0.0" />', encoding="utf-8"
    )
    real_write = Path.write_bytes

    def fail_write(self: Path, data: bytes) -> int:
        real_write(self, b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_bytes", fail_write)
    with pytest.raises(OSError, match="disk full"):
        publish.rewrite_local_filelist(path, "42", "1.0.1", GAME_VERSION)
    assert not (tmp_path / ".filelist.xml.tmp").exists()


def test_rewrite_local_filelist_writes_a_dot_named_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "filelist.xml"
    path.write_text(
        '<contentpackage name="Mod" modversion="1.0.0" />', encoding="utf-8"
    )
    real_replace = os.replace
    moved: list[str] = []

    def record(src: Path, dst: Path) -> None:
        moved.append(Path(src).name)
        real_replace(src, dst)

    monkeypatch.setattr(publish.os, "replace", record)
    publish.rewrite_local_filelist(path, "42", "1.0.1", GAME_VERSION)
    assert moved == [".filelist.xml.tmp"]
    assert layout.filelist_attrs(path)["steamworkshopid"] == "42"


def test_temp_cleanup_error_after_upload_still_runs_the_after_steps(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    _new_mod(desk)
    plan = _plan(desk, "18")
    assert plan.ok, plan.problems
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: {"ok": True, "workshopId": "42", "created": True},
    )
    real_rmtree = shutil.rmtree

    def locked_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        # Clean up for real, then report a file still held open (an AV scanner, say)
        # through the handler TemporaryDirectory passes (onexc from 3.12, onerror before).
        real_rmtree(path, ignore_errors=True)
        try:
            raise OSError("job.json is in use")
        except OSError as err:
            if kwargs.get("onexc") is not None:
                kwargs["onexc"](os.unlink, str(path), err)
            elif kwargs.get("onerror") is not None:
                kwargs["onerror"](os.unlink, str(path), sys.exc_info())
            else:
                raise

    monkeypatch.setattr(shutil, "rmtree", locked_rmtree)
    assert publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    monkeypatch.undo()
    attrs = layout.filelist_attrs(desk.local / "SupplyLines" / "filelist.xml")
    assert attrs["steamworkshopid"] == "42"
    assert sorted(
        p.name for p in (desk.text / "18 Supply Lines" / "done").iterdir()
    ) == [
        "18 Supply Lines - change note.txt",
        "18 Supply Lines - description (Gameplay mechanics, QOL).txt",
        "18 Supply Lines - in-game checks 0.1.0.md",
    ]


def test_shared_filelist_cases_match_expected_bytes(tmp_path: Path) -> None:
    fixture = (
        PUBLISH_SCRIPTS.parent
        / "uploader"
        / "BaroWorkshopUpload.Tests"
        / "filelist-cases.json"
    )
    cases = json.loads(fixture.read_text(encoding="utf-8"))
    rewrite_keys = ["modversion", "steamworkshopid", "gameversion"]
    rewritten = 0
    for case in cases:
        edited = publish.set_root_attributes(
            case["input"], dict(case["values"]), tuple(case["remove"])
        )
        assert edited == case["expected"], case["name"]
        values = dict(case["values"])
        if list(values) == rewrite_keys and case["remove"] == [
            "expectedhash",
            "installtime",
        ]:
            preamble = b"\xef\xbb\xbf" if case["bom"] else b""
            path = tmp_path / case["name"] / "filelist.xml"
            path.parent.mkdir()
            path.write_bytes(preamble + case["input"].encode("utf-8"))
            publish.rewrite_local_filelist(
                path,
                values["steamworkshopid"],
                values["modversion"],
                values["gameversion"],
            )
            assert path.read_bytes() == preamble + case["expected"].encode("utf-8")
            rewritten += 1
    assert len(cases) >= 5 and rewritten >= 1


def test_csharp_parity_constants() -> None:
    core = PUBLISH_SCRIPTS.parent / "uploader" / "BaroWorkshopUpload.Core"
    job_cs = (core / "PublishJob.cs").read_text(encoding="utf-8")
    editor_cs = (core / "FilelistEditor.cs").read_text(encoding="utf-8")
    proto_cs = (core / "UploaderProtocol.cs").read_text(encoding="utf-8")

    def const_int(text: str, name: str) -> int:
        m = re.search(rf"const int {name} = ([\d_]+);", text)
        assert m is not None, name
        return int(m.group(1).replace("_", ""))

    def string_list(text: str, name: str) -> tuple[str, ...]:
        m = re.search(rf"{name}\s*=\s*\[(.*?)\];", text, re.DOTALL)
        assert m is not None, name
        return tuple(re.findall(r'"([^"]+)"', m.group(1)))

    assert const_int(job_cs, "MaxTitleBytes") == publish.MAX_TITLE_BYTES
    assert const_int(job_cs, "MaxDescriptionBytes") == publish.MAX_DESCRIPTION_BYTES
    assert const_int(job_cs, "MaxChangeNoteBytes") == publish.MAX_CHANGE_NOTE_BYTES
    assert const_int(job_cs, "MaxImageBytes") == screens.MAX_IMAGE_BYTES
    assert string_list(job_cs, "AllowedTags") == publish.TAGS
    assert string_list(job_cs, "Visibilities") == publish.VISIBILITIES
    assert 'public const string FileName = "filelist.xml";' in editor_cs
    assert '["expectedhash", "installtime"]' in editor_cs
    m_timeout = re.search(r"const double DefaultTimeoutMinutes = ([\d.]+);", proto_cs)
    assert m_timeout is not None
    assert float(m_timeout.group(1)) == publish.DEFAULT_TIMEOUT_MINUTES


def test_whitespace_only_title_modversion_and_description_stop(desk: Desk) -> None:
    _new_mod(desk)
    desk.draft(
        "18 Supply Lines",
        "18 Supply Lines - description (Gameplay mechanics, QOL).txt",
        "   \r\n\t ",
    )
    (desk.local / "SupplyLines" / "filelist.xml").write_text(
        '<contentpackage name="   " modversion="  " />', encoding="utf-8"
    )
    plan = _plan(desk, "18", publish.Overrides(mod_dir=desk.local / "SupplyLines"))
    assert any("has no name" in p for p in plan.problems)
    assert any("has no modversion" in p for p in plan.problems)
    assert any(p.endswith("is empty") for p in plan.problems)


@pytest.mark.parametrize(
    ("scenario", "expected_sub", "is_warning"),
    [
        ("missing_preview", "does not exist", False),
        ("bad_preview", "is not a PNG or JPEG", False),
        ("no_title", "has no name", False),
        ("long_title", "title is over 128 bytes", False),
        ("no_modversion", "has no modversion", False),
        ("semi_modversion", "may not contain ';' or '='", False),
        ("eq_modversion", "may not contain ';' or '='", False),
        ("unreadable_desc", "cannot read", False),
        ("empty_desc", "is empty", False),
        ("empty_note", "change note", False),
        ("long_note", "Steam allows 8000", False),
        ("note_version_warn", "change note text starts with 0.0.9", True),
        ("no_pillow_gallery", "install Pillow", False),
    ],
)
def test_plan_mod_validation_branches(
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_sub: str,
    is_warning: bool,
) -> None:
    _new_mod(desk)
    ov: publish.Overrides | None = None
    if scenario == "missing_preview":
        ov = publish.Overrides(preview=desk.root / "nope.png")
    elif scenario == "bad_preview":
        desk.preview("18 Supply Lines.png", b"not an image")
    elif scenario == "no_title":
        (desk.local / "SupplyLines" / "filelist.xml").write_text(
            '<contentpackage name="" modversion="0.1.0" />', encoding="utf-8"
        )
        ov = publish.Overrides(mod_dir=desk.local / "SupplyLines")
    elif scenario == "long_title":
        (desk.local / "SupplyLines" / "filelist.xml").write_text(
            f'<contentpackage name="{"A" * 129}" modversion="0.1.0" />',
            encoding="utf-8",
        )
        ov = publish.Overrides(mod_dir=desk.local / "SupplyLines")
    elif scenario == "no_modversion":
        (desk.local / "SupplyLines" / "filelist.xml").write_text(
            '<contentpackage name="Supply Lines" modversion="" />', encoding="utf-8"
        )
    elif scenario == "semi_modversion":
        desk.mod("SupplyLines", "Supply Lines", "0.1;0")
    elif scenario == "eq_modversion":
        desk.mod("SupplyLines", "Supply Lines", "0.1=0")
    elif scenario == "unreadable_desc":
        ov = publish.Overrides(description=desk.root / "missing-desc.txt")
    elif scenario == "empty_desc":
        desk.draft(
            "18 Supply Lines",
            "18 Supply Lines - description (Gameplay mechanics, QOL).txt",
            "",
        )
    elif scenario == "empty_note":
        desk.draft("18 Supply Lines", "18 Supply Lines - change note.txt", "  \r\n")
    elif scenario == "long_note":
        desk.draft("18 Supply Lines", "18 Supply Lines - change note.txt", "x" * 8001)
    elif scenario == "note_version_warn":
        desk.draft(
            "18 Supply Lines",
            "18 Supply Lines - change note.txt",
            "0.0.9: wrong header.\r\n",
        )
    elif scenario == "no_pillow_gallery":
        shots = desk.shots / "18 Supply Lines"
        shots.mkdir()
        (shots / "huge.jpg").write_bytes(
            b"\xff\xd8\xff" + b"0" * screens.MAX_IMAGE_BYTES
        )
        real_import = builtins.__import__

        def no_pil(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "PIL" or name.startswith("PIL."):
                raise ImportError("no PIL")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", no_pil)

    plan = _plan(desk, "18", ov)
    bucket = plan.warnings if is_warning else plan.problems
    assert any(expected_sub in msg for msg in bucket), (scenario, bucket)


def test_format_plan_new_and_update_fields(desk: Desk) -> None:
    _new_mod(desk)
    shots = desk.shots / "18 Supply Lines"
    shots.mkdir()
    (shots / "s1.jpg").write_bytes(b"\xff\xd8\xff" + b"1" * 10)
    new_lines = "\n".join(publish.format_plan(_plan(desk, "18")))
    assert "== 18 Supply Lines: READY" in new_lines
    assert f"LocalMods:    {desk.local / 'SupplyLines'}" in new_lines
    assert "title:        Supply Lines" in new_lines
    assert "version:      0.1.0 (new item)" in new_lines
    assert f"game version: {GAME_VERSION}" in new_lines
    assert (
        "description:  18 Supply Lines - description (Gameplay mechanics, QOL).txt (7 bytes)"
        in new_lines
    )
    assert "change note:  18 Supply Lines - change note.txt" in new_lines
    assert "      | First release." in new_lines
    assert "tags:         gameplay mechanics, qol" in new_lines
    assert f"preview:      {desk.previews / '18 Supply Lines.png'}" in new_lines
    assert f"gallery:      s1.jpg (13 bytes) (from {shots})" in new_lines
    assert "visibility:   public" in new_lines
    assert "collection:   not configured" in new_lines
    assert "  checks: 1 passed, 0 skipped" in new_lines

    desk.set_collection("3853003996")
    configured_lines = "\n".join(publish.format_plan(_plan(desk, "18")))
    assert "collection:   will add to 3853003996" in configured_lines
    desk.set_collection(None)

    desk.draft("14 Suits", "14 Suits - change note 1.0.1.txt", "1.0.1: fix.\r\n")
    desk.mod("Suits", "Suits", "1.0.1", "3855798324")
    desk.record("14")
    upd_lines = "\n".join(publish.format_plan(_plan(desk, "14")))
    assert "== 14 Suits: READY" in upd_lines
    assert (
        f"version:      1.0.1 (update of 3855798324 ({publish.ITEM_URL.format('3855798324')}))"
        in upd_lines
    )
    assert "description:  unchanged" in upd_lines
    assert "tags:         unchanged" in upd_lines
    assert "preview:      unchanged" in upd_lines
    assert f"gallery:      none (from {desk.shots / '14 Suits'})" in upd_lines
    assert "visibility:   unchanged" in upd_lines
    assert "collection:" not in upd_lines


def test_game_running_tasklist_and_ps(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(publish.os, "name", "nt")
    monkeypatch.setattr(
        publish.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 0, stdout='"Barotrauma.exe","1234","Console","1","100 K"\n', stderr=""
        ),
    )
    assert publish.game_running() is True

    monkeypatch.setattr(
        publish.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 0, stdout="INFO: No tasks are running\n", stderr=""
        ),
    )
    assert publish.game_running() is False

    monkeypatch.setattr(
        publish.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 1, stdout="", stderr="ERROR: access denied"
        ),
    )
    assert publish.game_running() is True
    assert "could not check whether Barotrauma is running" in capsys.readouterr().err

    def boom(*a: Any, **kw: Any) -> Any:
        raise OSError("missing tasklist")

    monkeypatch.setattr(publish.subprocess, "run", boom)
    assert publish.game_running() is True
    assert "could not check whether Barotrauma is running" in capsys.readouterr().err


@pytest.mark.skipif(
    os.name == "nt" and sys.version_info < (3, 12),
    reason="PosixPath cannot be built on Windows before Python 3.12",
)
def test_game_running_ps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(publish.os, "name", "posix")
    monkeypatch.setattr(
        publish.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(
            a[0], 0, stdout="bash\nBarotrauma\n", stderr=""
        ),
    )
    assert publish.game_running() is True


def test_only_check_steam_and_check_steam(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _update_mod(desk)
    monkeypatch.setattr(publish, "game_running", lambda: True)
    assert (
        publish.main(["14", "--only-check-steam", "--config", str(desk.config_path)])
        == 1
    )
    assert "Barotrauma is running" in capsys.readouterr().err

    monkeypatch.setattr(publish, "game_running", lambda: False)
    seen_args: list[list[str]] = []

    def fake_ok(exe: Path, args: list[str]) -> dict[str, Any]:
        seen_args.append(args)
        return {
            "ok": True,
            "item": {
                "title": "Assigned Suits",
                "tags": ["qol"],
                "visibility": "public",
                "metadata": "gameversion=1.15.38.1;modversion=1.0.1",
                "ownedByUser": True,
            },
        }

    monkeypatch.setattr(publish, "run_uploader", fake_ok)
    code = publish.main(
        [
            "14",
            "--only-check-steam",
            "--timeout-minutes",
            "15",
            "--config",
            str(desk.config_path),
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert seen_args == [["check", "--item", "3855798324", "--timeout-minutes", "15"]]
    assert "warning: this version is already published" in out

    # Unowned item stops with exit 1.
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: {
            "ok": True,
            "item": {"title": "Forked", "ownedByUser": False},
        },
    )
    assert publish.check_steam([_plan(desk, "14")], desk.root / "fake.exe") == 1
    assert (
        "item 3855798324 belongs to another account (a fork?): remove steamworkshopid to publish as a new item"
        in capsys.readouterr().out
    )

    # Check failure returns 1; no update targets runs bare check.
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: {"ok": False, "error": "Steam offline"},
    )
    assert publish.check_steam([_plan(desk, "14")], desk.root / "fake.exe") == 1
    assert "check failed: Steam offline" in capsys.readouterr().out

    _new_mod(desk)
    monkeypatch.setattr(
        publish, "run_uploader", lambda exe, args: {"ok": True, "steamId": "123"}
    )
    assert publish.check_steam([_plan(desk, "18")], desk.root / "fake.exe") == 0


def test_unowned_workshop_item_stops_publish_one(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _update_mod(desk)
    calls: list[str] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        return {"ok": True, "item": {"title": "Other Mod", "ownedByUser": False}}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert not publish.publish_one(
        _plan(desk, "14"), desk.root / "fake.exe", datetime(2026, 12, 15)
    )
    assert calls == ["check"]
    assert (
        "STOP: item 3855798324 belongs to another account (a fork?): remove steamworkshopid to publish as a new item"
        in capsys.readouterr().out
    )


def test_stop_repeats_keys_on_workshop_id_and_local_folder(desk: Desk) -> None:
    desk.draft("06 EK", "06a EK Base - change note 1.0.0.txt")
    desk.draft("06 EK", "06b EK Addon - change note 1.0.0.txt")
    desk.mod("EKBase", "EK Base", "1.0.0", "555")
    desk.mod("EKAddon", "EK Addon", "1.0.0", "555")
    desk.record("06a")
    p1 = _plan(desk, "06a")
    p2 = _plan(desk, "06b")
    publish.stop_repeats([p1, p2])
    assert p1.ok
    assert any("same mod as selector '06a'" in p for p in p2.problems)

    # Local-only repeat key (two plans pointing at the same LocalMods folder with no text).
    local = layout.LocalMod(desk.local / "EKBase", "EK Base", "1.0.0", None, {})
    a = publish.Plan(selector="a", local=local)
    b = publish.Plan(selector="b", local=local)
    publish.stop_repeats([a, b])
    assert a.ok and any("same mod as selector 'a'" in p for p in b.problems)


@pytest.mark.parametrize("value", ["0", "-2", "0.5", "1440.5", "nan", "inf"])
def test_timeout_minutes_out_of_range_is_a_usage_error(
    desk: Desk, value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        publish.main(
            ["18", "--timeout-minutes", value, "--config", str(desk.config_path)]
        )
    assert exc.value.code == 2
    assert "--timeout-minutes must be 1 to 1440" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["1", "1440"])
def test_timeout_minutes_bounds_are_accepted(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    _new_mod(desk)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    assert (
        publish.main(
            ["18", "--timeout-minutes", value, "--config", str(desk.config_path)]
        )
        == 0
    )


def test_override_flags_visibility_preview_and_mod_dir(desk: Desk) -> None:
    _update_mod(desk)
    custom_preview = desk.preview("custom.png")
    plan = _plan(
        desk,
        "14",
        publish.Overrides(visibility="private", preview=custom_preview),
    )
    assert plan.ok and plan.visibility == "private" and plan.preview == custom_preview

    empty_dir = desk.root / "empty-mod"
    empty_dir.mkdir()
    bad_plan = _plan(desk, "14", publish.Overrides(mod_dir=empty_dir))
    assert any("has no readable filelist.xml" in p for p in bad_plan.problems)


def test_misc_branches_move_outside_id_mismatch_and_sibling_shot_folders(
    desk: Desk,
) -> None:
    outside = desk.root / "outside.txt"
    outside.write_text("hi", encoding="utf-8")
    folder = desk.text / "19 Suits"
    folder.mkdir()
    assert publish.move_to_done([outside], folder) == [
        f"left {outside} where it is (not in 19 Suits)"
    ]

    _update_mod(desk)
    shots = desk.shots / "14 Assigned Suits"
    shots.mkdir()
    (shots / ".published.json").write_text(
        json.dumps({"workshopId": "111", "images": []}), encoding="utf-8"
    )
    assert any(
        ".published.json records item 111 but filelist.xml has 3855798324" in w
        for w in _plan(desk, "14").warnings
    )

    desk.draft("06 EK", "06a EK Base - change note 1.0.0.txt", where="done")
    desk.draft("06 EK", "06d EK Arm - change note 1.2.1.txt")
    desk.mod("Arm", "EK Arm", "1.2.1", "5")
    (desk.shots / "06 EK").mkdir()
    (desk.shots / "06a EK Base").mkdir()
    (desk.shots / "06d EK Arm").mkdir()
    warnings = _plan(desk, "06d").warnings
    assert warnings == [
        f"screenshots in {desk.shots / '06 EK'} are not used; this mod's gallery folder is {desk.shots / '06d EK Arm'}"
    ]


def test_layout_error_paths(
    desk: Desk, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(layout.LayoutError, match="no config"):
        layout.load_config(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(layout.LayoutError, match="cannot read the config"):
        layout.load_config(bad)
    bad.write_text("[]", encoding="utf-8")
    with pytest.raises(layout.LayoutError, match="JSON object"):
        layout.load_config(bad)
    bad.write_text("{}", encoding="utf-8")
    with pytest.raises(layout.LayoutError, match="is missing"):
        layout.load_config(bad)
    cfg = dict(desk.config)
    cfg["steamScreenshots"] = 123  # type: ignore[typeddict-item]
    bad.write_text(json.dumps(cfg), encoding="utf-8")
    with pytest.raises(layout.LayoutError, match="steamScreenshots"):
        layout.load_config(bad)

    with pytest.raises(layout.LayoutError, match="is not a folder"):
        layout.text_folders(tmp_path / "no-text")
    with pytest.raises(layout.LayoutError, match="is not a folder"):
        layout.local_mods(tmp_path / "no-local")

    # Unreadable filelist.xml is skipped with a note on stderr.
    broken = desk.local / "Broken"
    broken.mkdir()
    (broken / "filelist.xml").write_text("<not closed", encoding="utf-8")
    layout.local_mods(desk.local)
    assert "skipped unreadable" in capsys.readouterr().err

    # Multiple draft prefixes for one letter stop resolve_selector.
    desk.draft("08 Multi", "08a First Name - change note.txt")
    desk.draft("08 Multi", "08a Second Name - change note.txt")
    with pytest.raises(layout.LayoutError, match="use several names"):
        layout.resolve_selector(desk.text, "08a")

    # installed_game_version error paths.
    with pytest.raises(layout.LayoutError, match="cannot read"):
        layout.installed_game_version(tmp_path / "no-game")
    no_ver = tmp_path / "no-ver"
    no_ver.mkdir()
    (no_ver / "Barotrauma.deps.json").write_text("{}", encoding="utf-8")
    with pytest.raises(layout.LayoutError, match="names no Barotrauma/<version>"):
        layout.installed_game_version(no_ver)


def test_config_example_and_collection_validation(desk: Desk, tmp_path: Path) -> None:
    example = layout.load_config(PUBLISH_SCRIPTS.parent / "config.example.json")
    assert example["collectionId"] is None
    assert example["collectionText"] is None

    desk.set_collection("3853003996", tmp_path / "collection.txt")
    loaded = desk.config
    assert loaded["collectionId"] == "3853003996"
    assert loaded["collectionText"] == str(tmp_path / "collection.txt")

    bad_path = tmp_path / "bad-col.json"
    for bad_id in ("", "0", "abc", " 123 ", "18446744073709551616", "١٢٣", 3853003996):
        cfg: dict[str, Any] = dict(desk.config)
        cfg["collectionId"] = bad_id
        bad_path.write_text(json.dumps(cfg), encoding="utf-8")
        with pytest.raises(layout.LayoutError, match="collectionId"):
            layout.load_config(bad_path)

    for bad_text in ("", "   ", 42, ["a.txt"]):
        cfg = dict(desk.config)
        cfg["collectionText"] = bad_text
        bad_path.write_text(json.dumps(cfg), encoding="utf-8")
        with pytest.raises(layout.LayoutError, match="collectionText"):
            layout.load_config(bad_path)


def test_publish_one_new_item_adds_to_configured_collection(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    desk.set_collection("3853003996")
    plan = _plan(desk, "18")
    assert plan.ok, plan.problems
    calls: list[list[str]] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        if args[0] == "publish":
            return {"ok": True, "workshopId": "42", "created": True}
        return {
            "ok": True,
            "added": ["42"],
            "alreadyIn": [],
            "descriptionUpdated": False,
            "error": None,
        }

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.publish_one(
        plan, desk.root / "fake.exe", datetime(2026, 12, 15, 12, 0)
    )
    out = capsys.readouterr().out
    assert len(calls) == 2
    assert calls[0][0] == "publish"
    assert calls[1] == [
        "collection",
        "--id",
        "3853003996",
        "--add",
        "42",
        "--timeout-minutes",
        "60",
    ]
    assert "collection: added to 3853003996" in out


def test_publish_one_new_item_already_in_collection_says_so(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    desk.set_collection("3853003996")
    plan = _plan(desk, "18")
    assert plan.ok, plan.problems

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        if args[0] == "publish":
            return {"ok": True, "workshopId": "42", "created": True}
        return {"ok": True, "added": [], "alreadyIn": ["42"]}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.publish_one(
        plan, desk.root / "fake.exe", datetime(2026, 12, 15, 12, 0)
    )
    out = capsys.readouterr().out
    assert "collection: already in 3853003996" in out
    assert "collection: added" not in out


def test_pending_plan_without_visibility_says_it_joins_only_if_public(
    desk: Desk,
) -> None:
    _update_mod(desk)
    desk.set_collection("3853003996")
    screens.record_published(
        desk.shots / "14 Assigned Suits",
        "3855798324",
        [],
        datetime(2026, 12, 15),
        pending=True,
    )
    plan = _plan(desk, "14")
    assert plan.pending and plan.visibility is None
    text = "\n".join(publish.format_plan(plan))
    assert "will add to 3853003996 if the item is public" in text


def test_publish_one_collection_failure_is_reported_and_does_not_fail_publish(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    desk.set_collection("3853003996")
    plan = _plan(desk, "18")
    assert plan.ok, plan.problems

    def fake_fail(exe: Path, args: list[str]) -> dict[str, Any]:
        if args[0] == "publish":
            return {"ok": True, "workshopId": "42", "created": True}
        return {
            "ok": False,
            "added": [],
            "alreadyIn": [],
            "descriptionUpdated": False,
            "error": "AddDependency failed: k_EResultFail",
        }

    monkeypatch.setattr(publish, "run_uploader", fake_fail)
    assert publish.publish_one(
        plan, desk.root / "fake.exe", datetime(2026, 12, 15, 12, 0)
    )
    out = capsys.readouterr().out
    assert (
        "collection: FAILED (AddDependency failed: k_EResultFail); "
        "run collection.py sync --yes to add it"
    ) in out
    assert f"published: {publish.ITEM_URL.format('42')}" in out


def test_publish_one_update_does_not_call_collection(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    _update_mod(desk)
    desk.set_collection("3853003996")
    plan = _plan(desk, "14")
    assert plan.ok, plan.problems
    calls: list[str] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        if args[0] == "check":
            return {
                "ok": True,
                "item": {
                    "title": "Assigned Suits",
                    "ownedByUser": True,
                    "visibility": "public",
                },
            }
        return {"ok": True, "workshopId": "3855798324", "created": False}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.publish_one(
        plan, desk.root / "fake.exe", datetime(2026, 12, 15, 12, 0)
    )
    assert calls == ["check", "publish"]


def test_pending_first_upload_retry_adds_to_collection(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _update_mod(desk)
    desk.set_collection("3853003996")
    screens.record_published(
        desk.shots / "14 Assigned Suits",
        "3855798324",
        [],
        datetime(2026, 12, 15),
        pending=True,
    )
    plan = _plan(desk, "14", publish.Overrides(visibility="public"))
    assert plan.pending
    assert "  collection:   will add to 3853003996" in publish.format_plan(plan)
    calls: list[list[str]] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        if args[0] == "check":
            return {"ok": False, "error": "k_EResultFileNotFound"}
        if args[0] == "publish":
            return {"ok": True, "workshopId": "3855798324"}
        return {"ok": True, "added": ["3855798324"], "alreadyIn": []}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    assert calls[-1][:5] == ["collection", "--id", "3853003996", "--add", "3855798324"]
    assert "collection: added to 3853003996" in capsys.readouterr().out


def test_publish_one_non_public_new_item_does_not_join_collection(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    desk.set_collection("3853003996")
    plan = _plan(desk, "18", publish.Overrides(visibility="unlisted"))
    assert plan.ok, plan.problems
    assert (
        "  collection:   will NOT add to 3853003996: the item is unlisted; "
        "collection.py sync adds it once it is public"
    ) in publish.format_plan(plan)
    calls: list[str] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        return {"ok": True, "workshopId": "42", "created": True}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    assert calls == ["publish"]
    assert (
        "collection: not added to 3853003996: the item is unlisted; "
        "collection.py sync adds it once it is public"
    ) in capsys.readouterr().out


def _collection_check(
    title: str, *, is_collection: bool, owned: bool = True, error: str | None = None
) -> dict[str, Any]:
    item = {
        "id": 3853003996,
        "title": title,
        "ownedByUser": owned,
        "isCollection": is_collection,
        "error": error,
    }
    return {"ok": True, "item": item, "items": [item]}


def test_main_dry_run_shows_the_collection_title(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    desk.set_collection("3853003996")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[list[str]] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        return _collection_check("Co0p Dawg's Baro Mods", is_collection=True)

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.main(["18", "--config", str(desk.config_path)]) == 0
    assert calls == [["check", "--item", "3853003996", "--timeout-minutes", "60"]]
    assert (
        "collection:   will add to 3853003996 'Co0p Dawg's Baro Mods'"
        in capsys.readouterr().out
    )


def test_main_refuses_a_collection_id_that_is_not_a_collection(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    desk.set_collection("3853003996")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[str] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        if args[0] == "check":
            return _collection_check("Assigned Suits", is_collection=False)
        return {"ok": True, "workshopId": "42", "created": True}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.main(["18", "--yes", "--config", str(desk.config_path)]) == 0
    out = capsys.readouterr().out
    assert calls == ["check", "publish"]
    problem = "'Assigned Suits' is not a Workshop collection; check collectionId"
    assert f"collection:   will NOT add to 3853003996: {problem}" in out
    assert (
        f"collection: FAILED ({problem}); fix collectionId, then "
        "run collection.py sync --yes to add it"
    ) in out
    assert f"published: {publish.ITEM_URL.format('42')}" in out


def test_publish_one_reports_an_add_result_that_names_neither_list(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _new_mod(desk)
    desk.set_collection("3853003996")
    plan = _plan(desk, "18")

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        if args[0] == "publish":
            return {"ok": True, "workshopId": "42", "created": True}
        return {"ok": True, "added": ["7"], "alreadyIn": []}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    out = capsys.readouterr().out
    assert "collection: added" not in out
    assert "collection: FAILED (the uploader did not report 42 as added: " in out
    assert "); run collection.py sync --yes to add it" in out


@pytest.mark.parametrize(
    ("check", "visibility", "expected"),
    [
        (
            {"ok": True, "item": {"ownedByUser": True, "visibility": "public"}},
            None,
            "collection: added to 3853003996",
        ),
        (
            {"ok": False, "error": "k_EResultFileNotFound"},
            None,
            "collection: not added to 3853003996: the item is of unknown visibility",
        ),
        (
            {"ok": True, "item": {"ownedByUser": True, "visibility": "friends"}},
            None,
            "collection: not added to 3853003996: the item is friends",
        ),
    ],
    ids=["live-public", "unreadable", "live-friends"],
)
def test_pending_retry_without_visibility_joins_only_when_steam_says_public(
    check: dict[str, Any],
    visibility: str | None,
    expected: str,
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _update_mod(desk)
    desk.set_collection("3853003996")
    screens.record_published(
        desk.shots / "14 Assigned Suits",
        "3855798324",
        [],
        datetime(2026, 12, 15),
        pending=True,
    )
    plan = _plan(desk, "14", publish.Overrides(visibility=visibility))
    assert plan.pending and plan.visibility is None
    calls: list[str] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        if args[0] == "check":
            return check
        if args[0] == "publish":
            return {"ok": True, "workshopId": "3855798324"}
        return {"ok": True, "added": ["3855798324"], "alreadyIn": []}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.publish_one(plan, desk.root / "fake.exe", datetime(2026, 12, 15))
    assert expected in capsys.readouterr().out
    joined = calls[-1] == "collection"
    assert joined == expected.startswith("collection: added")


def _raise_os_error(exe: Path, args: list[str]) -> dict[str, Any]:
    raise PermissionError(13, "Access is denied")


@pytest.mark.parametrize(
    ("check", "plan_line", "verb_called"),
    [
        (
            {"ok": False, "error": "Steam API init failed"},
            "will add to 3853003996; could not check the collection (Steam API init failed)",
            True,
        ),
        (
            _raise_os_error,
            "will add to 3853003996; could not check the collection ([Errno 13] Access is denied)",
            True,
        ),
        (
            {"ok": True, "item": {"id": 3853003996, "title": "Mods"}},
            (
                "will add to 3853003996; could not check the collection "
                "(the uploader build is older than the scripts: rebuild it with dotnet build"
            ),
            True,
        ),
        (
            {"ok": True, "item": {"id": 3853003996, "title": "Mods"}, "items": []},
            (
                "will NOT add to 3853003996: "
                "the uploader build is older than the scripts: rebuild it with dotnet build"
            ),
            False,
        ),
        (
            {"ok": False, "error": "Item 3853003996: k_EResultFileNotFound."},
            (
                "will NOT add to 3853003996: Steam reports an error for it "
                "(Item 3853003996: k_EResultFileNotFound.)"
            ),
            False,
        ),
        (
            _collection_check("", is_collection=False, error="k_EResultAccessDenied"),
            "will NOT add to 3853003996: Steam reports an error for it (k_EResultAccessDenied)",
            False,
        ),
        (
            _collection_check("Theirs", is_collection=True, owned=False),
            "will NOT add to 3853003996: 'Theirs' does not belong to the logged-in Steam account",
            False,
        ),
    ],
    ids=[
        "check-failed",
        "os-error",
        "old-build-no-items",
        "old-build-no-isCollection",
        "item-error-result",
        "item-error-field",
        "not-owned",
    ],
)
def test_main_collection_read_blocks_only_config_problems(
    check: Any,
    plan_line: str,
    verb_called: bool,
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _new_mod(desk)
    desk.set_collection("3853003996")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[str] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        if args[0] == "check":
            return check(exe, args) if callable(check) else check
        if args[0] == "publish":
            return {"ok": True, "workshopId": "42", "created": True}
        return {"ok": False, "error": "Item 3853003996: k_EResultTimeout."}

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.main(["18", "--yes", "--config", str(desk.config_path)]) == 0
    out = capsys.readouterr().out
    assert f"collection:   {plan_line}" in out
    assert ("collection" in calls) == verb_called
    retry = "run collection.py sync --yes to add it"
    if verb_called:
        assert "fix collectionId" not in out
        assert "collection: FAILED (could not check the collection (" in out
        assert f"); Item 3853003996: k_EResultTimeout.); {retry}" in out
    elif "older than the scripts" in plan_line:
        assert f"); rebuild, then {retry}" in out
        assert "fix collectionId" not in out
    else:
        assert f"); fix collectionId, then {retry}" in out
    assert f"published: {publish.ITEM_URL.format('42')}" in out


def test_main_does_not_read_the_collection_for_an_update_only_plan(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _update_mod(desk)
    desk.set_collection("3853003996")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[list[str]] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        return _collection_check("Mods", is_collection=True)

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.main(["14", "--config", str(desk.config_path)]) == 0
    assert calls == []
    assert "collection:" not in capsys.readouterr().out


def test_main_does_not_read_the_collection_while_the_game_runs(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    _new_mod(desk)
    desk.set_collection("3853003996")
    monkeypatch.setattr(publish, "game_running", lambda: True)
    calls: list[list[str]] = []

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        return _collection_check("Mods", is_collection=True)

    monkeypatch.setattr(publish, "run_uploader", fake)
    assert publish.main(["18", "--config", str(desk.config_path)]) == 1
    assert calls == []


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("3853003996", True),
        ("1", True),
        ("18446744073709551615", True),
        ("0", False),
        ("0123", False),
        ("18446744073709551616", False),
        ("1" * 21, False),
        ("9" * 5000, False),
        ("", False),
    ],
)
def test_is_workshop_id_refuses_leading_zeros_and_overlong_ids(
    value: str, ok: bool
) -> None:
    assert layout.is_workshop_id(value) is ok
