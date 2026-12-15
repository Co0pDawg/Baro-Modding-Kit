"""Compare two Barotrauma submarine files and report every difference between them.

Entities are matched by content, never by ID alone: the game renumbers IDs when it
loads a sub, closing gaps and keeping their order (`IdRemap.cs:23-40, 100-132`, used
by `MapEntity.LoadAll` at `MapEntity.cs:800`), and saves the new IDs
(`Item.cs:5209`, `Structure.cs:1888`, `Hull.cs:1857`, `Gap.cs:1088`,
`WayPoint.cs:1231`). Matching runs in this order:

1. Every non-wire entity by kind + identifier + position (`rect`, WayPoint `x,y`,
   LinkedSubmarine `pos`); ties go to ID order, then file order. The game keeps ID
   order when it renumbers, but when some of the tied entities were added or removed,
   those with the same settings pair first.
2. Every wire by its identifier and the matched pins at its ends, then the rest by
   identifier + `rect`.
3. Leftovers with the same kind, ID and identifier are the same entity, moved. A
   LinkedSubmarine has no ID, so leftovers pair by name, in file order.

References (`linked`, `contained`, `<link w>`, `disconnectedwires`, WayPoint
`linkedto*`/`ladders`/`gap`, LinkedSubmarine `linkedto`/`originallinkedto`, ballast
flora `claimed` and `ClaimedTarget` `id`) are the ones the engine remaps on load
(`GetOffsetId` callers); `originalmyport` is an ID inside the linked sub. All are
compared through the matched entities, so a renumbered copy shows no change. A
`<LinkedSubmarine>` is compared the same way in its own ID space. Whatever the
sections do not cover still prints a line under "Other differences".
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import circuitbox  # noqa: E402

# Attributes whose value lists entity IDs of the same sub, separated by ',' or ';'.
_REF_ANYWHERE = frozenset({"contained", "disconnectedwires"})
# Child-element references, by element and attribute (`BallastFloraBehavior.cs:456, 533`).
_REF_ON_CHILD = frozenset({("branch", "claimed"), ("claimedtarget", "id")})
_REF_ON_ENTITY = frozenset({"linked", "ladders", "gap", "originallinkedto"})
_WAYPOINT_LINK_RE = re.compile(r"linkedto\d+$")
_LIST_SPLIT_RE = re.compile(r"([,;])")


@dataclass(frozen=True)
class AttrChange:
    """A changed attribute on a matched entity or on the root element."""

    subject: str
    attr: str
    old: str
    new: str


@dataclass(frozen=True)
class CircuitBoxSummary:
    """Summary of one circuit box in the submarine diff."""

    name: str
    position: str
    parts: tuple[str, ...]
    inputs: tuple[tuple[str, str], ...]
    outputs: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ChangeGraph:
    """Structured diff between before and after submarine states."""

    root_attr_changes: tuple[AttrChange, ...] = ()
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    moved: tuple[str, ...] = ()
    attr_changes: tuple[AttrChange, ...] = ()
    added_connections: tuple[tuple[str, str], ...] = ()
    removed_connections: tuple[tuple[str, str], ...] = ()
    added_links: tuple[tuple[str, str], ...] = ()
    removed_links: tuple[tuple[str, str], ...] = ()
    redrawn_wires: tuple[str, ...] = ()
    circuit_boxes: tuple[CircuitBoxSummary, ...] = ()
    other: tuple[str, ...] = ()
    renumbered: int = 0
    reordered: bool = False
    linked_subs: tuple[tuple[str, "ChangeGraph"], ...] = field(default=())

    @property
    def unchanged(self) -> bool:
        """True when nothing differs apart from renumbered IDs."""
        return not (
            self.root_attr_changes
            or self.added
            or self.removed
            or self.moved
            or self.attr_changes
            or self.added_connections
            or self.removed_connections
            or self.added_links
            or self.removed_links
            or self.redrawn_wires
            or self.circuit_boxes
            or self.other
            or any(not sub.unchanged for _, sub in self.linked_subs)
        )

    @property
    def total_renumbered(self) -> int:
        """Renumbered entities here and in every linked sub."""
        return self.renumbered + sum(sub.total_renumbered for _, sub in self.linked_subs)


@dataclass
class _Entity:
    """One top-level child of a sub element."""

    index: int
    elem: ET.Element
    tag: str
    eid: str | None
    identifier: str
    position: str
    is_wire: bool

    @property
    def sort_key(self) -> tuple[int, int]:
        return (int(self.eid) if self.eid and self.eid.isdigit() else 1 << 30, self.index)


def _position(elem: ET.Element) -> str:
    """Return the entity's position text: `rect`, WayPoint `x,y`, or LinkedSubmarine `pos`."""
    if elem.get("rect") is not None:
        return elem.get("rect") or ""
    if elem.get("x") is not None or elem.get("y") is not None:
        return f"{elem.get('x')},{elem.get('y')}"
    return elem.get("pos") or ""


