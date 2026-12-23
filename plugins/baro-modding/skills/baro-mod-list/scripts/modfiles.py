"""Read and write Barotrauma's config_player.xml, Enhanced Mod List's Separators.xml, and mod metadata.

This module is pure standard library and Python 3.10+ compatible on Windows and Linux.
config_player.xml is edited surgically as text so everything outside <regularpackages>
stays byte-identical (encoding, BOM, line endings, attribute layout).
"""

from __future__ import annotations

import difflib
import html
import json
import os
import re
import stat
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypedDict

BOM = b"\xef\xbb\xbf"
SEPARATORS_REL = Path("ModData") / "Enhanced Mod List" / "Separators.xml"
WORKSHOP_REL = Path("WorkshopMods") / "Installed"

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:[/\\]")
_WORKSHOP_KEY = re.compile(
    r"(?:^|/)workshopmods/installed/(\d+)/filelist\.xml$",
    re.IGNORECASE,
)
_LOCAL_KEY = re.compile(r"^localmods/([^/]+)/filelist\.xml$", re.IGNORECASE)
_DLC_KEY = re.compile(r"^dlc/([^/]+)/filelist\.xml$", re.IGNORECASE)

_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_CONTENTPACKAGES_RE = re.compile(
    r"<contentpackages\b[^>]*>.*?</contentpackages>",
    re.DOTALL,
)
_REGULARPACKAGES_RE = re.compile(
    r"<regularpackages\b[^>]*>(?P<body>.*?)</regularpackages>"
    r"|<regularpackages\b[^>]*/\s*>",
    re.DOTALL,
)
_COREPACKAGE_RE = re.compile(r"<corepackage\b(?P<attrs>[^>]*)>")
_ENTRY_TOKEN_RE = re.compile(
    r"<!--(?P<comment>.*?)-->"
    r"|<package\b(?P<attrs>[^>]*?)(?:/>|>\s*</package>)",
    re.DOTALL,
)
_PATH_ATTR_RE = re.compile(
    r"""\bpath\s*=\s*(?P<q>["'])(?P<value>.*?)(?P=q)""",
    re.DOTALL,
)
_XML_MARKUP_RE = re.compile(r"<(?:!--.*?-->|![^-]|\?(?!xml\s))", re.DOTALL)
_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9 _-]+$")
_WINDOWS_RESERVED = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


class ModListError(Exception):
    """A config, file format, or validation problem."""


class ConfigData(TypedDict):
    """Resolved folder paths for the mod-list tool."""

    gameDir: str
    dataDir: str
    stateDir: str
    workshopDir: str


def default_state_dir() -> Path:
    """Return %APPDATA%/baro-mod-list (~/.config/baro-mod-list where APPDATA is unset)."""
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "baro-mod-list"


def default_config_path() -> Path:
    """Return the default config.json path under the state directory."""
    return default_state_dir() / "config.json"


def default_data_dir() -> Path:
    """Return Barotrauma's default user data folder for the current platform."""
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return Path(local_app) / "Daedalic Entertainment GmbH" / "Barotrauma"
        return (
            Path.home()
            / "AppData"
            / "Local"
            / "Daedalic Entertainment GmbH"
            / "Barotrauma"
        )
    return (
        Path.home() / ".local" / "share" / "Daedalic Entertainment GmbH" / "Barotrauma"
    )


def resolve_paths(
    *,
    config_path: Path | None = None,
    game_dir: Path | None = None,
    data_dir: Path | None = None,
    state_dir: Path | None = None,
    workshop_dir: Path | None = None,
) -> ConfigData:
    """Resolve gameDir, dataDir, stateDir and workshopDir from CLI flags and config.json.

    gameDir falls back to the BAROTRAUMA_DIR environment variable. Raises ModListError when
    gameDir cannot be resolved, dataDir does not exist or the config file is invalid.
    workshopDir may not exist: only `update` needs it.
    """
    cfg_path = config_path or default_config_path()
    raw_cfg: dict[str, object] = {}
    if config_path is not None or cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError as err:
            raise ModListError(
                f"no config at {cfg_path}: copy config.example.json there and set gameDir, "
                "or pass --game-dir"
            ) from err
        except (OSError, ValueError) as err:
            raise ModListError(f"cannot read config {cfg_path}: {err}") from err
        if not isinstance(loaded, dict):
            raise ModListError(f"{cfg_path} must hold a JSON object")
        raw_cfg = loaded

    def _opt_str(key: str) -> str | None:
        val = raw_cfg.get(key)
        if val is None:
            return None
        if not isinstance(val, str) or not val.strip():
            raise ModListError(f"{cfg_path}: {key} must be a non-empty path or null")
        return val

    resolved_game = (
        str(game_dir)
        if game_dir is not None
        else (_opt_str("gameDir") or os.environ.get("BAROTRAUMA_DIR", "").strip())
    )
    if not resolved_game:
        raise ModListError(
            f"no gameDir: copy config.example.json to {cfg_path} and set gameDir there, "
            "pass --game-dir, or set BAROTRAUMA_DIR"
        )
    resolved_data = (
        str(data_dir)
        if data_dir is not None
        else (_opt_str("dataDir") or str(default_data_dir()))
    )
    if not Path(resolved_data).is_dir():
        # Going on would edit config_player.xml and leave Separators.xml behind.
        raise ModListError(
            f"dataDir does not exist: {resolved_data} (set dataDir in {cfg_path} to "
            "Barotrauma's user data folder, null for the default, or pass --data-dir)"
        )
    resolved_state = (
        str(state_dir)
        if state_dir is not None
        else (_opt_str("stateDir") or str(default_state_dir()))
    )
    # The game is in <library>/steamapps/common/Barotrauma, its downloads in steamapps/workshop.
    steamapps = Path(os.path.abspath(resolved_game)).parent.parent
    resolved_workshop = (
        str(workshop_dir)
        if workshop_dir is not None
        else (_opt_str("workshopDir") or str(steamapps / "workshop"))
    )
    return ConfigData(
        gameDir=resolved_game,
        dataDir=resolved_data,
        stateDir=resolved_state,
        workshopDir=resolved_workshop,
    )


