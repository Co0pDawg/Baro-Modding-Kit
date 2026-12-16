"""Publish Barotrauma mods to the Steam Workshop the way the game's Publish tab does.

  publish.py SEL [SEL ...]           Dry run: print each mod's plan and every problem. Nothing is uploaded.
  publish.py SEL [SEL ...] --yes     Print the plans, then upload each mod that has no problem.
  publish.py SEL ... --only-check-steam
                                     Read each update's current Workshop item (title, tags, version)
                                     through the uploader. Read-only.

SEL is a Workshop Text folder number with an optional package letter (10, 16, 06d) or a folder name.
Overrides, for one SEL only: --description FILE, --change-note FILE, --preview FILE,
--tags "Item, QOL", --mod-dir LOCALMODS_FOLDER, --visibility public|friends|private|unlisted.

The config (default %APPDATA%/baro-workshop-publish/config.json, see config.example.json) names
the game, LocalMods, Workshop Text, preview and screenshot folders. The rules for which files are
used are in ../SKILL.md. A mod with any problem is skipped; the others go ahead.
After an upload: the LocalMods filelist.xml gets modversion, steamworkshopid and gameversion
and drops expectedhash and installtime (as the game does), the used description and change note
move into done/, and uploaded gallery images are recorded in the screenshot folder's .published.json.
With collectionId configured, a new public item is then added to that Workshop collection; a
failure there prints a FAILED line with the collection.py command to finish it and leaves the
exit code unchanged.

Usage: python -I publish.py SEL [SEL ...] [--yes | --only-check-steam] [options]
Exit codes: 0 every mod ready (or published), 1 a mod stopped or failed, 2 usage or config error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import layout
import screens

# SteamManager.Workshop.Tags (BarotraumaClient/ClientSource/Steam/Workshop.cs): case-insensitive,
# otherwise exact. The game sends the selected ones in lower case.
TAGS = (
    "submarine", "item", "monster", "mission", "outpost", "beacon station", "wreck", "ruin",
    "weapons", "medical", "equipment", "art", "event set", "total conversion", "game mode",
    "gameplay mechanics", "environment", "item assembly", "language", "qol", "client-side",
    "server-side", "outdated", "library",
)  # fmt: skip
VISIBILITIES = ("public", "friends", "private", "unlisted")
MAX_DESCRIPTION_BYTES = 8000  # k_cchPublishedDocumentDescriptionMax
MAX_CHANGE_NOTE_BYTES = 8000  # k_cchPublishedDocumentChangeDescriptionMax
MAX_TITLE_BYTES = 128  # k_cchPublishedDocumentTitleMax is 129 including the terminator
DEFAULT_TIMEOUT_MINUTES = 60.0
MIN_TIMEOUT_MINUTES = 1.0
MAX_TIMEOUT_MINUTES = 1440.0
UPLOADER = (
    Path(_SCRIPTS).parent
    / "uploader"
    / "BaroWorkshopUpload"
    / "bin"
    / "Release"
    / "net8.0"
    / "BaroWorkshopUpload.exe"
)
UPLOADER_SLN = Path(_SCRIPTS).parent / "uploader" / "BaroWorkshopUpload.sln"
STALE_UPLOADER = (
    "the uploader build is older than the scripts: "
    f"rebuild it with dotnet build -c Release {UPLOADER_SLN}"
)
ITEM_URL = "https://steamcommunity.com/sharedfiles/filedetails/?id={}"


@dataclass
class Overrides:
    """Per-mod choices given on the command line."""

    description: Path | None = None
    change_note: Path | None = None
    preview: Path | None = None
    tags: str | None = None
    mod_dir: Path | None = None
    visibility: str | None = None


@dataclass
class Plan:
    """Everything one upload would send, plus the reasons it cannot go ahead."""

    selector: str
    text: layout.ModText | None = None
    local: layout.LocalMod | None = None
    title: str = ""
    version: str = ""
    workshop_id: str | None = None
    description: Path | None = None
    description_bytes: int = 0
    change_note: Path | None = None
    change_note_text: str = ""
    tags: list[str] | None = None
    preview: Path | None = None
    gallery_dir: Path | None = None
    gallery: list[Path] = field(default_factory=list)
    visibility: str | None = None
    game_version: str = ""
    collection_id: str | None = None
    collection_title: str | None = None
    collection_problem: str | None = None
    collection_unchecked: str | None = None
    pending: bool = False
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def new(self) -> bool:
        """True when the mod has no Workshop item yet."""
        return self.workshop_id is None

    @property
    def ok(self) -> bool:
        """True when nothing stops this mod."""
        return not self.problems


def map_tags(text: str) -> tuple[list[str], list[str]]:
    """Map comma-separated display names to the game's exact tags.

    Returns (tags, unknown names). Matching ignores case and runs of spaces.
    """
    by_key = {t.casefold(): t for t in TAGS}
    tags: list[str] = []
    unknown: list[str] = []
    for raw in text.split(","):
        name = " ".join(raw.split())
        if not name:
            continue
        tag = by_key.get(name.casefold())
        if tag is None:
            unknown.append(name)
        elif tag not in tags:
            tags.append(tag)
    return tags, unknown


def text_bytes(path: Path) -> bytes:
    """Return a text file's bytes as sent to Steam: line endings kept, a UTF-8 BOM dropped."""
    data = path.read_bytes()
    return data[3:] if data.startswith(b"\xef\xbb\xbf") else data