def _xy(position: str) -> str:
    """Return the first two numbers of a position, as integers, joined by a comma."""
    parts = [p for p in position.split(",") if p.strip()]
    try:
        return ",".join(str(int(float(p))) for p in parts[:2])
    except ValueError:
        return position


def _entities(root: ET.Element) -> list[_Entity]:
    """Return every top-level child of `root` as an `_Entity`."""
    out: list[_Entity] = []
    for index, elem in enumerate(root):
        if not isinstance(elem.tag, str):
            continue
        identifier = elem.get("identifier") or ""
        if elem.tag == "LinkedSubmarine":
            identifier = elem.get("name") or ""
        out.append(
            _Entity(
                index=index,
                elem=elem,
                tag=elem.tag,
                eid=elem.get("ID"),
                identifier=identifier,
                position=_position(elem),
                is_wire=elem.tag == "Item" and circuitbox.is_wire_item(elem),
            )
        )
    return out


def _display(ent: _Entity) -> str:
    """Return a readable, ID-free name such as `lamp@100,0` or `Hull@0,408`."""
    if ent.tag == "LinkedSubmarine":
        return f"LinkedSubmarine {ent.identifier!r}"
    return f"{ent.identifier or ent.tag}@{_xy(ent.position)}"


def _wire_ends(entities: list[_Entity]) -> dict[str, list[tuple[str, str]]]:
    """Map wire ID to the `(item ID, pin)` pairs whose `<link w>` names it."""
    ends: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for ent in entities:
        panel = ent.elem.find("ConnectionPanel")
        if panel is None or ent.eid is None:
            continue
        for pin in panel:
            if pin.tag not in ("input", "output"):
                continue
            for link in pin.findall("link"):
                wid = link.get("w")
                if wid is not None:
                    ends[wid].append((ent.eid, pin.get("name") or ""))
    return ends