def loose(name: str) -> str:
    """Return a name for loose comparison: entities decoded, lower case, letters and digits only."""
    return "".join(ch for ch in html.unescape(name).casefold() if ch.isalnum())


def normalize_key(key: str) -> str:
    """Normalize a package key for duplicate/matching checks (forward slashes; casefold on Windows)."""
    norm = key.replace("\\", "/")
    return norm.casefold() if os.name == "nt" else norm


def xml_escape_attr(value: str) -> str:
    """Escape a value for a double-quoted XML attribute, matching .NET XDocument."""
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def sanitize_xml_comment(text: str) -> str:
    """Make text safe inside an XML comment (no '--' sequence and no trailing '-')."""
    cleaned = text.replace("\r", " ").replace("\n", " ")
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "- -")
    if cleaned.endswith("-"):
        cleaned += " "
    return cleaned


def is_junction(path: Path) -> bool:
    """Return True when path is a Windows directory junction (Python 3.10+ safe)."""
    if os.name != "nt":
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    tag = getattr(st, "st_reparse_tag", 0)
    mount_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    return bool(tag == mount_tag)


def is_link_or_junction(path: Path) -> bool:
    """Return True when path is a symlink or a Windows directory junction."""
    return path.is_symlink() or is_junction(path)


def link_target(path: Path) -> str | None:
    """Return the target path of a symlink or Windows junction, or None if not a link."""
    if not is_link_or_junction(path):
        return None
    try:
        target = os.readlink(path)
    except OSError:
        return None
    if os.name == "nt" and target.startswith("\\\\?\\"):
        target = target[4:]
    return target


def unlink_link_or_junction(path: Path) -> None:
    """Remove a symlink or Windows directory junction without touching its target."""
    if is_junction(path):
        os.rmdir(path)
        return
    try:
        os.unlink(path)
    except OSError:
        if os.name == "nt" and path.is_symlink():
            os.rmdir(path)
        else:
            raise


def validate_profile_name(name: str) -> str:
    """Validate a profile name so it stays strictly inside the profiles directory.

    Raises ModListError when the name is empty, has forbidden characters, or is reserved.
    """
    if not name or name != name.strip():
        raise ModListError(
            "profile name must not be empty or have leading/trailing spaces"
        )
    if len(name) > 100:
        raise ModListError("profile name must be 100 characters or fewer")
    if _PROFILE_NAME_RE.match(name) is None:
        raise ModListError(
            f"invalid profile name {name!r}: use only letters, digits, spaces, '-' and '_'"
        )
    if name.upper() in _WINDOWS_RESERVED:
        raise ModListError(f"invalid profile name {name!r}: reserved system name")
    return name


@dataclass(frozen=True)
class PackageEntry:
    """One enabled <package> entry inside config_player.xml's <regularpackages>."""

    key: str
    comment: str | None = None


@dataclass(frozen=True)
class ConfigPlayerDoc:
    """Parsed config_player.xml preserving all surrounding bytes verbatim."""

    path: Path
    raw_bytes: bytes
    bom: bool
    eol: str
    text: str
    block_start: int
    block_end: int
    indent: str
    was_self_closing: bool
    packages: list[PackageEntry]
    core_key: str | None = None  # the package selected as the game's core content
    unknown: str | None = None  # what a rewrite of the block would drop

    @property
    def outside_text(self) -> tuple[str, str]:
        """Return the text before and after <regularpackages>, the game's own settings."""
        return self.text[: self.block_start], self.text[self.block_end :]


def parse_config_player_bytes(
    raw: bytes, path: Path = Path("config_player.xml")
) -> ConfigPlayerDoc:
    """Parse config_player.xml bytes, locating the <regularpackages> block for surgical rewrite.

    Raises ModListError when the file is not UTF-8, or has no or more than one
    <contentpackages> or <regularpackages> outside of comments.
    """
    bom = raw.startswith(BOM)
    try:
        text = raw[len(BOM) if bom else 0 :].decode("utf-8")
    except UnicodeDecodeError as err:
        raise ModListError(f"{path} is not valid UTF-8: {err}") from err
    eol = "\r\n" if "\r\n" in text else "\n"
    # The same length, so a position found here is also the position in text.
    live = _COMMENT_RE.sub(lambda m: "#" * len(m.group()), text)
    for tag in ("contentpackages", "regularpackages"):
        if len(re.findall(rf"<{tag}\b", live)) > 1:
            raise ModListError(f"{path} has more than one <{tag}> block")
    cp = _CONTENTPACKAGES_RE.search(live)
    if cp is None:
        raise ModListError(f"{path} has no <contentpackages> block")
    rp = _REGULARPACKAGES_RE.search(live, cp.start(), cp.end())
    if rp is None:
        raise ModListError(f"{path} has no <regularpackages> block")
    core = _COREPACKAGE_RE.search(live, cp.start(), cp.end())
    core_path = _PATH_ATTR_RE.search(core.group("attrs")) if core else None

    was_self_closing = rp.group("body") is None
    body = "" if was_self_closing else text[rp.start("body") : rp.end("body")]
    before_block = text[: rp.start()]
    packages: list[PackageEntry] = []
    if body:
        pending_comment: str | None = None
        for tok in _ENTRY_TOKEN_RE.finditer(body):
            comment = tok.group("comment")
            if comment is not None:
                pending_comment = comment
                continue
            attrs = tok.group("attrs") or ""
            pm = _PATH_ATTR_RE.search(attrs)
            if pm is None:
                raise ModListError(f"{path}: <package> tag has no path attribute")
            key = html.unescape(pm.group("value"))
            packages.append(PackageEntry(key=key, comment=pending_comment))
            pending_comment = None

    return ConfigPlayerDoc(
        path=path,
        raw_bytes=raw,
        bom=bom,
        eol=eol,
        text=text,
        block_start=rp.start(),
        block_end=rp.end(),
        indent=before_block[len(before_block.rstrip(" \t")) :],
        was_self_closing=was_self_closing,
        packages=packages,
        core_key=html.unescape(core_path.group("value")) if core_path else None,
        unknown=_unknown_in_block(text[rp.start() : rp.end()], body),
    )