def _pick(
    mod: layout.ModText, kind: str, version: str, new: bool, required: bool
) -> tuple[layout.Draft | None, list[str], list[str]]:
    """Pick the one draft of `kind` that fits; return (draft, problems, warnings)."""
    drafts = [d for d in mod.drafts if d.kind == kind]
    if new:
        fits = [d for d in drafts if d.version is None or d.version == version]
    else:
        fits = [d for d in drafts if d.version == version]
    others = [d for d in drafts if d not in fits]
    warnings = [f"not used: {d.path.name}" for d in others]
    if len(fits) > 1:
        names = "; ".join(d.path.name for d in fits)
        return (
            None,
            [
                f"several {kind} files fit, pass --{kind.replace(' ', '-')} FILE: {names}"
            ],
            warnings,
        )
    if fits:
        return fits[0], [], warnings
    if not required:
        return None, [], warnings
    wrong = sorted({d.version for d in drafts if d.version and d.version != version})
    if wrong:
        return (
            None,
            [
                f"version mismatch: {kind} for {', '.join(wrong)} but filelist modversion is {version}"
            ],
            warnings,
        )
    if any(d.kind == kind and d.version == version for d in mod.done):
        return (
            None,
            [
                f"the {kind} for {version} is already in done/: is {version} already published?"
            ],
            warnings,
        )
    want = (
        f"{mod.prefix} - {kind} {version}.txt"
        if not new
        else f"{mod.prefix} - {kind}.txt"
    )
    return None, [f"no {kind} draft: expected {want} in {mod.folder}"], warnings


def find_preview(
    preview_root: Path, prefix: str, version: str, new: bool
) -> Path | None:
    """Return the preview image: `<prefix>.png` for a new mod, `<prefix> - <version>.png` for an update."""
    stem = prefix if new else f"{prefix} - {version}"
    for suffix in (".png", ".jpg", ".jpeg"):
        candidate = preview_root / f"{stem}{suffix}"
        if candidate.is_file():
            return candidate
    return None


def _check_image(path: Path, what: str) -> list[str]:
    if not path.is_file():
        return [f"{what} {path} does not exist"]
    if screens.image_kind(path) is None:
        return [f"{what} {path} is not a PNG or JPEG"]
    size = path.stat().st_size
    if size >= screens.MAX_IMAGE_BYTES:
        return [
            f"{what} {path} is {size} bytes; Steam needs it under {screens.MAX_IMAGE_BYTES}"
        ]
    return []


def plan_mod(
    config: layout.Config,
    selector: str,
    mods: list[layout.LocalMod],
    game_version: str,
    overrides: Overrides | None = None,
    game_is_running: bool = False,
) -> Plan:
    """Resolve one selector into a Plan, collecting every problem rather than stopping at the first."""
    ov = overrides or Overrides()
    plan = Plan(
        selector=selector,
        game_version=game_version,
        collection_id=config["collectionId"],
    )
    if game_is_running:
        plan.problems.append("Barotrauma is running: close the game before publishing")
    try:
        mod = layout.resolve_selector(Path(config["textRoot"]), selector)
    except layout.LayoutError as err:
        plan.problems.append(str(err))
        return plan
    plan.text = mod
    gallery_dir = screens.mod_folder(Path(config["screenshotRoot"]), mod)
    plan.gallery_dir = gallery_dir
    try:
        record = screens.load_published(gallery_dir)
    except layout.LayoutError as err:
        plan.problems.append(str(err))
        record = screens.PublishedRecord(workshopId=None, images=[], pending=False)

    if ov.mod_dir is not None:
        found = [m for m in mods if m.folder.resolve() == ov.mod_dir.resolve()]
        if not found and (ov.mod_dir / "filelist.xml").is_file():
            found = [
                m
                for m in layout.local_mods(ov.mod_dir.parent)
                if m.folder.resolve() == ov.mod_dir.resolve()
            ]
        if not found:
            plan.problems.append(f"--mod-dir {ov.mod_dir} has no readable filelist.xml")
            return plan
    else:
        found = layout.match_local_mod(mods, mod.name, record["workshopId"])
    if len(found) != 1:
        if found:
            listed = "; ".join(
                f"{m.folder} ({m.version or 'no version'}, id {m.workshop_id or 'none'})"
                for m in found
            )
            plan.problems.append(
                f"several LocalMods packages match {mod.name!r}, pass --mod-dir: {listed}"
            )
            if (
                len({(m.version, m.workshop_id) for m in found}) == 1
                and found[0].version
            ):
                # They agree on version and item, so the text can still be checked.
                plan.version, plan.workshop_id = found[0].version, found[0].workshop_id
                _pick_text(plan, mod, ov, version=plan.version)
        else:
            near = layout.near_matches(mods, mod.name)
            hint = "; ".join(f"{m.folder.name} ({m.name})" for m in near) or "none"
            plan.problems.append(
                f"no LocalMods package is named {mod.name!r}; near matches: {hint}; pass --mod-dir"
            )
        return plan
    local = found[0]
    plan.local = local
    plan.title = local.name
    plan.version = local.version
    plan.workshop_id = local.workshop_id
    if not plan.title.strip():
        plan.problems.append(f"{local.folder / 'filelist.xml'} has no name")
    elif len(plan.title.encode("utf-8")) > MAX_TITLE_BYTES:
        plan.problems.append(f"title is over {MAX_TITLE_BYTES} bytes")
    if not plan.version.strip():
        plan.problems.append(f"{local.folder / 'filelist.xml'} has no modversion")
    elif ";" in plan.version or "=" in plan.version:
        plan.problems.append(f"modversion {plan.version!r} may not contain ';' or '='")
    if (
        record["workshopId"]
        and plan.workshop_id
        and record["workshopId"] != plan.workshop_id
    ):
        plan.warnings.append(
            f"{screens.PUBLISHED_FILE} records item {record['workshopId']} but filelist.xml has {plan.workshop_id}"
        )
    if plan.new and record["workshopId"]:
        plan.problems.append(
            f"published as item {record['workshopId']} per {screens.PUBLISHED_FILE}; filelist.xml has no "
            f'steamworkshopid: add steamworkshopid="{record["workshopId"]}" to {local.folder / "filelist.xml"}, '
            f"or delete {gallery_dir / screens.PUBLISHED_FILE} if the Workshop item was removed on purpose"
        )
    if plan.new and mod.done:
        names = "; ".join(d.path.name for d in mod.done)
        plan.problems.append(
            f"done/ already holds published text ({names}); filelist.xml has no steamworkshopid: "
            f"add steamworkshopid to {local.folder / 'filelist.xml'}, "
            "or remove those done/ files if the Workshop item was removed on purpose"
        )
    plan.pending = bool(record["pending"]) and record["workshopId"] == plan.workshop_id
    _warn_other_shot_folders(plan, Path(config["screenshotRoot"]), mod)
    _pick_text(plan, mod, ov, version=plan.version)
    _pick_images(plan, config, mod, ov, record)
    if ov.visibility is not None:
        plan.visibility = ov.visibility
    elif plan.new:
        plan.visibility = "public"
    return plan


