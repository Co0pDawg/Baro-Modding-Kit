"""`sub.py`: every subcommand through `main`, including the no-overwrite rule and exit codes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import sub
import subfile
from subfixtures import CLEAN_SUB, PREFABS, edit, with_crlf
from test_wire_channels import SUB as DIAGONAL_SUB


def _run(capsys: pytest.CaptureFixture[str], *args: object) -> tuple[int, str, str]:
    code = sub.main([str(a) for a in args])
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture()
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # A bare prefab map is used only when no game folder is named, so keep the user's out.
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)
    path = tmp_path / "prefabs.json"
    path.write_text(json.dumps(PREFABS), encoding="utf-8")
    return path


def test_unpack_pack_round_trip_is_byte_exact(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = with_crlf(CLEAN_SUB)
    original = tmp_path / "boat.sub"
    subfile.write_sub(original, text)
    assert _run(capsys, "unpack", original)[0] == 0
    xml_path = tmp_path / "boat.xml"
    assert xml_path.read_bytes() == text.encode("utf-8")
    packed = tmp_path / "packed.sub"
    assert _run(capsys, "pack", xml_path, "-o", packed)[0] == 0
    assert subfile.read_sub(packed) == text


def test_writes_refuse_to_overwrite_without_force(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    original = tmp_path / "boat.sub"
    subfile.write_sub(original, CLEAN_SUB)
    xml_path = tmp_path / "boat.xml"
    xml_path.write_bytes(b"keep me")
    code, _, err = _run(capsys, "unpack", original)
    assert code == 2 and "exists; pass --force" in err
    assert xml_path.read_bytes() == b"keep me"
    code, out, _ = _run(capsys, "unpack", original, "--force")
    assert code == 0 and "Backed up" in out
    backups = list(tmp_path.glob("boat.xml.*.bak"))
    assert len(backups) == 1 and backups[0].read_bytes() == b"keep me"
    assert xml_path.read_bytes() == CLEAN_SUB.encode("utf-8")


def test_pack_rejects_malformed_xml(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.xml"
    bad.write_text("<Submarine>", encoding="utf-8")
    code, _, err = _run(capsys, "pack", bad)
    assert code == 2 and "not well-formed" in err
    assert not (tmp_path / "bad.sub").exists()


def test_check_ok_and_fail(tmp_path: Path, cache: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good = tmp_path / "good.sub"
    subfile.write_sub(good, CLEAN_SUB)
    code, out, _ = _run(capsys, "check", good, "--prefabs", cache)
    assert code == 0
    assert out.startswith(f"OK {good} (entities=11, items=11, wires=4,")
    bad = tmp_path / "bad.xml"
    bad.write_bytes(edit(CLEAN_SUB, 'rect="100,0,16,16">', 'rect="100,0,16,16" linked="999">').encode("utf-8"))
    code, out, _ = _run(capsys, "check", bad, "--prefabs", cache)
    assert (code, out) == (1, "FAIL bad linked ref 999 on #2 lamp\n")


def test_check_without_a_game_folder_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)
    good = tmp_path / "good.xml"
    good.write_text(CLEAN_SUB, encoding="utf-8")
    code, _, err = _run(capsys, "check", good)
    assert code == 2 and "pass --game" in err
    code, _, err = _run(capsys, "check", tmp_path / "missing.sub", "--game", tmp_path)
    assert code == 2 and "Failed to read" in err


def test_diff_prints_the_change_graph(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = tmp_path / "a.xml"
    after = tmp_path / "b.sub"
    before.write_text(CLEAN_SUB, encoding="utf-8")
    subfile.write_sub(after, edit(CLEAN_SUB, "</Submarine>", '  <Item identifier="lamp" ID="40" rect="5,6,16,16" />\n</Submarine>'))
    code, out, _ = _run(capsys, "diff", before, after)
    assert code == 0
    assert "== Entities added ==\n  + Item lamp@5,6 #40\n" in out


def test_channels_and_route(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "diag.sub"
    subfile.write_sub(path, DIAGONAL_SUB)
    code, out, _ = _run(capsys, "channels", path)
    assert code == 0
    assert out.splitlines() == [
        "wire #100 (bluewire) length 1118: #1 button.signal_out <-> #2 lamp.toggle",
        "wire #103 (bluewire) length 141: #3 button.signal_out <-> #4 lamp.toggle",
        "2 long diagonal wire(s)",
    ]
    code, _, err = _run(capsys, "route", path)
    assert code == 2 and "exists; pass --force" in err
    out_path = tmp_path / "routed.sub"
    code, out, _ = _run(capsys, "route", path, "-o", out_path)
    assert code == 0 and "Rerouted 2 wire(s): #100, #103" in out
    assert subfile.read_sub_or_xml(out_path) != DIAGONAL_SUB
    assert _run(capsys, "channels", out_path)[1].endswith("0 long diagonal wire(s)\n")
    code, _, err = _run(capsys, "route", out_path, "-o", tmp_path / "again.xml")
    assert code == 2 and "no long diagonal wire" in err


BAD_INPUTS = {
    "empty.xml": b"",
    "empty.sub": b"",
    "junk.xml": b"hello",
    "junk.sub": b"hello",
    "binary.xml": b"\xff\xfe\x00bin",
    "broken-gzip.sub": b"\x1f\x8b\x08\x00garbage",
    "other-root.xml": b"<Other />",
}


@pytest.mark.parametrize("name", [*BAD_INPUTS, "missing.xml"])
@pytest.mark.parametrize("command", ["unpack", "pack", "check", "diff", "channels", "route"])
def test_bad_input_exits_2_with_one_line(
    tmp_path: Path, cache: Path, capsys: pytest.CaptureFixture[str], command: str, name: str
) -> None:
    path = tmp_path / name
    if name in BAD_INPUTS:
        path.write_bytes(BAD_INPUTS[name])
    args: list[object] = {
        "unpack": [path, "-o", tmp_path / "out.xml"],
        "pack": [path, "-o", tmp_path / "out.sub"],
        "check": [path, "--prefabs", cache],
        "diff": [path, path],
        "channels": [path],
        "route": [path, "-o", tmp_path / "out.xml"],
    }[command]
    code, out, err = _run(capsys, command, *args)
    assert code == 2 and out == ""
    assert err.startswith("error: ") and err.count("\n") == 1, err
    assert not (tmp_path / "out.xml").exists() and not (tmp_path / "out.sub").exists()


def test_pack_refuses_an_output_that_is_not_a_sub(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    xml_path = tmp_path / "boat.xml"
    xml_path.write_text(CLEAN_SUB, encoding="utf-8")
    code, _, err = _run(capsys, "pack", xml_path, "-o", tmp_path / "boat.zip")
    assert code == 2 and "boat.zip" in err
    assert not (tmp_path / "boat.zip").exists()


def test_unpack_refuses_to_write_xml_as_a_sub(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    original = tmp_path / "boat.sub"
    subfile.write_sub(original, CLEAN_SUB)
    code, _, err = _run(capsys, "unpack", original, "-o", tmp_path / "other.sub")
    assert code == 2 and "other.sub" in err
    assert not (tmp_path / "other.sub").exists()


@pytest.mark.parametrize(("old", "new", "shown"), [('ID="2"', 'ID="2x"', "ID='2x' on <Item>"), ('w="11"', 'w="1l"', "w='1l' on <link>")])
def test_an_id_that_is_not_a_number_is_one_error_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], cache: Path, old: str, new: str, shown: str
) -> None:
    path = tmp_path / "boat.xml"
    path.write_text(CLEAN_SUB.replace(old, new, 1), encoding="utf-8")
    for args in (("check", path, "--prefabs", cache), ("diff", path, path), ("channels", path)):
        code, _, err = _run(capsys, *args)
        assert code == 2 and shown in err