def _unknown_in_block(block: str, body: str) -> str | None:
    """Return the first thing in <regularpackages> that a rewrite would drop, or None."""
    tag = block[: block.index(">")].removeprefix("<regularpackages").strip(" \t\r\n/")
    if tag:
        return tag
    left = _ENTRY_TOKEN_RE.sub("", body).strip()
    if left:
        return left
    comment: str | None = None
    for tok in _ENTRY_TOKEN_RE.finditer(body):
        if tok.group("comment") is not None:
            if comment is not None:
                break  # only the comment right above a package is kept, as its name
            comment = tok.group("comment")
            continue
        comment = None
        extra = _PATH_ATTR_RE.sub("", tok.group("attrs"), count=1).strip()
        if extra:
            return extra
    return f"<!--{comment}-->" if comment is not None else None


def load_config_player(game_dir: Path) -> ConfigPlayerDoc:
    """Read and parse <game_dir>/config_player.xml."""
    path = game_dir / "config_player.xml"
    try:
        raw = path.read_bytes()
    except OSError as err:
        raise ModListError(f"cannot read {path}: {err}") from err
    return parse_config_player_bytes(raw, path)


def render_config_player(
    doc: ConfigPlayerDoc, packages: Sequence[PackageEntry]
) -> bytes:
    """Render config_player.xml with only <regularpackages> replaced; all other bytes stay identical."""
    eol = doc.eol
    base = doc.indent
    entry_indent = base + "  "
    attr_indent = base + "    "
    if not packages:
        if doc.was_self_closing:
            block = "<regularpackages />"
        else:
            block = f"<regularpackages>{eol}{base}</regularpackages>"
    else:
        lines = ["<regularpackages>"]
        for pkg in packages:
            if pkg.comment is not None:
                lines.append(
                    f"{entry_indent}<!--{sanitize_xml_comment(pkg.comment)}-->"
                )
            lines.append(f"{entry_indent}<package")
            lines.append(f'{attr_indent}path="{xml_escape_attr(pkg.key)}" />')
        lines.append(f"{base}</regularpackages>")
        block = eol.join(lines)
    new_text = doc.text[: doc.block_start] + block + doc.text[doc.block_end :]
    return (BOM if doc.bom else b"") + new_text.encode("utf-8")


@dataclass
class Separator:
    """One <Separator> section in Enhanced Mod List's Separators.xml."""

    id: str
    title: str
    after: str | None = None
    mods: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SeparatorsDoc:
    """Parsed Separators.xml with formatting metadata preserved for clean rewrites."""

    path: Path
    raw_bytes: bytes
    bom: bool
    eol: str
    trailing_newline: bool
    separators: list[Separator]
    unknown: str | None = None  # what a rewrite of the file would drop


def parse_separators_bytes(
    raw: bytes, path: Path = Path("Separators.xml")
) -> SeparatorsDoc:
    """Parse Separators.xml bytes into a SeparatorsDoc.

    Raises ModListError when the file is not valid UTF-8 or valid ModListSeparators XML.
    """
    bom = raw.startswith(BOM)
    try:
        text = raw[len(BOM) if bom else 0 :].decode("utf-8")
    except UnicodeDecodeError as err:
        raise ModListError(f"{path} is not valid UTF-8: {err}") from err
    eol = "\r\n" if "\r\n" in text else "\n"
    trailing_newline = text.endswith("\n")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as err:
        raise ModListError(f"{path} is not valid XML: {err}") from err
    if root.tag != "ModListSeparators":
        raise ModListError(
            f"{path}: expected <ModListSeparators> root, got <{root.tag}>"
        )
    separators = [
        Separator(
            id=child.attrib.get("id", ""),
            title=child.attrib.get("title", ""),
            after=child.attrib.get("after"),
            mods=[
                m.attrib["key"] for m in child if m.tag == "Mod" and "key" in m.attrib
            ],
        )
        for child in root
        if child.tag == "Separator"
    ]
    return SeparatorsDoc(
        path=path,
        raw_bytes=raw,
        bom=bom,
        eol=eol,
        trailing_newline=trailing_newline,
        separators=separators,
        unknown=_unknown_in_separators(text, root),
    )