def _warn_other_shot_folders(plan: Plan, root: Path, mod: layout.ModText) -> None:
    """Warn about screenshot folders with the mod's number but another name: they are not read."""
    number = re.match(r"\d+", mod.prefix)
    if number is None or not root.is_dir():
        return
    sibling_prefixes = layout.folder_prefixes(mod.folder)
    for folder in sorted(root.iterdir()):
        m = re.match(r"(\d+)[a-z]? ", folder.name, re.IGNORECASE)
        if (
            folder.is_dir()
            and m is not None
            and int(m.group(1)) == int(number.group(0))
            and folder.name != mod.prefix
            and folder.name not in sibling_prefixes
        ):
            plan.warnings.append(
                f"screenshots in {folder} are not used; this mod's gallery folder is {plan.gallery_dir}"
            )


def _pick_text(plan: Plan, mod: layout.ModText, ov: Overrides, version: str) -> None:
    new = plan.new
    desc_draft: layout.Draft | None = None
    if ov.description is not None:
        plan.description = ov.description
        desc_draft = layout.parse_draft(ov.description)
    else:
        desc_draft, problems, warnings = _pick(
            mod, "description", version, new, required=new
        )
        plan.problems += problems
        plan.warnings += warnings
        plan.description = desc_draft.path if desc_draft else None
    if plan.description is not None:
        try:
            raw = text_bytes(plan.description)
        except OSError as err:
            plan.problems.append(f"cannot read {plan.description}: {err}")
        else:
            try:
                desc_text = raw.decode("utf-8")
            except UnicodeDecodeError:
                plan.problems.append(
                    f"{plan.description} is not UTF-8 (save it as UTF-8)"
                )
            else:
                plan.description_bytes = len(raw)
                if not desc_text.strip():
                    plan.problems.append(f"{plan.description.name} is empty")
                elif plan.description_bytes > MAX_DESCRIPTION_BYTES:
                    plan.problems.append(
                        f"description is {plan.description_bytes} bytes (CRLF counted); Steam allows {MAX_DESCRIPTION_BYTES}"
                    )
    if ov.change_note is not None:
        plan.change_note = ov.change_note
    else:
        note_draft, problems, warnings = _pick(
            mod, "change note", version, new, required=True
        )
        plan.problems += problems
        plan.warnings += warnings
        plan.change_note = note_draft.path if note_draft else None
    if plan.change_note is not None:
        try:
            raw = text_bytes(plan.change_note)
        except OSError as err:
            plan.problems.append(f"cannot read {plan.change_note}: {err}")
        else:
            try:
                plan.change_note_text = raw.decode("utf-8")
            except UnicodeDecodeError:
                plan.problems.append(
                    f"{plan.change_note} is not UTF-8 (save it as UTF-8)"
                )
            else:
                if not plan.change_note_text.strip():
                    plan.problems.append(
                        f"change note {plan.change_note.name} is empty"
                    )
                elif len(raw) > MAX_CHANGE_NOTE_BYTES:
                    plan.problems.append(
                        f"change note is {len(raw)} bytes; Steam allows {MAX_CHANGE_NOTE_BYTES}"
                    )
                named = re.match(rf"\s*({layout.VERSION})\s*:", plan.change_note_text)
                if named is not None and named.group(1) != version:
                    plan.warnings.append(
                        f"the change note text starts with {named.group(1)} but modversion is {version}"
                    )
    tag_text = (
        ov.tags if ov.tags is not None else (desc_draft.tags if desc_draft else None)
    )
    if tag_text is not None:
        tags, unknown = map_tags(tag_text)
        if unknown:
            plan.problems.append(
                f"unknown tag(s): {', '.join(unknown)}; allowed: {', '.join(TAGS)}"
            )
        elif not tags:
            plan.problems.append(
                "empty tag list: name at least one tag (the game never sends an empty set)"
            )
        plan.tags = tags
    elif new:
        plan.warnings.append(
            "no tags: the description file name carries none and --tags was not given"
        )


