"""Read the publisher's config and the Workshop text layout: selectors, drafts and LocalMods packages.

The layout (one folder per mod under textRoot, drafts at the top level, published text in done/) is
described in ../SKILL.md. Nothing here writes a file; publish.py, checks.py and screens.py do
the writing.
"""

from __future__ import annotations

import difflib
import html
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypedDict

CONFIG_KEYS = ("gameDir", "localMods", "textRoot", "previewRoot", "screenshotRoot")
DRAFT_KINDS = ("description", "change note")
CHECKS_KIND = "in-game checks"
VERSION = r"\d+(?:\.\d+)+"

_FOLDER = re.compile(r"^(?P<num>\d+)\s+(?P<name>.+)$")
_SELECTOR = re.compile(r"^(?P<num>\d+)(?P<letter>[a-z]?)$", re.IGNORECASE)
_DRAFT = re.compile(
    r"^(?P<prefix>(?P<num>\d+)(?P<letter>[a-z]?) (?P<name>.+)) - "
    r"(?P<kind>description|change note)(?P<rest>.*)\.txt$",
    re.IGNORECASE,
)
# The record of a package's in-game checks (checks.py): always versioned, and Markdown, not page text.
# Its version is any modversion a file name can hold, such as "1.0 beta".
_CHECKS = re.compile(
    rf"^(?P<prefix>\d+(?P<letter>[a-z]?) .+) - {CHECKS_KIND} (?P<version>[^<>:\"/\\|?*\x00-\x1f]+)\.md$",
    re.IGNORECASE,
)
_REST_VERSION = re.compile(rf"^ (?P<version>{VERSION})(?: \((?P<tags>[^()]*)\))?$")
_REST_TAGS = re.compile(r"^[^()]*\((?P<tags>[^()]*)\)$")


class Config(TypedDict):
    """The user's config file (see config.example.json)."""

    gameDir: str
    localMods: str
    textRoot: str
    previewRoot: str
    screenshotRoot: str
    steamScreenshots: str | None
    collectionId: str | None
    collectionText: str | None


class LayoutError(Exception):
    """A config, selector or layout problem that stops the command or one mod."""


def is_workshop_id(value: str) -> bool:
    """Return True when value is a positive 64-bit unsigned Workshop item id string.

    Leading zeros are refused, as the uploader refuses them.
    """
    return (
        value.isascii()
        and value.isdigit()
        and len(value) <= 20
        and not value.startswith("0")
        and int(value) < (1 << 64)
    )


def default_config_path() -> Path:
    """Return %APPDATA%/baro-workshop-publish/config.json (~/.config/... where APPDATA is unset)."""
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "baro-workshop-publish" / "config.json"


def load_config(path: Path | None = None) -> Config:
    """Load and check the config file.

    Raises LayoutError when the file is missing, is not JSON, or lacks a required key.
    """
    path = path or default_config_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as err:
        raise LayoutError(
            f"no config at {path}: copy config.example.json there and fill in your folders"
        ) from err
    except (OSError, ValueError) as err:
        raise LayoutError(f"cannot read the config {path}: {err}") from err
    if not isinstance(data, dict):
        raise LayoutError(f"{path} must hold a JSON object")
    missing = [
        k for k in CONFIG_KEYS if not isinstance(data.get(k), str) or not data[k]
    ]
    if missing:
        raise LayoutError(f"{path} is missing {', '.join(missing)}")
    shots = data.get("steamScreenshots")
    if shots is not None and not isinstance(shots, str):
        raise LayoutError(f"{path}: steamScreenshots must be a folder path or null")
    collection_id = data.get("collectionId")
    if collection_id is not None and (
        not isinstance(collection_id, str) or not is_workshop_id(collection_id)
    ):
        raise LayoutError(
            f"{path}: collectionId must be a Workshop item id string or null"
        )
    collection_text = data.get("collectionText")
    if collection_text is not None and (
        not isinstance(collection_text, str) or not collection_text.strip()
    ):
        raise LayoutError(f"{path}: collectionText must be a file path or null")
    return Config(
        gameDir=data["gameDir"],
        localMods=data["localMods"],
        textRoot=data["textRoot"],
        previewRoot=data["previewRoot"],
        screenshotRoot=data["screenshotRoot"],
        steamScreenshots=shots,
        collectionId=collection_id,
        collectionText=collection_text,
    )