def _unknown_in_separators(text: str, root: ET.Element) -> str | None:
    """Return the first thing in Separators.xml that a rewrite would drop, or None."""
    markup = _XML_MARKUP_RE.search(text)
    if markup:  # a comment or the like; "<" cannot occur inside an attribute value
        return markup.group()
    known = {
        "ModListSeparators": ((), "Separator"),
        "Separator": (("id", "title", "after"), "Mod"),
        "Mod": (("key",), None),
    }
    for parent in root.iter():
        attributes, child_tag = known[parent.tag]
        for name in parent.attrib:
            if name not in attributes:
                return f"attribute {name!r} on <{parent.tag}>"
        if parent.tag == "Mod" and "key" not in parent.attrib:
            return "a <Mod> without a key"
        for child in parent:
            if child.tag != child_tag:
                return f"<{child.tag}> inside <{parent.tag}>"
        for loose_text in (parent.text, *(child.tail for child in parent)):
            if loose_text and loose_text.strip():
                return f"text {loose_text.strip()!r} inside <{parent.tag}>"
    return None


def separators_path(data_dir: Path) -> Path:
    """Return <data_dir>/ModData/Enhanced Mod List/Separators.xml."""
    return data_dir / SEPARATORS_REL


def load_separators(data_dir: Path) -> SeparatorsDoc | None:
    """Load Separators.xml if present, or return None when the file does not exist."""
    path = separators_path(data_dir)
    if not path.exists():
        return None
    try:
        raw = path.read_bytes()
    except OSError as err:
        raise ModListError(f"cannot read {path}: {err}") from err
    return parse_separators_bytes(raw, path)


def render_separators(
    separators: Sequence[Separator],
    *,
    bom: bool = True,
    eol: str = "\r\n",
    trailing_newline: bool = False,
) -> bytes:
    """Render Separators.xml in Enhanced Mod List's exact XML shape."""
    root = "<ModListSeparators>" if separators else "<ModListSeparators />"
    lines = ['<?xml version="1.0" encoding="utf-8"?>', root]
    for sep in separators:
        after_attr = (
            f' after="{xml_escape_attr(sep.after)}"' if sep.after is not None else ""
        )
        head = (
            f'  <Separator id="{xml_escape_attr(sep.id)}" '
            f'title="{xml_escape_attr(sep.title)}"{after_attr}'
        )
        if sep.mods:
            lines.append(f"{head}>")
            for key in sep.mods:
                lines.append(f'    <Mod key="{xml_escape_attr(key)}" />')
            lines.append("  </Separator>")
        else:
            lines.append(f"{head} />")
    if separators:
        lines.append("</ModListSeparators>")
    text = eol.join(lines) + (eol if trailing_newline else "")
    return (BOM if bom else b"") + text.encode("utf-8")


def key_kind(key: str) -> str:
    """Classify a package key as 'local', 'workshop', 'dlc', or 'other'."""
    norm = key.replace("\\", "/")
    if _LOCAL_KEY.match(norm):
        return "local"
    if _WORKSHOP_KEY.search(norm):
        return "workshop"
    if _DLC_KEY.match(norm):
        return "dlc"
    return "other"


def key_local_folder(key: str) -> str | None:
    """Return the LocalMods subfolder name from a LocalMods package key, or None."""
    m = _LOCAL_KEY.match(key.replace("\\", "/"))
    return m.group(1) if m is not None else None


def key_workshop_id(key: str) -> str | None:
    """Return the Workshop item id from a WorkshopMods package key, or None."""
    m = _WORKSHOP_KEY.search(key.replace("\\", "/"))
    return m.group(1) if m is not None else None


def resolve_filelist_path(game_dir: Path, key: str) -> Path:
    """Resolve a package key from config_player.xml to its filelist.xml path on disk."""
    if _WINDOWS_DRIVE.match(key) or Path(key).is_absolute():
        return Path(key)
    return game_dir / Path(key)


def fold_name(name: str) -> str:
    """Return a folder name as the file system compares it."""
    return name.casefold() if os.name == "nt" else name


def local_folders_used(game_dir: Path, keys: Iterable[str]) -> set[str]:
    """Return the LocalMods folders, as folded names, that these package keys load from.

    Real locations are compared as well as the usual key, so an absolute or oddly spelled
    path counts, and so does a folder that an enabled link points at.
    """
    used: set[Path] = set()
    names: set[str] = set()
    for key in keys:
        folder = key_local_folder(key)
        if folder is not None:
            names.add(fold_name(folder))
        home = resolve_filelist_path(game_dir, key.replace("\\", "/")).parent
        used |= {Path(os.path.abspath(home)), Path(os.path.realpath(home))}
    used |= {parent for home in used for parent in home.parents}
    root = game_dir / "LocalMods"
    for entry in root.iterdir() if root.is_dir() else ():
        if used & {Path(os.path.abspath(entry)), Path(os.path.realpath(entry))}:
            names.add(fold_name(entry.name))
    return names


def read_filelist_attrs(path: Path) -> dict[str, str]:
    """Read root attributes of a filelist.xml with lower-case keys.

    Raises ModListError when the file cannot be read or parsed.
    """
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError, LookupError, ValueError) as err:
        # LookupError and ValueError: an encoding Python does not know or cannot use here.
        raise ModListError(str(err)) from err
    return {k.lower(): v for k, v in root.attrib.items()}


