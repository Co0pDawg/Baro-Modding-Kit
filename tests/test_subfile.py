"""`subfile`: byte-exact reads and writes, each error branch, and the safe user-file write."""

from __future__ import annotations

import gzip
from pathlib import Path
from unittest import mock

import pytest

import subfile
from subfixtures import CLEAN_SUB, with_crlf


def test_round_trip_keeps_bom_and_crlf(tmp_path: Path) -> None:
    text = with_crlf(CLEAN_SUB)
    path = tmp_path / "a.sub"
    subfile.write_sub(path, text)
    assert path.read_bytes()[:2] == subfile.GZIP_MAGIC
    assert subfile.read_sub(path) == text
    assert gzip.decompress(path.read_bytes()) == text.encode("utf-8")
    assert gzip.decompress(path.read_bytes()).startswith(b"\xef\xbb\xbf<?xml")
    assert subfile.round_trip_check(path)


def test_encoding_is_deterministic() -> None:
    assert subfile.encode_sub_bytes(CLEAN_SUB) == subfile.encode_sub_bytes(CLEAN_SUB)


def test_read_sub_or_xml_reads_both(tmp_path: Path) -> None:
    text = with_crlf(CLEAN_SUB)
    (tmp_path / "a.xml").write_bytes(text.encode("utf-8"))
    subfile.write_sub(tmp_path / "a.sub", text)
    assert subfile.read_sub_or_xml(tmp_path / "a.xml") == text
    assert subfile.read_sub_or_xml(tmp_path / "a.sub") == text


def test_read_sub_bytes_rejects_non_gzip() -> None:
    with pytest.raises(subfile.SubfileError, match="Failed to gunzip .sub data"):
        subfile.read_sub_bytes(b"<Submarine />")


def test_read_sub_bytes_rejects_non_utf8() -> None:
    with pytest.raises(subfile.SubfileError, match="Failed to decode .sub XML"):
        subfile.read_sub_bytes(gzip.compress(b"\xff\xfe<"))


def test_read_sub_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(subfile.SubfileError, match="Failed to read .*missing.sub"):
        subfile.read_sub(tmp_path / "missing.sub")


def test_read_sub_or_xml_rejects_non_utf8_xml(tmp_path: Path) -> None:
    path = tmp_path / "bad.xml"
    path.write_bytes(b"\xff\xfe<")
    with pytest.raises(subfile.SubfileError, match="Failed to decode .*bad.xml"):
        subfile.read_sub_or_xml(path)


def test_write_failure_removes_temp_file(tmp_path: Path) -> None:
    target = tmp_path / "out.sub"
    with mock.patch.object(subfile.os, "replace", side_effect=OSError("disk full")):
        with pytest.raises(subfile.SubfileError, match="Failed to write .*out.sub: disk full"):
            subfile.write_sub(target, "<Submarine />")
    assert list(tmp_path.iterdir()) == []


def test_write_user_file_refuses_then_backs_up(tmp_path: Path) -> None:
    target = tmp_path / "out.xml"
    assert subfile.write_user_file(target, b"one") is None
    with pytest.raises(subfile.SubfileError, match="exists; pass --force"):
        subfile.write_user_file(target, b"two")
    assert target.read_bytes() == b"one"
    backup = subfile.write_user_file(target, b"two", force=True)
    assert backup is not None and backup.read_bytes() == b"one"
    assert backup.name.startswith("out.xml.") and backup.name.endswith(".bak")
    assert target.read_bytes() == b"two"
    second = subfile.write_user_file(target, b"three", force=True)
    assert second != backup and backup.read_bytes() == b"one"
