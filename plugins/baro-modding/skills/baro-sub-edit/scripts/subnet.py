"""Netlist and prefab metadata helpers for decompressed Barotrauma sub XML.

Item prefabs are read at run time from the user's own game install (and from
mod folders the user names); nothing from the game is stored here.
"""

from __future__ import annotations

import collections
import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET

PrefabMap = dict[str, dict[str, object]]


def load(path: Path | str) -> ET.Element:
    """Parse a decompressed UTF-8 submarine XML file into an `ElementTree` root.

    Args:
        path: Path to the decompressed XML file.

    Returns:
        Root `<Submarine>` element.
    """
    xml_text = Path(path).read_bytes().decode("utf-8-sig")
    return ET.fromstring(xml_text)


def _determine_prefab_identifier(elem: ET.Element) -> str | None:
    """Resolve an `<Item>` prefab identifier, matching `ItemPrefab.DetermineIdentifier`.

    Legacy items with no explicit `identifier` attribute receive
    `legacyitem_<name without spaces>` (`ItemPrefab.cs:1172-1190`).

    Args:
        elem: Candidate `<Item>` XML element.

    Returns:
        Identifier string, or `None` if the element is not an identifiable item prefab.
    """
    idf = elem.get("identifier")
    if idf:
        return idf
    name = elem.get("name") or ""
    if not name:
        return None
    category_tokens = {
        tok.strip().lower()
        for tok in (elem.get("category") or "").split(",")
        if tok.strip()
    }
    if "legacy" in category_tokens:
        return f"legacyitem_{name.replace(' ', '')}"
    return None


def _scan_items_root(root: ET.Element, rel_file: str, prefab_map: PrefabMap) -> None:
    """Add every item prefab under one parsed items file to `prefab_map`.

    Args:
        root: Root element of an items XML file.
        rel_file: File path recorded in each entry (relative, for display).
        prefab_map: Mapping updated in place, keyed by lowercase identifier.
    """

    def visit(elem: ET.Element) -> None:
        idf = _determine_prefab_identifier(elem)
        if idf and (
            elem.find("Sprite") is not None
            or elem.find("sprite") is not None
            or elem.get("variantof")
        ):
            pins: dict[str, list[object]] = {}
            for cp in elem.iter():
                if cp.tag.lower() == "connectionpanel":
                    for pin in cp:
                        if pin.tag.lower() in ("input", "output"):
                            pin_name = pin.get("name")
                            if pin_name:
                                pins[pin_name] = [
                                    pin.tag.lower(),
                                    int(pin.get("maxwires", "5")),
                                ]
            prefab_map[idf.lower()] = {
                "file": rel_file,
                "tags": elem.get("tags") or elem.get("Tags") or "",
                "pins": pins,
                "variantof": elem.get("variantof"),
                "tag": elem.tag,
                "comps": [c.tag for c in elem],
            }
            return
        for child in elem:
            visit(child)

    if root.tag.lower() == "item":
        visit(root)
    else:
        for child in root:
            visit(child)


def game_dir_from(game_dir: Path | str | None = None) -> Path:
    """Return the game folder: `game_dir` if given, else `BAROTRAUMA_DIR`.

    Raises:
        RuntimeError: If neither names an existing folder.
    """
    raw = str(game_dir).strip() if game_dir else os.environ.get("BAROTRAUMA_DIR", "").strip()
    if not raw:
        raise RuntimeError(
            "no game folder: pass --game <Barotrauma folder> or set BAROTRAUMA_DIR"
        )
    path = Path(raw)
    if not path.is_dir():
        raise RuntimeError(f"game folder does not exist: {path}")
    return path


def game_version_key(game_path: Path) -> str:
    """Return the installed game's version text: Vanilla's `gameversion` and each DLC's versions."""
    parts: list[str] = []
    for filelist in [game_path / "Content" / "ContentPackages" / "Vanilla.xml"] + sorted(
        game_path.glob("DLC/*/filelist.xml")
    ):
        try:
            root = ET.parse(filelist).getroot()
        except (ET.ParseError, OSError):
            parts.append(f"{filelist.parent.name}=?")
            continue
        # A DLC can update without a new game version, so both count.
        version = "/".join(v for v in (root.get("gameversion"), root.get("modversion")) if v)
        parts.append(f"{root.get('name') or filelist.parent.name}={version}")
    return "; ".join(parts)


def _read_cache(cache_path: Path) -> dict[str, object] | None:
    """Return the cache's `{"game_dir", "version", "prefabs"}`, or None if unreadable.

    A bare prefab map (an older cache) has no game folder or version, so it is
    used only when no game folder is named.
    """
    try:
        with cache_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("prefabs"), dict):
        return data
    return {"prefabs": data}