class _Matcher:
    """Pairs the entities of two sub elements by content."""

    def __init__(self, before: list[_Entity], after: list[_Entity]) -> None:
        self.before = before
        self.after = after
        self.pairs: list[tuple[_Entity, _Entity]] = []
        self.moved: set[int] = set()
        self._left_b = {id(e): e for e in before}
        self._left_a = {id(e): e for e in after}
        self._pair_of_b: dict[str, int] = {}
        self._pair_of_a: dict[str, int] = {}

        def spot(e: _Entity) -> object:
            return None if e.is_wire else (e.tag, e.identifier.lower(), e.position)

        count_b, count_a = Counter(map(spot, before)), Counter(map(spot, after))
        self._match(
            lambda e: None if e.is_wire or count_b[spot(e)] == count_a[spot(e)] else (spot(e), _settings(e))
        )
        self._match(spot)
        ends_b, ends_a = _wire_ends(before), _wire_ends(after)
        self._match(lambda e: self._wire_key(e, ends_b, self._pair_of_b), lambda e: self._wire_key(e, ends_a, self._pair_of_a))
        self._match(lambda e: (e.tag, e.identifier.lower(), e.position) if e.is_wire else None)
        self._match(lambda e: (e.tag, e.identifier.lower(), e.eid) if e.eid else None, moved=True)
        self._match(lambda e: (e.tag, e.identifier) if e.tag == "LinkedSubmarine" else None, moved=True)
        self.removed = sorted(self._left_b.values(), key=lambda e: e.index)
        self.added = sorted(self._left_a.values(), key=lambda e: e.index)

    def _wire_key(
        self, ent: _Entity, ends: dict[str, list[tuple[str, str]]], pair_of: dict[str, int]
    ) -> object:
        if not ent.is_wire or ent.eid is None:
            return None
        pins = ends.get(ent.eid, [])
        if not pins or any(item_id not in pair_of for item_id, _ in pins):
            return None
        return (ent.identifier.lower(), tuple(sorted((pair_of[i], p) for i, p in pins)))

    def _match(self, key_b, key_a=None, moved: bool = False) -> None:  # type: ignore[no-untyped-def]
        key_a = key_a or key_b
        groups_b: dict[object, list[_Entity]] = defaultdict(list)
        for ent in self._left_b.values():
            k = key_b(ent)
            if k is not None:
                groups_b[k].append(ent)
        groups_a: dict[object, list[_Entity]] = defaultdict(list)
        for ent in self._left_a.values():
            k = key_a(ent)
            if k is not None:
                groups_a[k].append(ent)
        for k, bs in groups_b.items():
            as_ = groups_a.get(k)
            if not as_:
                continue
            for b, a in zip(sorted(bs, key=lambda e: e.sort_key), sorted(as_, key=lambda e: e.sort_key)):
                n = len(self.pairs)
                self.pairs.append((b, a))
                if moved:
                    self.moved.add(n)
                del self._left_b[id(b)]
                del self._left_a[id(a)]
                if b.eid is not None:
                    self._pair_of_b[b.eid] = n
                if a.eid is not None:
                    self._pair_of_a[a.eid] = n

    def tokens(self) -> tuple[dict[str, str], dict[str, str], list[str]]:
        """Return `(before ID -> label, after ID -> label, pair labels)`; labels are ID-free."""
        names: list[str] = []
        seen: dict[str, int] = defaultdict(int)
        for _, a in self.pairs:
            base = _display(a)
            seen[base] += 1
            names.append(base if seen[base] == 1 else f"{base} ({seen[base]})")
        tok_b = {eid: names[n] for eid, n in self._pair_of_b.items()}
        tok_a = {eid: names[n] for eid, n in self._pair_of_a.items()}
        for ent in self.removed:
            if ent.eid is not None:
                tok_b[ent.eid] = f"{_display(ent)} (removed #{ent.eid})"
        for ent in self.added:
            if ent.eid is not None:
                tok_a[ent.eid] = f"{_display(ent)} (added #{ent.eid})"
        return tok_b, tok_a, names


def _translate(value: str, tokens: dict[str, str]) -> str:
    """Replace every entity ID in a `,`/`;` separated list with its label."""
    out: list[str] = []
    for part in _LIST_SPLIT_RE.split(value):
        p = part.strip()
        if p.isdigit() and p != "0":
            out.append(tokens.get(p, f"#{p} (missing)"))
        else:
            out.append(part)
    return "".join(out)


def _is_child_ref(tag: str, attr: str) -> bool:
    """Return True if a child element's attribute holds entity IDs."""
    return attr.lower() in _REF_ANYWHERE or (tag.lower(), attr.lower()) in _REF_ON_CHILD


def _settings(ent: _Entity) -> tuple[object, ...]:
    """Return the entity's values without any IDs, to tell duplicates at one spot apart."""
    own = sorted(
        (k, v)
        for k, v in ent.elem.attrib.items()
        if k != "ID" and k.lower() != "originalmyport" and not _is_entity_ref(ent.tag, k)
    )
    if ent.tag == "LinkedSubmarine":
        return tuple(own)
    children = [
        (c.tag, tuple(sorted((k, v) for k, v in c.attrib.items() if not _is_child_ref(c.tag, k))))
        for c in ent.elem.iter()
        if c is not ent.elem and isinstance(c.tag, str) and c.tag != "link"
    ]
    return (tuple(own), tuple(children))


def _label_docking_port(before: ET.Element, after: ET.Element) -> None:
    """Replace a matched linked sub's `originalmyport` IDs with labels, in place.

    The value is an entity ID in the linked sub's own ID space (`LinkedSubmarine.cs:235, 365`).
    """
    tok_b, tok_a, _ = _Matcher(_entities(before), _entities(after)).tokens()
    for elem, tokens in ((before, tok_b), (after, tok_a)):
        port = elem.get("originalmyport")
        if port is not None:
            elem.set("originalmyport", _translate(port, tokens))