def _pick_images(
    plan: Plan,
    config: layout.Config,
    mod: layout.ModText,
    ov: Overrides,
    record: screens.PublishedRecord,
) -> None:
    plan.preview = ov.preview or find_preview(
        Path(config["previewRoot"]), mod.prefix, plan.version, plan.new
    )
    if plan.preview is not None:
        plan.problems += _check_image(plan.preview, "preview")
    elif plan.new:
        plan.problems.append(
            f"no preview: expected {Path(config['previewRoot']) / (mod.prefix + '.png')}"
        )
    if plan.gallery_dir is None:
        return
    plan.gallery = screens.unpublished(plan.gallery_dir, record)
    try:
        import PIL  # noqa: F401

        have_pillow = True
    except ImportError:
        have_pillow = False
    for image in plan.gallery:
        size = image.stat().st_size
        if size < screens.MAX_IMAGE_BYTES and screens.image_kind(image) is not None:
            continue
        if have_pillow:
            from PIL import Image

            try:
                # Decode it all, as screens._shrink will; verify() skips JPEG data.
                with Image.open(image) as opened:
                    opened.convert("RGB")
            except (
                OSError,
                ValueError,
                SyntaxError,
                EOFError,
                Image.DecompressionBombError,
            ) as err:
                plan.problems.append(f"unreadable gallery image {image}: {err}")
            else:
                plan.warnings.append(
                    f"{image.name} ({size} bytes) will be shrunk to a JPEG copy under 1 MB"
                )
        else:
            plan.problems.append(f"{image} is {size} bytes: {screens.PILLOW_HINT}")


def format_plan(plan: Plan) -> list[str]:
    """Return the plan as printable lines."""
    head = plan.text.prefix if plan.text else plan.selector
    lines = [f"== {head}: {'READY' if plan.ok else 'STOPPED'}"]
    if plan.local is not None:
        kind = (
            "new item"
            if plan.new
            else f"update of {plan.workshop_id} ({ITEM_URL.format(plan.workshop_id)})"
        )
        lines += [
            f"  LocalMods:    {plan.local.folder}",
            f"  title:        {plan.title}",
            f"  version:      {plan.version} ({kind})",
            f"  game version: {plan.game_version}",
        ]
    if plan.description is not None:
        lines.append(
            f"  description:  {plan.description.name} ({plan.description_bytes} bytes)"
        )
    elif plan.local is not None:
        lines.append(f"  description:  {'none' if plan.new else 'unchanged'}")
    if plan.change_note is not None:
        lines.append(f"  change note:  {plan.change_note.name}")
        lines += [f"      | {line}" for line in plan.change_note_text.splitlines()]
    if plan.local is not None:
        unset = "none" if plan.new else "unchanged"
        lines.append(
            f"  tags:         {', '.join(plan.tags) if plan.tags is not None else unset}"
        )
        lines.append(f"  preview:      {plan.preview or 'unchanged'}")
        gallery = (
            ", ".join(f"{p.name} ({p.stat().st_size} bytes)" for p in plan.gallery)
            or "none"
        )
        lines.append(f"  gallery:      {gallery} (from {plan.gallery_dir})")
        lines.append(f"  visibility:   {plan.visibility or 'unchanged'}")
        if plan.new or plan.pending:
            if not plan.collection_id:
                collection = "not configured"
            elif plan.collection_problem is not None:
                collection = (
                    f"will NOT add to {plan.collection_id}: {plan.collection_problem}"
                )
            elif plan.visibility not in (None, "public"):
                collection = (
                    f"will NOT add to {plan.collection_id}: the item is {plan.visibility}; "
                    "collection.py sync adds it once it is public"
                )
            else:
                collection = f"will add to {plan.collection_id}"
                if plan.collection_title is not None:
                    collection += f" '{plan.collection_title}'"
                if plan.pending and plan.visibility is None:
                    collection += " if the item is public"
                if plan.collection_unchecked is not None:
                    collection += f"; could not check the collection ({plan.collection_unchecked})"
            lines.append(f"  collection:   {collection}")
    lines += [f"  warning: {w}" for w in plan.warnings]
    lines += [f"  STOP: {p}" for p in plan.problems]
    return lines


def build_job(
    plan: Plan, gallery: list[Path], language: str = "english"
) -> dict[str, Any]:
    """Return the uploader's job: the shape BaroWorkshopUpload's `publish --job` reads."""
    if plan.local is None or plan.change_note is None:
        raise ValueError("plan is not ready")
    return {
        "localModDir": str(plan.local.folder.resolve()),
        "workshopId": plan.workshop_id,
        "title": plan.title,
        "descriptionFile": str(plan.description.resolve())
        if plan.description
        else None,
        "changeNoteFile": str(plan.change_note.resolve()),
        "tags": plan.tags,
        "previewFile": str(plan.preview.resolve()) if plan.preview else None,
        "galleryFiles": [str(p.resolve()) for p in gallery],
        "visibility": plan.visibility,
        "gameVersion": plan.game_version,
        "modVersion": plan.version,
        "language": language,
    }


_PROLOG = re.compile(
    r"\A(?:\ufeff|\s|<\?.*?\?>|<!--.*?-->|<!DOCTYPE[^>]*>)*", re.DOTALL
)
_START_TAG = re.compile(
    r"<(?P<tag>[\w:.-]+)(?P<attrs>(?:\s+[\w:.-]+\s*=\s*(?:\"[^\"]*\"|'[^']*'))*)(?P<tail>\s*/?>)"
)
_ATTR = re.compile(
    r"(?P<lead>\s+)(?P<name>[\w:.-]+)(?P<eq>\s*=\s*)(?P<q>[\"'])(?P<value>.*?)(?P=q)",
    re.DOTALL,
)


