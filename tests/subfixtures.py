"""Synthetic submarine XML and item prefabs for the sub-edit tests (no game files)."""

from __future__ import annotations

# Prefab map in the form `subnet.prefabs` returns: lowercase identifier ->
# {"pins": {pin: [kind, maxwires]}, "tags": "...", "variantof": ...}.
PREFABS: dict[str, dict[str, object]] = {
    "redwire": {"pins": {}, "tags": "wire", "variantof": None},
    "bluewire": {"pins": {}, "tags": "wire", "variantof": None},
    "battery": {
        "pins": {"power_in": ["input", 5], "power_out": ["output", 5]},
        "tags": "",
        "variantof": None,
    },
    "lamp": {
        "pins": {"power": ["input", 5], "toggle": ["input", 5]},
        "tags": "",
        "variantof": None,
    },
    "button": {"pins": {"signal_out": ["output", 1]}, "tags": "", "variantof": None},
    "junctionbox": {
        "pins": {"power": ["input", 5], "power_out": ["output", 5]},
        "tags": "junctionbox",
        "variantof": None,
    },
    "andcomponent": {
        "pins": {
            "signal_in1": ["input", 5],
            "signal_in2": ["input", 5],
            "signal_out": ["output", 5],
        },
        "tags": "smallitem,circuitboxcomponent",
        "variantof": None,
    },
    "circuitbox": {
        "pins": {"signal_in1": ["input", 5], "signal_out1": ["output", 5]},
        "tags": "",
        "variantof": None,
    },
    "pump": {"pins": {}, "tags": "", "variantof": None},
    "valve": {"pins": {}, "tags": "", "variantof": None},
}

# A small valid sub: a battery powers a lamp, a button toggles it, and a second
# button drives a circuit box whose AND component lights a second lamp.
CLEAN_SUB = """<?xml version="1.0" encoding="utf-8"?>
<Submarine name="Test Sub" requiredcontentpackages="Vanilla">
  <Item identifier="battery" ID="1" rect="0,0,32,32">
    <ConnectionPanel>
      <input name="power_in" />
      <output name="power_out">
        <link w="10" />
      </output>
    </ConnectionPanel>
  </Item>
  <Item identifier="lamp" ID="2" rect="100,0,16,16">
    <ConnectionPanel>
      <input name="power">
        <link w="10" />
      </input>
      <input name="toggle">
        <link w="11" />
      </input>
    </ConnectionPanel>
  </Item>
  <Item identifier="button" ID="3" rect="200,0,16,16">
    <ConnectionPanel>
      <output name="signal_out">
        <link w="11" />
      </output>
    </ConnectionPanel>
  </Item>
  <Item identifier="button" ID="4" rect="300,0,16,16">
    <ConnectionPanel>
      <output name="signal_out">
        <link w="12" />
      </output>
    </ConnectionPanel>
  </Item>
  <Item identifier="lamp" ID="5" rect="400,0,16,16">
    <ConnectionPanel>
      <input name="power" />
      <input name="toggle">
        <link w="13" />
      </input>
    </ConnectionPanel>
  </Item>
  <Item identifier="redwire" ID="10" rect="16,-16,42,16">
    <Wire nodes="16;-16;108;-8" />
  </Item>
  <Item identifier="bluewire" ID="11" rect="208,-8,42,16">
    <Wire nodes="208;-8;108;-8" />
  </Item>
  <Item identifier="bluewire" ID="12" rect="308,-8,42,16">
    <Wire nodes="308;-8;350;-8" />
  </Item>
  <Item identifier="bluewire" ID="13" rect="350,-8,42,16">
    <Wire nodes="350;-8;408;-8" />
  </Item>
  <Item identifier="circuitbox" ID="20" rect="340,0,32,32">
    <Holdable Attached="True" />
    <ItemContainer contained="21" />
    <ItemContainer contained="" />
    <ConnectionPanel>
      <input name="signal_in1">
        <link w="12" />
      </input>
      <output name="signal_out1">
        <link w="13" />
      </output>
    </ConnectionPanel>
    <CircuitBox>
      <InputNode pos="0,0" />
      <OutputNode pos="100,0" />
      <Component id="0" position="50,0" backingitemid="0,0" usedresource="fpgacircuit" />
      <Wire id="1" backingitemid="" prefab="bluewire">
        <From name="signal_in1" target="" />
        <To name="signal_in1" target="0" />
      </Wire>
      <Wire id="2" backingitemid="" prefab="bluewire">
        <From name="signal_out" target="0" />
        <To name="signal_out1" target="" />
      </Wire>
    </CircuitBox>
  </Item>
  <Item identifier="andcomponent" ID="21" rect="0,0,16,16">
    <ConnectionPanel>
      <input name="signal_in1" />
      <input name="signal_in2" />
      <output name="signal_out" />
    </ConnectionPanel>
  </Item>
</Submarine>
"""


def edit(xml_text: str, old: str, new: str) -> str:
    """Replace `old`, which must occur exactly once, with `new`."""
    assert xml_text.count(old) == 1, old
    return xml_text.replace(old, new)


def with_crlf(xml_text: str, bom: bool = True) -> str:
    """Return the text with CRLF line endings and, by default, a leading BOM."""
    text = xml_text.replace("\n", "\r\n")
    return ("\ufeff" + text) if bom else text