def loose(name: str) -> str:
    """Return a name for loose comparison: entities decoded, lower case, letters and digits only."""
    return "".join(ch for ch in html.unescape(name).casefold() if ch.isalnum())


@dataclass(frozen=True)
class Draft:
    """One description, change note or in-game checks file named by the layout's rules."""

    path: Path
    prefix: str
    letter: str
    kind: str
    version: str | None
    tags: str | None


def parse_draft(path: Path) -> Draft | None:
    """Parse a draft file name, or return None when it is none of the layout's kinds."""
    checks = _CHECKS.match(path.name)
    if checks is not None:
        return Draft(
            path=path,
            prefix=checks.group("prefix"),
            letter=checks.group("letter").lower(),
            kind=CHECKS_KIND,
            version=checks.group("version"),
            tags=None,
        )
    m = _DRAFT.match(path.name)
    if m is None:
        return None
    rest = m.group("rest")
    version = tags = None
    vm = _REST_VERSION.match(rest)
    tm = _REST_TAGS.match(rest)
    if vm is not None:
        version, tags = vm.group("version"), vm.group("tags")
    elif tm is not None:
        tags = tm.group("tags")
    return Draft(
        path=path,
        prefix=m.group("prefix"),
        letter=m.group("letter").lower(),
        kind=m.group("kind").lower(),
        version=version,
        tags=tags,
    )


def _drafts(folder: Path) -> list[Draft]:
    if not folder.is_dir():
        return []
    found = (parse_draft(p) for p in sorted(folder.iterdir()) if p.is_file())
    return [d for d in found if d is not None]


def folder_prefixes(folder: Path) -> set[str]:
    """Return every lettered package prefix found in `folder` or its `done/` subfolder."""
    return {d.prefix for d in _drafts(folder) + _drafts(folder / "done") if d.letter}


@dataclass
class ModText:
    """A selected package: its text folder, file-name prefix and drafts.

    `drafts` also holds checks records under an older name of the mod, so they stay in sight.
    """

    folder: Path
    prefix: str
    drafts: list[Draft] = field(default_factory=list)
    done: list[Draft] = field(default_factory=list)

    @property
    def name(self) -> str:
        """The mod name: the prefix without its `NN ` or `NNx ` number."""
        return re.sub(r"^\d+[a-z]? ", "", self.prefix, flags=re.IGNORECASE)


def text_folders(text_root: Path) -> list[Path]:
    """Return the numbered mod folders under textRoot, sorted by name."""
    if not text_root.is_dir():
        raise LayoutError(f"textRoot {text_root} is not a folder")
    return sorted(
        p for p in text_root.iterdir() if p.is_dir() and _FOLDER.match(p.name)
    )


def resolve_selector(text_root: Path, selector: str) -> ModText:
    """Resolve `10`, `16d` or a folder or mod name to one package's text.

    Raises LayoutError when nothing matches, when several folders match, or when a folder
    holds several lettered packages and the selector names none of them.
    """
    folders = []
    for f in text_folders(text_root):
        fm = _FOLDER.match(f.name)
        if fm is not None:
            folders.append((f, int(fm.group("num")), fm.group("name")))
    sm = _SELECTOR.match(selector.strip())
    letter = ""
    if sm is not None:
        num = int(sm.group("num"))
        letter = sm.group("letter").lower()
        hits = [f for f, n, _ in folders if n == num]
    else:
        want = loose(selector)
        hits = [f for f, _, name in folders if want in (loose(f.name), loose(name))]
        if not hits:
            for f, _, _ in folders:
                for d in _drafts(f) + _drafts(f / "done"):
                    if want in (loose(d.prefix), loose(ModText(f, d.prefix).name)):
                        hits.append(f)
                        letter = d.letter
                        break
    if not hits:
        raise LayoutError(f"{selector}: no folder in {text_root} matches")
    if len(hits) > 1:
        raise LayoutError(
            f"{selector}: several folders match: {', '.join(f.name for f in hits)}"
        )
    folder = hits[0]
    top, done = _drafts(folder), _drafts(folder / "done")
    # A checks record names the package only when no text does: one left from before the mod was
    # renamed must not stop it.
    prefixes: list[str] = []
    for drafts, records in ((top, False), (done, False), (top, True), (done, True)):
        prefixes = prefixes or sorted(
            {
                d.prefix
                for d in drafts
                if d.letter == letter and (d.kind == CHECKS_KIND) == records
            }
        )
    if letter and not prefixes:
        raise LayoutError(f"{selector}: no {letter} package drafts in {folder.name}")
    if not letter:
        lettered = sorted({d.prefix for d in top + done if d.letter})
        if lettered and not prefixes:
            raise LayoutError(
                f"{selector}: {folder.name} holds several packages "
                f"({', '.join(lettered)}); add the letter, e.g. {lettered[0].split()[0]}"
            )
    if len(prefixes) > 1:
        raise LayoutError(
            f"{selector}: drafts in {folder.name} use several names: {', '.join(prefixes)}"
        )
    prefix = prefixes[0] if prefixes else folder.name
    return ModText(
        folder=folder,
        prefix=prefix,
        drafts=[
            d
            for d in top
            if d.prefix == prefix or (d.kind == CHECKS_KIND and d.letter == letter)
        ],
        done=[d for d in done if d.prefix == prefix],
    )


