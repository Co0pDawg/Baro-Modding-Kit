"""`changegraph`: every entity matched by content, references, boxes and the catch-all."""

from __future__ import annotations

import re

import changegraph
from subfixtures import CLEAN_SUB, edit

# CLEAN_SUB plus structure, hull, gap, waypoints and a docked shuttle.
FULL_SUB = edit(
    CLEAN_SUB,
    "</Submarine>",
    """  <Structure identifier="wall" ID="30" rect="0,100,64,16" />
  <Hull identifier="" ID="31" rect="0,200,400,200" linked="32" />
  <Gap identifier="" ID="32" rect="400,200,16,200" linked="31" />
  <WayPoint ID="33" x="10" y="150" spawn="Path" linkedto0="34" gap="32" />
  <WayPoint ID="34" x="90" y="150" spawn="Path" linkedto0="33" />
  <LinkedSubmarine name="Shuttle" pos="0,-500" linkedto="1" originallinkedto="1" originalmyport="2">
    <Item identifier="lamp" ID="1" rect="0,0,16,16" />
    <Item identifier="button" ID="2" rect="50,0,16,16" linked="1" />
  </LinkedSubmarine>
</Submarine>""",
)

_ID_ATTR_RE = re.compile(r'\b(ID|linked|contained|w|linkedto\d*|originallinkedto|gap|ladders)="([0-9,;]*)"')


def _renumber(xml_text: str, mapping: dict[int, int]) -> str:
    """Rewrite every ID-valued attribute of the main sub, as the game's IdRemap does."""
    head, sep, tail = xml_text.partition("<LinkedSubmarine")
    inner, end, rest = tail.partition("</LinkedSubmarine>")
    if sep:
        # The shuttle's own items keep their ID space; only its parent-space attrs move.
        opening, gt, body = inner.partition(">")
        opening = re.sub(r'\b(linkedto|originallinkedto)="(\d+)"', lambda m: f'{m.group(1)}="{mapping[int(m.group(2))]}"', opening)
        inner = opening + gt + body

    def fix(match: re.Match[str]) -> str:
        parts = re.split(r"([,;])", match.group(2))
        new = "".join(str(mapping.get(int(p), p)) if p.isdigit() and p != "0" else p for p in parts)
        return f'{match.group(1)}="{new}"'

    return _ID_ATTR_RE.sub(fix, head) + sep + inner + end + _ID_ATTR_RE.sub(fix, rest)


def _ids(xml_text: str) -> list[int]:
    head = xml_text.split("<LinkedSubmarine")[0]
    return sorted(int(m) for m in re.findall(r'\bID="(\d+)"', head))


def _diff(before: str, after: str) -> str:
    return changegraph.format_changegraph(changegraph.compute_changegraph(before, after))


def test_identical_subs_say_so() -> None:
    cg = changegraph.compute_changegraph(FULL_SUB, FULL_SUB)
    assert cg.unchanged and cg.renumbered == 0
    assert changegraph.format_changegraph(cg) == "No differences: the two subs are the same."


def test_connections_are_flattened_through_the_circuit_box() -> None:
    graph = changegraph.circuitbox.flatten_xml(CLEAN_SUB)
    assert (4, "signal_out", 21, "signal_in1") in graph.signal_edges
    assert (21, "signal_out", 5, "toggle") in graph.signal_edges
    assert ((1, "power_out"), (2, "power")) in graph.power_edges


def test_shifted_ids_are_not_a_change() -> None:
    shifted = _renumber(FULL_SUB, {i: i + 1000 for i in _ids(FULL_SUB)})
    assert shifted != FULL_SUB
    cg = changegraph.compute_changegraph(FULL_SUB, shifted)
    assert cg.unchanged and cg.renumbered == len(_ids(FULL_SUB))
    assert changegraph.format_changegraph(cg) == (
        f"Note: IDs were renumbered on {len(_ids(FULL_SUB))} entities; entities are matched by content, "
        "so that alone is not a change.\nNo differences: the two subs are the same apart from their IDs."
    )


def test_closed_id_gaps_are_not_a_change() -> None:
    closed = _renumber(FULL_SUB, {old: n for n, old in enumerate(_ids(FULL_SUB), start=1)})
    text = _diff(FULL_SUB, closed)
    assert text.endswith("No differences: the two subs are the same apart from their IDs.")