def _escape(value: str, quote: str) -> str:
    out = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return out.replace(quote, "&quot;" if quote == '"' else "&apos;")


def set_root_attributes(
    xml_text: str, values: dict[str, str], remove: tuple[str, ...] = ()
) -> str:
    """Set and remove attributes on the root element's start tag only, leaving the rest byte for byte.

    Names match case-insensitively; an existing attribute keeps its place, quote style and spelling;
    a new one is added after the last attribute. Raises ValueError when no root start tag is found.
    """
    start = _PROLOG.match(xml_text)
    pos = start.end() if start else 0
    tag = _START_TAG.match(xml_text, pos)
    if tag is None:
        raise ValueError("no root element start tag")
    pending = {k.lower(): (k, v) for k, v in values.items()}
    drop = {r.lower() for r in remove}
    pieces = []
    for attr in _ATTR.finditer(tag.group("attrs")):
        key = attr.group("name").lower()
        if key in drop:
            continue
        if key in pending:
            _, value = pending.pop(key)
            q = attr.group("q")
            pieces.append(
                f"{attr.group('lead')}{attr.group('name')}{attr.group('eq')}{q}{_escape(value, q)}{q}"
            )
        else:
            pieces.append(attr.group(0))
    for name, value in pending.values():
        pieces.append(f' {name}="{_escape(value, chr(34))}"')
    new_tag = f"<{tag.group('tag')}{''.join(pieces)}{tag.group('tail')}"
    return xml_text[: tag.start()] + new_tag + xml_text[tag.end() :]


def rewrite_local_filelist(
    path: Path, workshop_id: str, mod_version: str, game_version: str
) -> None:
    """After a successful upload, update LocalMods' filelist.xml as the game does (PublishTab.cs:535-598).

    Sets modversion, steamworkshopid and gameversion and drops expectedhash and installtime
    (ModProject.DiscardHashAndInstallTime). Every other byte, the BOM and line endings included,
    is kept. Written atomically.
    """
    data = path.read_bytes()
    bom = data.startswith(b"\xef\xbb\xbf")
    text = data[3 if bom else 0 :].decode("utf-8")
    text = set_root_attributes(
        text,
        {
            "modversion": mod_version,
            "steamworkshopid": workshop_id,
            "gameversion": game_version,
        },
        remove=("expectedhash", "installtime"),
    )
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def move_to_done(files: list[Path], folder: Path) -> list[str]:
    """Move used drafts that sit in the mod's text folder into its done/ folder.

    Returns one line per file. A file already in done/ under the same name is left where it is.
    """
    done = folder / "done"
    lines = []
    for path in files:
        if path.parent.resolve() != folder.resolve():
            lines.append(f"left {path} where it is (not in {folder.name})")
            continue
        target = done / path.name
        if target.exists():
            lines.append(f"left {path.name}: done/ already has a file of that name")
            continue
        done.mkdir(exist_ok=True)
        shutil.move(str(path), str(target))
        lines.append(f"moved {path.name} to done/")
    return lines


def game_running() -> bool:
    """Return True when Barotrauma is running or the process check fails."""
    cmd = (
        ["tasklist", "/FI", "IMAGENAME eq Barotrauma.exe", "/FO", "CSV", "/NH"]
        if os.name == "nt"
        else ["ps", "-A", "-o", "comm="]
    )
    try:
        out = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as err:
        print(
            f"could not check whether Barotrauma is running: {err}",
            file=sys.stderr,
        )
        return True
    if out.returncode != 0:
        detail = (out.stderr or out.stdout).strip() or f"exit {out.returncode}"
        print(
            f"could not check whether Barotrauma is running: {detail}",
            file=sys.stderr,
        )
        return True
    if os.name == "nt":
        return "barotrauma.exe" in out.stdout.lower()
    return any(
        Path(line.strip()).name.lower() == "barotrauma"
        for line in out.stdout.splitlines()
    )


_CREATED = re.compile(r"created Workshop item (\d+)")


def run_uploader(exe: Path, args: list[str]) -> dict[str, Any]:
    """Run the uploader and return its JSON result line.

    Its progress text (stderr) is passed through as it comes. When it reports a created item
    there, the id is kept in the result even if the uploader dies before its result line.
    """
    if not exe.is_file():
        return {
            "ok": False,
            "error": f"uploader not built: {exe} (see SKILL.md, 'Build the uploader')",
        }
    sys.stdout.flush()  # keep our lines ahead of the uploader's progress text
    created: str | None = None
    with subprocess.Popen(
        [str(exe), *args],
        cwd=str(exe.parent),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    ) as proc:
        out_lines: list[str] = []
        reader = threading.Thread(
            target=lambda: out_lines.extend(proc.stdout or []), daemon=True
        )
        reader.start()
        for line in proc.stderr or []:
            sys.stderr.write(line)
            sys.stderr.flush()
            m = _CREATED.search(line)
            if m is not None:
                created = m.group(1)
        reader.join()
        code = proc.wait()
    result: dict[str, Any] = {
        "ok": False,
        "error": f"uploader exited {code} without a result line",
    }
    for line in reversed(out_lines):
        line = line.strip()
        if line.startswith("{"):
            try:
                result = json.loads(line)
            except ValueError:
                continue
            result.setdefault("ok", False)
            break
    if created is not None:
        result["created"] = True
        if not result.get("workshopId"):
            result["workshopId"] = created
    return result


