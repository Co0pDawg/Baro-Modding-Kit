"""`check.py`: one synthetic mutant per rule, each asserting its exact failure list."""

from __future__ import annotations

from pathlib import Path

import pytest

import check
import subnet
from subfixtures import CLEAN_SUB, PREFABS, edit, with_crlf

BOX = "circuitbox #20 (circuitbox@340,0)"


def failures_of(xml_text: str, **kwargs: object) -> list[str]:
    return check.check_xml(xml_text, prefabs=PREFABS, **kwargs)[0]


def test_clean_sub_passes_with_counts() -> None:
    failures, stats = check.check_xml(CLEAN_SUB, prefabs=PREFABS)
    assert failures == []
    assert (stats["entities"], stats["items"], stats["wires"], stats["circuit_boxes"]) == (11, 11, 4, 1)


def test_clean_sub_passes_with_bom_and_crlf() -> None:
    assert failures_of(with_crlf(CLEAN_SUB.split("\n", 1)[1])) == []


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param(
            '<Item identifier="lamp" ID="5"',
            '<Structure ID="1" />\n  <Item identifier="lamp" ID="5"',
            ["duplicate ID 1"],
            id="duplicate-id",
        ),
        pytest.param(
            '<Item identifier="lamp" ID="5"',
            '<Structure ID="65531" />\n  <Item identifier="lamp" ID="5"',
            ["ID 65531 out of valid range 1..65530"],
            id="unsafe-id",
        ),
        pytest.param(
            '<Item identifier="lamp" ID="2" rect="100,0,16,16">',
            '<Item identifier="lamp" ID="2" rect="100,0,16,16" linked="999">',
            ["bad linked ref 999 on #2 lamp"],
            id="unresolved-linked-ref",
        ),
        pytest.param(
            '<Item identifier="battery" ID="1" rect="0,0,32,32">',
            '<Item identifier="battery" ID="1" rect="0,0,32,32">\n    <ItemContainer contained="998" />',
            ["bad contained ref 998 on #1 battery"],
            id="unresolved-contained-ref",
        ),
        pytest.param(
            '<output name="signal_out">\n        <link w="11" />',
            '<output name="signal_out">\n        <link w="11" />\n        <link w="12" />',
            [
                "wire #12 (bluewire) has 3 end(s) (loose)",
                "pin #3 button.signal_out has 2 wires > maxwires 1",
            ],
            id="pin-limit",
        ),
        pytest.param(
            '<input name="toggle">\n        <link w="13" />',
            '<input name="toggle">\n        <link w="13" />\n        <link w="77" />',
            ["link w=77 on #5 lamp.toggle does not resolve to a wire"],
            id="unresolved-wire-link",
        ),
        pytest.param(
            '<input name="power_in" />',
            '<input name="power_in" />\n      <input name="bogus">\n        <link w="10" />\n      </input>',
            [
                "wire #10 (redwire) has 3 end(s) (loose)",
                "pin 'bogus' not in prefab for #1 battery (1 wires)",
            ],
            id="pin-not-in-prefab",
        ),
        pytest.param(
            '<Item identifier="lamp" ID="2" rect="100,0,16,16">\n    <ConnectionPanel>',
            '<Item identifier="lamp" ID="2" rect="100,0,16,16">\n    <ConnectionPanel disconnectedwires="11">',
            ["wire #11 is linked to a pin but also listed in disconnectedwires of #2 lamp"],
            id="disconnected-wire-also-linked",
        ),
        pytest.param(
            '<Item identifier="button" ID="3"',
            '<Item identifier="nosuchthing" ID="3"',
            ["unknown prefab for wired item #3 nosuchthing"],
            id="unknown-wired-prefab",
        ),
    ],
)
def test_rule_fires_with_exact_message(old: str, new: str, expected: list[str]) -> None:
    assert failures_of(edit(CLEAN_SUB, old, new)) == expected


def test_power_link_input_to_input_fails_without_junction_box() -> None:
    mutant = edit(
        CLEAN_SUB,
        '<output name="power_out">\n        <link w="10" />\n      </output>',
        '<output name="power_out" />',
    )
    mutant = edit(mutant, '<input name="power_in" />', '<input name="power_in">\n        <link w="10" />\n      </input>')
    assert failures_of(mutant) == [
        "invalid power link wire #10: #1 battery.power_in(input) <-> #2 lamp.power(input)"
    ]
    tagged = edit(mutant, '<Item identifier="battery" ID="1"', '<Item identifier="battery" tags="junctionbox" ID="1"')
    assert failures_of(tagged) == []