def test_a_renumbered_reference_to_another_entity_is_a_change() -> None:
    shifted = _renumber(FULL_SUB, {i: i + 1000 for i in _ids(FULL_SUB)})
    retargeted = edit(shifted, 'linkedto0="1034"', 'linkedto0="1031"')
    text = _diff(FULL_SUB, retargeted)
    assert "  ~ WayPoint WayPoint@10,150 linkedto0: 'WayPoint@90,150' -> 'Hull@0,200'" in text


def test_reports_each_kind_of_item_change() -> None:
    after = edit(CLEAN_SUB, 'name="Test Sub"', 'name="Test Sub 2"')
    after = edit(after, '<Item identifier="lamp" ID="2" rect="100,0,16,16">', '<Item identifier="lamp" ID="2" rect="100,0,16,16" linked="3">')
    after = edit(after, '<To name="signal_in1" target="0" />', '<To name="signal_in2" target="0" />')
    after = edit(after, '<InputNode pos="0,0" />', '<InputNode pos="0,0"><ConnectionLabelOverride name="signal_in1" value="Go" /></InputNode>')
    after = edit(after, "</Submarine>", '  <Item identifier="lamp" ID="40" rect="500,0,16,16" />\n</Submarine>')
    text = _diff(CLEAN_SUB, after)
    assert "  ~ Submarine.name: 'Test Sub' -> 'Test Sub 2'" in text
    assert "== Entities added ==\n  + Item lamp@500,0 #40\n" in text
    assert "  - andcomponent@0,0.signal_in1 <-> button@300,0.signal_out" in text
    assert "  + andcomponent@0,0.signal_in2 <-> button@300,0.signal_out" in text
    assert "== Linked entities added ==\n  + lamp@100,0 -> button@200,0\n" in text
    assert "  * circuitbox@340,0 @340,0 (1 parts)\n    parts: andcomponent@0,0\n    inputs (1): signal_in1='Go'" in text
    assert "  ~ Item circuitbox@340,0 CircuitBox/InputNode/ConnectionLabelOverride.value: '' -> 'Go'" in text


def test_reports_structures_hulls_gaps_and_waypoints() -> None:
    after = edit(FULL_SUB, '  <Structure identifier="wall" ID="30" rect="0,100,64,16" />\n', "")
    after = edit(after, 'rect="0,200,400,200"', 'rect="0,200,400,200" waterpercentage="50"')
    after = edit(after, 'x="90" y="150" spawn="Path"', 'x="90" y="150" spawn="Human"')
    after = edit(after, "</Submarine>", '  <Gap identifier="" ID="50" rect="0,300,64,16" />\n</Submarine>')
    text = _diff(FULL_SUB, after)
    assert "== Entities added ==\n  + Gap Gap@0,300 #50\n" in text
    assert "== Entities removed ==\n  - Structure wall@0,100 #30\n" in text
    assert "  ~ Hull Hull@0,200 waterpercentage: '' -> '50'" in text
    assert "  ~ WayPoint WayPoint@90,150 spawn: 'Path' -> 'Human'" in text


def test_reports_child_component_attributes() -> None:
    after = edit(CLEAN_SUB, '<Holdable Attached="True" />', '<Holdable Attached="False" />')
    after = edit(after, '<input name="power_in" />', '<input name="power_in" ispower="false" />')
    text = _diff(CLEAN_SUB, after)
    assert "  ~ Item circuitbox@340,0 Holdable.Attached: 'True' -> 'False'" in text
    assert "  ~ Item battery@0,0 ConnectionPanel/input[power_in].ispower: '' -> 'false'" in text


def test_redrawn_wires_are_counted_with_ids() -> None:
    after = edit(CLEAN_SUB, '<Wire nodes="208;-8;108;-8" />', '<Wire nodes="208;-8;150;-8;108;-8" />')
    after = edit(after, 'ID="10" rect="16,-16,42,16"', 'ID="10" rect="16,-20,42,16"')
    text = _diff(CLEAN_SUB, after)
    assert text == "== Redrawn wires ==\n  redrawn wires: 2: #10, #11"


def test_moved_entity_keeps_its_id_and_identifier() -> None:
    after = edit(FULL_SUB, 'ID="30" rect="0,100,64,16"', 'ID="30" rect="0,120,64,16"')
    text = _diff(FULL_SUB, after)
    assert text == "== Entities moved ==\n  > Structure wall@0,120 #30: position '0,100,64,16' -> '0,120,64,16'"


