"""Inspect and edit Barotrauma submarine files (`.sub`) from the command line.

Subcommands:
  unpack IN.sub [-o OUT.xml]     Decompress a .sub to its XML, byte for byte (BOM and CRLF kept).
  pack IN.xml [-o OUT.sub]       Compress XML back to a .sub (the XML must parse).
  check SUB [--game DIR] [--mod DIR ...] [--prefabs FILE]
                                 Check IDs, references, wires, pin limits, power links,
                                 valve links and circuit boxes against the game's prefabs.
                                 --mod: a mod whose items the sub uses (it must be named in
                                 requiredcontentpackages by its name or an altname).
                                 --prefabs: a cache, reused while the game folder and version match
                                 and rebuilt in place otherwise. Any other existing file is refused.
  diff BEFORE AFTER              Print every difference: entities added, removed or moved, settings,
                                 connections, links, redrawn wires, circuit boxes, and anything else.
                                 Entities are matched by content, so renumbered IDs are not a change.
  channels SUB                   List the long diagonal wires.
  route IN [-o OUT]              Redraw the long diagonal wires as right-angle paths along
                                 the sub's own wire channels.

Every command that writes its output refuses to replace an existing file unless --force is given; with
--force the old file is first copied to <name>.<timestamp>.bak. Writes are atomic.
The game folder comes from --game or the BAROTRAUMA_DIR environment variable.

Exit codes: 0 OK, 1 check failures, 2 usage or file error.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import changegraph  # noqa: E402
import check  # noqa: E402
import subfile  # noqa: E402
import wire_channels  # noqa: E402
from xmltext import XmlEditError  # noqa: E402


class _Parser(argparse.ArgumentParser):
    """Argument parser that exits with code 2 and a one-line error."""

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        print(f"error: {message}", file=sys.stderr)
        raise SystemExit(2)


class InputError(Exception):
    """Raised when an input file is not submarine XML."""


def use_utf8_output() -> None:
    """Make stdout and stderr UTF-8, so labels and paths in any language print when piped."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (ValueError, OSError):
                pass


def _read_sub_xml(path: Path | str) -> str:
    """Read a `.sub` or `.xml` and make sure it is a parsable `<Submarine>` document.

    Raises:
        InputError: If the file is empty, not XML, or not a submarine.
    """
    text = subfile.read_sub_or_xml(path)
    if not text.strip("\ufeff \t\r\n"):
        raise InputError(f"{path} is empty")
    try:
        root = ET.fromstring(text.lstrip("\ufeff"))
    except ET.ParseError as err:
        raise InputError(f"{path} is not well-formed XML: {err}") from err
    if root.tag != "Submarine":
        raise InputError(f"{path} is not a submarine: its root element is <{root.tag}>")
    for elem in root.iter():
        for attr in ("ID", "w"):
            value = elem.get(attr) if attr == "ID" or elem.tag == "link" else None
            if value is not None and not (value.isascii() and value.isdigit()):
                raise InputError(f"{path}: {attr}={value!r} on <{elem.tag}> is not a number")
    return text


def _require_saved_layout(path: Path | str, text: str) -> None:
    """Refuse XML whose top-level items the text tools cannot see (not laid out as the game saves)."""
    root = ET.fromstring(text.lstrip("\ufeff"))
    expected = sum(1 for e in root if e.tag == "Item")
    found = len(wire_channels.main_sub_blocks(text))
    if found != expected:
        raise InputError(
            f"{path}: found {found} of {expected} items; channels and route need the layout the game "
            "saves (one top-level element per line, indented two spaces)"
        )


def _write(path: Path, payload: bytes, force: bool) -> None:
    """Write a user's file with `subfile.write_user_file` and report where it went."""
    backup = subfile.write_user_file(path, payload, force=force)
    if backup is not None:
        print(f"Backed up {path} to {backup}")
    print(f"Wrote {path}")


def _encode_like(path: Path, text: str) -> bytes:
    """Return gzip bytes for a `.sub` path, else the plain UTF-8 text bytes."""
    if path.suffix.lower() == ".sub":
        return subfile.encode_sub_bytes(text)
    return text.encode("utf-8")


