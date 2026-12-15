"""`game_version.py`: save, compare, what changed, and its exit codes (0 same, 1 changed, 2 error)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import game_version


def _game(root: Path, vanilla: str = "1.2.3.4", dlc: str = "1.0", luacs: str | None = None) -> Path:
    (root / "Content" / "ContentPackages").mkdir(parents=True, exist_ok=True)
    (root / "Content" / "ContentPackages" / "Vanilla.xml").write_text(
        f'<contentpackage name="Vanilla" gameversion="{vanilla}" />', encoding="utf-8"
    )
    (root / "DLC" / "Pack").mkdir(parents=True, exist_ok=True)
    (root / "DLC" / "Pack" / "filelist.xml").write_text(
        f'<ContentPackage name="Some DLC" modversion="{dlc}" gameversion="{vanilla}" />', encoding="utf-8"
    )
    marker = root / "luacsversion.txt"
    if luacs is None:
        marker.unlink(missing_ok=True)
    else:
        marker.write_text("\ufeff" + luacs + "\n", encoding="utf-8")
    return root


def _run(capsys: pytest.CaptureFixture[str], *args: object) -> tuple[int, str, str]:
    code = game_version.main([str(a) for a in args])
    out, err = capsys.readouterr()
    return code, out, err


def test_read_versions(tmp_path: Path) -> None:
    game = _game(tmp_path / "game", luacs="2.0")
    assert game_version.read_versions(str(game)) == {
        "vanilla": "1.2.3.4",
        "dlc": {"Some DLC": {"modversion": "1.0", "gameversion": "1.2.3.4"}},
        "luacs": "2.0",
    }


def test_save_then_unchanged_then_changed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game")
    state = tmp_path / "state" / "versions.json"
    code, out, _ = _run(capsys, game, "--state", state, "--save")
    assert code == 0 and out == "saved: Vanilla 1.2.3.4; Some DLC 1.0; LuaCs not installed\n"
    assert json.loads(state.read_text(encoding="utf-8"))["versions"]["vanilla"] == "1.2.3.4"
    code, out, _ = _run(capsys, game, "--state", state)
    assert (code, out) == (0, "unchanged: Vanilla 1.2.3.4; Some DLC 1.0; LuaCs not installed\n")

    _game(game, vanilla="1.2.4.0", dlc="1.1", luacs="2.0")
    code, out, _ = _run(capsys, game, "--state", state)
    assert code == 1
    assert out.splitlines() == [
        "changed: Vanilla 1.2.3.4; Some DLC 1.0; LuaCs not installed -> Vanilla 1.2.4.0; Some DLC 1.1; LuaCs 2.0",
        "  Vanilla: 1.2.3.4 -> 1.2.4.0",
        "  DLC Some DLC modversion: 1.0 -> 1.1",
        "  DLC Some DLC gameversion: 1.2.3.4 -> 1.2.4.0",
        "  LuaCs: not installed -> 2.0",
    ]
    # Comparing writes nothing; saving again keeps the old record as .bak.
    assert not Path(str(state) + ".bak").exists()
    assert _run(capsys, game, "--state", state, "--save")[0] == 0
    assert json.loads(Path(str(state) + ".bak").read_text(encoding="utf-8"))["versions"]["vanilla"] == "1.2.3.4"
    assert _run(capsys, game, "--state", state)[0] == 0


def test_dlc_added_and_removed() -> None:
    old = {"vanilla": "1", "dlc": {"A": {"modversion": "1", "gameversion": "1"}}, "luacs": None}
    new = {"vanilla": "1", "dlc": {"B": {"modversion": "2", "gameversion": "1"}}, "luacs": None}
    assert game_version.changes(old, new) == ["DLC A: removed", "DLC B: added (2)"]


def test_errors_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    game = _game(tmp_path / "game")
    code, _, err = _run(capsys, game, "--state", tmp_path / "none.json")
    assert code == 2 and "run with --save first" in err
    bad_state = tmp_path / "bad.json"
    bad_state.write_text("[1, 2]", encoding="utf-8")
    code, _, err = _run(capsys, game, "--state", bad_state)
    assert code == 2 and "not a saved version state" in err
    code, _, err = _run(capsys, tmp_path / "not-a-game", "--state", bad_state)
    assert code == 2 and "cannot read the game versions" in err
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)
    with pytest.raises(SystemExit) as stop:
        game_version.main(["--state", str(bad_state)])
    assert stop.value.code == 2


def test_game_folder_from_environment(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    game = _game(tmp_path / "game")
    monkeypatch.setenv("BAROTRAUMA_DIR", str(game))
    assert _run(capsys, "--state", tmp_path / "s.json", "--save")[0] == 0
    assert _run(capsys, "--state", tmp_path / "s.json")[0] == 0


def test_default_state_is_per_user_not_per_folder() -> None:
    assert Path(game_version.DEFAULT_STATE).is_absolute()
    assert Path(game_version.DEFAULT_STATE).parent.parent == Path.home()


def test_save_refuses_a_file_that_is_not_a_saved_state(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game")
    for content in ("my notes", '["a list"]', '{"other": 1}'):
        notes = tmp_path / "notes.json"
        notes.write_text(content, encoding="utf-8")
        code, _, err = _run(capsys, game, "--state", notes, "--save")
        assert code == 2 and "cannot write" in err
        assert notes.read_text(encoding="utf-8") == content