def filelist_problem(game_dir: Path, key: str) -> str | None:
    """Return why the game could not load the package behind a key, or None."""
    path = resolve_filelist_path(game_dir, key)
    if not path.is_file():
        return f"filelist missing on disk: {key} (expected {path})"
    try:
        read_filelist_attrs(path)
    except ModListError as err:
        return f"filelist cannot be read: {key} ({err})"
    return None


@dataclass(frozen=True)
class InstalledMod:
    """A discovered package in LocalMods, WorkshopMods/Installed, or DLC."""

    kind: str  # "local" | "workshop" | "dlc"
    key: str
    folder: Path
    folder_name: str
    name: str
    version: str
    workshop_id: str | None
    has_filelist: bool
    filelist_error: str | None = None
    is_core: bool = False
    is_link: bool = False
    is_junction_link: bool = False
    link_target: str | None = None


@dataclass(frozen=True)
class TwinMatch:
    """Pairing between a local mod and a Workshop mod."""

    twin: InstalledMod
    by: str  # "id" | "name"


@dataclass
class ModCatalog:
    """All discovered installed mods and their local <-> workshop twin pairings."""

    local: list[InstalledMod]
    workshop: list[InstalledMod]
    dlc: list[InstalledMod]
    by_key: dict[str, InstalledMod]
    by_norm_key: dict[str, InstalledMod]
    twins: dict[str, list[TwinMatch]]

    @property
    def all_mods(self) -> list[InstalledMod]:
        """Return all installed mods across local, workshop and DLC."""
        return [*self.local, *self.workshop, *self.dlc]

    def lookup(self, key: str) -> InstalledMod | None:
        """Find an installed mod by exact key, falling back to normalized key or workshop id."""
        hit = self.by_key.get(key) or self.by_norm_key.get(normalize_key(key))
        if hit is not None:
            return hit
        wid = key_workshop_id(key)
        if wid is not None:
            for mod in self.workshop:
                if mod.workshop_id == wid or mod.folder_name == wid:
                    return mod
        return None


def _scan_mod_dir(root: Path, kind: str, key_prefix: str) -> list[InstalledMod]:
    if not root.is_dir():
        return []
    mods: list[InstalledMod] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        if entry.name.startswith("."):
            continue
        junction = is_junction(entry)
        sym = entry.is_symlink()
        if not entry.is_dir() and not junction and not sym:
            continue
        if sym and entry.is_file():
            continue  # a link to a plain file; broken and folder links stay listed
        target = link_target(entry)
        filelist = entry / "filelist.xml"
        key = f"{key_prefix}/{entry.name}/filelist.xml"
        name = ""
        version = ""
        wid: str | None = (
            entry.name if kind == "workshop" and entry.name.isdigit() else None
        )
        has_filelist = False
        is_core = False
        err_text: str | None = None
        if filelist.is_file():
            try:
                attrs = read_filelist_attrs(filelist)
            except ModListError as err:
                err_text = str(err)
                print(
                    f"note: skipped unreadable {filelist}: {err}",
                    file=sys.stderr,
                )
            else:
                has_filelist = True
                name = attrs.get("name", "")
                version = attrs.get("modversion", "")
                raw_id = attrs.get("steamworkshopid", "").strip()
                if raw_id and raw_id != "0":  # the game writes 0 for "not published"
                    wid = raw_id
                is_core = attrs.get("corepackage", "").strip().casefold() == "true"
        mods.append(
            InstalledMod(
                kind=kind,
                key=key,
                folder=entry,
                folder_name=entry.name,
                name=name,
                version=version,
                workshop_id=wid,
                has_filelist=has_filelist,
                filelist_error=err_text,
                is_core=is_core,
                is_link=sym or junction,
                is_junction_link=junction,
                link_target=target,
            )
        )
    return mods


def build_catalog(game_dir: Path, data_dir: Path) -> ModCatalog:
    """Discover installed LocalMods, WorkshopMods, and DLC, and pair local/workshop twins."""
    local = _scan_mod_dir(game_dir / "LocalMods", "local", "LocalMods")
    ws_root = data_dir / WORKSHOP_REL
    # Not resolve(): keys must match the ones in config_player.xml, which spell out the
    # usual data folder; a linked folder would give a second path for the same mod.
    ws_prefix = f"{Path(os.path.abspath(data_dir)).as_posix()}/WorkshopMods/Installed"
    workshop = _scan_mod_dir(ws_root, "workshop", ws_prefix)
    dlc = _scan_mod_dir(game_dir / "DLC", "dlc", "DLC")

    by_key: dict[str, InstalledMod] = {}
    by_norm_key: dict[str, InstalledMod] = {}
    for mod in (*local, *workshop, *dlc):
        by_key[mod.key] = mod
        by_norm_key[normalize_key(mod.key)] = mod

    ws_by_id: dict[str, list[InstalledMod]] = {}
    ws_by_loose: dict[str, list[InstalledMod]] = {}
    for ws in workshop:
        if ws.workshop_id:
            ws_by_id.setdefault(ws.workshop_id, []).append(ws)
        if ws.folder_name.isdigit() and ws.folder_name != ws.workshop_id:
            ws_by_id.setdefault(ws.folder_name, []).append(ws)
        if loose(ws.name):
            ws_by_loose.setdefault(loose(ws.name), []).append(ws)

    twins: dict[str, list[TwinMatch]] = {}

    def _add_twin(a: InstalledMod, b: InstalledMod, by: str) -> None:
        a_list = twins.setdefault(a.key, [])
        if not any(t.twin.key == b.key for t in a_list):
            a_list.append(TwinMatch(twin=b, by=by))
        b_list = twins.setdefault(b.key, [])
        if not any(t.twin.key == a.key for t in b_list):
            b_list.append(TwinMatch(twin=a, by=by))

    for loc in local:
        matched_id = False
        if loc.workshop_id and loc.workshop_id in ws_by_id:
            for ws in ws_by_id[loc.workshop_id]:
                _add_twin(loc, ws, "id")
            matched_id = True
        if not matched_id and loc.workshop_id is None and loc.name:
            for ws in ws_by_loose.get(loose(loc.name), []):
                _add_twin(loc, ws, "name")

    return ModCatalog(
        local=local,
        workshop=workshop,
        dlc=dlc,
        by_key=by_key,
        by_norm_key=by_norm_key,
        twins=twins,
    )