@pytest.mark.parametrize("tag", ["junctionbox", "dock", "Light, Dock"])
@pytest.mark.parametrize(("identifier", "item_id"), [("battery", "1"), ("lamp", "2")])
def test_power_link_input_to_input_passes_with_a_tagged_end(tag: str, identifier: str, item_id: str) -> None:
    mutant = edit(
        CLEAN_SUB,
        '<output name="power_out">\n        <link w="10" />\n      </output>',
        '<output name="power_out" />',
    )
    mutant = edit(mutant, '<input name="power_in" />', '<input name="power_in">\n        <link w="10" />\n      </input>')
    # The wire's ends are battery (#1) then lamp (#2); the tag on either one exempts it.
    tagged = edit(mutant, f'<Item identifier="{identifier}" ID="{item_id}"', f'<Item identifier="{identifier}" tags="{tag}" ID="{item_id}"')
    assert failures_of(tagged) == []


def test_power_to_signal_wire_fails() -> None:
    mutant = edit(
        CLEAN_SUB,
        '<input name="power">\n        <link w="10" />',
        '<input name="power" />\n      <input name="toggle2">\n        <link w="10" />',
    )
    prefabs = dict(PREFABS)
    prefabs["lamp"] = {**PREFABS["lamp"], "pins": {**PREFABS["lamp"]["pins"], "toggle2": ["input", 5]}}  # type: ignore[dict-item]
    assert check.check_xml(mutant, prefabs=prefabs)[0] == [
        "power<->signal wire #10: #1 battery.power_out <-> #2 lamp.toggle2"
    ]


def test_circuit_box_wire_before_component_fails() -> None:
    component = '      <Component id="0" position="50,0" backingitemid="0,0" usedresource="fpgacircuit" />\n'
    moved = edit(CLEAN_SUB, component, "")
    moved = edit(moved, "    </CircuitBox>", component + "    </CircuitBox>")
    assert failures_of(moved) == [f"{BOX}: <Wire> appears before <Component> inside <CircuitBox>"]


def test_circuit_box_rules() -> None:
    detached = edit(CLEAN_SUB, '<Holdable Attached="True" />', '<Holdable Attached="False" />')
    assert failures_of(detached) == [f"{BOX}: not attached to a wall (cannot be opened)"]
    untagged = dict(PREFABS)
    untagged["andcomponent"] = {**PREFABS["andcomponent"], "tags": "smallitem"}
    assert check.check_xml(CLEAN_SUB, prefabs=untagged)[0] == [
        f"{BOX}: contained component #21 (andcomponent) lacks circuitboxcomponent prefab tag"
    ]
    bad_pin = edit(CLEAN_SUB, '<To name="signal_out1" target="" />', '<To name="signal_out9" target="" />')
    assert failures_of(bad_pin) == [
        f"{BOX}: <Wire id='2'> <To name='signal_out9' target=\"\"> does not name an existing box output pin",
        f"{BOX}: box pin 'signal_out1' has outside wire(s) but no inside <Wire>",
        f"{BOX}: box pin 'signal_out9' has inside <Wire>(s) but no outside wire",
    ]


def test_valve_and_pump_links() -> None:
    valid = edit(
        CLEAN_SUB,
        "</Submarine>",
        '  <Item identifier="pump" ID="30" rect="0,-200,64,64" linked="31"><Pump /></Item>\n'
        '  <Item identifier="valve" ID="31" rect="0,-300,32,32" linked="30" />\n</Submarine>',
    )
    assert failures_of(valid) == []
    one_way = edit(valid, 'rect="0,-200,64,64" linked="31"', 'rect="0,-200,64,64"')
    assert failures_of(one_way) == ["valve #31 links to pump #30, but pump #30 does not link back"]


def test_linked_submarine_is_checked_as_its_own_sub() -> None:
    linked = edit(
        CLEAN_SUB,
        "</Submarine>",
        '  <LinkedSubmarine name="Shuttle">\n'
        '    <Structure ID="1" />\n'
        '    <Structure ID="1" />\n'
        "  </LinkedSubmarine>\n</Submarine>",
    )
    failures, stats = check.check_xml(linked, prefabs=PREFABS)
    assert failures == ["LinkedSubmarine 'Shuttle': duplicate ID 1"]
    assert stats["linked_subs"] == 1


def test_no_prefabs_is_a_failure() -> None:
    assert check.check_xml(CLEAN_SUB, prefabs={})[0] == [
        "prefabs unavailable: pass --game or set BAROTRAUMA_DIR"
    ]


