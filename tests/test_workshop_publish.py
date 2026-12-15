"""`publish.py` and `layout.py`: selectors, draft picking, tags, limits, LocalMods matching and the after-steps."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import stat
import sys
from typing import Any

import layout
import publish
import pytest
import screens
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
    assert d is not None and d.prefix == "23 Mod - A" and d.variant
    d = layout.parse_draft(Path("16 Sub - description 1.1.1 (Submarine).txt"))
    assert d is not None and (d.version, d.tags) == ("1.1.1", "Submarine")
    d = layout.parse_draft(Path("12 Locker - Descendant - change note.txt"))
    assert d is not None and d.plain and d.prefix == "12 Locker - Descendant"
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
        "no LocalMods package is named 'EK Engineering Arm'; near matches: "
        "EKUtilityArm (EK Utility H&H - Engineering Arm); pass --mod-dir"
    ]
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
    desk: Desk, monkeypatch: pytest.MonkeyPatch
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
    assert [c[0] for c in calls] == ["publish"]
    assert jobs[0]["workshopId"] is None and jobs[0]["galleryFiles"] == [
        str(shots / "20261215-120000.jpg")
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
        f'--description "{plan.description}"',
        f'--change-note "{plan.change_note}"',
        f'--preview "{plan.preview}"',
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
    assert _plan(desk, "18").problems == [
        "published as item 999 per .published.json; filelist.xml has no steamworkshopid; add it or pass --mod-dir"
    ]


def test_done_history_without_filelist_id_stops(desk: Desk) -> None:
    _new_mod(desk)
    desk.draft("18 Supply Lines", "18 Supply Lines - change note.txt", where="done")
    problems = _plan(desk, "18").problems
    assert len(problems) == 1 and problems[0].startswith(
        "done/ already holds published text"
    )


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

    def fake_publish(plan: Any, exe: Path, now: Any) -> bool:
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