def test_catch_all_reports_child_elements_and_wire_links() -> None:
    after = edit(CLEAN_SUB, '<Item identifier="lamp" ID="5" rect="400,0,16,16">', '<Item identifier="lamp" ID="5" rect="400,0,16,16">\n    <LightComponent />')
    text = _diff(CLEAN_SUB, after)
    assert "== Other differences ==\n  ? Item lamp@400,0 #5: child elements added, removed or reordered" in text
    indexed = edit(CLEAN_SUB, '<link w="11" />\n      </output>', '<link w="11" i="0" />\n      </output>')
    assert _diff(indexed, edit(indexed, 'w="11" i="0"', 'w="11" i="1"')) == (
        "== Other differences ==\n  ? Item button@200,0 #3: wire ends swapped (link end index changed)"
    )


def test_catch_all_reports_what_no_section_covers() -> None:
    after = edit(CLEAN_SUB, '<link w="13" />\n      </input>', '<link w="13" extra="1" />\n      </input>')
    assert _diff(CLEAN_SUB, after) == (
        "== Other differences ==\n  ? Item lamp@400,0 #5: differs in a way the sections above do not show"
    )


def test_reordered_entities_print_a_note() -> None:
    wall = '  <Structure identifier="wall" ID="30" rect="0,100,64,16" />\n'
    after = edit(FULL_SUB, wall, "")
    after = edit(after, '  <Item identifier="battery"', wall + '  <Item identifier="battery"')
    assert _diff(FULL_SUB, after) == (
        "Note: the entities are listed in a different order in the file.\n"
        "No differences: the two subs are the same."
    )


def test_linked_submarine_contents_are_compared_inside_it() -> None:
    after = edit(FULL_SUB, '<Item identifier="lamp" ID="1" rect="0,0,16,16" />', '<Item identifier="lamp" ID="1" rect="0,0,16,16" condition="5" />')
    text = _diff(FULL_SUB, after)
    assert text == "== LinkedSubmarine 'Shuttle': inside ==\n  == Attributes changed ==\n    ~ Item lamp@0,0 condition: '' -> '5'"


def test_docking_port_id_is_compared_inside_the_linked_sub() -> None:
    moved_ids = edit(
        edit(FULL_SUB, 'identifier="lamp" ID="1" rect="0,0,16,16"', 'identifier="lamp" ID="4" rect="0,0,16,16"'),
        'identifier="button" ID="2" rect="50,0,16,16" linked="1"',
        'identifier="button" ID="5" rect="50,0,16,16" linked="4"',
    )
    followed = edit(moved_ids, 'originalmyport="2"', 'originalmyport="5"')
    assert "No differences" in _diff(FULL_SUB, followed)
    # The raw number is the same, but it no longer names the button.
    assert "originalmyport" in _diff(FULL_SUB, moved_ids)


FLORA_SUB = edit(
    FULL_SUB,
    '<Hull identifier="" ID="31" rect="0,200,400,200" linked="32" />',
    """<Hull identifier="" ID="31" rect="0,200,400,200" linked="32">
    <BallastFlora identifier="ballastflora"><Branch ID="0" claimed="30" /><ClaimedTarget id="30" branchId="0" /></BallastFlora>
  </Hull>""",
)


def test_ballast_flora_claims_are_references() -> None:
    renamed = edit(FLORA_SUB, 'identifier="wall" ID="30"', 'identifier="wall" ID="40"')
    followed = edit(edit(renamed, 'claimed="30"', 'claimed="40"'), 'ClaimedTarget id="30"', 'ClaimedTarget id="40"')
    assert "No differences" in _diff(FLORA_SUB, followed)
    assert "claimed" in _diff(FLORA_SUB, edit(renamed, 'ClaimedTarget id="30"', 'ClaimedTarget id="40"'))
    assert "ClaimedTarget.id" in _diff(FLORA_SUB, edit(renamed, 'claimed="30"', 'claimed="40"'))


def test_a_moved_linked_sub_is_still_compared_inside() -> None:
    after = edit(edit(FULL_SUB, 'pos="0,-500"', 'pos="16,-500"'), 'ID="2" rect="50,0,16,16"', 'ID="2" rect="60,0,16,16"')
    text = _diff(FULL_SUB, after)
    assert "'0,-500' -> '16,-500'" in text
    assert "'50,0,16,16' -> '60,0,16,16'" in text
    assert "Entities removed" not in text
    assert "Other differences" not in text and "#None" not in text