def test_parse_error_is_reported() -> None:
    assert check.check_xml("<Submarine>", prefabs=PREFABS)[0][0].startswith("XML parse error:")


def _write_mod(folder: Path, name: str, altnames: str | None = None) -> None:
    (folder / "Items").mkdir(parents=True)
    alt = "" if altnames is None else f' altnames="{altnames}"'
    (folder / "filelist.xml").write_text(
        f'<contentpackage name="{name}"{alt}>\n  <Item file="%ModDir%/Items/items.xml" />\n</contentpackage>',
        encoding="utf-8",
    )
    (folder / "Items" / "items.xml").write_text(
        '<Items><Item identifier="ModLocker"><Sprite texture="x.png" />'
        '<ConnectionPanel><input name="power_in" maxwires="2" /></ConnectionPanel></Item></Items>',
        encoding="utf-8",
    )


def test_mod_item_needs_its_package(tmp_path: Path) -> None:
    _write_mod(tmp_path / "mod", "Some Mod &amp; Co")
    mod_items = check.load_mod_items([tmp_path / "mod"])
    assert mod_items == {"modlocker": (("Some Mod & Co",), {"power_in": ["input", 2]})}
    sub = edit(CLEAN_SUB, '<Item identifier="lamp" ID="2"', '<Item identifier="ModLocker" ID="2"')
    sub = edit(sub, '<input name="power">\n        <link w="10" />\n      </input>', '<input name="power_in">\n        <link w="10" />\n      </input>')
    sub = edit(sub, '<input name="toggle">\n        <link w="11" />\n      </input>', "")
    sub = edit(sub, '<link w="11" />', "")
    sub = edit(sub, '  <Item identifier="bluewire" ID="11" rect="208,-8,42,16">\n    <Wire nodes="208;-8;108;-8" />\n  </Item>\n', "")
    assert failures_of(sub, mod_items=mod_items) == [
        "mod item #2 ModLocker needs content package 'Some Mod & Co' in requiredcontentpackages"
    ]
    required = edit(sub, 'requiredcontentpackages="Vanilla"', 'requiredcontentpackages="Vanilla, some mod &amp; co "')
    failures, stats = check.check_xml(required, prefabs=PREFABS, mod_items=mod_items)
    assert failures == []
    assert stats["mod_items"] == 1
    assert failures_of(required) == ["unknown prefab for wired item #2 ModLocker"]


def _mod_locker_sub(required: str) -> str:
    sub = edit(CLEAN_SUB, '<Item identifier="lamp" ID="2"', '<Item identifier="ModLocker" ID="2"')
    sub = edit(sub, '<input name="power">\n        <link w="10" />\n      </input>', '<input name="power_in">\n        <link w="10" />\n      </input>')
    sub = edit(sub, '<input name="toggle">\n        <link w="11" />\n      </input>', "")
    sub = edit(sub, '<link w="11" />', "")
    sub = edit(sub, '  <Item identifier="bluewire" ID="11" rect="208,-8,42,16">\n    <Wire nodes="208;-8;108;-8" />\n  </Item>\n', "")
    return edit(sub, 'requiredcontentpackages="Vanilla"', f'requiredcontentpackages="{required}"')


def test_mod_item_package_may_be_named_by_an_altname(tmp_path: Path) -> None:
    _write_mod(tmp_path / "mod", "Lockers Updated", altnames="Lockers, Old Lockers")
    mod_items = check.load_mod_items([tmp_path / "mod"])
    assert mod_items["modlocker"][0] == ("Lockers Updated", "Lockers", "Old Lockers")
    for required in ("Vanilla, Lockers Updated", "Vanilla,old lockers", "Lockers"):
        assert failures_of(_mod_locker_sub(required), mod_items=mod_items) == [], required
    assert failures_of(_mod_locker_sub("Vanilla, Lockers Classic"), mod_items=mod_items) == [
        "mod item #2 ModLocker needs content package 'Lockers Updated' (or 'Lockers', 'Old Lockers') "
        "in requiredcontentpackages"
    ]


def test_mod_package_without_a_name_takes_its_first_altname(tmp_path: Path) -> None:
    _write_mod(tmp_path / "mod", "", altnames=" Lockers , Old Lockers")
    assert check.load_mod_items([tmp_path / "mod"])["modlocker"][0] == ("Lockers", "Old Lockers")