def _is_entity_ref(tag: str, attr: str) -> bool:
    """Return True if a top-level entity attribute holds entity IDs."""
    low = attr.lower()
    if low in _REF_ON_ENTITY:
        return True
    if tag == "WayPoint" and _WAYPOINT_LINK_RE.match(low):
        return True
    return tag == "LinkedSubmarine" and low == "linkedto"


def _flat_attrs(ent: _Entity, tokens: dict[str, str]) -> dict[str, str]:
    """Flatten an entity's attributes and its children's into `{path: value}`.

    IDs are replaced by labels; `<link>` elements under pins are left to the
    connection sections; a LinkedSubmarine's children are compared separately.
    """
    attrs: dict[str, str] = {}
    for k, v in ent.elem.attrib.items():
        if k == "ID":
            continue
        attrs[k] = _translate(v, tokens) if _is_entity_ref(ent.tag, k) else v
    if ent.tag == "LinkedSubmarine":
        return attrs

    def walk(elem: ET.Element, prefix: str) -> None:
        counts: dict[str, int] = defaultdict(int)
        for child in elem:
            if not isinstance(child.tag, str) or child.tag == "link":
                continue
            name = child.get("name")
            if name is not None and child.tag in ("input", "output"):
                label = f"{child.tag}[{name}]"
            else:
                n = counts[child.tag]
                counts[child.tag] += 1
                label = child.tag if n == 0 else f"{child.tag}[{n}]"
            path = f"{prefix}{label}"
            for k, v in child.attrib.items():
                attrs[f"{path}.{k}"] = _translate(v, tokens) if _is_child_ref(child.tag, k) else v
            walk(child, path + "/")

    walk(ent.elem, "")
    return attrs


def _skeleton(elem: ET.Element, top: bool) -> object:
    """Return the element tree without attributes or `<link>`s: tags, order and text only.

    Attributes are compared by `_flat_attrs` and links by the connection sections;
    a LinkedSubmarine's children are compared on their own.
    """
    if top and elem.tag == "LinkedSubmarine":
        return elem.tag
    kids = tuple(_skeleton(c, False) for c in elem if isinstance(c.tag, str) and c.tag != "link")
    return (elem.tag, (elem.text or "").strip(), kids)


def _link_label(link: ET.Element, tokens: dict[str, str]) -> str:
    """Return a `<link>` as its wire label."""
    return _translate(link.get("w") or "", tokens)


def _pin_links(elem: ET.Element, tokens: dict[str, str]) -> list[tuple[str, str, tuple[str, ...]]]:
    """Return each pin's wires as labels: `[(kind, pin, sorted wire labels)]`."""
    panel = elem.find("ConnectionPanel")
    if panel is None:
        return []
    return [
        (pin.tag, pin.get("name") or "", tuple(sorted(_link_label(l, tokens) for l in pin.findall("link"))))
        for pin in panel
        if pin.tag in ("input", "output")
    ]


def _end_changes(
    before: ET.Element, after: ET.Element, tok_b: dict[str, str], tok_a: dict[str, str]
) -> tuple[bool, bool]:
    """Compare the end index `i` of the wires both versions have on the same pin.

    Returns:
        `(swapped, rewritten)`: a wire joins by its other end; a wire has the index in
        only one version. Older files leave it out, and the game then takes the wire's
        first free end (`Connection.cs:203-211, 431`).
    """

    def ends(elem: ET.Element, tokens: dict[str, str]) -> dict[tuple[str, str, str], str | None]:
        return {
            (pin.tag, pin.get("name") or "", _link_label(link, tokens)): link.get("i")
            for pin in elem.findall("ConnectionPanel/*")
            for link in pin.findall("link")
        }

    ends_b, ends_a = ends(before, tok_b), ends(after, tok_a)
    changed = [(ends_b[k], ends_a[k]) for k in ends_b.keys() & ends_a.keys() if ends_b[k] != ends_a[k]]
    return any(None not in c for c in changed), any(None in c for c in changed)


def _where(ent: _Entity, label: str) -> str:
    """Return `Tag label #ID`; a linked sub has no ID, and its label already names the tag."""
    return label if ent.eid is None else f"{ent.tag} {label} #{ent.eid}"


