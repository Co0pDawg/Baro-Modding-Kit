"""`screens.py`: Steam folder discovery, pull, the published record and prepare()."""

from __future__ import annotations

import builtins
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import layout
import pytest
import screens
from conftest import PUBLISH_SCRIPTS
from workshopfixtures import Desk

JPG = b"\xff\xd8\xff\xe0" + b"j" * 32


def _steam_folder(root: Path, user: str, names: list[str], mtime: float) -> Path:
    folder = root / "userdata" / user / "760" / "remote" / "602960" / "screenshots"
    (folder / "thumbnails").mkdir(parents=True)
    for name in names:
        (folder / name).write_bytes(JPG + name.encode())
        (folder / "thumbnails" / name).write_bytes(b"thumb")
    os.utime(folder, (mtime, mtime))
    return folder


def test_find_steam_screenshots_picks_the_newest_user(tmp_path: Path) -> None:
    old = _steam_folder(tmp_path, "111", [], 1_000)
    new = _steam_folder(tmp_path, "222", [], 2_000)
    (tmp_path / "userdata" / "0" / "760").mkdir(parents=True)
    folder, note = screens.find_steam_screenshots(None, tmp_path)
    assert folder == new
    assert note is not None and "111" in note
    assert screens.find_steam_screenshots(str(old), None) == (old, None)
    with pytest.raises(layout.LayoutError, match="set steamScreenshots"):
        screens.find_steam_screenshots(None, tmp_path / "nowhere")


def test_pull_copies_the_newest_n_and_skips_thumbnails(tmp_path: Path) -> None:
    names = [
        "20220326192804_1.jpg",
        "20220330020600_2.jpg",
        "20220330020600_1.jpg",
        "20211203143936_1.jpg",
    ]
    folder = _steam_folder(tmp_path, "111", names, 1_000)
    shots = screens.pick_shots(screens.steam_shots(folder), last=3)
    assert [s.path.name for s in shots] == [
        "20220326192804_1.jpg",
        "20220330020600_1.jpg",
        "20220330020600_2.jpg",
    ]
    dest = tmp_path / "out" / "10 Mod"
    copied = screens.copy_shots(shots, dest)
    assert sorted(p.name for p in dest.iterdir()) == [
        "20220326-192804.jpg",
        "20220330-020600-2.jpg",
        "20220330-020600.jpg",
    ]
    assert all(c is not None for _, c in copied)
    again = screens.copy_shots(shots, dest)
    assert [c for _, c in again] == [None, None, None]
    since = screens.pick_shots(screens.steam_shots(folder), since=datetime(2022, 3, 30))
    assert [s.path.name for s in since] == [
        "20220330020600_1.jpg",
        "20220330020600_2.jpg",
    ]


def test_pull_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path / "desk")
    desk.draft("06 EK", "06d EK Arm - change note.txt")
    steam = _steam_folder(
        tmp_path / "steam",
        "111",
        ["20221201120000_1.jpg", "20221201120500_1.jpg"],
        1_000,
    )
    monkeypatch.setattr(screens, "steam_root_from_registry", lambda: tmp_path / "steam")
    assert (
        screens.main(
            ["--config", str(desk.config_path), "pull", "--mod", "06d", "--last", "1"]
        )
        == 0
    )
    assert [p.name for p in (desk.shots / "06d EK Arm").iterdir()] == [
        "20221201-120500.jpg"
    ]
    assert steam.is_dir()
    assert screens.main(["--config", str(desk.config_path), "list"]) == 0
    assert (
        "06d EK Arm: 1 image(s), 1 not yet on the Workshop" in capsys.readouterr().out
    )


def test_published_record_dedups_by_name_and_content(tmp_path: Path) -> None:
    folder = tmp_path / "10 Mod"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(JPG + b"a")
    (folder / "b.png").write_bytes(b"\x89PNG\r\n\x1a\nb")
    (folder / "notes.txt").write_text("x", encoding="utf-8")
    record = screens.load_published(folder)
    assert [p.name for p in screens.unpublished(folder, record)] == ["a.jpg", "b.png"]
    screens.record_published(
        folder, "42", [folder / "a.jpg"], datetime(2026, 12, 15, 12, 0)
    )
    (folder / "a copy.jpg").write_bytes(JPG + b"a")
    record = screens.load_published(folder)
    assert record["workshopId"] == "42"
    assert [p.name for p in screens.unpublished(folder, record)] == ["b.png"]
    # A published name stays published even when its content changes.
    (folder / "a.jpg").write_bytes(JPG + b"edited")
    assert [p.name for p in screens.unpublished(folder, record)] == ["b.png"]
    (folder / screens.PUBLISHED_FILE).write_text("[]", encoding="utf-8")
    with pytest.raises(layout.LayoutError):
        screens.load_published(folder)