def test_mod_variant_of_a_game_item_takes_its_pins(tmp_path: Path) -> None:
    folder = tmp_path / "mod"
    (folder / "Items").mkdir(parents=True)
    (folder / "filelist.xml").write_text(
        '<contentpackage name="Big Batteries"><Item file="%ModDir%/Items/items.xml" /></contentpackage>',
        encoding="utf-8",
    )
    (folder / "Items" / "items.xml").write_text(
        '<Items><Item identifier="BigBattery" variantof="battery"><Sprite texture="x.png" /></Item></Items>',
        encoding="utf-8",
    )
    mod_items = check.load_mod_items([folder], PREFABS)
    assert mod_items == {"bigbattery": (("Big Batteries",), PREFABS["battery"]["pins"])}
    sub = edit(CLEAN_SUB, '<Item identifier="battery" ID="1"', '<Item identifier="BigBattery" ID="1"')
    sub = edit(sub, 'requiredcontentpackages="Vanilla"', 'requiredcontentpackages="Vanilla,Big Batteries"')
    assert failures_of(sub, mod_items=mod_items) == []


def _vanilla(game: Path, version: str) -> None:
    (game / "Content" / "ContentPackages").mkdir(parents=True, exist_ok=True)
    (game / "Content" / "ContentPackages" / "Vanilla.xml").write_text(
        f'<contentpackage name="Vanilla" gameversion="{version}" />', encoding="utf-8"
    )


def test_prefab_scan_reads_maxwires_and_writes_a_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)
    game = tmp_path / "game"
    _vanilla(game, "1.0.0.0")
    (game / "Content" / "Items").mkdir(parents=True)
    (game / "Content" / "Items" / "a.xml").write_text(
        '<Items><Item identifier="Relay" tags="logic"><Sprite texture="r.png" /><ConnectionPanel>'
        '<input name="power_in" /><output name="power_out" maxwires="1" /></ConnectionPanel></Item>'
        '<Item identifier="relaybig" variantof="relay" /></Items>',
        encoding="utf-8",
    )
    (game / "Content" / "Other.xml").write_text("<Sounds />", encoding="utf-8")
    cache = tmp_path / "cache" / "prefabs.json"
    found = check.load_prefabs(cache, game)
    assert found["relay"]["pins"] == {"power_in": ["input", 5], "power_out": ["output", 1]}
    assert found["relaybig"]["variantof"] == "relay"
    assert cache.exists()
    assert check.load_prefabs(cache) == found  # no game folder named: the cache is used as it is
    assert check._resolve_prefab_pins("RelayBig", found) == found["relay"]["pins"]


def test_prefab_cache_is_rebuilt_when_the_game_changes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)
    game = tmp_path / "game"
    _vanilla(game, "1.0.0.0")
    items = game / "Content" / "Items" / "a.xml"
    items.parent.mkdir(parents=True)
    items.write_text('<Items><Item identifier="lamp"><Sprite texture="l.png" /><ConnectionPanel><input name="power" /></ConnectionPanel></Item></Items>', encoding="utf-8")
    cache = tmp_path / "prefabs.json"
    assert set(check.load_prefabs(cache, game)) == {"lamp"}
    items.write_text('<Items><Item identifier="lamp2"><Sprite texture="l.png" /><ConnectionPanel><input name="power" /></ConnectionPanel></Item></Items>', encoding="utf-8")
    assert set(check.load_prefabs(cache, game)) == {"lamp"}  # same folder and version: cached
    _vanilla(game, "1.1.0.0")
    assert set(check.load_prefabs(cache, game)) == {"lamp2"}  # new version: rebuilt
    other = tmp_path / "other"
    _vanilla(other, "1.1.0.0")
    (other / "Content" / "Items").mkdir(parents=True)
    (other / "Content" / "Items" / "b.xml").write_text('<Items><Item identifier="lamp3"><Sprite texture="l.png" /></Item></Items>', encoding="utf-8")
    assert set(check.load_prefabs(cache, other)) == {"lamp3"}  # other folder: rebuilt
    with pytest.raises(RuntimeError, match="does not exist"):
        check.load_prefabs(cache, tmp_path / "nowhere")


def test_prefab_scan_needs_a_game_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)
    with pytest.raises(RuntimeError, match="pass --game"):
        subnet.prefabs()
    monkeypatch.setenv("BAROTRAUMA_DIR", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="does not exist"):
        subnet.prefabs()


def test_a_dlc_only_update_changes_the_version_key(tmp_path: Path) -> None:
    filelist = tmp_path / "DLC" / "Some DLC" / "filelist.xml"
    filelist.parent.mkdir(parents=True)
    keys = set()
    for dlc in ("1.0", "1.1"):
        filelist.write_text(f'<ContentPackage name="Some DLC" modversion="{dlc}" gameversion="9.9" />', encoding="utf-8")
        keys.add(subnet.game_version_key(tmp_path))
    assert len(keys) == 2