def filelist_attrs(path: Path) -> dict[str, str]:
    """Return the root attributes of a filelist.xml with lower-case keys (values entity-decoded)."""
    root = ET.parse(path).getroot()
    return {k.lower(): v for k, v in root.attrib.items()}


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


@dataclass(frozen=True)
class LocalMod:
    """A package in LocalMods."""

    folder: Path
    name: str
    version: str
    workshop_id: str | None
    attrs: dict[str, str]


def local_mods(local_root: Path) -> list[LocalMod]:
    """Read every LocalMods/*/filelist.xml; unreadable ones are skipped with a note on stderr."""
    if not local_root.is_dir():
        raise LayoutError(f"localMods {local_root} is not a folder")
    mods = []
    for filelist in sorted(local_root.glob("*/filelist.xml")):
        try:
            attrs = filelist_attrs(filelist)
        except (OSError, ET.ParseError) as err:
            print(f"note: skipped unreadable {filelist}: {err}", file=sys.stderr)
            continue
        mods.append(
            LocalMod(
                folder=filelist.parent,
                name=attrs.get("name", ""),
                version=attrs.get("modversion", ""),
                workshop_id=attrs.get("steamworkshopid") or None,
                attrs=attrs,
            )
        )
    return mods


def match_local_mod(
    mods: list[LocalMod], mod_name: str, known_id: str | None = None
) -> list[LocalMod]:
    """Return the packages for a mod: by the known Workshop id first, then by loose name.

    With a known id (recorded after an earlier publish), packages carrying that id win; the
    name decides only when no package has it.
    """
    if known_id:
        by_id = [m for m in mods if m.workshop_id == known_id]
        if by_id:
            return by_id
    want = loose(mod_name)
    return [m for m in mods if loose(m.name) == want]


def package_at(mods: list[LocalMod], folder: Path) -> list[LocalMod]:
    """Return the package in `folder` (inside LocalMods or not), or nothing when it has none."""
    found = [m for m in mods if m.folder.resolve() == folder.resolve()]
    if not found and (folder / "filelist.xml").is_file():
        found = [
            m
            for m in local_mods(folder.parent)
            if m.folder.resolve() == folder.resolve()
        ]
    return found


def near_matches(mods: list[LocalMod], mod_name: str, count: int = 3) -> list[LocalMod]:
    """Return up to `count` packages whose names look like the mod name, best first."""
    want = loose(mod_name)
    scored = sorted(
        (
            (
                difflib.SequenceMatcher(None, want, loose(m.name)).ratio(),
                m.folder.name,
                m,
            )
            for m in mods
        ),
        key=lambda t: (-t[0], t[1]),
    )
    return [m for ratio, _, m in scored if ratio >= 0.5][:count]


def installed_game_version(game_dir: Path) -> str:
    """Read the installed game version from Barotrauma.deps.json (`"Barotrauma/<ver>"`)."""
    deps = game_dir / "Barotrauma.deps.json"
    try:
        text = deps.read_text(encoding="utf-8-sig")
    except OSError as err:
        raise LayoutError(f"cannot read {deps}: {err}") from err
    m = re.search(rf'"Barotrauma/({VERSION})"', text)
    if m is None:
        raise LayoutError(f"{deps} names no Barotrauma/<version>")
    return m.group(1)


def use_utf8_output() -> None:
    """Make stdout and stderr UTF-8, so names and paths in any language print when piped."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (ValueError, OSError):
                pass