def _canonical(elem: ET.Element, tokens: dict[str, str], top: bool = True) -> object:
    """Return the whole element, IDs replaced by labels, for the final safety check."""
    attrs: list[tuple[str, str]] = []
    for k, v in elem.attrib.items():
        if top and k == "ID":
            continue
        is_ref = _is_entity_ref(elem.tag, k) if top else (_is_child_ref(elem.tag, k) or (elem.tag == "link" and k == "w"))
        attrs.append((k, _translate(v, tokens) if is_ref else v))
    kids: tuple[object, ...] = ()
    if not (top and elem.tag == "LinkedSubmarine"):
        # The game saves a pin's links in wire ID order (`Connection.cs:447-456`), so
        # renumbering can reorder them.
        kids = tuple(_canonical(c, tokens, False) for c in elem if isinstance(c.tag, str) and c.tag != "link")
        kids += tuple(sorted((repr(_canonical(c, tokens, False)) for c in elem if c.tag == "link")))
    return (elem.tag, tuple(sorted(attrs)), (elem.text or "").strip(), kids)


def _box_position(rect: str) -> str:
    """Return `"x,y"` position string from a box `rect` attribute."""
    if not rect:
        return ""
    parts = [int(float(v)) for v in rect.split(",")]
    return f"{parts[0]},{parts[1]}"


def _box_summaries(root: ET.Element) -> tuple[CircuitBoxSummary, ...]:
    """Summarise every circuit box of one sub element."""
    all_by_id = {e.get("ID"): e for e in root if e.get("ID") is not None}
    summaries: list[CircuitBoxSummary] = []
    for box in circuitbox.parse_circuit_boxes(root):
        parts = tuple(
            sorted(
                circuitbox.item_key(all_by_id[str(cid)])
                for cid in box.contained_comp_ids
                if str(cid) in all_by_id
            )
        )
        in_map = dict(box.input_labels)
        out_map = dict(box.output_labels)
        in_pins = sorted({w.from_name for w in box.wires if w.from_target == ""})
        out_pins = sorted({w.to_name for w in box.wires if w.to_target == ""})
        summaries.append(
            CircuitBoxSummary(
                name=box.name,
                position=_box_position(box.rect),
                parts=parts,
                inputs=tuple((p, in_map.get(p, "")) for p in in_pins),
                outputs=tuple((p, out_map.get(p, "")) for p in out_pins),
            )
        )
    return tuple(sorted(summaries, key=lambda b: (b.name, b.position)))


def _connections(root: ET.Element, tokens: dict[str, str]) -> set[tuple[str, str]]:
    """Return the flattened connections (through circuit boxes) as label pairs."""
    flat = circuitbox.flatten_graph(root)
    out: set[tuple[str, str]] = set()
    for (id_a, pin_a), (id_b, pin_b) in flat.undirected_edges:
        a = f"{tokens.get(str(id_a), f'#{id_a}')}.{pin_a}"
        b = f"{tokens.get(str(id_b), f'#{id_b}')}.{pin_b}"
        out.add((a, b) if a <= b else (b, a))
    return out


def _links(entities: list[_Entity], tokens: dict[str, str]) -> set[tuple[str, str]]:
    """Return `linked` edges as label pairs."""
    out: set[tuple[str, str]] = set()
    for ent in entities:
        if ent.eid is None:
            continue
        for ref in (ent.elem.get("linked") or "").split(","):
            if ref.strip():
                out.add((tokens.get(ent.eid, f"#{ent.eid}"), _translate(ref.strip(), tokens)))
    return out