def published_version(check: dict[str, Any]) -> str | None:
    """Return modversion from a check result's item metadata ("gameversion=X;modversion=Y")."""
    meta = (check.get("item") or {}).get("metadata") or ""
    for part in str(meta).split(";"):
        key, _, value = part.partition("=")
        if key.strip() == "modversion":
            return value.strip() or None
    return None


def retry_hint(plan: Plan, workshop_id: str) -> str:
    """Explain how to retry a new item whose content upload failed after it was created.

    Call it only when filelist.xml really holds the id: a rerun is then an update, so it
    must name the new-mod files and set the preview and visibility itself.
    """
    parts = [f"publish.py {plan.selector} --yes"]
    for flag, value in (
        ("--description", plan.description),
        ("--change-note", plan.change_note),
        ("--preview", plan.preview),
    ):
        if value is not None:
            parts.append(f'{flag} "{value.resolve()}"')
    if plan.tags:
        parts.append(f'--tags "{", ".join(plan.tags)}"')
    parts.append(f"--visibility {plan.visibility or 'public'}")
    return (
        f"Item {workshop_id} was created and its id written to filelist.xml, so a rerun "
        f"is an update. To retry: {' '.join(parts)}"
    )


def _after_failed_create(plan: Plan, workshop_id: str, now: datetime) -> None:
    """Say how to go on after a new item was created but its upload failed."""
    if plan.local is None:
        return
    filelist = plan.local.folder / "filelist.xml"
    try:
        recorded = layout.filelist_attrs(filelist).get("steamworkshopid")
    except (OSError, ET.ParseError):
        recorded = None
    if recorded == workshop_id:
        print(f"  {retry_hint(plan, workshop_id)}")
    else:
        print(
            f'  Item {workshop_id} was created but NOT recorded: add steamworkshopid="{workshop_id}" '
            f"to {filelist} before rerunning, or the rerun creates a second item."
        )
    if plan.gallery_dir is not None:
        try:
            screens.record_published(
                plan.gallery_dir, workshop_id, [], now, pending=True
            )
        except (OSError, layout.LayoutError) as err:
            print(
                f"  could not record item {workshop_id} in {screens.PUBLISHED_FILE}: {err}"
            )


def check_collection(
    exe: Path, collection_id: str, timeout_minutes: float = DEFAULT_TIMEOUT_MINUTES
) -> tuple[str | None, str | None, str | None]:
    """Read the collection (read-only) and return (title, problem, unchecked).

    problem is set only for a config problem that must stop the add (not a collection, not
    owned, Steam reports an error for that item). unchecked is set when the read itself failed
    or the uploader is too old to tell; the add then still runs and the uploader decides.
    """
    try:
        result = run_uploader(
            exe,
            [
                "check",
                "--item",
                collection_id,
                "--timeout-minutes",
                f"{timeout_minutes:g}",
            ],
        )
    except OSError as err:
        return None, None, str(err)
    error = str(result.get("error") or "")
    if not result.get("ok"):
        if error.startswith(f"Item {collection_id}:"):
            return None, f"Steam reports an error for it ({error})", None
        return None, None, error or str(result)
    if "items" not in result:
        return None, None, STALE_UPLOADER
    item = result.get("item")
    if not isinstance(item, dict):
        return None, None, "Steam returned no item"
    title = str(item.get("title") or "")
    if item.get("error"):
        return title, f"Steam reports an error for it ({item['error']})", None
    if "isCollection" not in item:
        # A build with "items" but no "isCollection" also lacks the uploader's own
        # collection guard, so block the add rather than risk adding to a mod.
        return title, STALE_UPLOADER, None
    if item.get("isCollection") is not True:
        return (
            title,
            f"'{title}' is not a Workshop collection; check collectionId",
            None,
        )
    if item.get("ownedByUser") is not True:
        return (
            title,
            f"'{title}' does not belong to the logged-in Steam account",
            None,
        )
    return title, None, None


def add_to_collection(
    plan: Plan, exe: Path, workshop_id: str, visibility: str | None, timeout_arg: str
) -> None:
    """Add a newly published public item to the configured collection; report, never raise."""
    retry = "run collection.py sync --yes to add it"
    if visibility != "public":
        print(
            f"  collection: not added to {plan.collection_id}: the item is "
            f"{visibility or 'of unknown visibility'}; collection.py sync adds it once it is public"
        )
        return
    if plan.collection_problem is not None:
        fix = (
            "rebuild"
            if plan.collection_problem == STALE_UPLOADER
            else "fix collectionId"
        )
        print(f"  collection: FAILED ({plan.collection_problem}); {fix}, then {retry}")
        return
    unchecked = (
        f"could not check the collection ({plan.collection_unchecked}); "
        if plan.collection_unchecked is not None
        else ""
    )
    try:
        col = run_uploader(
            exe,
            [
                "collection",
                "--id",
                str(plan.collection_id),
                "--add",
                workshop_id,
                "--timeout-minutes",
                timeout_arg,
            ],
        )
    except OSError as err:
        print(f"  collection: FAILED ({unchecked}{err}); {retry}")
        return
    if not col.get("ok"):
        print(f"  collection: FAILED ({unchecked}{col.get('error') or col}); {retry}")
    elif workshop_id in (col.get("added") or []):
        print(f"  collection: added to {plan.collection_id}")
    elif workshop_id in (col.get("alreadyIn") or []):
        print(f"  collection: already in {plan.collection_id}")
    else:
        print(
            f"  collection: FAILED (the uploader did not report {workshop_id} as added: "
            f"{col}); {retry}"
        )