def _noise_png(path: Path, width: int, height: int) -> None:
    image_mod = pytest.importorskip("PIL.Image")
    image_mod.frombytes("RGB", (width, height), os.urandom(width * height * 3)).save(
        path, format="PNG"
    )


def test_prepare_keeps_originals_and_gets_under_the_limit(tmp_path: Path) -> None:
    big = tmp_path / "shots" / "big.png"
    big.parent.mkdir()
    _noise_png(big, 2400, 1350)
    small = tmp_path / "shots" / "small.jpg"
    small.write_bytes(JPG)
    before = big.read_bytes()
    assert len(before) > screens.MAX_IMAGE_BYTES
    ready = screens.prepare([big, small], tmp_path / "upload")
    assert ready[1] == small
    assert ready[0].parent == tmp_path / "upload" and ready[0].suffix == ".jpg"
    assert ready[0].stat().st_size < screens.MAX_IMAGE_BYTES
    assert screens.image_kind(ready[0]) == "jpg"
    from PIL import Image

    with Image.open(ready[0]) as shrunk:
        assert shrunk.width <= screens.MAX_WIDTH
    assert big.read_bytes() == before


def test_prepare_without_pillow_explains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    big = tmp_path / "big.jpg"
    big.write_bytes(JPG + b"x" * screens.MAX_IMAGE_BYTES)
    real_import = builtins.__import__

    def no_pil(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("no PIL")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pil)
    with pytest.raises(screens.PrepareError, match="install Pillow"):
        screens.prepare([big], tmp_path / "upload")


def test_scripts_run_alone(tmp_path: Path) -> None:
    dest = tmp_path / "copied" / "scripts"
    shutil.copytree(PUBLISH_SCRIPTS, dest, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("publish.py", "screens.py"):
        result = subprocess.run(
            [sys.executable, "-I", str(dest / name), "--help"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert result.returncode == 0, result.stderr


def test_list_labels_new_and_published_and_mod_filter(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path / "desk")
    desk.draft("14 Suits", "14 Suits - change note 1.0.1.txt")
    desk.draft("18 Empty", "18 Empty - change note.txt")
    shots = desk.shots / "14 Suits"
    shots.mkdir()
    (shots / "old.jpg").write_bytes(JPG + b"1")
    (shots / "new.png").write_bytes(b"\x89PNG\r\n\x1a\n2")
    screens.record_published(shots, "42", [shots / "old.jpg"], datetime(2026, 12, 15))
    assert screens.main(["--config", str(desk.config_path), "list"]) == 0
    out = capsys.readouterr().out
    assert "14 Suits: 2 image(s), 1 not yet on the Workshop" in out
    assert "old.jpg" in out and "published" in out
    assert "new.png" in out and "new" in out
    assert "18 Empty" not in out
    assert screens.main(["--config", str(desk.config_path), "list", "--mod", "18"]) == 0
    assert "18 Empty: 0 image(s), 0 not yet on the Workshop" in capsys.readouterr().out


def test_pull_since_and_no_screenshots_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(tmp_path / "desk")
    desk.draft("14 Suits", "14 Suits - change note.txt")
    _steam_folder(
        tmp_path / "steam",
        "111",
        ["20221201120000_1.jpg", "20221201120500_1.jpg"],
        1_000,
    )
    monkeypatch.setattr(screens, "steam_root_from_registry", lambda: tmp_path / "steam")
    assert (
        screens.main(
            [
                "--config",
                str(desk.config_path),
                "pull",
                "--mod",
                "14",
                "--since",
                "2022-12-01 12:03",
            ]
        )
        == 0
    )
    assert [p.name for p in (desk.shots / "14 Suits").iterdir()] == [
        "20221201-120500.jpg"
    ]
    capsys.readouterr()
    assert (
        screens.main(
            [
                "--config",
                str(desk.config_path),
                "pull",
                "--mod",
                "14",
                "--since",
                "2029-01-01 00:00",
            ]
        )
        == 1
    )
    assert "no screenshots to copy" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        screens.main(
            [
                "--config",
                str(desk.config_path),
                "pull",
                "--mod",
                "14",
                "--since",
                "not-a-date",
            ]
        )


def test_steam_shots_mtime_fallback_and_png_copy(tmp_path: Path) -> None:
    folder = tmp_path / "shots"
    folder.mkdir()
    custom = folder / "custom.png"
    custom.write_bytes(b"\x89PNG\r\n\x1a\np")
    when = datetime(2025, 6, 7, 8, 9, 10)
    os.utime(custom, (when.timestamp(), when.timestamp()))
    shots = screens.steam_shots(folder)
    assert len(shots) == 1
    assert shots[0].taken == when and shots[0].index == 0
    dest = tmp_path / "dest"
    screens.copy_shots(shots, dest)
    assert [p.name for p in dest.iterdir()] == ["20250607-080910.png"]