def _compare(before_root: ET.Element, after_root: ET.Element, with_root_attrs: bool) -> ChangeGraph:
    """Compare two sub elements (a `<Submarine>` or a `<LinkedSubmarine>`)."""
    before, after = _entities(before_root), _entities(after_root)
    matcher = _Matcher(before, after)
    tok_b, tok_a, names = matcher.tokens()

    root_changes: list[AttrChange] = []
    if with_root_attrs:
        for k in sorted(set(before_root.attrib) | set(after_root.attrib)):
            old, new = before_root.get(k, ""), after_root.get(k, "")
            if old != new:
                root_changes.append(AttrChange(subject=before_root.tag, attr=k, old=old, new=new))

    moved_lines: list[str] = []
    moved_subjects: set[str] = set()
    attr_changes: list[AttrChange] = []
    redrawn: list[str] = []
    linked_subs: list[tuple[str, ChangeGraph]] = []
    renumbered = 0
    pending_other: list[tuple[str, _Entity, _Entity]] = []

    for n, (b, a) in enumerate(matcher.pairs):
        label = names[n]
        if a.tag == "LinkedSubmarine":
            _label_docking_port(b.elem, a.elem)
        if b.eid != a.eid:
            renumbered += 1
        skip: set[str] = {"linked"}
        if n in matcher.moved and b.position != a.position:
            moved_subjects.add(f"{a.tag} {label}")
            moved_lines.append(f"{_where(a, label)}: position {b.position!r} -> {a.position!r}")
            skip |= {"rect", "x", "y", "pos"}
        if a.is_wire:
            wb, wa = b.elem.find("Wire"), a.elem.find("Wire")
            nodes_b = wb.get("nodes") if wb is not None else None
            nodes_a = wa.get("nodes") if wa is not None else None
            if nodes_b != nodes_a or b.position != a.position:
                redrawn.append(f"#{a.eid}")
            skip |= {"rect", "Wire.nodes"}
        fb, fa = _flat_attrs(b, tok_b), _flat_attrs(a, tok_a)
        for k in sorted(set(fb) | set(fa)):
            if k in skip:
                continue
            old, new = fb.get(k, ""), fa.get(k, "")
            if old != new:
                attr_changes.append(AttrChange(subject=f"{a.tag} {label}", attr=k, old=old, new=new))
        if a.tag == "LinkedSubmarine":
            nested = _compare(b.elem, a.elem, with_root_attrs=False)
            linked_subs.append((label, nested))
        pending_other.append((label, b, a))

    conn_b, conn_a = _connections(before_root, tok_b), _connections(after_root, tok_a)
    links_b, links_a = _links(before, tok_b), _links(after, tok_a)
    in_connections = {end.rsplit(".", 1)[0] for pair in conn_b ^ conn_a for end in pair}

    # Catch-all: whatever the sections above cannot show still prints a line.
    other: list[str] = []
    end_rewrites = 0
    shown = {c.subject for c in attr_changes} | moved_subjects
    linked_labels = {end for pair in links_b ^ links_a for end in pair}
    for label, b, a in pending_other:
        before_other = len(other)
        if _skeleton(b.elem, True) != _skeleton(a.elem, True):
            other.append(f"{_where(a, label)}: child elements added, removed or reordered")
        if label not in in_connections and _pin_links(b.elem, tok_b) != _pin_links(a.elem, tok_a):
            other.append(f"{_where(a, label)}: wire links changed")
        swapped, rewritten = _end_changes(b.elem, a.elem, tok_b, tok_a)
        end_rewrites += rewritten
        if swapped:
            other.append(f"{_where(a, label)}: wire ends swapped (link end index changed)")
        if (
            len(other) == before_other
            and not rewritten
            and f"{a.tag} {label}" not in shown
            and f"#{a.eid}" not in redrawn
            and label not in in_connections
            and label not in linked_labels
            and _canonical(b.elem, tok_b) != _canonical(a.elem, tok_a)
        ):
            other.append(f"{_where(a, label)}: differs in a way the sections above do not show")

    if end_rewrites:
        other.append(f"{end_rewrites} item(s): wire end index added or removed (older files leave it out)")

    boxes_b = set(_box_summaries(before_root))
    added_boxes = tuple(b for b in _box_summaries(after_root) if b not in boxes_b)

    cg = ChangeGraph(
        root_attr_changes=tuple(root_changes),
        added=tuple(f"{e.tag} {_display(e)} #{e.eid}" for e in matcher.added),
        removed=tuple(f"{e.tag} {_display(e)} #{e.eid}" for e in matcher.removed),
        moved=tuple(sorted(moved_lines)),
        attr_changes=tuple(sorted(attr_changes, key=lambda c: (c.subject, c.attr))),
        added_connections=tuple(sorted(conn_a - conn_b)),
        removed_connections=tuple(sorted(conn_b - conn_a)),
        added_links=tuple(sorted(links_a - links_b)),
        removed_links=tuple(sorted(links_b - links_a)),
        redrawn_wires=tuple(sorted(redrawn, key=lambda s: int(s[1:]) if s[1:].isdigit() else 0)),
        circuit_boxes=added_boxes,
        other=tuple(sorted(other)),
        renumbered=renumbered,
        linked_subs=tuple(linked_subs),
    )
    if cg.unchanged:
        # Safety net: compare the whole XML, IDs mapped to labels, so a difference
        # no section above covers still prints a line.
        canon_b = [repr(_canonical(e.elem, tok_b)) for e in before]
        canon_a = [repr(_canonical(e.elem, tok_a)) for e in after]
        if sorted(canon_b) != sorted(canon_a):
            cg = replace(cg, other=("the XML differs in a way the sections above do not show",))
        elif canon_b != canon_a:
            cg = replace(cg, reordered=True)
    return cg


