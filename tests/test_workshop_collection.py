"""`collection.py`: collection status, dry-run/apply sync, description diffing, ownership and game-running checks."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import collection
import publish
import pytest
from conftest import PUBLISH_SCRIPTS
from workshopfixtures import Desk

COLLECTION_ID = "3853003996"


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    return Desk(tmp_path)


def _check_payload(
    *,
    children: list[int],
    items: list[dict[str, Any]],
    title: str = "Cooper's Mods",
    description: str = "Collection description.\n",
    owned: bool | None = True,
    is_collection: bool = True,
) -> dict[str, Any]:
    col_item: dict[str, Any] = {
        "id": int(COLLECTION_ID),
        "title": title,
        "tags": [],
        "visibility": "public",
        "timeUpdated": "2026-12-15T00:00:00+00:00",
        "additionalPreviews": 0,
        "metadata": "",
        "ownedByUser": owned,
        "description": description,
        "children": children,
        "isCollection": is_collection,
        "error": None,
    }
    if owned is None:
        del col_item["ownedByUser"]
    return {
        "ok": True,
        "steamId": "76561198000000000",
        "item": None,
        "items": [col_item, *items],
    }


def _mod_item(
    wid: int,
    title: str,
    owned: bool = True,
    error: str | None = None,
    visibility: str = "public",
) -> dict[str, Any]:
    return {
        "id": wid,
        "title": title,
        "tags": ["qol"],
        "visibility": visibility,
        "timeUpdated": "2026-12-15T00:00:00+00:00",
        "additionalPreviews": 0,
        "metadata": "",
        "ownedByUser": owned,
        "description": "",
        "children": [],
        "error": error,
    }


def test_status_lists_collection_items_and_missing_own_mods(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    desk.mod("ModB", "Mod B", "1.0.0", "102")
    desk.mod("OtherMod", "Other Mod", "1.0.0", "103")
    desk.mod("Unpublished", "Unpublished", "1.0.0", None)
    desk.mod("ModADup", "Mod A Copy", "1.0.0", "101")
    desk.mod("BadId", "Bad Id", "1.0.0", "not-an-id")
    desk.mod("GoneMod", "Gone Mod", "1.0.0", "104")

    seen_args: list[list[str]] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        seen_args.append(args)
        return _check_payload(
            children=[101, 999],
            items=[
                _mod_item(101, "Mod A", owned=True),
                _mod_item(102, "Mod B", owned=True),
                _mod_item(103, "Other Mod", owned=False),
                _mod_item(104, "", owned=False, error="k_EResultFileNotFound"),
            ],
        )

    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(["status", "--config", str(desk.config_path)])
    captured = capsys.readouterr()

    assert code == 0
    assert seen_args == [
        [
            "check",
            "--item",
            COLLECTION_ID,
            "--item",
            "104",
            "--item",
            "101",
            "--item",
            "102",
            "--item",
            "103",
            "--timeout-minutes",
            "60",
        ]
    ]
    assert "Collection 3853003996: Cooper's Mods (2 item(s))" in captured.out
    assert "101  Mod A" in captured.out
    assert "  999\n" in captured.out
    assert "Not in collection (1):" in captured.out
    assert "102  Mod B (ModB)" in captured.out
    assert "103" not in captured.out
    assert "skipped invalid steamworkshopid 'not-an-id'" in captured.err
    assert "Could not read (1):\n  104  Gone Mod (GoneMod): k_EResultFileNotFound" in (
        captured.out
    )


def test_status_reports_nothing_missing_when_all_own_mods_are_in_collection(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    desk.mod("Other", "Other", "1.0.0", "202")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: _check_payload(
            children=[101],
            items=[
                _mod_item(101, "Mod A", owned=True),
                _mod_item(202, "Other", owned=False),
            ],
        ),
    )

    code = collection.main(["--config", str(desk.config_path), "status"])
    out = capsys.readouterr().out

    assert code == 0
    assert (
        "Not in collection: none (all 1 own public mod(s) are in the collection)" in out
    )


def test_sync_dry_run_shows_additions_and_description_diff_without_writing(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desc_file = desk.root / "collection.txt"
    desc_file.write_bytes(b"Updated description.\r\n")
    desk.set_collection(COLLECTION_ID, desc_file)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    desk.mod("ModB", "Mod B", "1.0.0", "102")

    calls: list[list[str]] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        assert args[0] == "check", "dry run must not write to Steam"
        return _check_payload(
            children=[101],
            items=[
                _mod_item(101, "Mod A", owned=True),
                _mod_item(102, "Mod B", owned=True),
            ],
            description="Old description.\n",
        )

    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(["sync", "--config", str(desk.config_path)])
    out = capsys.readouterr().out

    assert code == 0
    assert [c[0] for c in calls] == ["check"]
    assert "to add (1):" in out
    assert "102  Mod B (ModB)" in out
    assert "differs from" in out
    assert "pass --description to update" in out
    assert "dry run: would add 1 item(s); add --yes to apply" in out


def test_sync_dry_run_normalizes_crlf_and_says_nothing_to_add(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desc_file = desk.root / "collection.txt"
    desc_file.write_bytes(b"\xef\xbb\xbfLine 1\r\nLine 2\r\n")
    desk.set_collection(COLLECTION_ID, desc_file)
    desk.mod("ModA", "Mod A", "1.0.0", "101")

    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: _check_payload(
            children=[101],
            items=[_mod_item(101, "Mod A", owned=True)],
            description="Line 1\nLine 2\n",
        ),
    )

    code = collection.main(["sync", "--description", "--config", str(desk.config_path)])
    out = capsys.readouterr().out

    assert code == 0
    assert "to add:        nothing to add" in out
    assert f"matches {desc_file}" in out
    assert "dry run: nothing to add; nothing to change" in out


def test_sync_yes_adds_missing_mods_only_without_description_flag(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desc_file = desk.root / "collection.txt"
    desc_file.write_bytes(b"Different text.\r\n")
    desk.set_collection(COLLECTION_ID, desc_file)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    desk.mod("ModB", "Mod B", "1.0.0", "102")

    calls: list[list[str]] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        if args[0] == "check":
            return _check_payload(
                children=[101],
                items=[
                    _mod_item(101, "Mod A", owned=True),
                    _mod_item(102, "Mod B", owned=True),
                ],
                description="Old text.\n",
            )
        return {
            "ok": True,
            "added": ["102"],
            "alreadyIn": [],
            "descriptionUpdated": False,
            "error": None,
        }

    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(["sync", "--yes", "--config", str(desk.config_path)])
    out = capsys.readouterr().out

    assert code == 0
    assert calls[1] == [
        "collection",
        "--id",
        COLLECTION_ID,
        "--add",
        "102",
        "--timeout-minutes",
        "60",
    ]
    assert "added (1): 102" in out
    assert "description updated" not in out


def test_sync_yes_with_description_pushes_items_and_description(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desc_file = desk.root / "collection.txt"
    desc_file.write_bytes(b"New description.\r\n")
    desk.set_collection(COLLECTION_ID, desc_file)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    desk.mod("ModB", "Mod B", "1.0.0", "102")

    calls: list[list[str]] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        if args[0] == "check":
            return _check_payload(
                children=[101],
                items=[
                    _mod_item(101, "Mod A", owned=True),
                    _mod_item(102, "Mod B", owned=True),
                ],
                description="Old description.\n",
            )
        return {
            "ok": True,
            "added": ["102"],
            "alreadyIn": [],
            "descriptionUpdated": True,
            "error": None,
        }

    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(
        ["sync", "--yes", "--description", "--config", str(desk.config_path)]
    )
    out = capsys.readouterr().out

    assert code == 0
    assert calls[1] == [
        "collection",
        "--id",
        COLLECTION_ID,
        "--add",
        "102",
        "--description-file",
        str(desc_file.resolve()),
        "--timeout-minutes",
        "60",
    ]
    assert "added (1): 102" in out
    assert f"description updated from {desc_file}" in out


def test_sync_yes_skips_uploader_when_nothing_changed(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desc_file = desk.root / "collection.txt"
    desc_file.write_bytes(b"Same.\r\n")
    desk.set_collection(COLLECTION_ID, desc_file)
    desk.mod("ModA", "Mod A", "1.0.0", "101")

    calls: list[str] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        return _check_payload(
            children=[101],
            items=[_mod_item(101, "Mod A", owned=True)],
            description="Same.\n",
        )

    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(
        ["sync", "--yes", "--description", "--config", str(desk.config_path)]
    )
    out = capsys.readouterr().out

    assert code == 0
    assert calls == ["check"]
    assert "nothing to add; nothing to change" in out


def test_sync_refuses_unowned_collection(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[str] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        return _check_payload(children=[], items=[], owned=False)

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(["sync", "--yes", "--config", str(desk.config_path)])
    out = capsys.readouterr().out

    assert code == 1
    assert calls == ["check"]
    assert "STOP: collection 3853003996 does not belong" in out


def test_sync_stops_when_ownership_is_missing(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[str] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        return _check_payload(children=[], items=[_mod_item(101, "Mod A")], owned=None)

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(["sync", "--yes", "--config", str(desk.config_path)])

    assert code == 1
    assert calls == ["check"]
    assert "STOP: collection 3853003996 does not belong" in capsys.readouterr().out


@pytest.mark.parametrize("command", [["status"], ["sync", "--yes"]])
def test_refuses_an_owned_item_that_is_not_a_collection(
    command: list[str],
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[str] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        return _check_payload(
            children=[],
            items=[_mod_item(101, "Mod A")],
            title="Assigned Suits",
            is_collection=False,
        )

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main([*command, "--config", str(desk.config_path)])
    captured = capsys.readouterr()

    assert code == 1
    assert calls == ["check"]
    assert (
        "item 3853003996 ('Assigned Suits') is not a Workshop collection"
        in captured.err
    )


def test_sync_never_adds_the_collection_to_itself(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    desk.mod("Odd", "Odd", "1.0.0", COLLECTION_ID)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[list[str]] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        return _check_payload(children=[101], items=[_mod_item(101, "Mod A")])

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(["sync", "--yes", "--config", str(desk.config_path)])

    assert code == 0
    assert len(calls) == 1
    assert calls[0].count(COLLECTION_ID) == 1
    assert "nothing to add" in capsys.readouterr().out


@pytest.mark.parametrize("command", [["status"], ["sync", "--yes"]])
def test_only_public_own_mods_are_candidates(
    command: list[str],
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    desk.mod("ModB", "Mod B", "1.0.0", "102")
    desk.mod("ModC", "Mod C", "1.0.0", "103")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[list[str]] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        if args[0] == "check":
            return _check_payload(
                children=[],
                items=[
                    _mod_item(101, "Mod A"),
                    _mod_item(102, "Mod B", visibility="private"),
                    _mod_item(103, "Mod C", visibility="unlisted"),
                ],
            )
        return {"ok": True, "added": ["101"], "alreadyIn": []}

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main([*command, "--config", str(desk.config_path)])
    captured = capsys.readouterr()

    assert code == 0
    assert "101  Mod A (ModA)" in captured.out
    assert "102  Mod B" not in captured.out
    assert "left out 102 (Mod B): it is private; only public mods join" in captured.err
    assert "left out 103 (Mod C): it is unlisted" in captured.err
    if command[0] == "sync":
        assert calls[-1][:5] == ["collection", "--id", COLLECTION_ID, "--add", "101"]
        assert "102" not in calls[-1]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (None, "no collectionText configured"),
        (b"   \r\n", "is empty"),
        (b"bad \x92 byte", "is not UTF-8"),
        ((b"x" * 99 + b"\r\n") * 80, "Steam allows 8000"),
    ],
)
def test_sync_description_validation_stops(
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    content: bytes | None,
    expected: str,
) -> None:
    if content is not None:
        desc_file = desk.root / "bad.txt"
        desc_file.write_bytes(content)
        desk.set_collection(COLLECTION_ID, desc_file)
    else:
        desk.set_collection(COLLECTION_ID, None)

    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[str] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        return _check_payload(children=[], items=[])

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(
        ["sync", "--yes", "--description", "--config", str(desk.config_path)]
    )
    out = capsys.readouterr().out

    assert code == 1
    assert calls == ["check"]
    assert expected in out


@pytest.mark.parametrize("subcmd", ["status", "sync"])
def test_refuses_while_barotrauma_is_running(
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    subcmd: str,
) -> None:
    desk.set_collection(COLLECTION_ID)
    monkeypatch.setattr(publish, "game_running", lambda: True)
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: pytest.fail("talked to Steam while game was running"),
    )

    code = collection.main([subcmd, "--config", str(desk.config_path)])

    assert code == 1
    assert "Barotrauma is running" in capsys.readouterr().err


def test_sync_yes_rechecks_game_running_before_write(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModB", "Mod B", "1.0.0", "102")
    answers = iter([False, True])
    monkeypatch.setattr(publish, "game_running", lambda: next(answers))
    calls: list[str] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        return _check_payload(children=[], items=[_mod_item(102, "Mod B", owned=True)])

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(["sync", "--yes", "--config", str(desk.config_path)])

    assert code == 1
    assert calls == ["check"]
    assert "STOP: Barotrauma is running" in capsys.readouterr().out


def test_sync_reports_partial_failure(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    desk.mod("ModB", "Mod B", "1.0.0", "102")
    monkeypatch.setattr(publish, "game_running", lambda: False)

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        if args[0] == "check":
            return _check_payload(
                children=[],
                items=[
                    _mod_item(101, "Mod A", owned=True),
                    _mod_item(102, "Mod B", owned=True),
                ],
            )
        return {
            "ok": False,
            "added": ["101"],
            "alreadyIn": [],
            "descriptionUpdated": False,
            "error": "AddDependency(3853003996, 102) failed: k_EResultFail.",
        }

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(["sync", "--yes", "--config", str(desk.config_path)])
    out = capsys.readouterr().out

    assert code == 1
    assert "added before failure: 101" in out
    assert "FAILED: AddDependency(3853003996, 102) failed" in out


def test_cli_collection_override_and_config_errors(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # No collectionId in config and no --collection -> exit 2.
    code = collection.main(["status", "--config", str(desk.config_path)])
    assert code == 2
    assert "no collectionId configured" in capsys.readouterr().err

    # Invalid --collection -> exit 2.
    with pytest.raises(SystemExit) as exc:
        collection.main(
            ["status", "--collection", "abc", "--config", str(desk.config_path)]
        )
    assert exc.value.code == 2

    # Valid --collection after subcommand overrides missing config collectionId.
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: _check_payload(children=[], items=[]),
    )
    assert (
        collection.main(
            ["status", "--collection", COLLECTION_ID, "--config", str(desk.config_path)]
        )
        == 0
    )


def test_collection_cli_standalone_and_utf8_output(tmp_path: Path) -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONIOENCODING", "PYTHONUTF8", "BAROTRAUMA_DIR")
    }
    result = subprocess.run(
        [sys.executable, "-I", str(PUBLISH_SCRIPTS / "collection.py"), "--help"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert b"collection.py status" in result.stdout

    missing_cfg = tmp_path / "なし.json"
    err = subprocess.run(
        [
            sys.executable,
            "-I",
            str(PUBLISH_SCRIPTS / "collection.py"),
            "status",
            "--config",
            str(missing_cfg),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert err.returncode == 2
    assert "なし.json" in err.stderr.decode("utf-8")


def test_status_lists_an_id_steam_did_not_return_and_never_says_none(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    desk.mod("Lost", "Lost Mod", "1.0.0", "105")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: _check_payload(
            children=[101], items=[_mod_item(101, "Mod A", owned=True)]
        ),
    )

    code = collection.main(["status", "--config", str(desk.config_path)])
    out = capsys.readouterr().out

    assert code == 0
    assert "Not in collection: none" not in out
    assert "Not in collection: unknown for 1 unread mod(s)" in out
    assert "Could not read (1):\n  105  Lost Mod (Lost): not returned by Steam" in out


def test_an_error_result_never_replaces_a_readable_item(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: _check_payload(
            children=[],
            items=[
                _mod_item(101, "Mod A", owned=True),
                _mod_item(101, "", owned=False, error="k_EResultFail"),
            ],
        ),
    )

    code = collection.main(["status", "--config", str(desk.config_path)])
    out = capsys.readouterr().out

    assert code == 0
    assert "Not in collection (1):\n  101  Mod A (ModA)" in out
    assert "Could not read" not in out


@pytest.mark.parametrize("apply", [False, True])
def test_sync_adds_what_it_could_read_and_exits_1_for_unread_mods(
    apply: bool,
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModB", "Mod B", "1.0.0", "102")
    desk.mod("Gone", "Gone Mod", "1.0.0", "104")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[list[str]] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        if args[0] == "check":
            return _check_payload(
                children=[],
                items=[
                    _mod_item(102, "Mod B", owned=True),
                    _mod_item(104, "", owned=False, error="k_EResultFileNotFound"),
                ],
            )
        return {"ok": True, "added": ["102"], "alreadyIn": []}

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    argv = ["sync", "--config", str(desk.config_path)]
    code = collection.main([*argv, "--yes"] if apply else argv)
    out = capsys.readouterr().out

    assert code == 1
    assert "Could not read (1):\n    104  Gone Mod (Gone): k_EResultFileNotFound" in out
    if apply:
        assert calls[-1][:5] == ["collection", "--id", COLLECTION_ID, "--add", "102"]
        assert "added (1): 102" in out
        assert "1 mod(s) could not be read (listed above)" in out
    else:
        assert [c[0] for c in calls] == ["check"]
        assert (
            "dry run: would add 1 item(s); add --yes to apply; 1 mod(s) could not"
            in out
        )


def test_sync_says_nothing_among_readable_mods_when_some_are_unread(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("Lost", "Lost Mod", "1.0.0", "105")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(
        publish, "run_uploader", lambda exe, args: _check_payload(children=[], items=[])
    )

    code = collection.main(["sync", "--yes", "--config", str(desk.config_path)])
    out = capsys.readouterr().out

    assert code == 1
    assert "to add:        nothing among the mods that could be read" in out
    assert "105  Lost Mod (Lost): not returned by Steam" in out


@pytest.mark.parametrize(
    "payload",
    [
        {"ok": True, "steamId": "1", "item": {"id": int(COLLECTION_ID)}},
        _check_payload(children=[], items=[]),
    ],
    ids=["no-items", "no-isCollection"],
)
def test_an_old_uploader_build_says_rebuild_not_collection_id(
    payload: dict[str, Any],
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if "items" in payload:
        del payload["items"][0]["isCollection"]
    desk.set_collection(COLLECTION_ID)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(publish, "run_uploader", lambda exe, args: payload)

    code = collection.main(["status", "--config", str(desk.config_path)])
    err = capsys.readouterr().err

    assert code == 1
    assert "the uploader build is older than the scripts: rebuild it with" in err
    assert "dotnet build -c Release" in err
    assert "collectionId" not in err


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {"ok": False, "error": "Steam API init failed"},
            "check failed: Steam API init failed",
        ),
        (
            {"ok": True, "steamId": "1", "item": None, "items": []},
            f"cannot read collection {COLLECTION_ID}: not returned by Steam",
        ),
        (
            {
                "ok": True,
                "steamId": "1",
                "item": None,
                "items": [{"id": int(COLLECTION_ID), "error": "k_EResultFileNotFound"}],
            },
            f"cannot read collection {COLLECTION_ID}: k_EResultFileNotFound",
        ),
    ],
    ids=["check-failed", "not-returned", "error-item"],
)
@pytest.mark.parametrize("command", [["status"], ["sync", "--yes"]])
def test_collection_read_errors_exit_1_with_the_reason(
    command: list[str],
    payload: dict[str, Any],
    expected: str,
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    desk.set_collection(COLLECTION_ID)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[str] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args[0])
        return payload

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main([*command, "--config", str(desk.config_path)])

    assert code == 1
    assert calls == ["check"]
    assert f"error: {expected}" in capsys.readouterr().err


@pytest.mark.parametrize("failing_verb", ["check", "collection"])
def test_an_uploader_that_will_not_launch_is_a_clean_error(
    failing_verb: str,
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    desk.set_collection(COLLECTION_ID)
    desk.mod("ModB", "Mod B", "1.0.0", "102")
    monkeypatch.setattr(publish, "game_running", lambda: False)

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        if args[0] == failing_verb:
            raise PermissionError(13, "Access is denied")
        return _check_payload(children=[], items=[_mod_item(102, "Mod B")])

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(["sync", "--yes", "--config", str(desk.config_path)])

    assert code == 1
    assert "error: cannot run the uploader " in capsys.readouterr().err


@pytest.mark.parametrize(
    "steam_text",
    [
        "Line 1\nLine 2",
        "Line 1  \r\nLine 2\t\r\n\r\n",
        "\nLine 1\nLine 2\n\n",
    ],
)
def test_description_compare_ignores_trailing_whitespace_and_outer_blank_lines(
    steam_text: str,
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    desc_file = desk.root / "collection.txt"
    desc_file.write_bytes(b"Line 1 \r\nLine 2\r\n")
    desk.set_collection(COLLECTION_ID, desc_file)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: _check_payload(children=[], items=[], description=steam_text),
    )

    code = collection.main(["sync", "--description", "--config", str(desk.config_path)])

    assert code == 0
    assert f"matches {desc_file}" in capsys.readouterr().out


def test_description_compare_still_sees_a_changed_line(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desc_file = desk.root / "collection.txt"
    desc_file.write_bytes(b"Line 1\r\nLine 2\r\n")
    desk.set_collection(COLLECTION_ID, desc_file)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(
        publish,
        "run_uploader",
        lambda exe, args: _check_payload(
            children=[], items=[], description="Line 1\n\nLine 2\n"
        ),
    )

    code = collection.main(["sync", "--description", "--config", str(desk.config_path)])
    out = capsys.readouterr().out

    assert code == 0
    assert "differs from" in out
    assert "will update" in out
    assert "dry run: would update description; add --yes to apply" in out


def test_sync_yes_description_only_sends_one_update_without_add(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config_text = desk.root / "config-text.txt"
    config_text.write_bytes(b"From config.\r\n")
    override = desk.root / "override.txt"
    override.write_bytes(b"From the option.\r\n")
    desk.set_collection(COLLECTION_ID, config_text)
    desk.mod("ModA", "Mod A", "1.0.0", "101")
    monkeypatch.setattr(publish, "game_running", lambda: False)
    calls: list[list[str]] = []

    def fake_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
        calls.append(args)
        if args[0] == "check":
            return _check_payload(
                children=[101],
                items=[_mod_item(101, "Mod A", owned=True)],
                description="From config.\n",
            )
        return {"ok": True, "added": [], "alreadyIn": [], "descriptionUpdated": True}

    monkeypatch.setattr(publish, "run_uploader", fake_uploader)

    code = collection.main(
        [
            "sync",
            "--yes",
            "--description",
            "--description-file",
            str(override),
            "--config",
            str(desk.config_path),
        ]
    )
    out = capsys.readouterr().out

    assert code == 0
    assert calls[1] == [
        "collection",
        "--id",
        COLLECTION_ID,
        "--description-file",
        str(override.resolve()),
        "--timeout-minutes",
        "60",
    ]
    assert len(calls) == 2
    assert f"description updated from {override.resolve()}" in out
