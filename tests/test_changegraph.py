"""`changegraph`: items, attributes, connections through circuit boxes, links and boxes."""

from __future__ import annotations

import changegraph
from subfixtures import CLEAN_SUB, edit


def test_identical_subs_have_no_changes() -> None:
    cg = changegraph.compute_changegraph(CLEAN_SUB, CLEAN_SUB)
    assert cg.added_items == cg.removed_items == ()
    assert cg.item_attr_changes == cg.root_attr_changes == ()
    assert cg.added_connections == cg.removed_connections == ()
    assert cg.circuit_boxes == ()


def test_connections_are_flattened_through_the_circuit_box() -> None:
    graph = changegraph.circuitbox.flatten_xml(CLEAN_SUB)
    assert (4, "signal_out", 21, "signal_in1") in graph.signal_edges
    assert (21, "signal_out", 5, "toggle") in graph.signal_edges
    assert ((1, "power_out"), (2, "power")) in graph.power_edges


def test_reports_each_kind_of_change() -> None:
    after = edit(CLEAN_SUB, 'name="Test Sub"', 'name="Test Sub 2"')
    after = edit(after, '<Item identifier="lamp" ID="2" rect="100,0,16,16">', '<Item identifier="lamp" ID="2" rect="100,0,16,16" linked="3">')
    after = edit(after, '<Wire nodes="208;-8;108;-8" />', '<Wire nodes="208;-8;150;-8;108;-8" />')
    after = edit(after, '<To name="signal_in1" target="0" />', '<To name="signal_in2" target="0" />')
    after = edit(after, '<InputNode pos="0,0" />', '<InputNode pos="0,0"><ConnectionLabelOverride name="signal_in1" value="Go" /></InputNode>')
    after = edit(after, "</Submarine>", '  <Item identifier="lamp" ID="40" rect="500,0,16,16" />\n</Submarine>')
    cg = changegraph.compute_changegraph(CLEAN_SUB, after)
    text = changegraph.format_changegraph(cg)
    assert "  ~ Submarine.name: 'Test Sub' -> 'Test Sub 2'" in text
    assert "  + lamp@500,0" in text
    assert "  ~ lamp@100,0 linked: '' -> '3'" in text
    assert "  - andcomponent@0,0.signal_in1 <-> button@300,0.signal_out" in text
    assert "  + andcomponent@0,0.signal_in2 <-> button@300,0.signal_out" in text
    assert "  + lamp@100,0 -> button@200,0" in text
    assert "  * circuitbox@340,0 @340,0 (1 parts)\n    parts: andcomponent@0,0\n    inputs (1): signal_in1='Go'" in text
    # Wires are not items in the diff: a re-drawn wire changes no connection.
    assert "bluewire" not in text
