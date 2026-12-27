"""`describe.py`: the description-only update of one mod item, with a fake uploader."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import describe
import publish
import pytest

ITEM = "3852996228"


class Steam:
    """A fake uploader holding one item's description."""

    def __init__(self) -> None:
        self.live = "Old text.\n"
        self.calls: list[list[str]] = []
        self.item: dict[str, Any] = {
            "title": "My Mod",
            "ownedByUser": True,
            "isCollection": False,
            "error": None,
        }
        self.write: dict[str, Any] = {"ok": True, "descriptionUpdated": True}
        self.stale_reads = 0
        self.store: Callable[[str], str] = lambda text: text
        self.pending: str | None = None

    def run(self, exe: Path, args: list[str]) -> dict[str, Any]:
        self.calls.append(args)
        if args[0] == "check":
            if self.pending is not None:
                if self.stale_reads:
                    self.stale_reads -= 1
                else:
                    self.live, self.pending = self.pending, None
            return {"ok": True, "item": {**self.item, "description": self.live}}
        if self.write.get("ok"):
            data = Path(args[args.index("--description-file") + 1]).read_bytes()
            self.pending = self.store(data.decode("utf-8-sig"))
        return self.write

    @property
    def verbs(self) -> list[str]:
        return [c[0] for c in self.calls]


@pytest.fixture
def steam(monkeypatch: pytest.MonkeyPatch) -> Steam:
    fake = Steam()
    monkeypatch.setattr(publish, "run_uploader", fake.run)
    monkeypatch.setattr(publish, "game_running", lambda: False)
    monkeypatch.setattr(describe, "READ_BACK_WAIT_SECONDS", 0.0)
    return fake


@pytest.fixture
def page(tmp_path: Path) -> Path:
    path = tmp_path / "page é.txt"
    path.write_bytes("\ufeffNew text é.\r\n".encode())
    return path


def test_dry_run_shows_title_sizes_and_diff_and_never_writes(
    steam: Steam, page: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert describe.main([ITEM, str(page)]) == 0
    out = capsys.readouterr().out
    assert steam.verbs == ["check"]
    assert f"== {ITEM}: My Mod" in out
    assert "new:         14 bytes (1 CR, 1 LF)" in out
    assert "-Old text." in out and "+New text é." in out
    assert "dry run: would replace only the description" in out


def test_yes_sends_only_the_description_and_reads_it_back(
    steam: Steam, page: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    steam.stale_reads = 1
    assert describe.main([ITEM, str(page), "--yes"]) == 0
    assert steam.verbs == ["check", "describe", "check", "check"]
    assert steam.calls[1] == [
        "describe",
        "--id",
        ITEM,
        "--description-file",
        str(page.resolve()),
        "--timeout-minutes",
        "60",
    ]
    assert "matches the file exactly" in capsys.readouterr().out


def test_read_back_difference_is_not_reported_as_success(
    steam: Steam, page: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    steam.store = lambda text: text[:5]
    assert describe.main([ITEM, str(page), "--yes"]) == 1
    assert steam.verbs.count("describe") == 1
    assert "NOT CONFIRMED: Steam accepted the update" in capsys.readouterr().out


def test_identical_text_is_not_sent_again(
    steam: Steam, page: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    steam.live = "New text é.\r\n"
    assert describe.main([ITEM, str(page), "--yes"]) == 0
    assert steam.verbs == ["check"]
    assert "nothing to change" in capsys.readouterr().out


def test_line_ending_only_difference_is_named(
    steam: Steam, page: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    steam.live = "New text é.\n"
    assert describe.main([ITEM, str(page)]) == 0
    assert "only line endings" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"ownedByUser": False}, "does not belong"),
        ({"isCollection": True}, "is a collection"),
        ({"error": "k_EResultFileNotFound"}, "k_EResultFileNotFound"),
    ],
)
def test_items_that_may_not_be_updated_stop(
    steam: Steam,
    page: Path,
    capsys: pytest.CaptureFixture[str],
    change: dict[str, Any],
    message: str,
) -> None:
    steam.item.update(change)
    assert describe.main([ITEM, str(page), "--yes"]) == 1
    assert steam.verbs == ["check"]
    captured = capsys.readouterr()
    assert message in captured.out + captured.err


@pytest.mark.parametrize("states", [[True], [False, True]])
def test_refuses_while_the_game_runs(
    steam: Steam, page: Path, monkeypatch: pytest.MonkeyPatch, states: list[bool]
) -> None:
    monkeypatch.setattr(publish, "game_running", lambda: states.pop(0))
    assert describe.main([ITEM, str(page), "--yes"]) == 1
    assert "describe" not in steam.verbs


def test_limit_counts_crlf_as_two_bytes(
    steam: Steam, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "big.txt"
    path.write_bytes(b"x" * 7997 + b"\r\n")
    assert describe.main([ITEM, str(path)]) == 0
    steam.calls.clear()
    path.write_bytes(b"x" * 7998 + b"\r\n")
    assert describe.main([ITEM, str(path)]) == 1
    out = capsys.readouterr().out
    assert "is 8000 bytes (CRLF counted); Steam allows 7999" in out
    assert "with LF line endings it would be 7999 bytes" in out
    assert steam.calls == []


@pytest.mark.parametrize("data", [b"\x68\x92", b" \r\n", b"a\0b", None])
def test_bad_file_stops_before_steam(
    steam: Steam, tmp_path: Path, data: bytes | None
) -> None:
    path = tmp_path / "bad.txt"
    if data is not None:
        path.write_bytes(data)
    assert describe.main([ITEM, str(path), "--yes"]) == 1
    assert steam.calls == []


@pytest.mark.parametrize(
    ("error", "message"),
    [
        ("usage: BaroWorkshopUpload check", "uploader build is older"),
        (
            "SubmitItemUpdate did not finish within 60 minutes.",
            "without --yes to see what Steam has now",
        ),
    ],
)
def test_failed_write_is_reported(
    steam: Steam,
    page: Path,
    capsys: pytest.CaptureFixture[str],
    error: str,
    message: str,
) -> None:
    steam.write = {"ok": False, "error": error}
    assert describe.main([ITEM, str(page), "--yes"]) == 1
    assert message in capsys.readouterr().out
    assert steam.verbs == ["check", "describe"]


@pytest.mark.parametrize("bad", ["0", "abc", "-1"])
def test_bad_item_id_is_a_usage_error(steam: Steam, page: Path, bad: str) -> None:
    with pytest.raises(SystemExit) as err:
        describe.main([bad, str(page)])
    assert err.value.code == 2
