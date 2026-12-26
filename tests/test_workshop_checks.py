"""`checks.py` and the release gate in `publish.py`: records, the package hash, and what warns before an upload."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import checks
import layout
import publish
import pytest
import screens
from conftest import PUBLISH_SCRIPTS
from workshopfixtures import GAME_VERSION, Desk

PREFIX = "14 Assigned Suits"
RECORD = f"{PREFIX} - in-game checks 1.0.1.md"
# Worked out by hand from the rule: path, NUL, SHA-256 of the bytes, without the rewritten attributes.
PINNED = "073da4324290758b442c8e73ea74731385bf90bcedf7851ebd6a171ae6785a19"
TESTING = """# In-game test script

| # | Area | Do | Expect |
|---|---|---|---|
| U0 | Load | Start a round. | No red lines. |
| F6 | Two-handed item | Hold `a \\| b`; **aim**. | It sits in front. |
| F7 | Broken row | Hold a | b. | Too many cells. |
| F8 | Twice | One. | - |
| F8 | Twice | Two. | - |

| # | API | Do | Expect |
|:--|:-:|---|---|
| UP1 | `Refresh` | Check 6. | Not run. |
| UP2 | `Spawn` | | It has | an extra cell. |
| UP3 | `Scan` | Look. | Lua does not run here. |
"""


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    """An update that is ready but for its checks record."""
    made = Desk(tmp_path)
    made.draft(PREFIX, f"{PREFIX} - change note 1.0.1.txt", "1.0.1: fixes.\r\n")
    package = made.mod("AssignedSuits", "Assigned Suits", "1.0.1", "42")
    (package / "Items").mkdir()
    (package / "Items" / "a.xml").write_bytes(b"<Items />")
    return made


def _package(desk: Desk) -> Path:
    return desk.local / "AssignedSuits"


def _plan(desk: Desk) -> publish.Plan:
    return publish.plan_mod(
        desk.config, "14", layout.local_mods(desk.local), GAME_VERSION
    )


def _problems(desk: Desk) -> list[str]:
    """Return what the record says is missing, after checking that none of it stops the mod."""
    plan = _plan(desk)
    assert plan.ok, plan.problems
    assert plan.checks is not None and not plan.checks.complete
    return plan.checks.problems


def _run(desk: Desk, *args: str) -> int:
    return checks.main([*args, "--config", str(desk.config_path)])


def _uploader(calls: list[str], published: str = "1.0.0") -> Any:
    """Return a fake uploader that accepts everything and notes each verb."""

    def fake(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        item = {"title": "Assigned Suits", "metadata": f"modversion={published}"}
        return {"ok": True, "workshopId": "42", "item": item}

    return fake


# The gate


def test_passed_and_explained_rows_let_the_mod_go(desk: Desk) -> None:
    record = desk.record(
        "14",
        "- [x] U0: Load - Start a round",
        "- [skip] F14: Multiplayer | no second player",
    )
    plan = _plan(desk)
    assert plan.ok, plan.problems
    assert plan.warnings == []
    assert plan.checks is not None and plan.checks.path == record
    lines = publish.format_plan(plan)
    at = lines.index("  checks: 1 passed, 1 skipped")
    assert lines[at + 1] == "      skipped F14: Multiplayer | no second player"


def test_no_record_warns(desk: Desk) -> None:
    [problem] = _problems(desk)
    assert problem.startswith("no record of in-game checks for 1.0.1 (make one with ")
    # The record of another version does not count.
    desk.record("14").rename(desk.text / PREFIX / RECORD.replace("1.0.1", "1.0.0"))
    [problem] = _problems(desk)
    assert problem.startswith("no record of in-game checks for 1.0.1")


def test_a_record_of_another_version_is_named_with_its_open_checks(desk: Desk) -> None:
    rows = ("- [x] U0: a", "- [fail] F6: b | crashed", "- [ ] F7: c")
    old = desk.record("14", *rows)
    kept = old.with_name(RECORD.replace("1.0.1", "1.0.0"))
    old.rename(kept)
    desk.record("14")
    plan = _plan(desk)
    assert plan.ok, plan.problems
    assert plan.warnings == [f"not used: {kept.name} (failed: F6; not run: F7)"]
    kept.write_text("- [?] F6: b\n", encoding="utf-8")
    [warning] = _plan(desk).warnings
    assert warning.startswith(f"not used: {kept.name} is malformed")


def test_a_record_in_done_does_not_count(desk: Desk) -> None:
    record = desk.record("14")
    done = desk.text / PREFIX / "done"
    done.mkdir()
    record.rename(done / RECORD)
    [problem] = _problems(desk)
    assert "in-game checks for 1.0.1 are already in done/" in problem


@pytest.mark.parametrize(
    ("rows", "problem"),
    [
        (["- [x] U0: a", "- [ ] F6: b"], "in-game checks not run: F6"),
        (
            ["- [x] U0: a", "- [skip] F6: b"],
            "without a reason, written '- [skip] ID: text | reason'",
        ),
        (
            ["- [x] U0: a", "- [skip] F6: b |  "],
            "without a reason, written '- [skip] ID: text | reason'",
        ),
        (
            ["- [x] U0: a", "- [skip] F6: hold a | b | "],
            "without a reason, written '- [skip] ID: text | reason'",
        ),
        (["- [skip] F6: b | no time"], "no in-game check passed"),
        (["- [x] U0: a", "- [skip] F6: b|no gun"], "skipped without a reason"),
        (["- [x] U0: a", "> - [ ] F6: b"], "line 6 hides a check as a note"),
        (["- [x] U0: a", "# - [ ] F6: b"], "line 6 hides a check as a note"),
        (["- [x] U0: a", "> > * [x] F6: b"], "line 6 hides a check as a note"),
        (["- [x] U0: a", "- [x] U0: b"], "Checks: line (repeated: U0)"),
        (["- [x] U0: a", "- [X?] F6: b"], "line 6 has the unknown mark [X?]"),
        (["- [x] U0: a", "- [] F6: b"], "line 6 has the unknown mark []"),
        (["- [x] U0: a", "[ ] F6: b"], "line 6 is not a check"),
        (["- [x] U0: a", "* [ ] F6: b"], "line 6 is not a check"),
        (["- [x] U0: a", "  - [ ] F6: b"], "line 6 is not a check"),
        (["- [x] U0: a", "- [ ] F6 b"], "line 6 is not a check"),
        (["- [x] U0: a", "Game: 1.0"], "exactly one 'Game: <version>' line"),
        (["- [x] U0: a", f"Package: sha256:{'0' * 64}"], "exactly one 'Package:"),
        (["- [x] U0: a", "Checks: U0"], "exactly one 'Checks: <ids>' line"),
        (["- [x] U0: a", "Not included: none"], "exactly one 'Not included: <ids>'"),
    ],
)
def test_an_unfinished_or_malformed_record_warns(
    desk: Desk, rows: list[str], problem: str
) -> None:
    desk.record("14", *rows)
    problems = _problems(desk)
    assert len(problems) == 1 and problem in problems[0], problems


@pytest.mark.parametrize(
    ("listed", "problem"),
    [
        ("U0, F6", "(missing: F6)"),
        ("F7", "(missing: F7)"),
        ("F7", "(extra: U0)"),
        ("u0", "(extra: U0)"),
    ],
)
def test_rows_that_are_not_the_chosen_checks_warn(
    desk: Desk, listed: str, problem: str
) -> None:
    desk.record("14", "- [x] U0: a", listed=listed)
    [found] = _problems(desk)
    assert f"the rows are not those of its Checks: line {problem}" in found


def test_a_malformed_record_names_the_allowed_forms(desk: Desk) -> None:
    desk.record("14", "- [x] U0: a", "- [done] F6: b")
    [problem] = _problems(desk)
    for form in ("- [ ] ID", "- [x] ID", "- [fail] ID", "- [skip] ID: text | reason"):
        assert form in problem
    assert "notes (>)" in problem


def test_what_a_person_may_write(desk: Desk) -> None:
    desk.record(
        "14",
        "- [X] U0: a",
        "- [skip] F6: hold a | b | no gun",
        "### Second evening",
        "> [x] is what I put for a pass",
        ">",
        "#",
    )
    plan = _plan(desk)
    assert plan.ok, plan.problems
    assert plan.checks is not None and plan.checks.record is not None
    assert plan.checks.record.rows == [
        checks.Check("U0", "a", "x"),
        checks.Check("F6", "hold a | b", "skip", "no gun"),
    ]


def test_what_was_left_out_is_shown_and_does_not_stop(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.record(
        "14",
        left_out=(
            "Not included, never run in game: F6, U13",
            "Not included, maybe never run in game: U7b, U8",
            "Not included: U1, U2, U3, F6, U13, U7b, U8, U9, M1",
        ),
    )
    shown = [
        "  not included, never run in game: 2 (F6, U13)",
        "  not included, maybe never run in game (their section says so): 2 (U7b, U8)",
        "  not included, others: 5 (U1-U3, U9, M1)",
    ]
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[str] = []
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    assert _run(desk, "status", "14") == 0
    lines = capsys.readouterr().out.splitlines()
    at = lines.index(shown[0])
    assert lines[at : at + 3] == shown
    assert publish.main(["14", "--yes", "--config", str(desk.config_path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    at = lines.index(shown[0])
    assert lines[at : at + 3] == shown
    assert at < lines.index("== publishing 14 Assigned Suits")
    assert calls == ["check", "publish"]


def test_a_record_without_a_script_says_so(desk: Desk) -> None:
    desk.record("14")
    lines = publish.format_plan(_plan(desk))
    assert "  not included: unknown (no test script given)" in lines


@pytest.mark.parametrize(
    "left_out",
    [
        ("Not included: U1",),
        ("Not included, never run in game: U1",),
        ("Not included: U1", "Not included, never run in game: U1"),
        (
            "Not included: unknown (no test script given)",
            "Not included, maybe never run in game: U1",
        ),
        (),
    ],
)
def test_a_record_must_say_what_was_left_out(
    desk: Desk, left_out: tuple[str, ...]
) -> None:
    desk.record("14", left_out=left_out)
    [problem] = _problems(desk)
    assert "it needs exactly one 'Not included" in problem


@pytest.mark.parametrize("missing", ["Package:", "Game:", "Checks:"])
def test_a_record_without_its_header_lines_warns(desk: Desk, missing: str) -> None:
    record = desk.record("14")
    lines = record.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if not line.startswith(missing)]
    record.write_text("\n".join(kept), encoding="utf-8")
    [problem] = _problems(desk)
    assert f"it needs exactly one '{missing}" in problem


def test_an_unreadable_record_warns(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = desk.record("14")
    good = record.read_bytes()
    record.write_bytes(good + b"> \x92\n")
    [problem] = _problems(desk)
    assert problem.startswith(f"cannot read {record}")

    record.write_bytes(good)
    real = Path.read_text

    def denied(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == record:
            raise PermissionError("in use")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    [problem] = _problems(desk)
    assert problem == f"cannot read {record}: in use"


def test_an_unreadable_package_file_stops(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = desk.record("14")
    real = Path.read_bytes

    def denied(self: Path) -> bytes:
        if self.name == "a.xml":
            raise PermissionError("in use")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", denied)
    plan = _plan(desk)
    [problem] = plan.problems
    assert problem.startswith("cannot hash the package") and "in use" in problem
    # It is the package that cannot be read, so it stops the mod without a record too.
    record.unlink()
    assert _plan(desk).problems == [problem]
    calls: list[str] = []
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    assert not publish.publish_one(plan, desk.root / "x.exe", datetime(2026, 12, 23))
    assert calls == ["check"]


def test_a_changed_package_warns_and_names_the_way_out(desk: Desk) -> None:
    desk.record("14")
    (_package(desk) / "Items" / "a.xml").write_bytes(b"<Items/>")
    [problem] = _problems(desk)
    assert "the package changed after" in problem
    assert '(checks.py new "14" --again --force)' in problem
    # The command it names works, and gives the same checks, open again.
    assert _run(desk, "new", "14", "--again") == 1
    assert _run(desk, "new", "14", "--again", "--force") == 0
    record = checks.read_record(desk.text / PREFIX / RECORD)
    assert record.rows == [checks.Check("A1", "Load a round")]
    assert record.package == _hash_of(_package(desk))


def test_another_game_version_only_warns(desk: Desk) -> None:
    desk.record("14", game="1.14.0.0")
    plan = _plan(desk)
    assert plan.ok
    assert plan.warnings == [
        f"the in-game checks were run on game 1.14.0.0; {GAME_VERSION} is installed"
    ]


def test_two_records_for_one_version_warn(desk: Desk) -> None:
    record = desk.record("14")
    other = record.with_name(RECORD.replace("in-game", "In-Game"))
    if other.exists():
        pytest.skip("the disk ignores case, so there cannot be two")
    other.write_bytes(record.read_bytes())
    [problem] = _problems(desk)
    assert problem.startswith("several records of in-game checks for 1.0.1")


def test_the_record_is_not_a_text_draft(desk: Desk) -> None:
    desk.record("14")
    mod = layout.resolve_selector(desk.text, "14")
    assert mod.prefix == PREFIX
    assert sorted(d.kind for d in mod.drafts) == ["change note", "in-game checks"]
    plan = _plan(desk)
    assert plan.description is None
    assert not any("not used" in w for w in plan.warnings)


# publish.py around the gate


def _changed_package(desk: Desk) -> None:
    desk.record("14")
    (_package(desk) / "Items" / "new.xml").write_bytes(b"<Items />")


def _undecodable(desk: Desk) -> None:
    record = desk.record("14")
    record.write_bytes(record.read_bytes() + b"> \x92\n")


@pytest.mark.parametrize(
    ("prepare", "state", "alert"),
    [
        (
            lambda desk: None,
            "not complete",
            "CHECKS WARNING: no record of in-game checks for 1.0.1",
        ),
        (
            lambda desk: desk.record("14", "- [x] U0: a", "- [ ] F6: b"),
            "not complete",
            "CHECKS WARNING: in-game checks not run: F6",
        ),
        (
            lambda desk: desk.record("14", "- [x] U0: a", "- [fail] F6: b | crashed"),
            "FAILED",
            "CHECK FAILED: F6: b | crashed",
        ),
        (
            lambda desk: desk.record("14", "- [x] U0: a", "- [skip] F6: b"),
            "not complete",
            "CHECKS WARNING: in-game checks skipped without a reason",
        ),
        (
            lambda desk: desk.record("14", "- [skip] F6: b | no gun"),
            "not complete",
            "CHECKS WARNING: no in-game check passed",
        ),
        (
            _changed_package,
            "not complete",
            "CHECKS WARNING: the package changed after",
        ),
        (_undecodable, "not complete", "CHECKS WARNING: cannot read"),
        (
            lambda desk: desk.record("14", "- [x] U0: a", "- [done] F6: b"),
            "not complete",
            f"CHECKS WARNING: {RECORD} is malformed",
        ),
    ],
    ids=["none", "open", "failed", "skip", "no-pass", "changed", "unreadable", "form"],
)
def test_no_record_problem_blocks_an_upload(
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    prepare: Callable[[Desk], object],
    state: str,
    alert: str,
) -> None:
    prepare(desk)
    record = desk.text / PREFIX / RECORD
    before = record.read_bytes() if record.exists() else None
    calls: list[str] = []
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    for mode in ([], ["--yes"]):
        assert publish.main(["14", *mode, "--config", str(desk.config_path)]) == 0
        out = capsys.readouterr().out
        assert f"== 14 Assigned Suits: READY (in-game checks {state})\n" in out
        # Once in the plan, and not again when the package is read again before the upload.
        assert out.count(f"  {alert}") == 1
        assert "STOP" not in out
    assert calls == ["check", "publish"]
    # The record is evidence: it stays as the person left it, and is not filed as finished.
    done = desk.text / PREFIX / "done"
    assert not (done / RECORD).exists()
    assert (done / f"{PREFIX} - change note 1.0.1.txt").is_file()
    assert (record.read_bytes() if record.exists() else None) == before
    left = f"  left {RECORD} where it is: in-game checks {state}\n"
    assert (left in out) == (before is not None)


def test_a_record_from_before_a_rename_only_warns(desk: Desk) -> None:
    record = desk.record("14", "- [x] U0: a", "- [fail] F6: b")
    old = record.with_name("14 Old Suits - in-game checks 1.0.0.md")
    record.rename(old)
    plan = _plan(desk)
    assert plan.ok, plan.problems
    assert plan.text is not None and plan.text.prefix == PREFIX
    assert plan.warnings == [f"not used: {old.name} (failed: F6)"]


def test_other_problems_still_stop_a_mod_with_open_checks(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.record("14", "- [fail] F6: b")
    (desk.text / PREFIX / f"{PREFIX} - change note 1.0.1.txt").unlink()
    calls: list[str] = []
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    for mode in ([], ["--yes"]):
        assert publish.main(["14", *mode, "--config", str(desk.config_path)]) == 1
        out = capsys.readouterr().out
        assert "== 14 Assigned Suits: STOPPED (in-game checks FAILED)" in out
        assert "STOP: no change note draft" in out
        assert "CHECK FAILED: F6: b" in out
    assert calls == []


def test_failed_rows_come_first_and_the_counts_name_every_mark(desk: Desk) -> None:
    desk.record("14", "- [ ] U0: a", "- [x] U1: b", "- [fail] F6: c", "- [fail] F7: d")
    lines = publish.format_plan(_plan(desk))
    assert "  checks: 1 passed, 0 skipped, 2 FAILED, 1 not run" in lines
    at = lines.index("  CHECK FAILED: F6: c")
    assert lines[at + 1] == "  CHECK FAILED: F7: d"
    assert lines[at + 2].startswith("  CHECKS WARNING: in-game checks not run: U0")


def test_a_failed_row_shows_even_when_the_record_is_malformed(desk: Desk) -> None:
    desk.record("14", "- [x] U0: a", "- [fail] F6: b | crashed", "oops")
    plan = _plan(desk)
    assert plan.ok
    lines = publish.format_plan(plan)
    assert lines[0].endswith("READY (in-game checks FAILED)")
    assert "  CHECK FAILED: F6: b | crashed" in lines


def test_passes_on_another_package_are_not_counted_as_passes_on_this_one(
    desk: Desk,
) -> None:
    _changed_package(desk)
    [line] = [x for x in publish.format_plan(_plan(desk)) if x.startswith("  checks:")]
    assert line.endswith("on an earlier state of the package, not on this one")


def test_a_record_left_after_a_publish_is_named_for_the_next_version(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.record("14", "- [x] U0: a", "- [fail] F6: b", "- [ ] F7: c")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", _uploader([]))
    assert publish.main(["14", "--yes", "--config", str(desk.config_path)]) == 0
    # The publish rewrote filelist.xml, and the record still fits the package.
    plan = _plan(desk)
    assert plan.checks is not None and not plan.checks.outdated
    filelist = _package(desk) / "filelist.xml"
    text = filelist.read_text(encoding="utf-8").replace("1.0.1", "1.0.2")
    filelist.write_text(text, encoding="utf-8")
    warnings = _plan(desk).warnings
    assert f"not used: {RECORD} (failed: F6; not run: F7)" in warnings


def test_only_check_steam_needs_no_record(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    args = ["14", "--only-check-steam", "--config", str(desk.config_path)]
    assert publish.main(args) == 0
    assert calls == ["check"]
    assert "published modversion: 1.0.0" in capsys.readouterr().out


def test_an_upload_moves_the_record_to_done(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = desk.record("14")
    calls: list[str] = []
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    assert publish.main(["14", "--yes", "--config", str(desk.config_path)]) == 0
    assert calls == ["check", "publish"]
    assert not record.exists()
    assert (desk.text / PREFIX / "done" / RECORD).is_file()


def test_a_package_changed_after_planning_warns_before_the_upload(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.record("14")
    plan = _plan(desk)
    assert plan.ok
    (_package(desk) / "Items" / "new.xml").write_bytes(b"<Items />")
    calls: list[str] = []
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    assert publish.publish_one(plan, desk.root / "x.exe", datetime(2026, 12, 23))
    assert calls == ["check", "publish"]
    assert "  CHECKS WARNING: the package changed after" in capsys.readouterr().out
    # The passes in the record are not for what went out, so it is not filed as finished.
    assert (desk.text / PREFIX / RECORD).is_file()


def test_a_package_changed_while_the_images_are_prepared_warns(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.record("14")
    plan = _plan(desk)

    def prepare(*_: Any) -> list[Path]:
        (_package(desk) / "Items" / "new.xml").write_bytes(b"<Items />")
        return []

    calls: list[str] = []
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    monkeypatch.setattr(screens, "prepare", prepare)
    assert publish.publish_one(plan, desk.root / "x.exe", datetime(2026, 12, 23))
    assert calls == ["check", "publish"]
    assert "  CHECKS WARNING: the package changed after" in capsys.readouterr().out
    # The passes in the record are not for what went out, so it is not filed as finished.
    assert (desk.text / PREFIX / RECORD).is_file()


def test_a_failed_first_upload_retries_on_the_same_record(tmp_path: Path) -> None:
    desk = Desk(tmp_path)
    desk.draft("18 Lines", "18 Lines - description (QOL).txt")
    desk.draft("18 Lines", "18 Lines - change note.txt")
    desk.preview("18 Lines.png")
    package = desk.mod(
        "Lines", "Lines", "0.1.0", extra=' expectedhash="A" installtime="5"'
    )
    desk.record("18")
    before = _hash_of(package)
    publish.rewrite_local_filelist(package / "filelist.xml", "77", "0.1.0", "1.16.0.0")
    assert _hash_of(package) == before
    note = desk.text / "18 Lines" / "18 Lines - change note.txt"
    plan = publish.plan_mod(
        desk.config,
        "18",
        layout.local_mods(desk.local),
        GAME_VERSION,
        publish.Overrides(change_note=note),
    )
    assert not plan.new
    assert plan.ok, plan.problems


# The hash


def _hash_of(folder: Path) -> str:
    return checks.package_hash(folder)


def test_the_hash_covers_what_the_upload_stages(desk: Desk) -> None:
    package = _package(desk)
    names = {
        ".git/config": False,
        ".hidden": False,
        "Items/.hidden": False,
        "Items/x.TMP": False,
        "x.tmp/kept.xml": True,
        "Items/x.tmp.xml": True,
        "Sub/filelist.xml": True,
    }
    for name, staged in names.items():
        before = _hash_of(package)
        path = package / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"data")
        assert (_hash_of(package) != before) == staged, name
    assert sorted(name for name, _ in checks.staged_files(package)) == [
        "Items/a.xml",
        "Items/x.tmp.xml",
        "Sub/filelist.xml",
        "filelist.xml",
        "x.tmp/kept.xml",
    ]


def test_the_hash_covers_linked_folders(desk: Desk) -> None:
    """The uploader copies what a junction or symlink points to, so a change there counts."""
    package = _package(desk)
    target = desk.root / "Shared"
    target.mkdir()
    (target / "a.lua").write_bytes(b"return 1")
    link = package / "Lua"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    assert "Lua/a.lua" in [name for name, _ in checks.staged_files(package)]
    before = _hash_of(package)
    (target / "a.lua").write_bytes(b"return 2")
    assert _hash_of(package) != before


def test_the_hash_sees_names_and_every_other_filelist_change(desk: Desk) -> None:
    package = _package(desk)
    seen = {_hash_of(package)}
    (package / "Items" / "a.xml").rename(package / "Items" / "b.xml")
    seen.add(_hash_of(package))
    filelist = package / "filelist.xml"
    text = filelist.read_bytes()
    filelist.write_bytes(text.replace(b'corepackage="False"', b'corepackage="True"'))
    seen.add(_hash_of(package))
    filelist.write_bytes(text.replace(b"Items/a.xml", b"Items/b.xml"))
    seen.add(_hash_of(package))
    assert len(seen) == 4


def test_the_hash_of_a_known_package(tmp_path: Path) -> None:
    """A changed hash rule would ask for new checks on every package, so it is pinned."""
    (tmp_path / "Lua").mkdir()
    (tmp_path / "Lua" / "a.lua").write_bytes(b"return 1\r\n")
    (tmp_path / "filelist.xml").write_bytes(
        b'\xef\xbb\xbf<contentpackage name="A" ModVersion="1.0" altnames="B"/>'
    )
    assert _hash_of(tmp_path) == PINNED


# The command line


def test_new_writes_an_open_record_and_status_reads_it(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    testing = desk.root / "TESTING.md"
    testing.write_text(TESTING, encoding="utf-8")
    args = ["--testing", str(testing), "--ids", "F6,U0"]
    injected = "R1: Look\n- [x] R2: sneaked | in"
    assert _run(desk, "new", "14", *args, "--row", injected) == 0
    record = checks.read_record(desk.text / PREFIX / RECORD)
    assert (record.package, record.game) == (_hash_of(_package(desk)), GAME_VERSION)
    assert record.left_out == ["F7", "F8", "UP1", "UP2", "UP3"]
    assert record.never_run == ["UP1"]
    assert record.rows == [
        checks.Check("F6", "Two-handed item - Hold `a / b`; **aim**."),
        checks.Check("U0", "Load - Start a round."),
        checks.Check("R1", "Look - [x] R2: sneaked / in"),
    ]
    capsys.readouterr()
    assert _run(desk, "status", "14") == 1
    out = capsys.readouterr().out
    assert "== 14 Assigned Suits: in-game checks not complete" in out
    assert "not run F6: Two-handed item - Hold" in out
    assert "CHECKS WARNING: in-game checks not run: F6, U0, R1" in out
    assert "STOP" not in out


def test_new_reads_a_table_without_area_and_do(desk: Desk) -> None:
    testing = desk.root / "TESTING.md"
    testing.write_text(TESTING, encoding="utf-8")
    args = ["--testing", str(testing), "--ids", "UP1,UP2", "--row", "F7: Hold a or b"]
    assert _run(desk, "new", "14", *args) == 0
    record = checks.read_record(desk.text / PREFIX / RECORD)
    assert record.rows == [
        checks.Check("UP1", "`Refresh` - Check 6. - Not run."),
        checks.Check("UP2", "`Spawn` - It has - an extra cell."),
        checks.Check("F7", "Hold a or b"),
    ]
    assert record.left_out == ["U0", "F6", "F8", "UP3"]
    assert record.never_run == []


@pytest.mark.parametrize(
    ("text", "never"),
    [
        ("Not run in game. Start a campaign.", True),
        ("**Not run.** The wrench goes to the free slot.", True),
        ("Multiplayer (not run)", True),
        ("It has not been run.", True),
        ("Never run in game", True),
        ("The Lua does not run on a client.", False),
        ("Untested in multiplayer.", True),
        ("**Not** run in game.", True),
        ("Hasn't been run.", True),
        ("Not checked in game.", True),
        ("Did not run in game.", True),
        ("The script must not run twice.", False),
        ("Run once in game.", False),
    ],
)
def test_the_wordings_of_a_check_never_run(
    tmp_path: Path, text: str, never: bool
) -> None:
    path = tmp_path / "T.md"
    path.write_text(f"| # | Do |\n|---|---|\n| A1 | {text} |\n", encoding="utf-8")
    ids = checks.left_out(checks.read_script(path), [])
    assert ids == (["A1"], ["A1"] if never else [], [])


def test_a_section_that_says_not_run_covers_its_own_rows_only(tmp_path: Path) -> None:
    path = tmp_path / "T.md"
    table = "| # | Do |\n|---|---|\n"
    path.write_text(
        f"# A\nRun in game.\n\n{table}| A1 | Look |\n"
        f"## F\nIt has not been run in game: no row is confirmed.\n\n{table}"
        f"| F6 | Hold a gun |\n| F7 | Not run. |\n\nMore:\n\n{table}| F8 | Swim |\n"
        f"## G\n{table}| G1 | Walk |\n",
        encoding="utf-8",
    )
    ids = checks.left_out(checks.read_script(path), [])
    assert ids == (["A1", "F6", "F7", "F8", "G1"], ["F7"], ["F6", "F8"])


def test_again_keeps_the_lists_and_refuses_a_lost_row(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    left = (
        "Not included, never run in game: F9",
        "Not included, maybe never run in game: F8",
        "Not included: F8, F9",
    )
    rows = ("- [x] U0: a", "- [skip] F6: b | no gun")
    record = desk.record("14", *rows, left_out=left)
    assert _run(desk, "new", "14", "--again", "--force") == 0
    made = checks.read_record(record)
    assert made.rows == [checks.Check("U0", "a"), checks.Check("F6", "b")]
    assert (made.left_out, made.never_run) == (["F8", "F9"], ["F9"])
    assert made.maybe_run == ["F8"]
    text = record.read_text(encoding="utf-8")
    record.write_text(text.replace("- [ ] F6: b\n", ""), encoding="utf-8")
    capsys.readouterr()
    assert _run(desk, "new", "14", "--again", "--force") == 2
    assert "(missing: F6)" in capsys.readouterr().err


def test_status_is_ready_once_a_person_marked_the_rows(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(desk, "new", "14", "--row", "U0: a", "--row", "F6: b") == 0
    path = desk.text / PREFIX / RECORD
    text = path.read_text(encoding="utf-8")
    text = text.replace("- [ ] U0: a", "- [x] U0: a")
    text = text.replace("- [ ] F6: b", "- [skip] F6: b | no gun")
    path.write_text(text, encoding="utf-8")
    capsys.readouterr()
    assert _run(desk, "status", "14") == 0
    out = capsys.readouterr().out
    assert "== 14 Assigned Suits: in-game checks complete" in out
    assert "checks: 1 passed, 1 skipped" in out
    assert "skipped F6: b | no gun" in out
    plan = _plan(desk)
    assert plan.checks is not None and plan.checks.complete


@pytest.mark.parametrize("mark", ["x", "fail", "skip", "done"])
def test_new_keeps_a_marked_record_unless_forced(desk: Desk, mark: str) -> None:
    record = desk.record("14", "- [ ] U0: a", f"- [{mark}] F6: b")
    before = record.read_bytes()
    assert _run(desk, "new", "14", "--row", "N1: new") == 1
    assert record.read_bytes() == before
    assert _run(desk, "new", "14", "--row", "N1: new", "--force") == 0
    assert checks.read_record(record).rows == [checks.Check("N1", "new")]
    # An open record holds nothing a person did, so it is replaced.
    assert _run(desk, "new", "14", "--row", "N2: newer") == 0
    assert checks.read_record(record).rows == [checks.Check("N2", "newer")]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "name the checks to run"),
        (["--ids", "F6"], "--ids needs --testing"),
        (["--testing", "T"], "name the checks to run"),
        (["--again", "--row", "F6: a"], "--again takes its checks from the record"),
        (["--again"], "cannot read"),
        (["--row", "F6,F7: a"], "may not hold spaces"),
        (["--row", "no id"], 'is not "ID: what to do"'),
        (["--row", "two words: text"], "may not hold spaces"),
        (["--row", "F6: "], "has no text"),
        (["--row", "none: a"], "stands for an empty list"),
        (["--row", "F6: a", "--row", "F6: b"], "given more than once: F6"),
        (["--testing", "T", "--ids", "F9"], "has no check F9"),
        (["--testing", "T", "--ids", "F7"], "it has 5 cells for 4 columns"),
        (["--testing", "T", "--ids", "F7"], 'give it as --row "F7: what to do"'),
        (["--testing", "T", "--ids", "F8"], "several checks F8: lines 8, 9"),
    ],
)
def test_new_refuses_unusable_rows(
    desk: Desk, capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    testing = desk.root / "TESTING.md"
    testing.write_text(TESTING, encoding="utf-8")
    try:
        code = _run(desk, "new", "14", *[str(testing) if a == "T" else a for a in args])
    except SystemExit as stopped:
        code = int(stopped.code or 0)
    assert code == 2
    assert message in capsys.readouterr().err
    assert not (desk.text / PREFIX / RECORD).exists()


def test_new_needs_one_package_and_takes_mod_dir(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    other = desk.mod("Copy", "Assigned Suits", "1.0.1", "43")
    assert _run(desk, "new", "14", "--row", "U0: a") == 2
    assert "pass --mod-dir" in capsys.readouterr().err
    assert _run(desk, "new", "14", "--row", "U0: a", "--mod-dir", str(other)) == 0
    record = checks.read_record(desk.text / PREFIX / RECORD)
    assert record.package == _hash_of(other)


def test_new_takes_the_package_with_the_recorded_workshop_id(desk: Desk) -> None:
    other = desk.mod("Copy", "Assigned Suits", "1.0.1", "43")
    shots = Path(desk.config["screenshotRoot"]) / PREFIX
    shots.mkdir(parents=True, exist_ok=True)
    screens.record_published(shots, "43", [], datetime(2026, 1, 1))
    assert _run(desk, "new", "14", "--row", "U0: a") == 0
    record = checks.read_record(desk.text / PREFIX / RECORD)
    assert record.package == _hash_of(other)


def test_a_failure_note_stays_out_of_the_check_when_it_is_run_again(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    record = desk.record("14", "- [fail] F6: Hold a gun | crashed twice")
    assert _run(desk, "status", "14") == 1
    assert "CHECK FAILED: F6: Hold a gun | crashed twice" in capsys.readouterr().out
    assert _run(desk, "new", "14", "--again", "--force") == 0
    assert checks.read_record(record).rows == [checks.Check("F6", "Hold a gun")]


def test_ids_a_list_cannot_hold_are_still_named(tmp_path: Path) -> None:
    path = tmp_path / "T.md"
    path.write_text(
        "| # | Do |\n|---|---|\n| | Look |\n| A,B | Go |\n| none | Run |\n",
        encoding="utf-8",
    )
    ids = checks.left_out(checks.read_script(path), [])
    assert ids == (["line 3", "A;B", "line 5"], [], [])


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (b"\xff\xfe", "cannot read"),
        (b"| ID | Do |\n|---|---|\n| A1 | Look |\n", "no table row with a '#' column"),
        (
            b"| # | Do |\n|---|---|\n| A1 | Look |\n\n# | Do\n--- | ---\nB1 | Go\n",
            "start each row of the table on line 5 with '|'",
        ),
        (
            b"| # | Do |\n|---|---|\n| U0 | Load |\nF6 | Not run |\n| F7 | Go |\n",
            "start the table row on line 4 with '|'",
        ),
        (
            b"| # | Do |\n|---|---|\n| U0 | Load |\nand then\n| F7 | Not run |\n",
            "the table on line 5 has no line of dashes under its header",
        ),
    ],
)
def test_a_script_that_would_hide_checks_is_refused(
    tmp_path: Path, text: bytes, message: str
) -> None:
    path = tmp_path / "T.md"
    path.write_bytes(text)
    with pytest.raises(layout.LayoutError, match=re.escape(message)):
        checks.read_script(path)


def test_a_table_in_a_code_fence_is_an_example(tmp_path: Path) -> None:
    path = tmp_path / "T.md"
    table = "| # | Do |\n|---|---|\n| {} | Look |\n"
    path.write_text(
        f"```\n{table.format('X1')}```\n{table.format('A1')}", encoding="utf-8"
    )
    assert [row.ident for row in checks.read_script(path)] == ["A1"]


@pytest.mark.parametrize("version", ["1.0 beta", "2.0 (test) - b", "v3"])
def test_any_version_a_file_name_can_hold_gets_a_record(
    desk: Desk, version: str
) -> None:
    desk.mod("AssignedSuits", "Assigned Suits", version, "42")
    assert _run(desk, "new", "14", "--row", "U0: a") == 0
    record = desk.text / PREFIX / RECORD.replace("1.0.1", version)
    text = record.read_text(encoding="utf-8").replace("- [ ]", "- [x]")
    record.write_text(text, encoding="utf-8")
    assert _run(desk, "status", "14") == 0


def test_a_version_that_cannot_name_a_file_is_refused(
    desk: Desk, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.mod("AssignedSuits", "Assigned Suits", "1.0/1", "42")
    assert _run(desk, "new", "14", "--row", "U0: a") == 2
    assert "no record can be named for" in capsys.readouterr().err


def test_checks_runs_in_isolated_mode_and_prints_non_ascii(tmp_path: Path) -> None:
    desk = Desk(tmp_path)
    desk.draft("14 潜水服", "14 潜水服 - change note 1.0.0.txt")
    desk.mod("Suits", "潜水服", "1.0.0", "42")
    result = subprocess.run(
        [
            *(sys.executable, "-I", str(PUBLISH_SCRIPTS / "checks.py")),
            *("new", "14", "--row", "U0: 開始", "--config", str(desk.config_path)),
        ],
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    name = "14 潜水服 - in-game checks 1.0.0.md"
    assert name in result.stdout.decode("utf-8")
    assert "- [ ] U0: 開始" in (desk.text / "14 潜水服" / name).read_text("utf-8")


@pytest.mark.parametrize(
    ("text", "maybe"),
    [
        ("None of these rows has been run in game.", True),
        ("This has not been called from Lua in game.", True),
        ("Run once. No other row is confirmed.", True),
        ("It hasn't been run.", True),
        ("It has **not** been\n  > run in game.", True),
        ("Not yet run.", True),
        ("Untested in multiplayer.", True),
        ("These weren't run.", True),
        ("It wasn\u2019t tested.", True),
        ("Never tested.", True),
        ("Not checked in game.", True),
        ("None were run.", True),
        ("Every row was run in game.", False),
        ("The Lua does not run on a client.", False),
    ],
)
def test_the_wordings_of_a_section_never_run(
    tmp_path: Path, text: str, maybe: bool
) -> None:
    path = tmp_path / "T.md"
    path.write_text(
        f"# Script\nMost of it was not run in game.\n\n## A\n{text}\n\n### More\n```\n# not a heading\n```\n"
        "| # | Do |\n|---|---|\n| A1 | Look |\n\n## B\n| # | Do |\n|---|---|\n| B1 | Go |\n",
        encoding="utf-8",
    )
    ids = checks.left_out(checks.read_script(path), [])
    assert ids == (["A1", "B1"], [], ["A1"] if maybe else [])


def test_an_id_used_twice_in_the_script_stays_listed(tmp_path: Path) -> None:
    path = tmp_path / "T.md"
    path.write_text(
        "| # | Do |\n|---|---|\n| F6 | Look |\n| F6 | Go |\n", encoding="utf-8"
    )
    ids = checks.left_out(checks.read_script(path), [checks.Check("F6", "Look")])
    assert ids[0] == ["F6"]


def test_a_table_right_under_the_title_has_the_titles_text(tmp_path: Path) -> None:
    path = tmp_path / "T.md"
    path.write_text(
        "# Script\nNot run in game.\n\n| # | Do |\n|---|---|\n| A1 | Look |\n",
        encoding="utf-8",
    )
    assert checks.left_out(checks.read_script(path), []) == (["A1"], [], ["A1"])
