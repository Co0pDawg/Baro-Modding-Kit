"""`wire_channels`: select long diagonal wires and reroute them along the sub's own channels."""

from __future__ import annotations

import pytest

import wire_channels
from subfixtures import with_crlf
from xmltext import XmlEditError, iter_item_blocks


def _item(idf: str, item_id: int, x: int, y: int, pin_tag: str, pin: str, wire: int) -> str:
    return (
        f'  <Item identifier="{idf}" ID="{item_id}" rect="{x},{y},16,16">\n'
        f"    <ConnectionPanel>\n"
        f'      <{pin_tag} name="{pin}">\n'
        f'        <link w="{wire}" i="{0 if pin_tag == "output" else 1}" />\n'
        f"      </{pin_tag}>\n"
        f"    </ConnectionPanel>\n"
        f"  </Item>\n"
    )


def _wire(item_id: int, nodes: str) -> str:
    return (
        f'  <Item identifier="bluewire" ID="{item_id}" rect="0,0,42,16">\n'
        f'    <Wire nodes="{nodes}" />\n'
        f"  </Item>\n"
    )


SUB = (
    '<Submarine name="Channels">\n'
    + _item("button", 1, 0, 0, "output", "signal_out", 100)
    + _item("lamp", 2, 1000, -500, "input", "toggle", 100)
    + _item("button", 3, 292, 0, "output", "signal_out", 103)
    + _item("lamp", 4, 392, -100, "input", "toggle", 103)
    + _wire(100, "8;-8;1008;-508")
    + _wire(101, "0;-100;1200;-100")
    + _wire(102, "1008;-100;1008;-600")
    + _wire(103, "300;-8;400;-108")
    + _wire(104, "0;0;50;0")
    + '  <LinkedSubmarine name="Drone">\n'
    + _wire(200, "0;0;900;-900")
    + "  </LinkedSubmarine>\n"
    + "</Submarine>\n"
)


def test_is_long_diagonal() -> None:
    assert wire_channels.is_long_diagonal([(0, 0), (100, 100)])
    assert not wire_channels.is_long_diagonal([(0, 0), (500, 10)])
    assert not wire_channels.is_long_diagonal([(0, 0), (50, 50)])


def test_selects_only_linked_long_diagonals_of_the_main_sub() -> None:
    blocks = wire_channels.main_sub_blocks(SUB)
    assert [b.item_id for b in wire_channels.select_wires(blocks)] == [100, 103]


def test_reroute_follows_channels_and_keeps_the_ends() -> None:
    new_text, ids = wire_channels.reroute(SUB)
    assert ids == [100, 103]
    wires = {b.item_id: wire_channels.wire_points(b) for b in iter_item_blocks(new_text)}
    assert wires[100] == [(8, -8), (8, -100), (1008, -100), (1008, -508)]
    assert wires[103] == [(300, -8), (300, -108), (400, -108)]
    assert wires[200] == [(0, 0), (900, -900)]
    for wid in (100, 103):
        wire_channels.check_path(wires[wid])
    # Only the two nodes attributes changed.
    before = SUB.splitlines()
    after = new_text.splitlines()
    changed = [(a, b) for a, b in zip(before, after) if a != b]
    assert len(before) == len(after) and len(changed) == 2
    assert all("<Wire nodes=" in a for a, _ in changed)


def test_reroute_keeps_crlf_and_bom() -> None:
    new_text, _ = wire_channels.reroute(with_crlf(SUB))
    assert new_text.startswith("\ufeff<Submarine")
    assert "\n" not in new_text.replace("\r\n", "")


def test_second_run_finds_nothing() -> None:
    new_text, _ = wire_channels.reroute(SUB)
    with pytest.raises(XmlEditError, match="no long diagonal wire"):
        wire_channels.reroute(new_text)


def test_unreachable_end_raises() -> None:
    lonely = SUB.replace(_wire(101, "0;-100;1200;-100"), "").replace(_wire(102, "1008;-100;1008;-600"), "")
    with pytest.raises(XmlEditError, match="No channel path"):
        wire_channels.reroute(lonely)