def cmd_unpack(args: argparse.Namespace) -> int:
    """Decompress a `.sub` into its XML text."""
    src = Path(args.input)
    out = Path(args.output) if args.output else src.with_suffix(".xml")
    if out.suffix.lower() == ".sub":
        print(f"error: unpack writes plain XML, which the game can't load as {out.name}", file=sys.stderr)
        return 2
    text = subfile.read_sub(src)
    _read_sub_xml(src)
    _write(out, text.encode("utf-8"), args.force)
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    """Compress XML text into a `.sub`, refusing XML that does not parse."""
    src = Path(args.input)
    out = Path(args.output) if args.output else src.with_suffix(".sub")
    if out.suffix.lower() != ".sub":
        print(f"error: pack writes a .sub file, not {out.name}", file=sys.stderr)
        return 2
    text = _read_sub_xml(src)
    _write(out, subfile.encode_sub_bytes(text), args.force)
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    """Run every integrity check and print one FAIL line per problem."""
    target = Path(args.sub)
    text = _read_sub_xml(target)
    try:
        prefabs = check.load_prefabs(args.prefabs, args.game)
        mod_items = check.load_mod_items(args.mod or [], prefabs)
    except RuntimeError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    failures, stats = check.check_xml(text, prefabs=prefabs, mod_items=mod_items)
    for reason in failures:
        print(f"FAIL {reason}")
    if failures:
        return 1
    print(check.summary_line(target, stats))
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    """Print the change graph between two subs."""
    before = _read_sub_xml(args.before)
    after = _read_sub_xml(args.after)
    print(changegraph.format_changegraph(changegraph.compute_changegraph(before, after)))
    return 0


def cmd_channels(args: argparse.Namespace) -> int:
    """List the main sub's long diagonal wires."""
    text = _read_sub_xml(args.sub)
    _require_saved_layout(args.sub, text)
    blocks = wire_channels.main_sub_blocks(text)
    selected = wire_channels.select_wires(blocks)
    _, ends = wire_channels.build_wire_index(blocks)
    for block in selected:
        points = wire_channels.wire_points(block) or []
        length = sum(
            ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
            for (x0, y0), (x1, y1) in zip(points, points[1:])
        )
        joined = " <-> ".join(
            f"#{item.item_id} {item.identifier}.{pin}" for item, pin, _ in ends[block.item_id]
        )
        print(f"wire #{block.item_id} ({block.identifier}) length {length:.0f}: {joined}")
    print(f"{len(selected)} long diagonal wire(s)")
    return 0


def cmd_route(args: argparse.Namespace) -> int:
    """Reroute the long diagonal wires and write the result."""
    src = Path(args.input)
    out = Path(args.output) if args.output else src
    text = _read_sub_xml(src)
    _require_saved_layout(src, text)
    new_text, ids = wire_channels.reroute(text)
    _write(out, _encode_like(out, new_text), args.force)
    print(f"Rerouted {len(ids)} wire(s): {', '.join(f'#{i}' for i in ids)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Return the `sub.py` argument parser."""
    parser = _Parser(
        prog="sub.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    p = commands.add_parser("unpack", help="decompress a .sub to XML")
    p.add_argument("input")
    p.add_argument("-o", "--output", help="output XML (default: IN with .xml)")
    p.add_argument("--force", action="store_true", help="replace an existing output (keeps a backup)")
    p.set_defaults(func=cmd_unpack)

    p = commands.add_parser("pack", help="compress XML to a .sub")
    p.add_argument("input")
    p.add_argument("-o", "--output", help="output .sub (default: IN with .sub)")
    p.add_argument("--force", action="store_true", help="replace an existing output (keeps a backup)")
    p.set_defaults(func=cmd_pack)

    p = commands.add_parser("check", help="check a .sub or .xml")
    p.add_argument("sub")
    p.add_argument("--game", help="Barotrauma folder (default: BAROTRAUMA_DIR)")
    p.add_argument("--mod", action="append", help="a mod folder whose items the sub uses (repeatable)")
    p.add_argument("--prefabs", help="prefab cache JSON: reused while the game folder and version match, else rebuilt")
    p.set_defaults(func=cmd_check)

    p = commands.add_parser("diff", help="compare two subs")
    p.add_argument("before")
    p.add_argument("after")
    p.set_defaults(func=cmd_diff)

    p = commands.add_parser("channels", help="list long diagonal wires")
    p.add_argument("sub")
    p.set_defaults(func=cmd_channels)

    p = commands.add_parser("route", help="reroute long diagonal wires along wire channels")
    p.add_argument("input")
    p.add_argument("-o", "--output", help="output file (default: IN; .sub is gzipped, else plain XML)")
    p.add_argument("--force", action="store_true", help="replace an existing output (keeps a backup)")
    p.set_defaults(func=cmd_route)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run one subcommand.

    Args:
        argv: Argument list (default: `sys.argv[1:]`).

    Returns:
        The process exit code.
    """
    use_utf8_output()
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (subfile.SubfileError, XmlEditError, ET.ParseError, InputError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