@dataclass(frozen=True)
class EnabledModInfo:
    """Enriched information about one enabled package in load order."""

    index: int
    entry: PackageEntry
    kind: str
    name: str
    filelist_path: Path
    filelist_exists: bool
    installed: InstalledMod | None
    section_index: int | None  # titles can repeat, so they do not identify a section
    section_title: str | None
    twins: list[TwinMatch]


@dataclass
class StateAnalysis:
    """Full status report and problem classification for config_player.xml + Separators.xml."""

    config_doc: ConfigPlayerDoc
    separators_doc: SeparatorsDoc | None
    catalog: ModCatalog
    enabled: list[EnabledModInfo]
    inactive_separator_keys: list[tuple[str, str]]  # (section title, key)
    separator_problems: list[str]
    config_problems: list[str]
    disk_problems: list[str]
    unknown_content: list[str]
    enabled_local_folders: set[str]  # folded names
    unused_local: list[InstalledMod]

    @property
    def problems(self) -> list[str]:
        """Return all status problems in display order."""
        return [
            *self.disk_problems,
            *self.config_problems,
            *self.separator_problems,
            *self.unknown_content,
        ]

    @property
    def enabled_keys(self) -> set[str]:
        """Return the normalized key of every enabled package and of its installed copy.

        The two differ when config_player.xml reaches a Workshop mod by another path.
        """
        keys = {normalize_key(m.entry.key) for m in self.enabled}
        return keys | {
            normalize_key(m.installed.key)
            for m in self.enabled
            if m.installed is not None
        }


@dataclass
class SeparatorCheck:
    """How a separator layout fits a load order."""

    problems: list[str] = field(default_factory=list)
    inactive_keys: list[tuple[str, str]] = field(default_factory=list)
    key_to_section: dict[str, int] = field(default_factory=dict)


def find_duplicate_packages(packages: Sequence[PackageEntry]) -> list[str]:
    """Return one problem line for each package key listed again."""
    problems: list[str] = []
    seen: dict[str, int] = {}
    for idx, pkg in enumerate(packages):
        first = seen.setdefault(normalize_key(pkg.key), idx)
        if first != idx:
            problems.append(
                f"duplicate enabled package in config_player.xml: {pkg.key} "
                f"(positions {first + 1} and {idx + 1})"
            )
    return problems


def check_separators(
    packages: Sequence[PackageEntry], separators: Sequence[Separator]
) -> SeparatorCheck:
    """Check that each section's enabled mods sit together and in load order."""
    check = SeparatorCheck()
    key_to_index: dict[str, int] = {}
    for idx, pkg in enumerate(packages):
        key_to_index.setdefault(pkg.key, idx)
    seen_sep: dict[str, str] = {}
    last_enabled_idx = -1
    last_enabled_label = ""
    first_sep_start: int | None = None

    for sep_idx, sep in enumerate(separators):
        sep_enabled_indices: list[tuple[int, str]] = []
        for key in sep.mods:
            nk = normalize_key(key)
            if nk in seen_sep:
                check.problems.append(
                    f"duplicate key in Separators.xml: {key} "
                    f"(in '{seen_sep[nk]}' and '{sep.title}')"
                )
            else:
                seen_sep[nk] = sep.title
            if key not in key_to_index:
                check.inactive_keys.append((sep.title, key))
                continue
            cfg_idx = key_to_index[key]
            check.key_to_section.setdefault(key, sep_idx)
            sep_enabled_indices.append((cfg_idx, key))
            if cfg_idx < last_enabled_idx:
                check.problems.append(
                    f"separator '{sep.title}' key {key} (pos {cfg_idx + 1}) is out of order "
                    f"after {last_enabled_label} (pos {last_enabled_idx + 1})"
                )
            else:
                last_enabled_idx = cfg_idx
                last_enabled_label = f"'{sep.title}' {key}"

        if sep_enabled_indices:
            indices = [i for i, _ in sep_enabled_indices]
            lo, hi = min(indices), max(indices)
            if first_sep_start is None:
                first_sep_start = lo
            if hi - lo + 1 != len(set(indices)):
                in_sep = set(indices)
                interleaved = [
                    packages[i].comment or packages[i].key
                    for i in range(lo, hi + 1)
                    if i not in in_sep
                ]
                check.problems.append(
                    f"section '{sep.title}' enabled mods are not contiguous "
                    f"(positions {lo + 1}..{hi + 1}; interleaved: {', '.join(interleaved)})"
                )
        elif first_sep_start is None:
            if sep.after is None:
                first_sep_start = 0
            elif sep.after in key_to_index:
                first_sep_start = key_to_index[sep.after] + 1

    if first_sep_start is not None:
        for idx, pkg in enumerate(packages):
            if idx >= first_sep_start and pkg.key not in check.key_to_section:
                label = pkg.comment or pkg.key
                check.problems.append(
                    f"enabled mod in no section below the first separator: "
                    f"{label} ({pkg.key}, pos {idx + 1})"
                )
    return check


