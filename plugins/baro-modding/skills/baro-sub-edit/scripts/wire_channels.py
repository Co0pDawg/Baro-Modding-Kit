"""Find long diagonal wires and redraw them as right-angle paths along wire channels.

A wire is selected by geometry, never by ID: both ends linked and one straight
segment of `MIN_DIAGONAL_PX` or more that is neither horizontal nor vertical.
The channels are the long horizontal and vertical segments of every other wire
of the main sub. Only the `nodes` of a selected wire change; its first and last
node keep their exact text, since node 0 sits at connection 0
(`Wire.cs:722-752`). A `<LinkedSubmarine>` is never read or changed.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
import heapq
from pathlib import Path
import sys

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from xmltext import (  # noqa: E402
    ItemBlock,
    XmlEditError,
    apply_replacements,
    build_wire_index,
    format_nodes,
    iter_item_blocks,
    set_wire_nodes,
)

Point = tuple[float, float]
# A horizontal channel is `(y, x_min, x_max)`, a vertical one `(x, y_min, y_max)`.
Channel = tuple[float, float, float]

MIN_DIAGONAL_PX = 100.0
AXIS_TOLERANCE_PX = 12.0
CHANNEL_MIN_PX = 80.0
SHORT_WIRE_PX = 300.0
OFF_CHANNEL_COST = 6.0
POINT_COST = 1.0
STUB_REACH_PX = 700.0
END_STUB_REACH_PX = 900.0
_LINKED_SUB_TAG = "\n  <LinkedSubmarine"


def wire_points(block: ItemBlock) -> list[Point] | None:
    """Return a wire item's `nodes` as points, or `None` when it has none.

    Args:
        block: An `<Item>` block.

    Returns:
        The `(x, y)` points in node order, or `None` for a non-wire or a wire
        saved without `nodes`.

    Raises:
        XmlEditError: If `nodes` holds an odd number of values.
    """
    wire = block.elem.find("Wire")
    raw = wire.get("nodes") if wire is not None else None
    if not raw:
        return None
    values = [float(tok) for tok in raw.split(";") if tok]
    if len(values) % 2:
        raise XmlEditError(f"Wire #{block.item_id} has malformed nodes {raw!r}")
    return list(zip(values[::2], values[1::2], strict=True))


def is_long_diagonal(points: Sequence[Point]) -> bool:
    """Return whether a path has a long straight segment off both axes.

    Args:
        points: Wire points in node order.

    Returns:
        True when one segment is at least `MIN_DIAGONAL_PX` long and both its
        |dx| and |dy| exceed `AXIS_TOLERANCE_PX`.
    """
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        if (
            dx > AXIS_TOLERANCE_PX
            and dy > AXIS_TOLERANCE_PX
            and (dx * dx + dy * dy) ** 0.5 >= MIN_DIAGONAL_PX
        ):
            return True
    return False


def main_sub_blocks(text: str) -> list[ItemBlock]:
    """Return the `<Item>` blocks of the main sub, before any `<LinkedSubmarine>`."""
    limit = text.find(_LINKED_SUB_TAG)
    blocks = iter_item_blocks(text)
    if limit == -1:
        return blocks
    return [block for block in blocks if block.end <= limit]


def select_wires(blocks: Sequence[ItemBlock]) -> list[ItemBlock]:
    """Return the wires with two linked ends and a long diagonal segment.

    Args:
        blocks: The main sub's `<Item>` blocks.

    Returns:
        The selected wire blocks in document order.
    """
    wires_by_id, wire_ends = build_wire_index(blocks)
    selected: list[ItemBlock] = []
    for block in blocks:
        if block.item_id not in wires_by_id:
            continue
        points = wire_points(block)
        if points is None or len(wire_ends.get(block.item_id, [])) != 2:
            continue
        if is_long_diagonal(points):
            selected.append(block)
    return selected


def channels(
    blocks: Sequence[ItemBlock], skip: Collection[int]
) -> tuple[list[Channel], list[Channel]]:
    """Collect the wire channels: long axis-aligned segments of the other wires.

    Args:
        blocks: The main sub's `<Item>` blocks.
        skip: Item IDs of the wires being rerouted.

    Returns:
        Sorted, de-duplicated `(horizontal, vertical)` channel lists.
    """
    horizontal: set[Channel] = set()
    vertical: set[Channel] = set()
    for block in blocks:
        if block.item_id in skip:
            continue
        points = wire_points(block)
        if points is None:
            continue
        for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
            if y0 == y1 and abs(x1 - x0) >= CHANNEL_MIN_PX:
                horizontal.add((y0, min(x0, x1), max(x0, x1)))
            if x0 == x1 and abs(y1 - y0) >= CHANNEL_MIN_PX:
                vertical.add((x0, min(y0, y1), max(y0, y1)))
    return sorted(horizontal), sorted(vertical)


def _manhattan(p: Point, q: Point) -> float:
    """Return the |dx| + |dy| distance between two points."""
    return abs(p[0] - q[0]) + abs(p[1] - q[1])


def _graph(
    horizontal: Sequence[Channel], vertical: Sequence[Channel], a: Point, b: Point
) -> dict[Point, list[tuple[Point, float]]]:
    """Build the routing graph: channel edges plus off-channel stubs."""
    hs, vs = sorted(horizontal), sorted(vertical)
    pts: set[Point] = {a, b}
    for y, x0, x1 in hs:
        pts |= {(x0, y), (x1, y)}
    for x, y0, y1 in vs:
        pts |= {(x, y0), (x, y1)}
    for y, x0, x1 in hs:
        for x, y0, y1 in vs:
            if x0 <= x <= x1 and y0 <= y <= y1:
                pts.add((x, y))

    stubs: list[tuple[Point, Point]] = []
    for p in sorted(pts):
        for y, x0, x1 in hs:
            if x0 <= p[0] <= x1 and 0 < abs(p[1] - y) <= STUB_REACH_PX:
                stubs.append((p, (p[0], y)))
        for x, y0, y1 in vs:
            if y0 <= p[1] <= y1 and 0 < abs(p[0] - x) <= STUB_REACH_PX:
                stubs.append((p, (x, p[1])))
    pts |= {q for _, q in stubs}

    adj: dict[Point, list[tuple[Point, float]]] = {p: [] for p in sorted(pts)}

    def add(p: Point, q: Point, cost: float) -> None:
        if p == q:
            return
        adj.setdefault(p, []).append((q, cost))
        adj.setdefault(q, []).append((p, cost))

    ordered = sorted(pts)
    for y, x0, x1 in hs:
        row = [p for p in ordered if p[1] == y and x0 <= p[0] <= x1]
        for p, q in zip(row, row[1:], strict=False):
            add(p, q, q[0] - p[0])
    for x, y0, y1 in vs:
        col = sorted(
            (p for p in ordered if p[0] == x and y0 <= p[1] <= y1),
            key=lambda p: (p[1], p[0]),
        )
        for p, q in zip(col, col[1:], strict=False):
            add(p, q, q[1] - p[1])
    for p, q in stubs:
        add(p, q, OFF_CHANNEL_COST * _manhattan(p, q))

    # Off-channel L-shaped stubs from each end to nearby channel points.
    base = [p for p in ordered if p not in (a, b)]
    for end in (a, b):
        for p in base:
            if _manhattan(p, end) > END_STUB_REACH_PX:
                continue
            for corner in ((p[0], end[1]), (end[0], p[1])):
                add(end, corner, OFF_CHANNEL_COST * _manhattan(end, corner))
                add(corner, p, OFF_CHANNEL_COST * _manhattan(corner, p))
    for p in adj:
        adj[p].sort()
    return adj


def route(
    horizontal: Sequence[Channel], vertical: Sequence[Channel], a: Point, b: Point
) -> list[Point]:
    """Return the cheapest right-angle path from `a` to `b` along the channels.

    A step along a channel costs its length, a step off a channel
    `OFF_CHANNEL_COST` times its length, and every point `POINT_COST`. Equal
    costs go to the smaller predecessor point, so the result never depends on
    the order of the channel lists.

    Args:
        horizontal: Horizontal channels `(y, x_min, x_max)`.
        vertical: Vertical channels `(x, y_min, y_max)`.
        a: Start point (node 0).
        b: End point (last node).

    Returns:
        The simplified path from `a` to `b`.

    Raises:
        XmlEditError: If `b` cannot be reached from `a`.
    """
    adj = _graph(horizontal, vertical, a, b)
    dist: dict[Point, float] = {a: 0.0}
    prev: dict[Point, Point] = {}
    heap: list[tuple[float, Point]] = [(0.0, a)]
    done: set[Point] = set()
    while heap:
        d, p = heapq.heappop(heap)
        if p in done:
            continue
        done.add(p)
        if p == b:
            break
        for q, cost in adj.get(p, []):
            if q in done:
                continue
            nd = d + cost + POINT_COST
            old = dist.get(q)
            if old is None or nd < old or (nd == old and p < prev[q]):
                dist[q] = nd
                prev[q] = p
                heapq.heappush(heap, (nd, q))
    if b not in done:
        raise XmlEditError(f"No channel path from {a} to {b}")
    path = [b]
    while path[-1] != a:
        path.append(prev[path[-1]])
    path.reverse()
    return simplify(path)


def simplify(path: Sequence[Point]) -> list[Point]:
    """Drop repeated points and middle points in line with both neighbours.

    Args:
        path: Points in order.

    Returns:
        The path with every kept middle point a corner.
    """
    out: list[Point] = []
    for p in path:
        if out and out[-1] == p:
            continue
        while len(out) >= 2 and (
            out[-2][0] == out[-1][0] == p[0] or out[-2][1] == out[-1][1] == p[1]
        ):
            out.pop()
        if out and out[-1] == p:
            continue
        out.append(p)
    return out


def corner_route(points: Sequence[Point], corner_end: int) -> list[Point]:
    """Return a one-corner path: vertical from the `corner_end` node, then across.

    Args:
        points: The wire's current points.
        corner_end: 0 when the corner end is node 0, -1 when it is the last.

    Returns:
        `[first, corner, last]`, simplified, where the corner is
        `(x of the corner end, y of the other end)`.
    """
    first, last = points[0], points[-1]
    own, other = (first, last) if corner_end == 0 else (last, first)
    return simplify([first, (own[0], other[1]), last])


def check_path(path: Sequence[Point]) -> None:
    """Raise unless every segment is axis-aligned, non-zero and a real corner.

    Args:
        path: Points in order.

    Raises:
        XmlEditError: On a diagonal or zero-length segment, or a middle point in
            line with its neighbours (which includes doubling back).
    """
    if len(path) < 2:
        raise XmlEditError(f"Path {path} has fewer than two points")
    for p, q in zip(path, path[1:], strict=False):
        if p == q:
            raise XmlEditError(f"Zero-length segment at {p}")
        if p[0] != q[0] and p[1] != q[1]:
            raise XmlEditError(f"Diagonal segment {p} -> {q}")
    for p, m, q in zip(path, path[1:], path[2:], strict=False):
        if p[0] == m[0] == q[0] or p[1] == m[1] == q[1]:
            raise XmlEditError(f"Middle point {m} is not a corner")


def reroute(text: str) -> tuple[str, list[int]]:
    """Reroute every long diagonal wire of the main sub along the wire channels.

    A wire whose ends are at most `SHORT_WIRE_PX` apart (|dx| + |dy|) gets a
    one-corner path, vertical from node 0 and then across; a longer one gets the
    cheapest channel path from `route`.

    Args:
        text: Submarine XML text.

    Returns:
        `(updated text, rerouted wire IDs)`; only the selected wires' `nodes`
        change.

    Raises:
        XmlEditError: If no wire is selected, a path cannot be routed or fails
            `check_path`, or an end node's text would change.
    """
    blocks = main_sub_blocks(text)
    selected = select_wires(blocks)
    if not selected:
        raise XmlEditError("no long diagonal wire to reroute")
    horizontal, vertical = channels(blocks, {block.item_id for block in selected})
    replacements: list[tuple[int, int, str]] = []
    for block in selected:
        points = wire_points(block)
        if points is None:
            raise XmlEditError(f"Wire #{block.item_id} lost its nodes")
        a, b = points[0], points[-1]
        if _manhattan(a, b) <= SHORT_WIRE_PX:
            path = corner_route(points, 0)
        else:
            path = route(horizontal, vertical, a, b)
        check_path(path)
        if path[0] != a or path[-1] != b:
            raise XmlEditError(f"Wire #{block.item_id}: route moved an end")
        wire = block.elem.find("Wire")
        raw_tokens = ((wire.get("nodes") if wire is not None else None) or "").split(
            ";"
        )
        new_tokens = format_nodes(path).split(";")
        if new_tokens[:2] != raw_tokens[:2] or new_tokens[-2:] != raw_tokens[-2:]:
            raise XmlEditError(f"Wire #{block.item_id}: end node text would change")
        replacements.append((block.start, block.end, set_wire_nodes(block.text, path)))
    return apply_replacements(text, replacements), [block.item_id for block in selected]