def publish_one(
    plan: Plan,
    exe: Path,
    now: datetime,
    timeout_minutes: float = DEFAULT_TIMEOUT_MINUTES,
) -> bool:
    """Upload one ready plan and do the after-steps. Returns True only when all of it worked."""
    if plan.local is None or plan.text is None:
        raise ValueError("plan is not ready")
    timeout_arg = f"{timeout_minutes:g}"
    live_title: str | None = None
    live_visibility: str | None = None
    if not plan.new:
        check = run_uploader(
            exe,
            [
                "check",
                "--item",
                str(plan.workshop_id),
                "--timeout-minutes",
                timeout_arg,
            ],
        )
        if check.get("ok"):
            item = check.get("item") or {}
            if item.get("ownedByUser") is False:
                print(
                    f"  STOP: item {plan.workshop_id} belongs to another account (a fork?): "
                    "remove steamworkshopid to publish as a new item"
                )
                return False
            live_title = item.get("title")
            live_visibility = item.get("visibility")
            current = published_version(check)
            if current == plan.version:
                print(f"  warning: the Workshop item already says modversion {current}")
        elif plan.pending:
            # The item was created but its first upload failed, so Steam may not list it yet.
            print(
                f"  warning: cannot read item {plan.workshop_id} ({check.get('error', check)}); "
                "going on, as its first upload never finished"
            )
        else:
            print(
                f"  STOP: cannot read item {plan.workshop_id}: {check.get('error', check)}"
            )
            return False
    with tempfile.TemporaryDirectory(
        prefix="baro-publish-", ignore_cleanup_errors=True
    ) as tmp:
        try:
            gallery = screens.prepare(plan.gallery, Path(tmp) / "gallery")
        except (screens.PrepareError, OSError) as err:
            print(f"  STOP: {err}")
            return False
        job_path = Path(tmp) / "job.json"
        job_path.write_text(
            json.dumps(build_job(plan, gallery), indent=2), encoding="utf-8"
        )
        result = run_uploader(
            exe,
            ["publish", "--job", str(job_path), "--timeout-minutes", timeout_arg],
        )
    workshop_id = str(result.get("workshopId") or plan.workshop_id or "")
    if not result.get("ok"):
        print(f"  FAILED: {result.get('result') or result.get('error') or result}")
        if plan.new and result.get("created") and workshop_id:
            _after_failed_create(plan, workshop_id, now)
        return False
    ok = True

    def step(name: str, action: Callable[[], None]) -> None:
        nonlocal ok
        try:
            action()
        except (OSError, layout.LayoutError) as err:
            ok = False
            print(f"  UPLOADED item {workshop_id}, but {name} failed: {err}")

    if plan.gallery_dir is not None:
        gallery_dir = plan.gallery_dir
        step(
            "recording the gallery images",
            lambda: screens.record_published(
                gallery_dir, workshop_id, plan.gallery, now
            ),
        )
    filelist = plan.local.folder / "filelist.xml"
    step(
        f"updating {filelist}",
        lambda: rewrite_local_filelist(
            filelist, workshop_id, plan.version, plan.game_version
        ),
    )
    if ok:
        print(
            f"  filelist.xml: modversion {plan.version}, steamworkshopid {workshop_id}"
        )
    text_folder = plan.text.folder
    used = [p for p in (plan.description, plan.change_note) if p is not None]
    step(
        "moving the text into done/",
        lambda: print(
            "\n".join(f"  {line}" for line in move_to_done(used, text_folder))
        ),
    )
    if (plan.new or plan.pending) and plan.collection_id and workshop_id:
        add_to_collection(
            plan, exe, workshop_id, plan.visibility or live_visibility, timeout_arg
        )
    print(f"  published: {ITEM_URL.format(workshop_id)}")
    if live_title is not None and live_title != plan.title:
        print(
            f"  warning: the Workshop title was '{live_title}'; it is now '{plan.title}'"
        )
    if result.get("needsLegalAgreement"):
        print(
            "  Steam hides the item until you accept the Workshop legal agreement: open the link above."
        )
    return ok


def check_steam(
    plans: list[Plan],
    exe: Path,
    timeout_minutes: float = DEFAULT_TIMEOUT_MINUTES,
) -> int:
    """Print each update's current Workshop state (read-only). Returns the exit code."""
    timeout_arg = f"{timeout_minutes:g}"
    code = 0
    targets = [p for p in plans if p.workshop_id]
    if not targets:
        result = run_uploader(exe, ["check", "--timeout-minutes", timeout_arg])
        print(json.dumps(result))
        return 0 if result.get("ok") else 1
    for plan in targets:
        result = run_uploader(
            exe,
            [
                "check",
                "--item",
                str(plan.workshop_id),
                "--timeout-minutes",
                timeout_arg,
            ],
        )
        head = plan.text.prefix if plan.text else plan.selector
        if not result.get("ok"):
            print(f"== {head}: check failed: {result.get('error', result)}")
            code = 1
            continue
        item = result.get("item") or {}
        if item.get("ownedByUser") is False:
            print(
                f"== {head}: STOP: item {plan.workshop_id} belongs to another account (a fork?): "
                "remove steamworkshopid to publish as a new item"
            )
            code = 1
            continue
        current = published_version(result)
        print(f"== {head}: item {plan.workshop_id} '{item.get('title')}'")
        print(
            f"  tags: {', '.join(item.get('tags') or [])}; visibility: {item.get('visibility')}"
        )
        print(
            f"  published modversion: {current or '?'}; LocalMods modversion: {plan.version}"
        )
        if current == plan.version:
            print("  warning: this version is already published")
    return code


