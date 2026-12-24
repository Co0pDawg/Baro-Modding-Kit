"""`checks.py` and the release gate in `publish.py`: records, the package hash, and what stops an upload."""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import checks
import layout
import publish
import pytest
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

| # | API | Where checked |
|---|---|---|
| UP1 | `Refresh` | source |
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


def test_no_record_stops(desk: Desk) -> None:
    [problem] = _plan(desk).problems
    assert problem.startswith("no record of in-game checks for 1.0.1 (make one with ")
    # The record of another version does not count.
    desk.record("14").rename(desk.text / PREFIX / RECORD.replace("1.0.1", "1.0.0"))
    [problem] = _plan(desk).problems
    assert problem.startswith("no record of in-game checks for 1.0.1")


def test_a_record_in_done_does_not_count(desk: Desk) -> None:
    record = desk.record("14")
    done = desk.text / PREFIX / "done"
    done.mkdir()
    record.rename(done / RECORD)
    [problem] = _plan(desk).problems
    assert "in-game checks for 1.0.1 are already in done/" in problem


@pytest.mark.parametrize(
    ("rows", "problem"),
    [
        (["- [x] U0: a", "- [ ] F6: b"], "in-game checks not run: F6"),
        (["- [x] U0: a", "- [fail] F6: b"], "in-game checks failed: F6"),
        (["- [x] U0: a", "- [skip] F6: b"], "skipped without a reason"),
        (["- [x] U0: a", "- [skip] F6: b |  "], "skipped without a reason"),
        (["- [skip] F6: b | no time"], "no in-game check passed"),
        (["> no rows"], "lists no checks"),
        (["- [x] U0: a", "- [X?] F6: b"], "line 4 has the unknown mark [X?]"),
        (["- [x] U0: a", "- [] F6: b"], "line 4 has the unknown mark []"),
        (["- [x] U0: a", "[ ] F6: b"], "line 4 is not a check row"),
        (["- [x] U0: a", "* [ ] F6: b"], "line 4 is not a check row"),
        (["- [x] U0: a", "  - [ ] F6: b"], "line 4 is not a check row"),
        (["- [x] U0: a", "- [ ] F6 b"], "line 4 is not a check row"),
        (["- [x] U0: a", "Game: 1.0"], "exactly one 'Game: <version>' line"),
        (["- [x] U0: a", f"Package: sha256:{'0' * 64}"], "exactly one 'Package:"),
    ],
)
def test_an_unfinished_or_malformed_record_stops(
    desk: Desk, rows: list[str], problem: str
) -> None:
    desk.record("14", *rows)
    problems = _plan(desk).problems
    assert len(problems) == 1 and problem in problems[0], problems


@pytest.mark.parametrize("missing", ["Package:", "Game:"])
def test_a_record_without_its_header_lines_stops(desk: Desk, missing: str) -> None:
    record = desk.record("14")
    lines = record.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if not line.startswith(missing)]
    record.write_text("\n".join(kept), encoding="utf-8")
    [problem] = _plan(desk).problems
    assert f"it needs exactly one '{missing}" in problem


def test_an_unreadable_record_stops(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = desk.record("14")
    good = record.read_bytes()
    record.write_bytes(good + b"> \x92\n")
    [problem] = _plan(desk).problems
    assert problem.startswith(f"cannot read {record}")

    record.write_bytes(good)
    real = Path.read_text

    def denied(self: Path, *args: Any, **kwargs: Any) -> str:
        if self == record:
            raise PermissionError("in use")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    [problem] = _plan(desk).problems
    assert problem == f"cannot read {record}: in use"


def test_an_unreadable_package_file_stops(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.record("14")
    real = Path.read_bytes

    def denied(self: Path) -> bytes:
        if self.name == "a.xml":
            raise PermissionError("in use")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", denied)
    [problem] = _plan(desk).problems
    assert problem.startswith("cannot hash the package") and "in use" in problem


def test_a_changed_package_stops_and_names_the_way_out(desk: Desk) -> None:
    desk.record("14")
    (_package(desk) / "Items" / "a.xml").write_bytes(b"<Items/>")
    [problem] = _plan(desk).problems
    assert "the package changed after" in problem
    assert 'checks.py new "14" --row "ID: what to do" --force' in problem


def test_another_game_version_only_warns(desk: Desk) -> None:
    desk.record("14", game="1.14.0.0")
    plan = _plan(desk)
    assert plan.ok
    assert plan.warnings == [
        f"the in-game checks were run on game 1.14.0.0; {GAME_VERSION} is installed"
    ]


def test_the_record_is_not_a_text_draft(desk: Desk) -> None:
    desk.record("14")
    mod = layout.resolve_selector(desk.text, "14")
    assert mod.prefix == PREFIX
    assert sorted(d.kind for d in mod.drafts) == ["change note", "in-game checks"]
    plan = _plan(desk)
    assert plan.description is None
    assert not any("not used" in w for w in plan.warnings)


# publish.py around the gate


def test_dry_run_and_yes_both_stop(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.record("14", "- [x] U0: a", "- [ ] F6: Two-handed item")
    calls: list[str] = []
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    for mode in ([], ["--yes"]):
        assert publish.main(["14", *mode, "--config", str(desk.config_path)]) == 1
        out = capsys.readouterr().out
        assert "== 14 Assigned Suits: STOPPED" in out
        assert "STOP: in-game checks not run: F6" in out
    assert calls == []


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


def test_a_package_changed_after_planning_is_not_uploaded(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.record("14")
    plan = _plan(desk)
    assert plan.ok
    (_package(desk) / "Items" / "new.xml").write_bytes(b"<Items />")
    calls: list[str] = []
    monkeypatch.setattr(publish, "run_uploader", _uploader(calls))
    assert not publish.publish_one(plan, desk.root / "x.exe", datetime(2026, 12, 23))
    assert calls == ["check"]
    assert "STOP: the package changed after" in capsys.readouterr().out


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
    assert record.rows == [
        checks.Check("F6", "Two-handed item - Hold `a / b`; **aim**."),
        checks.Check("U0", "Load - Start a round."),
        checks.Check("R1", "Look - [x] R2: sneaked / in"),
    ]
    capsys.readouterr()
    assert _run(desk, "status", "14") == 1
    out = capsys.readouterr().out
    assert "== 14 Assigned Suits: STOPPED" in out
    assert "not run F6: Two-handed item - Hold" in out
    assert "STOP: in-game checks not run: F6, U0, R1" in out
    assert _plan(desk).problems != []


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
    assert "READY" in out and "checks: 1 passed, 1 skipped" in out
    assert "skipped F6: b | no gun" in out
    assert _plan(desk).ok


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
        (["--ids", "F6"], "--testing and --ids go together"),
        (["--testing", "T"], "--testing and --ids go together"),
        (["--row", "no id"], 'is not "ID: what to do"'),
        (["--row", "two words: text"], "may not hold spaces"),
        (["--row", "F6: "], "has no text"),
        (["--row", "F6: a", "--row", "F6: b"], "given more than once: F6"),
        (["--testing", "T", "--ids", "F9"], "has no check F9"),
        (["--testing", "T", "--ids", "UP1"], "has no check UP1"),
        (["--testing", "T", "--ids", "F7"], "one cell per column"),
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
