"""Text-level XML inspection and targeted editing helpers for Barotrauma subs.

All edits operate directly on source text spans so untouched XML lines,
attribute order, and line endings remain byte-for-byte identical.
ElementTree is used read-only for parsing attributes and connection graphs.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re
import xml.etree.ElementTree as ET

_ITEM_OPEN_RE = re.compile(r'^  <Item\b(?:[^>"\']*|"[^"]*"|\'[^\']*\')*>', re.M)
_CLOSE_ITEM = "  </Item>"


class XmlEditError(Exception):
    """Raised when a text-level XML match or edit precondition fails."""


@dataclass(frozen=True)
class ItemBlock:
    """A single top-level `<Item>` block in the submarine XML text."""

    start: int
    end: int
    text: str
    elem: ET.Element

    @property
    def item_id(self) -> int:
        """Return the integer ID of this item."""
        raw = self.elem.get("ID")
        if raw is None:
            raise XmlEditError("Item block missing ID attribute")
        return int(raw)

    @property
    def identifier(self) -> str:
        """Return the item identifier attribute."""
        return self.elem.get("identifier") or ""

    @property
    def rect(self) -> tuple[int, int, int, int]:
        """Return the parsed `(x, y, w, h)` integer rectangle."""
        raw = self.elem.get("rect")
        if raw is None:
            raise XmlEditError(f"Item {self.identifier} missing rect attribute")
        parts = [int(float(v)) for v in raw.split(",")]
        if len(parts) != 4:
            raise XmlEditError(f"Item {self.identifier} has malformed rect={raw!r}")
        return (parts[0], parts[1], parts[2], parts[3])

    @property
    def xy(self) -> tuple[int, int]:
        """Return the `(x, y)` origin from the item's `rect`."""
        x, y, _, _ = self.rect
        return (x, y)

    @property
    def center(self) -> tuple[float, float]:
        """Return the visual centre `(cx, cy)` in Barotrauma coordinates."""
        x, y, w, h = self.rect
        return (x + w / 2.0, y - h / 2.0)


def iter_item_blocks(text: str) -> list[ItemBlock]:
    """Locate every top-level `<Item>` block with exact character spans.

    Args:
        text: Submarine XML text.

    Returns:
        List of `ItemBlock` objects in document order.

    Raises:
        XmlEditError: If an `<Item>` tag is unclosed or malformed.
    """
    blocks: list[ItemBlock] = []
    pos = 0
    while True:
        match = _ITEM_OPEN_RE.search(text, pos)
        if match is None:
            break
        if match.group(0).endswith("/>"):
            end = match.end()
        else:
            close_idx = text.find(_CLOSE_ITEM, match.end())
            if close_idx == -1:
                raise XmlEditError(
                    f"Unclosed <Item> starting at offset {match.start()}"
                )
            end = close_idx + len(_CLOSE_ITEM)
        block_text = text[match.start() : end]
        try:
            elem = ET.fromstring(block_text)
        except ET.ParseError as err:
            raise XmlEditError(
                f"Malformed <Item> at offset {match.start()}: {err}"
            ) from err
        blocks.append(
            ItemBlock(start=match.start(), end=end, text=block_text, elem=elem)
        )
        pos = end
    return blocks


def build_wire_index(
    blocks: Sequence[ItemBlock],
) -> tuple[dict[int, ItemBlock], dict[int, list[tuple[ItemBlock, str, str]]]]:
    """Build read-only lookup maps for wires and pin endpoints.

    Args:
        blocks: Sequence of all `ItemBlock` objects in the sub.

    Returns:
        Tuple of `(wires_by_id, wire_endpoints)` where `wire_endpoints[wire_id]`
        lists `(item_block, pin_name, pin_tag)` tuples.
    """
    wires_by_id: dict[int, ItemBlock] = {}
    wire_endpoints: dict[int, list[tuple[ItemBlock, str, str]]] = {}
    for block in blocks:
        if block.elem.find("Wire") is not None:
            wires_by_id[block.item_id] = block
        cp = block.elem.find("ConnectionPanel")
        if cp is None:
            continue
        for pin in cp:
            if pin.tag not in ("input", "output"):
                continue
            pin_name = pin.get("name") or ""
            for link in pin.findall("link"):
                raw_w = link.get("w")
                if raw_w is None:
                    continue
                wire_endpoints.setdefault(int(raw_w), []).append(
                    (block, pin_name, pin.tag)
                )
    return wires_by_id, wire_endpoints