def test_duplicates_at_one_spot_pair_by_their_settings() -> None:
    twins = edit(
        FULL_SUB,
        '  <Structure identifier="wall" ID="30" rect="0,100,64,16" />',
        """  <Structure identifier="wall" ID="30" rect="0,100,64,16" tint="red" />
  <Structure identifier="wall" ID="41" rect="0,100,64,16" tint="blue" />""",
    )
    one_left = edit(twins, '  <Structure identifier="wall" ID="30" rect="0,100,64,16" tint="red" />\n', "")
    text = _diff(twins, one_left)
    assert "#30" in text and "tint" not in text


def test_identifier_case_does_not_unpair_an_entity() -> None:
    cg = changegraph.compute_changegraph(FULL_SUB, edit(FULL_SUB, 'identifier="wall"', 'identifier="Wall"'))
    assert not cg.added and not cg.removed


def test_a_reordered_links_list_is_reported_without_claiming_a_link_changed() -> None:
    one = edit(FULL_SUB, 'ID="31" rect="0,200,400,200" linked="32"', 'ID="31" rect="0,200,400,200" linked="32,30"')
    other = edit(FULL_SUB, 'ID="31" rect="0,200,400,200" linked="32"', 'ID="31" rect="0,200,400,200" linked="30,32"')
    # The game saves links in their own order, not by ID (`MapEntity.cs:1032`).
    assert _diff(one, other) == (
        "== Other differences ==\n  ? Hull Hull@0,200 #31: differs in a way the sections above do not show"
    )


def test_editing_one_of_two_stacked_items_does_not_swap_them() -> None:
    # Two lamps at one spot, wired differently; the edit makes their settings equal.
    lamp = '<Item identifier="lamp" ID="{}" rect="{},0,16,16">'
    before = edit(CLEAN_SUB, lamp.format(2, 100), lamp.format(2, 100).replace(">", ' tint="a">'))
    before = edit(before, lamp.format(5, 400), lamp.format(5, 100).replace(">", ' tint="b">'))
    assert _diff(before, edit(before, 'tint="a"', 'tint="b"')) == (
        "== Attributes changed ==\n  ~ Item lamp@100,0 tint: 'a' -> 'b'"
    )


def test_a_wire_end_swap_is_reported_next_to_another_connection_change() -> None:
    before = edit(CLEAN_SUB, '<link w="10" />\n      </input>', '<link w="10" i="0" />\n      </input>')
    after = edit(
        before,
        '<link w="10" i="0" />\n      </input>\n      <input name="toggle">\n        <link w="11" />\n      </input>',
        '<link w="10" i="1" />\n      </input>\n      <input name="toggle" />',
    )
    text = _diff(before, after)
    assert "button@200,0.signal_out <-> lamp@100,0.toggle" in text
    assert "lamp@100,0 #2: wire ends swapped" in text


def test_adding_the_wire_end_index_is_one_line_not_a_swap() -> None:
    assert _diff(CLEAN_SUB, CLEAN_SUB.replace('w="11"', 'w="11" i="0"')) == (
        "== Other differences ==\n  ? 2 item(s): wire end index added or removed (older files leave it out)"
    )


def test_identical_wires_pair_by_their_ends_when_wires_are_added_or_removed() -> None:
    # Two look-alike wires; the first is deleted and the game closes the gap in the IDs.
    def sub(*wires: tuple[int, int, int]) -> str:
        buttons = "".join(
            f'<Item identifier="button" ID="{n}" rect="{n * 100},0,16,16"><ConnectionPanel><output name="signal_out">'
            + "".join(f'<link w="{w}" />' for w, b, _ in wires if b == n)
            + "</output></ConnectionPanel></Item>"
            for n in (1, 2)
        )
        lamps = "".join(
            f'<Item identifier="lamp" ID="{n}" rect="{n * 100},0,16,16"><ConnectionPanel><input name="toggle">'
            + "".join(f'<link w="{w}" />' for w, _, x in wires if x == n)
            + "</input></ConnectionPanel></Item>"
            for n in (3, 4)
        )
        items = "".join(f'<Item identifier="redwire" ID="{w}" rect="0,0,16,16"><Wire nodes="" /></Item>' for w, _, _ in wires)
        return f'<Submarine name="S">{buttons}{lamps}{items}</Submarine>'

    text = _diff(sub((10, 1, 3), (11, 2, 4)), sub((10, 2, 4)))
    assert "button@100,0.signal_out <-> lamp@300,0.toggle" in text
    assert "#10" in text and "wire links changed" not in text
    assert "lamp@400,0" not in text and "button@200,0" not in text