def analyze_state(
    game_dir: Path,
    config_doc: ConfigPlayerDoc,
    separators_doc: SeparatorsDoc | None,
    catalog: ModCatalog,
) -> StateAnalysis:
    """Analyze enabled packages, separators, twins, unused local mods, and all problems."""
    disk_problems: list[str] = []
    sections = separators_doc.separators if separators_doc is not None else []
    check = check_separators(config_doc.packages, sections)

    enabled_infos: list[EnabledModInfo] = []
    local_by_place = {Path(os.path.abspath(m.folder)): m for m in catalog.local}
    for idx, pkg in enumerate(config_doc.packages):
        fl_path = resolve_filelist_path(game_dir, pkg.key)
        fl_exists = fl_path.is_file()
        disk_problem = filelist_problem(game_dir, pkg.key)
        if disk_problem is not None:
            disk_problems.append(f"enabled package {disk_problem}")
        inst = catalog.lookup(pkg.key) or local_by_place.get(
            Path(os.path.abspath(fl_path.parent))
        )
        kind = inst.kind if inst is not None else key_kind(pkg.key)
        name = (
            (inst.name if inst is not None and inst.name else None)
            or pkg.comment
            or pkg.key
        )
        twins = catalog.twins.get(inst.key, []) if inst is not None else []
        section = check.key_to_section.get(pkg.key)
        enabled_infos.append(
            EnabledModInfo(
                index=idx,
                entry=pkg,
                kind=kind,
                name=name,
                filelist_path=fl_path,
                filelist_exists=fl_exists,
                installed=inst,
                section_index=section,
                section_title=sections[section].title if section is not None else None,
                twins=twins,
            )
        )

    loaded_keys = [pkg.key for pkg in config_doc.packages]
    if config_doc.core_key is not None:
        loaded_keys.append(config_doc.core_key)
    enabled_local_folders = local_folders_used(game_dir, loaded_keys)
    unknown_content = [
        f"{doc.path.name} holds something this tool does not know and would drop: "
        f"{' '.join(doc.unknown.split())[:80]}"
        for doc in (config_doc, separators_doc)
        if doc is not None and doc.unknown is not None
    ]

    return StateAnalysis(
        config_doc=config_doc,
        separators_doc=separators_doc,
        catalog=catalog,
        enabled=enabled_infos,
        inactive_separator_keys=check.inactive_keys,
        separator_problems=check.problems,
        config_problems=find_duplicate_packages(config_doc.packages),
        disk_problems=disk_problems,
        unknown_content=unknown_content,
        enabled_local_folders=enabled_local_folders,
        unused_local=[
            mod
            for mod in catalog.local
            if fold_name(mod.folder_name) not in enabled_local_folders
        ],
    )


def resolve_enabled_selector(
    analysis: StateAnalysis, selector: str
) -> tuple[EnabledModInfo | None, str | None]:
    """Resolve a selector against enabled packages.

    Returns (match, error_message). Tries the full key, then a Workshop id, then a name or
    folder; the first of these that matches decides, and more than one match is an error.
    """
    sel = selector.strip()
    if not sel:
        return None, "empty mod selector"
    sel_norm = normalize_key(sel)

    # 1. Exact/normalized full key match.
    exact = [m for m in analysis.enabled if normalize_key(m.entry.key) == sel_norm]
    if len(exact) == 1:
        return exact[0], None
    if len(exact) > 1:
        return None, f"{selector!r}: matches several enabled entries ({len(exact)})"

    # 2. Workshop id match (digits only).
    if sel.isascii() and sel.isdigit():
        id_hits = [
            m
            for m in analysis.enabled
            if key_workshop_id(m.entry.key) == sel
            or (m.installed is not None and m.installed.workshop_id == sel)
        ]
        if len(id_hits) == 1:
            return id_hits[0], None
        if len(id_hits) > 1:
            desc = "; ".join(f"{m.name} [{m.kind}] ({m.entry.key})" for m in id_hits)
            return None, f"{selector!r}: matches several enabled mods: {desc}"

    # 3. Loose filelist/comment name or LocalMods/DLC folder name.
    want_loose = loose(sel)
    want_cf = sel.casefold()
    hits: list[EnabledModInfo] = []
    seen: set[int] = set()
    for m in analysis.enabled:
        folder = key_local_folder(m.entry.key) or (
            m.installed.folder_name if m.installed is not None else None
        )
        matched = (
            (want_loose and loose(m.name) == want_loose)
            or (
                want_loose
                and m.entry.comment is not None
                and loose(m.entry.comment) == want_loose
            )
            or (folder is not None and folder.casefold() == want_cf)
        )
        if matched and m.index not in seen:
            hits.append(m)
            seen.add(m.index)

    if len(hits) == 1:
        return hits[0], None
    if len(hits) > 1:
        desc = "; ".join(f"{m.name} [{m.kind}] ({m.entry.key})" for m in hits)
        return None, f"{selector!r}: matches several enabled mods: {desc}"

    near = _near_enabled(analysis.enabled, sel)
    hint = "; ".join(f"{m.name} [{m.kind}]" for m in near) or "none"
    return None, f"{selector!r}: no enabled mod matches (near matches: {hint})"