def set_attr_in_tag(
    block_text: str,
    tag_name: str,
    attr_name: str,
    new_value: str,
    *,
    expected_old: str | None = None,
) -> str:
    """Replace an attribute value inside the first matching `<tag_name ...>` tag.

    Args:
        block_text: XML text containing the tag.
        tag_name: Exact XML element tag name (e.g. `"Item"`, `"XorComponent"`).
        attr_name: Exact attribute name to modify.
        new_value: Replacement attribute value (already XML-escaped if needed).
        expected_old: If given, require the existing value to equal this string.

    Returns:
        Updated XML text with only that attribute changed.

    Raises:
        XmlEditError: If the tag or attribute is missing, ambiguous, or does not
            match `expected_old`.
    """
    tag_re = re.compile(rf"<{re.escape(tag_name)}\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>")
    tag_matches = list(tag_re.finditer(block_text))
    if len(tag_matches) != 1:
        raise XmlEditError(f"Expected 1 <{tag_name}> tag, found {len(tag_matches)}")
    tag_match = tag_matches[0]
    tag_str = tag_match.group(0)

    attr_re = re.compile(rf'(\s{re.escape(attr_name)}=")([^"]*)(")')
    attr_matches = list(attr_re.finditer(tag_str))
    if len(attr_matches) != 1:
        raise XmlEditError(
            f"Expected 1 {attr_name} attribute on <{tag_name}>, found {len(attr_matches)}"
        )
    attr_match = attr_matches[0]
    old_value = attr_match.group(2)
    if expected_old is not None and old_value != expected_old:
        raise XmlEditError(
            f"Attribute {tag_name}.{attr_name} expected {expected_old!r}, found {old_value!r}"
        )
    new_tag = tag_str[: attr_match.start(2)] + new_value + tag_str[attr_match.end(2) :]
    return block_text[: tag_match.start()] + new_tag + block_text[tag_match.end() :]


def format_nodes(nodes: Sequence[tuple[float, float]]) -> str:
    """Format wire coordinate pairs into Barotrauma's semicolon-separated `nodes`.

    Args:
        nodes: Sequence of `(x, y)` points (two or more).

    Returns:
        Semicolon-separated coordinate string.
    """
    parts: list[str] = []
    for x, y in nodes:
        for coord in (x, y):
            if float(coord).is_integer():
                parts.append(str(int(coord)))
            else:
                parts.append(f"{coord:g}")
    return ";".join(parts)


def set_wire_nodes(block_text: str, nodes: Sequence[tuple[float, float]]) -> str:
    """Update the `nodes` attribute on an existing wire `<Item>` block.

    Args:
        block_text: Existing wire `<Item>` XML text.
        nodes: New sequence of `(x, y)` points.

    Returns:
        Updated wire XML text.
    """
    return set_attr_in_tag(block_text, "Wire", "nodes", format_nodes(nodes))


def apply_replacements(
    text: str,
    replacements: Sequence[tuple[int, int, str]],
) -> str:
    """Apply non-overlapping `(start, end, new_text)` span replacements.

    Args:
        text: Original XML text.
        replacements: Sequence of `(start, end, replacement)` tuples.

    Returns:
        Text with all replacements applied.

    Raises:
        XmlEditError: If any two spans overlap.
    """
    ordered = sorted(replacements, key=lambda item: item[0])
    for idx in range(1, len(ordered)):
        if ordered[idx][0] < ordered[idx - 1][1]:
            raise XmlEditError(
                f"Overlapping replacement spans: {ordered[idx - 1][:2]} and {ordered[idx][:2]}"
            )
    result = text
    for start, end, repl in reversed(ordered):
        result = result[:start] + repl + result[end:]
    return result