def prefabs(
    cache: Path | str | None = None,
    game_dir: Path | str | None = None,
) -> PrefabMap:
    """Load item prefab metadata from a JSON cache or scan the game install.

    Args:
        cache: Optional path to a JSON prefab cache file. It records the game
            folder and version it was built from; it is used when they match the
            game folder, and rebuilt when they differ. With no game folder given
            at all, an existing cache is used as it is.
        game_dir: Game folder; defaults to `BAROTRAUMA_DIR`.

    Returns:
        Mapping from lowercase item identifier to prefab metadata dictionary.

    Raises:
        RuntimeError: If no cache exists and the game folder is unset or invalid,
            if any game XML file fails to parse, or if zero prefabs are discovered.
    """
    cache_path = Path(cache) if cache else None
    cached = _read_cache(cache_path) if cache_path is not None and cache_path.exists() else None
    no_game = not (str(game_dir).strip() if game_dir else os.environ.get("BAROTRAUMA_DIR", "").strip())
    if cached is not None and no_game:
        return dict(cached["prefabs"])  # type: ignore[arg-type]

    game_path = game_dir_from(game_dir)
    folder, version = str(game_path.resolve()), game_version_key(game_path)
    if cached is not None and cached.get("game_dir") == folder and cached.get("version") == version:
        return dict(cached["prefabs"])  # type: ignore[arg-type]
    prefab_map: PrefabMap = {}
    parse_errors: list[str] = []

    for sub_dir in ("Content", "DLC"):
        base = game_path / sub_dir
        if not base.is_dir():
            continue
        for xml_path in sorted(base.rglob("*.xml")):
            try:
                root = ET.parse(xml_path).getroot()
            except (ET.ParseError, OSError) as err:
                rel = xml_path.relative_to(game_path).as_posix()
                parse_errors.append(f"{rel}: {err}")
                continue
            if root.tag.lower() not in ("items", "item"):
                continue
            _scan_items_root(root, xml_path.relative_to(game_path).as_posix(), prefab_map)

    if parse_errors:
        sample = "; ".join(parse_errors[:5])
        more = f" (+{len(parse_errors) - 5} more)" if len(parse_errors) > 5 else ""
        raise RuntimeError(
            f"Failed to parse {len(parse_errors)} Barotrauma XML file(s): {sample}{more}"
        )

    if not prefab_map:
        raise RuntimeError(f"No item prefabs found under {game_path}; check the game folder")

    if cache_path is not None:
        payload = json.dumps({"game_dir": folder, "version": version, "prefabs": prefab_map}).encode("utf-8")
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_name(cache_path.name + ".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, cache_path)
    return prefab_map


def mod_prefabs(mod_dir: Path | str) -> tuple[tuple[str, ...], PrefabMap]:
    """Load the item prefabs a mod's `filelist.xml` lists.

    Args:
        mod_dir: The mod folder (the one holding `filelist.xml`).

    Returns:
        `(package names, prefab map)`: the names are the package `name` then its
        `altnames`, any of which a sub may require (`ContentPackage.cs:444-452`,
        `NameMatches` at `:546-547`); the map has the same form as `prefabs`.

    Raises:
        RuntimeError: If the filelist or a listed items file cannot be read.
    """
    folder = Path(mod_dir)
    filelist = folder / "filelist.xml"
    try:
        package = ET.parse(filelist).getroot()
    except (ET.ParseError, OSError) as err:
        raise RuntimeError(f"Failed to read {filelist}: {err}") from err
    name = (package.get("name") or "").strip()
    altnames = [n.strip() for n in (package.get("altnames") or "").split(",") if n.strip()]
    if not name and altnames:
        name = altnames[0]  # the game names the package after its first altname
    if not name:
        raise RuntimeError(f"{filelist} has no package name")
    names = tuple(dict.fromkeys([name] + altnames))
    prefab_map: PrefabMap = {}
    for entry in package:
        if entry.tag.lower() != "item":
            continue
        raw = (entry.get("file") or "").strip().replace("\\", "/")
        if not raw.lower().startswith("%moddir%"):
            continue
        rel = raw[len("%moddir%"):].lstrip("/")
        path = folder / rel
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError) as err:
            raise RuntimeError(f"Failed to read {path}: {err}") from err
        _scan_items_root(root, rel, prefab_map)
    return names, prefab_map


class Sub:
    """Lightweight read-only netlist view of a decompressed Barotrauma XML submarine."""

    def __init__(self, path: Path | str) -> None:
        self.root = load(path)
        self.byid: dict[str | None, ET.Element] = {}
        self.dups: list[str | None] = []
        for elem in self.root:
            eid = elem.get("ID")
            if eid in self.byid:
                self.dups.append(eid)
            self.byid[eid] = elem
        self.items = [elem for elem in self.root if elem.tag == "Item"]
        self.wires = {
            elem.get("ID"): elem for elem in self.items if elem.find("Wire") is not None
        }
        self.wend: dict[str | None, list[tuple[ET.Element, str | None, str]]] = (
            collections.defaultdict(list)
        )
        for elem in self.items:
            cp = elem.find("ConnectionPanel")
            if cp is None:
                continue
            for pin in cp:
                if pin.tag in ("input", "output"):
                    for lnk in pin.findall("link"):
                        self.wend[lnk.get("w")].append((elem, pin.get("name"), pin.tag))

    def name(self, elem: ET.Element) -> str:
        """Return `#ID identifier` display label for an element."""
        return f"#{elem.get('ID')} {elem.get('identifier')}"

    def peers(
        self,
        elem: ET.Element,
        pin: str | None,
    ) -> list[tuple[ET.Element | None, str | None, str | None, str | None]]:
        """Return wired peer endpoints for `pin` on `elem`."""
        out: list[tuple[ET.Element | None, str | None, str | None, str | None]] = []
        cp = elem.find("ConnectionPanel")
        if cp is None:
            return out
        for p in cp:
            if p.get("name") == pin and p.tag in ("input", "output"):
                for lnk in p.findall("link"):
                    wid = lnk.get("w")
                    for other, opin, okind in self.wend[wid]:
                        if other is elem and opin == pin:
                            continue
                        out.append((other, opin, okind, wid))
                    if len(self.wend[wid]) < 2:
                        out.append((None, "DANGLING", None, wid))
        return out