def stop_repeats(plans: list[Plan]) -> None:
    """Stop every plan whose mod an earlier plan already covers.

    Two selectors can name one mod (``18`` and ``"Supply Lines"``). Plans are all built before
    any upload, so both would still read as new and publish two Workshop items.
    """
    seen: dict[object, str] = {}
    for plan in plans:
        keys: list[object] = []
        if plan.local is not None:
            keys.append(("local", plan.local.folder.resolve()))
        if plan.text is not None:
            keys.append(("text", plan.text.folder.resolve(), plan.text.prefix))
        if plan.workshop_id is not None:
            keys.append(("id", plan.workshop_id))
        for key in keys:
            if key in seen:
                plan.problems.append(
                    f"same mod as selector {seen[key]!r}: give each mod only once"
                )
                break
        for key in keys:
            seen.setdefault(key, plan.selector)


def main(argv: list[str] | None = None) -> int:
    """Run the publish command line."""
    layout.use_utf8_output()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "selectors", nargs="+", metavar="SEL", help="mods to publish, e.g. 10 14 06d"
    )
    parser.add_argument(
        "--config",
        type=Path,
        help=f"config file (default: {layout.default_config_path()})",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--yes", action="store_true", help="upload (the default is a dry run)"
    )
    mode.add_argument(
        "--only-check-steam",
        action="store_true",
        help="read the current Workshop items, no upload",
    )
    parser.add_argument(
        "--description", type=Path, help="description file to use (one SEL only)"
    )
    parser.add_argument(
        "--change-note", type=Path, help="change note file to use (one SEL only)"
    )
    parser.add_argument(
        "--preview", type=Path, help="preview image to set (one SEL only)"
    )
    parser.add_argument("--tags", help='tags to set, e.g. "Item, QOL" (one SEL only)')
    parser.add_argument(
        "--mod-dir", type=Path, help="LocalMods folder to upload (one SEL only)"
    )
    parser.add_argument(
        "--visibility", choices=VISIBILITIES, help="set visibility (one SEL only)"
    )
    parser.add_argument(
        "--uploader",
        type=Path,
        default=UPLOADER,
        help=f"uploader exe (default: {UPLOADER})",
    )
    parser.add_argument(
        "--timeout-minutes",
        type=float,
        default=DEFAULT_TIMEOUT_MINUTES,
        help=f"minutes to wait for each Steam call, {MIN_TIMEOUT_MINUTES:g} to {MAX_TIMEOUT_MINUTES:g} (default: {DEFAULT_TIMEOUT_MINUTES:g})",
    )
    args = parser.parse_args(argv)
    if not MIN_TIMEOUT_MINUTES <= args.timeout_minutes <= MAX_TIMEOUT_MINUTES:
        parser.error(
            f"--timeout-minutes must be {MIN_TIMEOUT_MINUTES:g} to {MAX_TIMEOUT_MINUTES:g}"
        )
    ov = Overrides(
        args.description.resolve() if args.description is not None else None,
        args.change_note.resolve() if args.change_note is not None else None,
        args.preview.resolve() if args.preview is not None else None,
        args.tags,
        args.mod_dir.resolve() if args.mod_dir is not None else None,
        args.visibility,
    )
    if len({s.strip().casefold() for s in args.selectors}) != len(args.selectors):
        parser.error("each SEL may be given only once")
    if len(args.selectors) > 1 and any(v is not None for v in vars(ov).values()):
        parser.error(
            "--description, --change-note, --preview, --tags, --mod-dir and --visibility need exactly one SEL"
        )
    try:
        config = layout.load_config(args.config)
        mods = layout.local_mods(Path(config["localMods"]))
        game_version = layout.installed_game_version(Path(config["gameDir"]))
    except layout.LayoutError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    running = game_running()
    plans = [
        plan_mod(config, sel, mods, game_version, ov, game_is_running=running)
        for sel in args.selectors
    ]
    stop_repeats(plans)
    collection_id = config["collectionId"]
    joining = [p for p in plans if p.ok and (p.new or p.pending)]
    if collection_id and joining and not running:
        title, problem, unchecked = check_collection(
            args.uploader, collection_id, args.timeout_minutes
        )
        for plan in joining:
            plan.collection_title = title
            plan.collection_problem = problem
            plan.collection_unchecked = unchecked
    for plan in plans:
        print("\n".join(format_plan(plan)))
    if args.only_check_steam:
        if running:
            print(
                "error: Barotrauma is running; close it before talking to Steam",
                file=sys.stderr,
            )
            return 1
        return check_steam(plans, args.uploader, timeout_minutes=args.timeout_minutes)
    if not args.yes:
        ready = sum(p.ok for p in plans)
        print(
            f"\ndry run: {ready} of {len(plans)} ready; nothing was uploaded (add --yes to publish)"
        )
        return 0 if ready == len(plans) else 1
    code = 0 if all(p.ok for p in plans) else 1
    for plan in plans:
        if not plan.ok:
            continue
        print(f"\n== publishing {plan.text.prefix if plan.text else plan.selector}")
        try:
            if game_running():
                print("  STOP: Barotrauma is running: close the game before publishing")
                code = 1
                continue
            if not publish_one(
                plan,
                args.uploader,
                datetime.now().astimezone(),
                timeout_minutes=args.timeout_minutes,
            ):
                code = 1
        except Exception as err:  # noqa: BLE001
            print(f"  FAILED: unexpected error: {err}")
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
