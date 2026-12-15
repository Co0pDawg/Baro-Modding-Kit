"""Inspect and sync a Steam Workshop collection with your published LocalMods.

  collection.py status             List the collection's items and your own public mods not in it.
  collection.py sync               Dry run: show what would be added and whether the description differs.
  collection.py sync --yes         Add missing own public mods to the collection.
  collection.py sync --description --yes
                                   Also replace the collection's description from collectionText
                                   (description-only update, no change note).

Collection id and description file come from the config (`collectionId`, `collectionText`) and can
be overridden with `--collection ID` and `--description-file FILE`. Refuses while Barotrauma is
running.

Usage: python -I collection.py [options] status|sync ...
Exit codes: 0 OK, 1 Steam, ownership, validation or game-running failure, 2 usage or config error.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import layout
import publish


class CollectionError(Exception):
    """A Steam or collection lookup problem that stops the command."""


def normalize_newlines(text: str) -> str:
    """Normalize CRLF and CR line endings to LF for text comparison."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_description_file(path: Path) -> tuple[str | None, int, str | None]:
    """Read and validate a collection description file against Steam's strict UTF-8 and byte limit.

    Returns (text, byte_count, error). When error is not None, text is None.
    """
    try:
        raw = publish.text_bytes(path)
    except OSError as err:
        return None, 0, f"cannot read {path}: {err}"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, len(raw), f"{path} is not UTF-8 (save it as UTF-8)"
    if not text.strip():
        return None, len(raw), f"{path} is empty"
    if len(raw) > publish.MAX_DESCRIPTION_BYTES:
        return (
            None,
            len(raw),
            f"{path} is {len(raw)} bytes (CRLF counted); Steam allows {publish.MAX_DESCRIPTION_BYTES}",
        )
    return text, len(raw), None


def local_published_mods(
    mods: Sequence[layout.LocalMod], collection_id: str
) -> list[layout.LocalMod]:
    """Return unique LocalMods with valid steamworkshopid values, excluding the collection itself."""
    seen: set[str] = set()
    published: list[layout.LocalMod] = []
    for mod in mods:
        wid = mod.workshop_id
        if wid is None:
            continue
        if not layout.is_workshop_id(wid):
            print(
                f"note: skipped invalid steamworkshopid {wid!r} in {mod.folder}",
                file=sys.stderr,
            )
            continue
        if wid == collection_id or wid in seen:
            continue
        seen.add(wid)
        published.append(mod)
    return published