def _small_game(root: Path) -> Path:
    _vanilla(root, "1.0.0.0")
    (root / "Content" / "Items").mkdir(parents=True)
    (root / "Content" / "Items" / "a.xml").write_text(
        '<Items><Item identifier="lamp"><Sprite texture="l.png" /></Item></Items>', encoding="utf-8"
    )
    return root


@pytest.mark.parametrize("content", [b"my notes", b'["a list"]', b'{"a": 1}', b"{}", b"<Submarine />", b"\x1f\x8b\xff"])
def test_prefab_cache_never_replaces_another_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: bytes
) -> None:
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)
    game = _small_game(tmp_path / "game")
    notes = tmp_path / "notes.json"
    notes.write_bytes(content)
    for game_dir in (game, None):
        with pytest.raises(RuntimeError, match="not a prefab cache"):
            check.load_prefabs(notes, game_dir)
    assert notes.read_bytes() == content


def test_prefab_cache_from_another_kit_version_is_rebuilt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    game = _small_game(tmp_path / "game")
    cache = tmp_path / "prefabs.json"
    check.load_prefabs(cache, game)
    monkeypatch.setattr(subnet, "CACHE_FORMAT", subnet.CACHE_FORMAT + 1)
    (game / "Content" / "Items" / "a.xml").write_text(
        '<Items><Item identifier="lamp2"><Sprite texture="l.png" /></Item></Items>', encoding="utf-8"
    )
    assert set(check.load_prefabs(cache, game)) == {"lamp2"}


def test_an_unchecked_cache_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("BAROTRAUMA_DIR", raising=False)
    cache = tmp_path / "prefabs.json"
    check.load_prefabs(cache, _small_game(tmp_path / "game"))
    assert capsys.readouterr().err == ""
    check.load_prefabs(cache)
    err = capsys.readouterr().err
    assert "not compared with your game" in err and "Vanilla=1.0.0.0" in err


def _mod(folder: Path, file: str, items: str) -> Path:
    folder.mkdir()
    (folder / "filelist.xml").write_text(
        f'<contentpackage name="My Mod" altnames="Old Name" steamworkshopid="123"><Item file="{file}" /></contentpackage>',
        encoding="utf-8",
    )
    (folder / "i.xml").write_text(f"<Items>{items}</Items>", encoding="utf-8")
    return folder


@pytest.mark.parametrize("own", ["%ModDir%", "%moddir:my mod%", "%ModDir:Old Name%", "%ModDir:123%"])
def test_a_mod_can_name_its_own_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str], own: str) -> None:
    mod = _mod(tmp_path / "mod", f"{own}/i.xml", '<Item identifier="glow"><Sprite texture="g.png" /></Item>')
    assert set(subnet.mod_prefabs(mod)[1]) == {"glow"}
    assert capsys.readouterr().err == ""


def test_item_files_outside_the_mod_are_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert subnet.mod_prefabs(_mod(tmp_path / "mod", "%ModDir:Other%/i.xml", ""))[1] == {}
    assert "note: My Mod: items in %ModDir:Other%/i.xml were not read" in capsys.readouterr().err
    assert subnet.mod_prefabs(_mod(tmp_path / "mod2", "Content/Items/i.xml", ""))[1] == {}
    assert capsys.readouterr().err == ""


def test_a_mod_override_replaces_the_game_items_pins() -> None:
    pins = {name: [kind, 0] for name, (kind, _) in PREFABS["lamp"]["pins"].items()}
    found = failures_of(CLEAN_SUB, mod_items={"lamp": (("Lamp Mod",), pins)})
    assert found and all("> maxwires 0" in line for line in found)


def test_a_linked_sub_held_by_a_missing_port_fails() -> None:
    shuttle = '  <LinkedSubmarine name="Shuttle" linkedto="{}" />\n</Submarine>'
    assert failures_of(edit(CLEAN_SUB, "</Submarine>", shuttle.format(2))) == []
    assert failures_of(edit(CLEAN_SUB, "</Submarine>", shuttle.format(0))) == []
    assert failures_of(edit(CLEAN_SUB, "</Submarine>", shuttle.format("1, 2"))) == []
    assert failures_of(edit(CLEAN_SUB, "</Submarine>", shuttle.format("1,998"))) == ["bad linkedto ref 998 on LinkedSubmarine 'Shuttle'"]
    assert failures_of(edit(CLEAN_SUB, "</Submarine>", shuttle.format(999))) == ["bad linkedto ref 999 on LinkedSubmarine 'Shuttle'"]