def compute_changegraph(before_xml: str, after_xml: str) -> ChangeGraph:
    """Compute every difference between two submarine XML texts.

    Args:
        before_xml: Baseline submarine XML text.
        after_xml: Modified submarine XML text.

    Returns:
        `ChangeGraph` describing every structural and attribute delta.
    """
    before_root = ET.fromstring(before_xml.lstrip("\ufeff"))
    after_root = ET.fromstring(after_xml.lstrip("\ufeff"))
    return _compare(before_root, after_root, with_root_attrs=True)


def _section_lines(cg: ChangeGraph) -> list[str]:
    """Return the non-empty sections of one change graph."""
    lines: list[str] = []

    def section(title: str, rows: list[str]) -> None:
        if rows:
            lines.append(f"== {title} ==")
            lines.extend(rows)

    section("Submarine attributes changed", [f"  ~ {c.subject}.{c.attr}: {c.old!r} -> {c.new!r}" for c in cg.root_attr_changes])
    section("Entities added", [f"  + {x}" for x in cg.added])
    section("Entities removed", [f"  - {x}" for x in cg.removed])
    section("Entities moved", [f"  > {x}" for x in cg.moved])
    section("Attributes changed", [f"  ~ {c.subject} {c.attr}: {c.old!r} -> {c.new!r}" for c in cg.attr_changes])
    section("Connections removed", [f"  - {a} <-> {b}" for a, b in cg.removed_connections])
    section("Connections added", [f"  + {a} <-> {b}" for a, b in cg.added_connections])
    section("Linked entities removed", [f"  - {s} -> {d}" for s, d in cg.removed_links])
    section("Linked entities added", [f"  + {s} -> {d}" for s, d in cg.added_links])
    if cg.redrawn_wires:
        section(
            "Redrawn wires",
            [f"  redrawn wires: {len(cg.redrawn_wires)}: {', '.join(cg.redrawn_wires)}"],
        )
    rows: list[str] = []
    for box in cg.circuit_boxes:
        rows.append(f"  * {box.name} @{box.position} ({len(box.parts)} parts)")
        rows.append(f"    parts: {', '.join(box.parts)}")
        in_desc = ", ".join(f"{p}={lbl!r}" if lbl else p for p, lbl in box.inputs)
        out_desc = ", ".join(f"{p}={lbl!r}" if lbl else p for p, lbl in box.outputs)
        rows.append(f"    inputs ({len(box.inputs)}): {in_desc}")
        rows.append(f"    outputs ({len(box.outputs)}): {out_desc}")
    section("Circuit boxes added or changed", rows)
    section("Other differences", [f"  ? {x}" for x in cg.other])
    for name, sub in cg.linked_subs:
        if not sub.unchanged:
            lines.append(f"== {name}: inside ==")
            lines.extend("  " + line for line in _section_lines(sub))
    return lines


def _any_reordered(cg: ChangeGraph) -> bool:
    return cg.reordered or any(_any_reordered(sub) for _, sub in cg.linked_subs)


def format_changegraph(cg: ChangeGraph) -> str:
    """Render a `ChangeGraph` as deterministic human-readable text.

    Only sections with changes are printed. An unchanged pair says so in words,
    and renumbered IDs are noted either way.

    Args:
        cg: Computed `ChangeGraph`.

    Returns:
        Formatted multi-line string.
    """
    lines: list[str] = []
    if cg.total_renumbered:
        lines.append(
            f"Note: IDs were renumbered on {cg.total_renumbered} entities; "
            "entities are matched by content, so that alone is not a change."
        )
    if _any_reordered(cg):
        lines.append("Note: the entities are listed in a different order in the file.")
    if cg.unchanged:
        lines.append("No differences: the two subs are the same" + (" apart from their IDs." if cg.total_renumbered else "."))
        return "\n".join(lines)
    lines.extend(_section_lines(cg))
    return "\n".join(lines)