def query_collection_and_mods(
    exe: Path,
    collection_id: str,
    mods: Sequence[layout.LocalMod],
    timeout_minutes: float = publish.DEFAULT_TIMEOUT_MINUTES,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Run one read-only uploader check for the collection and every LocalMods workshop id.

    Returns (collection_item, items_by_id). Raises CollectionError on failure.
    """
    timeout_arg = f"{timeout_minutes:g}"
    args = ["check", "--item", collection_id]
    for mod in mods:
        if mod.workshop_id is not None:
            args += ["--item", mod.workshop_id]
    args += ["--timeout-minutes", timeout_arg]
    result = publish.run_uploader(exe, args)
    if not result.get("ok"):
        raise CollectionError(f"check failed: {result.get('error') or result}")
    raw_items = result.get("items")
    if isinstance(raw_items, list):
        item_list = [i for i in raw_items if isinstance(i, dict)]
    elif isinstance(result.get("item"), dict):
        item_list = [result["item"]]
    else:
        item_list = []
    items_by_id = {str(item["id"]): item for item in item_list if "id" in item}
    collection_item = items_by_id.get(collection_id)
    if collection_item is None:
        raise CollectionError(f"collection {collection_id} was not returned by Steam")
    if collection_item.get("error"):
        raise CollectionError(
            f"cannot read collection {collection_id}: {collection_item['error']}"
        )
    if collection_item.get("isCollection") is not True:
        raise CollectionError(
            f"item {collection_id} ('{collection_item.get('title') or ''}') is not a "
            "Workshop collection; check collectionId"
        )
    return collection_item, items_by_id


def collection_children(collection_item: Mapping[str, Any]) -> list[str]:
    """Return the collection's child Workshop ids as strings."""
    raw = collection_item.get("children")
    if not isinstance(raw, list):
        return []
    return [str(child) for child in raw]


def own_published_mods(
    mods: Sequence[layout.LocalMod],
    items_by_id: Mapping[str, Mapping[str, Any]],
) -> list[layout.LocalMod]:
    """Return LocalMods whose Steam check reports ownedByUser is True and visibility public."""
    owned: list[layout.LocalMod] = []
    for mod in mods:
        if mod.workshop_id is None:
            continue
        item = items_by_id.get(mod.workshop_id)
        if item is None:
            continue
        if item.get("error"):
            print(
                f"note: could not read item {mod.workshop_id} ({mod.name}): {item['error']}",
                file=sys.stderr,
            )
            continue
        if item.get("ownedByUser") is not True:
            continue
        if item.get("visibility") != "public":
            print(
                f"note: left out {mod.workshop_id} ({mod.name}): it is "
                f"{item.get('visibility') or 'of unknown visibility'}; only public mods join",
                file=sys.stderr,
            )
            continue
        owned.append(mod)
    return owned


def missing_mods(
    own_mods: Sequence[layout.LocalMod], children: Sequence[str]
) -> list[layout.LocalMod]:
    """Return own published mods that are not yet in the collection."""
    in_collection = set(children)
    return [m for m in own_mods if m.workshop_id not in in_collection]


def _item_label(
    item_id: str,
    items_by_id: Mapping[str, Mapping[str, Any]],
    local_by_id: Mapping[str, layout.LocalMod],
) -> str:
    item = items_by_id.get(item_id)
    title = str(item.get("title") or "") if item else ""
    if title:
        return f"{item_id}  {title}"
    local = local_by_id.get(item_id)
    if local and local.name:
        return f"{item_id}  {local.name}"
    return item_id


def cmd_status(
    config: layout.Config,
    collection_id: str,
    exe: Path,
    timeout_minutes: float = publish.DEFAULT_TIMEOUT_MINUTES,
) -> int:
    """List the collection's items and the user's own published mods not in it."""
    if publish.game_running():
        print(
            "error: Barotrauma is running; close it before talking to Steam",
            file=sys.stderr,
        )
        return 1
    mods = local_published_mods(
        layout.local_mods(Path(config["localMods"])), collection_id
    )
    local_by_id = {m.workshop_id: m for m in mods if m.workshop_id is not None}
    collection_item, items_by_id = query_collection_and_mods(
        exe, collection_id, mods, timeout_minutes=timeout_minutes
    )
    children = collection_children(collection_item)
    own = own_published_mods(mods, items_by_id)
    missing = missing_mods(own, children)
    title = str(collection_item.get("title") or "")
    print(f"Collection {collection_id}: {title} ({len(children)} item(s))")
    print(f"  {publish.ITEM_URL.format(collection_id)}")
    if collection_item.get("ownedByUser") is False:
        print(
            "  warning: this collection does not belong to the logged-in Steam account"
        )
    print(f"In collection ({len(children)}):")
    if children:
        for cid in children:
            print(f"  {_item_label(cid, items_by_id, local_by_id)}")
    else:
        print("  (none)")
    if missing:
        print(f"Not in collection ({len(missing)}):")
        for mod in missing:
            print(f"  {mod.workshop_id}  {mod.name} ({mod.folder.name})")
    else:
        print(
            f"Not in collection: none (all {len(own)} own public mod(s) are in the collection)"
        )
    return 0


def cmd_sync(
    config: layout.Config,
    collection_id: str,
    exe: Path,
    *,
    apply: bool = False,
    push_description: bool = False,
    description_file: Path | None = None,
    timeout_minutes: float = publish.DEFAULT_TIMEOUT_MINUTES,
) -> int:
    """Dry-run or apply adding missing own mods and optionally updating the collection description."""
    if publish.game_running():
        print(
            "error: Barotrauma is running; close it before talking to Steam",
            file=sys.stderr,
        )
        return 1
    mods = local_published_mods(
        layout.local_mods(Path(config["localMods"])), collection_id
    )
    collection_item, items_by_id = query_collection_and_mods(
        exe, collection_id, mods, timeout_minutes=timeout_minutes
    )
    if collection_item.get("ownedByUser") is not True:
        print(
            f"STOP: collection {collection_id} does not belong to the logged-in Steam account"
        )
        return 1

    children = collection_children(collection_item)
    own = own_published_mods(mods, items_by_id)
    missing = missing_mods(own, children)
    desc_path = (
        description_file.resolve()
        if description_file is not None
        else (Path(config["collectionText"]) if config["collectionText"] else None)
    )
    steam_desc = str(collection_item.get("description") or "")
    desc_differs = False
    desc_bytes = 0
    desc_error: str | None = None
    if desc_path is not None:
        local_desc, desc_bytes, desc_error = read_description_file(desc_path)
        if local_desc is not None:
            desc_differs = normalize_newlines(local_desc) != normalize_newlines(
                steam_desc
            )
    elif push_description:
        desc_error = "no collectionText configured (set collectionText in config.json or pass --description-file FILE)"

    title = str(collection_item.get("title") or "")
    print(f"== Collection {collection_id}: {title}")
    print(f"  in collection: {len(children)} item(s)")
    if missing:
        print(f"  to add ({len(missing)}):")
        for mod in missing:
            print(f"    {mod.workshop_id}  {mod.name} ({mod.folder.name})")
    else:
        print("  to add:        nothing to add")

    if desc_path is None:
        if desc_error is not None:
            print(f"  STOP:          {desc_error}")
        else:
            print("  description:   not configured")
    elif desc_error is not None:
        label = "STOP" if push_description else "warning"
        print(f"  description:   {label}: {desc_error}")
    elif desc_differs:
        action = "will update" if push_description else "pass --description to update"
        print(
            f"  description:   differs from {desc_path} ({desc_bytes} bytes; {action})"
        )
    else:
        print(f"  description:   matches {desc_path} ({desc_bytes} bytes)")

    if push_description and desc_error is not None:
        return 1

    want_desc = push_description and desc_differs and desc_path is not None
    if not apply:
        parts: list[str] = []
        if missing:
            parts.append(f"would add {len(missing)} item(s)")
        if want_desc:
            parts.append("would update description")
        if parts:
            print(f"\ndry run: {', '.join(parts)}; add --yes to apply")
        else:
            print("\ndry run: nothing to add; nothing to change")
        return 0

    if not missing and not want_desc:
        print("\nnothing to add; nothing to change")
        return 0

    if publish.game_running():
        print("STOP: Barotrauma is running: close the game before updating Steam")
        return 1

    timeout_arg = f"{timeout_minutes:g}"
    args = ["collection", "--id", collection_id]
    for mod in missing:
        if mod.workshop_id is not None:
            args += ["--add", mod.workshop_id]
    if want_desc and desc_path is not None:
        args += ["--description-file", str(desc_path.resolve())]
    args += ["--timeout-minutes", timeout_arg]
    result = publish.run_uploader(exe, args)
    added = result.get("added") or []
    already_in = result.get("alreadyIn") or []
    if not result.get("ok"):
        if added:
            print(f"  added before failure: {', '.join(str(x) for x in added)}")
        print(f"FAILED: {result.get('error') or result}")
        return 1
    if added:
        print(f"  added ({len(added)}): {', '.join(str(x) for x in added)}")
    if already_in:
        print(
            f"  already in collection ({len(already_in)}): "
            f"{', '.join(str(x) for x in already_in)}"
        )
    if result.get("descriptionUpdated"):
        print(f"  description updated from {desc_path}")
    print(f"  collection: {publish.ITEM_URL.format(collection_id)}")
    return 0


def _add_shared_options(parser: argparse.ArgumentParser, *, defaults: bool) -> None:
    def opt(value: object) -> Any:
        return value if defaults else argparse.SUPPRESS

    parser.add_argument(
        "--config",
        type=Path,
        default=opt(None),
        help=f"config file (default: {layout.default_config_path()})",
    )
    parser.add_argument(
        "--collection",
        default=opt(None),
        help="Workshop collection id (overrides config collectionId)",
    )
    parser.add_argument(
        "--uploader",
        type=Path,
        default=opt(publish.UPLOADER),
        help=f"uploader exe (default: {publish.UPLOADER})",
    )
    parser.add_argument(
        "--timeout-minutes",
        type=float,
        default=opt(publish.DEFAULT_TIMEOUT_MINUTES),
        help=(
            f"minutes to wait for each Steam call, "
            f"{publish.MIN_TIMEOUT_MINUTES:g} to {publish.MAX_TIMEOUT_MINUTES:g} "
            f"(default: {publish.DEFAULT_TIMEOUT_MINUTES:g})"
        ),
    )


def main(argv: list[str] | None = None) -> int:
    """Run the collection command line."""
    layout.use_utf8_output()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    _add_shared_options(parser, defaults=True)
    sub = parser.add_subparsers(dest="command", required=True)
    status_parser = sub.add_parser(
        "status",
        help="list the collection's items and own public mods not in it",
    )
    _add_shared_options(status_parser, defaults=False)
    sync_parser = sub.add_parser(
        "sync",
        help="dry-run or apply adding missing own mods and optionally updating the description",
    )
    _add_shared_options(sync_parser, defaults=False)
    sync_parser.add_argument(
        "--yes",
        action="store_true",
        help="apply changes to Steam (the default is a dry run)",
    )
    sync_parser.add_argument(
        "--description",
        action="store_true",
        help="also update the collection description from collectionText",
    )
    sync_parser.add_argument(
        "--description-file",
        type=Path,
        help="collection description file (overrides config collectionText)",
    )

    args = parser.parse_args(argv)
    if (
        not publish.MIN_TIMEOUT_MINUTES
        <= args.timeout_minutes
        <= publish.MAX_TIMEOUT_MINUTES
    ):
        parser.error(
            f"--timeout-minutes must be {publish.MIN_TIMEOUT_MINUTES:g} to {publish.MAX_TIMEOUT_MINUTES:g}"
        )
    if args.collection is not None and not layout.is_workshop_id(args.collection):
        parser.error(f"--collection {args.collection!r} is not a Workshop item id")

    try:
        config = layout.load_config(args.config)
    except layout.LayoutError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    collection_id = args.collection or config["collectionId"]
    if not collection_id:
        print(
            "error: no collectionId configured (set collectionId in config.json or pass --collection ID)",
            file=sys.stderr,
        )
        return 2

    try:
        if args.command == "status":
            return cmd_status(
                config,
                collection_id,
                args.uploader,
                timeout_minutes=args.timeout_minutes,
            )
        return cmd_sync(
            config,
            collection_id,
            args.uploader,
            apply=args.yes,
            push_description=args.description,
            description_file=args.description_file,
            timeout_minutes=args.timeout_minutes,
        )
    except layout.LayoutError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    except CollectionError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
