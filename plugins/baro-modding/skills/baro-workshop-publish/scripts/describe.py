"""Replace only the description of one published Workshop mod item.

  describe.py ID FILE              Dry run: show the item, the sizes and a diff. Nothing is written.
  describe.py ID FILE --yes        Replace the description, then read it back from Steam.

FILE is UTF-8 BBCode text; a BOM is dropped and line endings are sent as they are. Nothing else on
the item is sent: no title, content, preview, tags, version or change note. Refuses while Barotrauma
is running, for an item of another Steam account and for a collection (use collection.py). Needs no
config file.

Usage: python -I describe.py ID FILE [--yes] [options]
Exit codes: 0 OK (dry run ready, updated and read back, or nothing to change), 1 refused, failed or
not confirmed by the read-back, 2 usage error.
"""

from __future__ import annotations

import argparse
import difflib
import sys
import time
from pathlib import Path
from typing import Any

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import collection
import layout
import publish

# Steam returns a description in an 8000-byte buffer that includes the terminating NUL
# (SteamUGCDetails_t.m_rgchDescription), so 7999 bytes is the most that can be read back.
MAX_BYTES = publish.MAX_DESCRIPTION_BYTES - 1
READ_BACK_TRIES = 4
READ_BACK_WAIT_SECONDS = 3.0


def read_item(exe: Path, item_id: str, timeout_arg: str) -> dict[str, Any]:
    """Read one item from Steam; raises CollectionError when it cannot be read."""
    result = collection.run_uploader(
        exe, ["check", "--item", item_id, "--timeout-minutes", timeout_arg]
    )
    if not result.get("ok"):
        raise collection.CollectionError(
            f"check failed: {result.get('error') or result}"
        )
    item = result.get("item")
    if (
        not isinstance(item, dict)
        or "isCollection" not in item
        or "description" not in item
    ):
        raise collection.CollectionError(publish.STALE_UPLOADER)
    if item.get("error"):
        raise collection.CollectionError(f"cannot read item {item_id}: {item['error']}")
    return item


def size_text(text: str) -> str:
    """Describe a text's size as Steam counts it: UTF-8 bytes, a CRLF being two."""
    return f"{len(text.encode('utf-8'))} bytes ({text.count(chr(13))} CR, {text.count(chr(10))} LF)"


def print_diff(old: str, new: str) -> None:
    """Print a line diff of Steam's text and the file's, ignoring line endings and trailing spaces."""
    diff = difflib.unified_diff(
        collection.normalize_description(old).split("\n"),
        collection.normalize_description(new).split("\n"),
        "on Steam",
        "file",
        lineterm="",
        n=1,
    )
    for line in diff:
        print(f"    {line}")


def read_back(exe: Path, item_id: str, text: str, timeout_arg: str) -> int:
    """Compare Steam's description with what was sent, allowing it a moment to catch up."""
    problem = ""
    for attempt in range(READ_BACK_TRIES):
        if attempt:
            time.sleep(READ_BACK_WAIT_SECONDS)
        try:
            live = str(read_item(exe, item_id, timeout_arg)["description"])
        except collection.CollectionError as err:
            problem = str(err)
            continue
        if live == text:
            print(f"  read back:   matches the file exactly, {size_text(live)}")
            return 0
        problem = f"Steam returns different text, {size_text(live)}"
    print(
        f"NOT CONFIRMED: Steam accepted the update, but the read-back failed: {problem}. "
        "Run the same command without --yes to look again."
    )
    return 1


def describe(
    item_id: str, path: Path, exe: Path, *, apply: bool, timeout_minutes: float
) -> int:
    """Show, and with `apply` send, a description-only update; return the exit code."""
    text, size, error = collection.read_description_file(path, MAX_BYTES)
    if text is None:
        print(f"STOP: {error}")
        if size > MAX_BYTES:
            lf_size = len(publish.text_bytes(path).replace(b"\r\n", b"\n"))
            if lf_size != size:
                print(f"  with LF line endings it would be {lf_size} bytes")
        return 1
    if "\0" in text:
        print(f"STOP: {path} contains a NUL character")
        return 1
    if publish.game_running():
        print("STOP: Barotrauma is running: close the game before talking to Steam")
        return 1

    timeout_arg = f"{timeout_minutes:g}"
    item = read_item(exe, item_id, timeout_arg)
    title = str(item.get("title") or "")
    live = str(item["description"])
    print(f"== {item_id}: {title}")
    print(f"  {publish.ITEM_URL.format(item_id)}")
    print(f"  file:        {path}")
    if item.get("ownedByUser") is not True:
        print("STOP: the item does not belong to the logged-in Steam account")
        return 1
    if item["isCollection"]:
        print("STOP: the item is a collection; use collection.py sync --description")
        return 1
    print(f"  on Steam:    {size_text(live)}")
    print(f"  new:         {size_text(text)}; the limit is {MAX_BYTES} bytes")
    if live == text:
        print("\nnothing to change: Steam already has exactly this text")
        return 0
    if collection.normalize_description(live) == collection.normalize_description(text):
        print("  only line endings, trailing spaces or outer blank lines differ")
    else:
        print_diff(live, text)
    if not apply:
        print("\ndry run: would replace only the description; add --yes to apply")
        return 0

    if publish.game_running():
        print("STOP: Barotrauma is running: close the game before updating Steam")
        return 1
    result = collection.run_uploader(
        exe,
        [
            "describe",
            "--id",
            item_id,
            "--description-file",
            str(path.resolve()),
            "--timeout-minutes",
            timeout_arg,
        ],
    )
    if not result.get("ok"):
        reason = str(result.get("error") or result)
        if reason.startswith("usage:"):
            print(f"FAILED: {publish.STALE_UPLOADER}")
        else:
            print(
                f"FAILED: {reason}. Run the same command without --yes to see what Steam has now."
            )
        return 1
    print("  description updated")
    if result.get("needsLegalAgreement"):
        print(
            "  Steam says the Workshop legal agreement needs accepting on the item's page"
        )
    return read_back(exe, item_id, text, timeout_arg)


def main(argv: list[str] | None = None) -> int:
    """Run the describe command line."""
    layout.use_utf8_output()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("item", metavar="ID", help="Workshop item id")
    parser.add_argument(
        "file", metavar="FILE", type=Path, help="UTF-8 description file"
    )
    parser.add_argument(
        "--yes", action="store_true", help="write to Steam (the default is a dry run)"
    )
    parser.add_argument(
        "--uploader",
        type=Path,
        default=publish.UPLOADER,
        help=f"uploader exe (default: {publish.UPLOADER})",
    )
    parser.add_argument(
        "--timeout-minutes",
        type=float,
        default=publish.DEFAULT_TIMEOUT_MINUTES,
        help=f"minutes to wait for each Steam call (default: {publish.DEFAULT_TIMEOUT_MINUTES:g})",
    )
    args = parser.parse_args(argv)
    if not layout.is_workshop_id(args.item):
        parser.error(f"{args.item!r} is not a Workshop item id")
    low, high = publish.MIN_TIMEOUT_MINUTES, publish.MAX_TIMEOUT_MINUTES
    if not low <= args.timeout_minutes <= high:
        parser.error(f"--timeout-minutes must be {low:g} to {high:g}")
    try:
        return describe(
            args.item,
            args.file,
            args.uploader,
            apply=args.yes,
            timeout_minutes=args.timeout_minutes,
        )
    except collection.CollectionError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