def both_copies_error(
    selector: str, copies: Sequence[InstalledMod], note: str = ""
) -> str:
    """Return the message that asks for --local or --workshop and lists the copies."""
    desc = "; ".join(f"{m.name or m.folder_name} [{m.kind}] ({m.key})" for m in copies)
    return (
        f"{selector!r}: both local and workshop copies exist{note}; "
        f"pass --local or --workshop: {desc}"
    )


def resolve_installed_selector(
    catalog: ModCatalog,
    selector: str,
    *,
    kind_filter: str | None = None,
) -> tuple[InstalledMod | None, str | None]:
    """Resolve a selector against installed mods, optionally filtered by 'local' or 'workshop'.

    Returns (match, error_message). Tries the full key, then a Workshop id, then a name or
    folder; the first of these that matches decides, and more than one match is an error,
    also when they are the local and the Workshop copy of one mod.
    """
    sel = selector.strip()
    if not sel:
        return None, "empty mod selector"
    pool = [m for m in catalog.all_mods if kind_filter is None or m.kind == kind_filter]
    sel_norm = normalize_key(sel)

    # 1. Full key match.
    exact = [m for m in pool if normalize_key(m.key) == sel_norm]
    if len(exact) == 1:
        return exact[0], None

    # 2. Workshop id match (digits only).
    if sel.isascii() and sel.isdigit():
        id_hits = [
            m
            for m in pool
            if m.workshop_id == sel or (m.kind == "workshop" and m.folder_name == sel)
        ]
        if len(id_hits) == 1:
            return id_hits[0], None
        if len(id_hits) > 1:
            desc = "; ".join(
                f"{m.name or m.folder_name} [{m.kind}] ({m.key})" for m in id_hits
            )
            return None, f"{selector!r}: matches several installed mods: {desc}"

    # 3. Loose name or folder name.
    want_loose = loose(sel)
    want_cf = sel.casefold()
    hits: list[InstalledMod] = []
    seen_keys: set[str] = set()
    for m in pool:
        matched = (want_loose and m.name and loose(m.name) == want_loose) or (
            m.folder_name.casefold() == want_cf
        )
        if matched and m.key not in seen_keys:
            hits.append(m)
            seen_keys.add(m.key)

    if len(hits) == 1:
        return hits[0], None
    if len(hits) > 1:
        kinds = {m.kind for m in hits}
        desc = "; ".join(
            f"{m.name or m.folder_name} [{m.kind}] ({m.key})" for m in hits
        )
        if kinds == {"local", "workshop"} and kind_filter is None:
            return None, both_copies_error(selector, hits)
        return None, f"{selector!r}: matches several installed mods: {desc}"

    near = _near_installed(pool, sel)
    hint = "; ".join(f"{m.name or m.folder_name} [{m.kind}]" for m in near) or "none"
    extra = f" ({kind_filter} only)" if kind_filter else ""
    return None, f"{selector!r}: no installed mod{extra} matches (near matches: {hint})"


def section_label(separators: Sequence[Separator], index: int | None) -> str:
    """Return a section's title, with its place in the list when another one shares it."""
    if index is None:
        return "(no section)"
    title = separators[index].title
    shared = sum(sep.title == title for sep in separators) > 1
    return f"{title} (separator {index + 1})" if shared else title


def resolve_separator_selector(
    separators: Sequence[Separator], title: str
) -> tuple[int | None, str | None]:
    """Resolve a separator title (exact case-insensitive, then loose). Returns (index, error)."""
    want = title.strip()
    if not want:
        return None, "empty section title"
    exact = [
        i for i, sep in enumerate(separators) if sep.title.casefold() == want.casefold()
    ]
    if len(exact) == 1:
        return exact[0], None
    if len(exact) > 1:
        names = ", ".join(repr(separators[i].title) for i in exact)
        return None, f"{title!r}: matches several sections: {names}"
    want_loose = loose(want)
    fuzzy = [
        i
        for i, sep in enumerate(separators)
        if want_loose and loose(sep.title) == want_loose
    ]
    if len(fuzzy) == 1:
        return fuzzy[0], None
    if len(fuzzy) > 1:
        names = ", ".join(repr(separators[i].title) for i in fuzzy)
        return None, f"{title!r}: matches several sections: {names}"
    avail = ", ".join(repr(s.title) for s in separators) or "none"
    return None, f"{title!r}: no section matches (available: {avail})"


def _near_enabled(
    mods: Sequence[EnabledModInfo], query: str, count: int = 3
) -> list[EnabledModInfo]:
    want = loose(query)
    if not want:
        return []
    scored = sorted(
        (
            (
                difflib.SequenceMatcher(None, want, loose(m.name)).ratio(),
                m.index,
                m,
            )
            for m in mods
        ),
        key=lambda t: (-t[0], t[1]),
    )
    return [m for ratio, _, m in scored if ratio >= 0.45][:count]


def _near_installed(
    mods: Sequence[InstalledMod], query: str, count: int = 3
) -> list[InstalledMod]:
    want = loose(query)
    if not want:
        return []
    scored = sorted(
        (
            (
                max(
                    difflib.SequenceMatcher(None, want, loose(m.name)).ratio(),
                    difflib.SequenceMatcher(None, want, loose(m.folder_name)).ratio(),
                ),
                m.key,
                m,
            )
            for m in mods
        ),
        key=lambda t: (-t[0], t[1]),
    )
    return [m for ratio, _, m in scored if ratio >= 0.45][:count]


def use_utf8_output() -> None:
    """Make stdout and stderr UTF-8 so non-ASCII mod names and paths print cleanly when piped."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (ValueError, OSError):
                pass
