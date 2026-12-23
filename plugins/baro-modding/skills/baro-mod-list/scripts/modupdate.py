"""Find Workshop mods whose installed copy is behind Steam's download, and install those downloads.

The game does this when the player presses its update button. Here the folder in
WorkshopMods/Installed is replaced in place, so the mod list files never change.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import TypeAlias

import modfiles
import modops

APP_ID = "602960"
CURRENT = "current"
READY = "update ready"
WAITING = "waiting for Steam"
UNKNOWN = "unknown"
STAGING_REL = Path("WorkshopMods") / "baro-mod-list-staging"
BUILD_SCRIPT = Path(__file__).resolve().parent / "build_install.ps1"
BUILD_TIMEOUT = 900  # seconds, for one mod
# The game marks a copy it is still making with this file, and deletes marked folders at its start.
COPY_INDICATOR = ".copying"
CODE_SUFFIXES = frozenset({".lua", ".cs", ".dll", ".xml"})  # stale ones can still load
OLDEST_GAME_VERSION = (0, 18, 3, 0)  # for older mods the game also rewrites paths
DEFAULT_MOD_VERSION = "1.0.0"  # what the game takes when modversion is missing
FIRST_INSTALL = "no installed copy yet; the game does first installs"
STRANDED = "an update that did not finish left its only copy in the staging folder, see the note"
# How the game writes a time in words: "2021Y 02M 20D 21HR 07MIN 29SEC UTC+2:30".
_GAME_DATE = re.compile(
    r"(\d+)Y (\d+)M (\d+)D (\d+)HR (\d+)MIN (\d+)SEC(?: UTC(?:([+-])(\d+)(?::(\d+))?)?)?",
    re.ASCII | re.IGNORECASE,
)

KeyValues: TypeAlias = "dict[str, str | KeyValues]"
FileStats: TypeAlias = "dict[str, tuple[int, int]]"  # (size, mtime_ns) by relative path
_ESCAPES = {"\\": "\\", '"': '"', "n": "\n", "t": "\t"}


# --- Steam's metadata ---------------------------------------------------------


def _tokens(text: str) -> Iterator[tuple[str, str]]:
    """Yield ("{", ""), ("}", "") and ("text", value) from Valve KeyValues text."""

    def bad(what: str) -> modfiles.ModListError:
        return modfiles.ModListError(
            f"{what} on line {text.count(chr(10), 0, pos) + 1}"
        )

    pos = 0
    while pos < len(text):
        char = text[pos]
        if char.isspace():
            pos += 1
            continue
        if char in "{}":
            yield char, ""
            pos += 1
            continue
        if char != '"':
            raise bad(f"unexpected {char!r}")
        pos += 1
        value: list[str] = []
        while text[pos : pos + 1] != '"':
            char = text[pos : pos + 1]
            if char == "\\":
                pos += 1
                char = _ESCAPES.get(text[pos : pos + 1], "")
                if not char:
                    raise bad("unknown escape")
            if not char:
                raise bad("a string without an end")
            value.append(char)
            pos += 1
        yield "text", "".join(value)
        pos += 1


def parse_keyvalues(text: str) -> KeyValues:
    """Parse Valve KeyValues text such as an .acf file.

    Raises ModListError on anything but quoted names with a quoted value or a block.
    """
    root: KeyValues = {}
    open_blocks = [root]
    name: str | None = None
    for kind, value in _tokens(text):
        block = open_blocks[-1]
        if kind == "}":
            if name is not None:
                raise modfiles.ModListError(f"{name!r} has no value")
            if len(open_blocks) == 1:
                raise modfiles.ModListError("a '}' too many")
            open_blocks.pop()
        elif name is None:
            if kind == "{":
                raise modfiles.ModListError("a block without a name")
            if value in block:
                raise modfiles.ModListError(f"{value!r} is there twice")
            name = value
        else:
            if kind == "{":
                child: KeyValues = {}
                block[name] = child
                open_blocks.append(child)
            else:
                block[name] = value
            name = None
    if name is not None or len(open_blocks) > 1:
        raise modfiles.ModListError("the text ends too early")
    return root


@dataclass(frozen=True)
class SteamItem:
    """What Steam's metadata says about one Workshop item; None where it says nothing."""

    manifest: str | None  # of the download on disk
    latest_manifest: str | None
    latest_time: int | None
    size: int | None = None  # of the download on disk, in bytes


def _number(block: KeyValues, name: str) -> str | None:
    value = block.get(name)
    if isinstance(value, str) and value.isascii() and value.isdigit() and int(value):
        return value
    return None


def _sub_block(block: KeyValues, name: str) -> KeyValues:
    value = block.get(name, {})
    if isinstance(value, str):
        raise modfiles.ModListError(f"{name!r} is not a block")
    return value


def acf_path(workshop_dir: Path) -> Path:
    """Return where Steam keeps its metadata about the game's Workshop items."""
    return workshop_dir / f"appworkshop_{APP_ID}.acf"


def load_steam_items(workshop_dir: Path) -> dict[str, SteamItem]:
    """Read appworkshop_602960.acf from Steam's workshop folder, by Workshop id.

    Raises ModListError when the folder or file is missing, or the file is malformed.
    """
    if not workshop_dir.is_dir():
        raise modfiles.ModListError(
            f"no Steam workshop folder at {workshop_dir}: set workshopDir in the config file "
            "or pass --workshop-dir (it is steamapps/workshop of the library Barotrauma is in)"
        )
    path = acf_path(workshop_dir)
    try:
        app = _sub_block(
            parse_keyvalues(path.read_text(encoding="utf-8-sig")), "AppWorkshop"
        )
        if app.get("appid") != APP_ID:
            raise modfiles.ModListError(f"it is not about app {APP_ID}")
        on_disk = _sub_block(app, "WorkshopItemsInstalled")
        details = _sub_block(app, "WorkshopItemDetails")
        items: dict[str, SteamItem] = {}
        for item_id in {*on_disk, *details}:
            detail = _sub_block(details, item_id)
            latest_time = _number(detail, "latest_timeupdated")
            size = _number(_sub_block(on_disk, item_id), "size")
            items[item_id] = SteamItem(
                manifest=_number(_sub_block(on_disk, item_id), "manifest"),
                latest_manifest=_number(detail, "latest_manifest"),
                latest_time=int(latest_time) if latest_time else None,
                size=int(size) if size else None,
            )
    except (OSError, ValueError, modfiles.ModListError) as err:
        raise modfiles.ModListError(f"cannot read Steam's {path}: {err}") from err
    return items


# --- State of each mod --------------------------------------------------------


@dataclass
class ModUpdate:
    """One Workshop mod: how its installed copy compares with Steam's download."""

    id: str
    name: str
    folder: Path  # the installed copy
    download: Path
    enabled: bool = False
    named: bool = False  # asked for by name
    state: str = UNKNOWN
    reason: str = ""  # behind the states "waiting for Steam" and "unknown"
    refusal: str = ""  # why this tool does not install an update that is ready
    installed_version: str = ""
    new_version: str = ""
    install_time_missing: bool = False
    # For an update that is ready:
    item: SteamItem | None = None
    game_version: str = ""
    download_files: FileStats = field(default_factory=dict)
    installed_files: FileStats = field(default_factory=dict)
    dropped: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    # After the run:
    updated: bool = False
    error: str = ""
    old_copy: Path | None = None

    @property
    def installable(self) -> bool:
        """Return True when `update --yes` installs this one."""
        return self.state == READY and not self.refusal

    @property
    def label(self) -> str:
        """Return the name and Workshop id."""
        return f"{self.name} [{self.id}]"


def _version(text: str) -> tuple[int, ...] | None:
    """Parse a version the way .NET compares it: a missing part is lower than 0."""
    parts = [part.strip() for part in text.split(".")]
    if not 2 <= len(parts) <= 4 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    return (*map(int, parts), *(-1,) * (4 - len(parts)))


def _install_time(text: str) -> int | None:
    """Return an installtime in Unix seconds, from either form the game reads, else None."""
    text = text.strip()
    if text.isascii() and text.isdigit():
        return int(text) or None
    match = _GAME_DATE.fullmatch(text)
    if match is None:
        return None
    sign, zone_hours, zone_minutes = match.groups()[6:]
    try:
        zone = timedelta(hours=int(zone_hours or 0), minutes=int(zone_minutes or 0))
        year, month, day, hour, minute, second = map(int, match.groups()[:6])
        local = datetime(year, month, day, hour, minute, second)
        utc = local + zone if sign == "-" else local - zone
        return (utc - datetime(1970, 1, 1)) // timedelta(seconds=1)
    except (ValueError, OverflowError):  # not a real date
        return None


def _is_newer(new: str, old: str) -> bool | None:
    """Return whether one modversion is above another, or None when they cannot be compared."""
    if new.strip() == old.strip():
        return False
    numbers: list[list[int]] = []
    for text in (new, old):
        parts = [part.strip() for part in text.split(".")]
        if not all(part.isascii() and part.isdigit() for part in parts):
            return None
        found = [int(part) for part in parts]
        while found and not found[-1]:
            found.pop()  # 1.2 and 1.2.0 are the same version
        numbers.append(found)
    return numbers[0] > numbers[1]


def read_game_version(game_dir: Path) -> str:
    """Return the game's version from Vanilla.xml, or an empty string when it cannot be read."""
    path = game_dir / "Content" / "ContentPackages" / "Vanilla.xml"
    try:
        found = modfiles.read_filelist_attrs(path).get("gameversion", "")
    except modfiles.ModListError:
        return ""  # it only stands in for a mod that names no gameversion
    return found if _version(found) else ""


def _shipped(download_files: Collection[str]) -> set[str]:
    """Return the files of a download the game installs: no part of the path starts with a dot."""
    return {
        rel
        for rel in download_files
        if not any(p.startswith(".") for p in rel.split("/"))
    }


def _split_leftovers(
    installed_files: Collection[str], shipped: Collection[str]
) -> tuple[list[str], list[str]]:
    """Return (dropped, kept): what is installed now and not in the new version."""
    new_files = {modfiles.fold_name(rel) for rel in shipped}
    new_folders = {str(p) for rel in new_files for p in PurePosixPath(rel).parents}
    dropped: list[str] = []
    kept: list[str] = []
    for rel in sorted(installed_files):
        path = PurePosixPath(modfiles.fold_name(rel))
        if str(path) in new_files:
            continue
        in_the_way = str(path) in new_folders or any(
            str(parent) in new_files for parent in path.parents
        )
        code = path.suffix.lower() in CODE_SUFFIXES
        (dropped if code or in_the_way else kept).append(rel)
    return dropped, kept


def _plan_ready(mod: ModUpdate, attrs: dict[str, str], own_game_version: str) -> None:
    """Fill in what an install would do, or why this tool refuses it."""
    for what, folder in (("installed copy", mod.folder), ("download", mod.download)):
        if modfiles.is_link_or_junction(folder):
            mod.refusal = f"the {what} is a link ({folder})"
            return
    if not attrs.get("name", "").strip():
        mod.refusal = "the download has no name in its filelist.xml"
        return
    mod.game_version = attrs.get("gameversion", "")
    if _version(mod.game_version) is None:
        mod.game_version = own_game_version  # as the game does
    version = _version(mod.game_version)
    if version is None:
        mod.refusal = (
            "the download names no gameversion, and the game's own was not found"
        )
        return
    if version < OLDEST_GAME_VERSION:
        mod.refusal = (
            f"made for game version {mod.game_version}, which needs the game's old path "
            "fixes; let the game install it"
        )
        return
    mod.download_files, links, _ = modops._scan_no_follow(mod.download)
    mod.installed_files, more_links, _ = modops._scan_no_follow(mod.folder)
    if links or more_links:
        mod.refusal = f"there is a link inside: {(links + more_links)[0]}"
        return
    size = sum(file_size for file_size, _ in mod.download_files.values())
    if mod.item is not None and mod.item.size not in (None, size):
        mod.refusal = (
            f"the download has {size} bytes and Steam says {mod.item.size}, so it is not "
            "complete; let Steam verify the game's files"
        )
        return
    mod.dropped, mod.kept = _split_leftovers(
        mod.installed_files, _shipped(mod.download_files)
    )


def _examine(mod: ModUpdate, item: SteamItem | None, own_game_version: str) -> None:
    """Set the state of a mod that has an installed copy."""
    if not (mod.id.isascii() and mod.id.isdigit()):
        mod.reason = "the name of its folder is not a Workshop id"
        return
    try:
        installed = modfiles.read_filelist_attrs(mod.folder / "filelist.xml")
    except modfiles.ModListError as err:
        mod.reason = f"the installed filelist.xml cannot be read ({err})"
        return
    mod.installed_version = installed.get("modversion") or DEFAULT_MOD_VERSION
    if (mod.folder / COPY_INDICATOR).exists():
        mod.reason = "the game did not finish installing it, and deletes this copy when it starts"
        return
    if item is None or item.latest_manifest is None or item.latest_time is None:
        mod.reason = "Steam's metadata does not say what the latest version is"
        return
    if item.manifest is None:
        mod.reason = "Steam has not downloaded it"
        return
    if item.manifest != item.latest_manifest:
        mod.state = WAITING
        mod.reason = (
            "a newer version is not downloaded yet; let Steam finish downloading"
        )
        return
    if not mod.download.is_dir():
        mod.reason = f"the download is missing ({mod.download})"
        return
    try:
        new = modfiles.read_filelist_attrs(mod.download / "filelist.xml")
    except modfiles.ModListError as err:
        mod.reason = f"the filelist.xml of the download cannot be read ({err})"
        return
    mod.item = item
    mod.new_version = new.get("modversion") or DEFAULT_MOD_VERSION
    install_time = _install_time(installed.get("installtime", ""))
    if install_time is not None:
        behind = item.latest_time > install_time
    else:
        # The game takes such a copy as up to date. A folder copied in by hand has none.
        mod.install_time_missing = True
        newer = _is_newer(mod.new_version, mod.installed_version)
        if newer is None or _is_newer(mod.installed_version, mod.new_version):
            # A copy put there by hand can be ahead of the download: never go back.
            mod.reason = (
                "install time missing, and the installed copy looks newer than the download"
                if newer is False
                else "install time missing, and the versions do not say which copy is newer"
            )
            return
        behind = newer
    mod.state = READY if behind else CURRENT
    if behind:
        try:
            _plan_ready(mod, new, own_game_version)
        except OSError as err:  # such as a file that vanished while it was read
            mod.refusal = f"its files cannot be read ({err})"


@dataclass
class UpdatePlan:
    """The mods that were looked at, and the selectors that named none."""

    mods: list[ModUpdate] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)  # messages
    not_enabled: int = 0  # installed mods left out because no mod was named

    @property
    def ready(self) -> list[ModUpdate]:
        """Return the mods `update --yes` installs."""
        return [mod for mod in self.mods if mod.installable]

    @property
    def stopped_by_name(self) -> bool:
        """Return True when a mod asked for by name cannot be updated."""
        return bool(self.unmatched) or any(
            mod.named and mod.state != CURRENT and not mod.installable
            for mod in self.mods
        )


def _enabled_folders(analysis: modfiles.StateAnalysis) -> dict[str, str]:
    """Return the names of the enabled Workshop mods by their folder in WorkshopMods/Installed.

    A Workshop mod selected as the game's core package is one of them.
    """
    folders = {_folder(m): m.name for m in analysis.enabled if m.kind == "workshop"}
    core_key = analysis.config_doc.core_key or ""
    core_id = modfiles.key_workshop_id(core_key)
    if core_id is not None:
        core = analysis.catalog.lookup(core_key)
        folders[core.folder_name if core else core_id] = (core and core.name) or core_id
    return folders


def _folder(mod: modfiles.EnabledModInfo) -> str:
    if mod.installed is not None:
        return mod.installed.folder_name
    return modfiles.key_workshop_id(mod.entry.key) or ""


def plan_updates(
    analysis: modfiles.StateAnalysis,
    items: dict[str, SteamItem],
    selectors: Sequence[str],
    *,
    game_dir: Path,
    data_dir: Path,
    workshop_dir: Path,
) -> UpdatePlan:
    """Compare the enabled Workshop mods, or the ones named, with Steam's downloads."""
    plan = UpdatePlan()
    enabled = _enabled_folders(analysis)
    installed_ids = {mod.folder_name for mod in analysis.catalog.workshop}
    stranded = stranded_ids(data_dir)
    names: dict[str, str] = {}  # by folder name, which is the Workshop id
    if not selectors:
        names = enabled
        plan.not_enabled = len(installed_ids - enabled.keys())
    for selector in selectors:
        hit, _ = modfiles.resolve_enabled_selector(analysis, selector)
        if hit is not None and hit.kind == "workshop":
            names[_folder(hit)] = hit.name
            continue
        mod, err = modfiles.resolve_installed_selector(
            analysis.catalog, selector, kind_filter="workshop"
        )
        if mod is not None:
            names[mod.folder_name] = mod.name
        elif selector.strip() in stranded:
            plan.unmatched.append(f"{selector!r}: {STRANDED}")
        elif selector.strip() in items:
            plan.unmatched.append(f"{selector!r}: {FIRST_INSTALL}")
        else:
            plan.unmatched.append(err or f"{selector!r}: no installed mod matches")

    own_game_version = read_game_version(game_dir)
    for mod_id, name in names.items():
        update = ModUpdate(
            id=mod_id,
            name=name or mod_id,
            folder=data_dir / modfiles.WORKSHOP_REL / mod_id,
            download=workshop_dir / "content" / APP_ID / mod_id,
            enabled=mod_id in enabled,
            named=bool(selectors),
        )
        if mod_id in installed_ids:
            _examine(update, items.get(mod_id), own_game_version)
        else:
            update.reason = STRANDED if mod_id in stranded else FIRST_INSTALL
        plan.mods.append(update)
    return plan


# --- Installing ---------------------------------------------------------------


Builder: TypeAlias = Callable[[ModUpdate, Path], None]


def pwsh_builder() -> Builder | None:
    """Return a builder that runs build_install.ps1, or None without PowerShell 7."""
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        return None

    def build(mod: ModUpdate, dest: Path) -> None:
        assert mod.item is not None
        result = subprocess.run(
            [
                *(pwsh, "-NoProfile", "-NonInteractive", "-File", str(BUILD_SCRIPT)),
                *("-Source", os.path.abspath(mod.download)),
                *("-Destination", os.path.abspath(dest)),
                *("-Id", mod.id),
                *("-InstallTime", str(mod.item.latest_time)),
                *("-GameVersion", mod.game_version),
                *("-InstalledFilelist", os.path.abspath(mod.folder / "filelist.xml")),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=BUILD_TIMEOUT,
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise modfiles.ModListError(
                f"build_install.ps1 failed: {detail or f'exit {result.returncode}'}"
            )

    return build


def unfinished_runs(data_dir: Path) -> tuple[list[Path], list[Path]]:
    """Return (old copies, other staging folders) that updates which did not finish left."""
    old_copies: list[Path] = []
    others: list[Path] = []
    root = data_dir / STAGING_REL
    for run in sorted(root.iterdir()) if root.is_dir() else ():
        old = run / "old"
        copies = sorted(old.iterdir()) if old.is_dir() else []
        old_copies += copies
        if not copies:
            others.append(run)
    return old_copies, others


def stranded_ids(data_dir: Path) -> set[str]:
    """Return the ids of mods whose only copy is in the staging folder of an update."""
    old_copies, _ = unfinished_runs(data_dir)
    installed = data_dir / modfiles.WORKSHOP_REL
    return {old.name for old in old_copies if not (installed / old.name).exists()}


def _stage(
    mod: ModUpdate, dest: Path, build: Builder, workshop_dir: Path
) -> dict[str, str]:
    """Build the new folder at dest, leftovers included, and return the hash of every file."""
    build(mod, dest)
    if (
        modops._scan_no_follow(mod.download)[:2] != (mod.download_files, [])
        or load_steam_items(workshop_dir).get(mod.id) != mod.item
    ):
        raise modfiles.ModListError(
            "the download changed while it was read; let Steam finish and run it again"
        )
    built, links, _ = modops._scan_no_follow(dest)
    if links or built.keys() != _shipped(mod.download_files):
        raise modfiles.ModListError(
            "the new folder does not hold the files of the download"
        )
    for rel in mod.kept:
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mod.folder / rel, dest / rel)
    # Names as they are on disk: a kept file takes the spelling of a folder that is there.
    files = modops._scan_no_follow(dest)[0]
    if len(files) != len(built) + len(mod.kept):
        raise modfiles.ModListError("a kept file took the place of a new one")
    return modops._digests(dest, files)


def _check_installed(mod: ModUpdate, want: dict[str, str]) -> None:
    found, links, _ = modops._scan_no_follow(mod.folder)
    if links or modops._digests(mod.folder, found) != want:
        raise modfiles.ModListError(
            "the installed files differ from the ones that were built"
        )


def _swap_in(mod: ModUpdate, new: Path, old: Path, want: dict[str, str]) -> None:
    """Move the installed copy to old and new into its place, or leave things as they were."""
    if modops._scan_no_follow(mod.folder)[:2] != (mod.installed_files, []):
        raise modfiles.ModListError(
            "the installed copy changed after it was read; nothing was changed, run it again"
        )
    try:
        os.rename(mod.folder, old)
        os.rename(new, mod.folder)
        _check_installed(mod, want)
    except BaseException as err:  # Ctrl-C between the renames must not lose the mod
        if not os.path.lexists(old):  # the first rename failed, so nothing moved
            if not isinstance(err, OSError):
                raise
            raise modfiles.ModListError(
                f"the installed folder could not be moved ({err}); nothing was changed. Close "
                f"any program that uses {mod.folder} and run it again"
            ) from err
        try:
            if os.path.lexists(mod.folder):
                os.rename(mod.folder, new)
            os.rename(old, mod.folder)
        except OSError as back_err:
            if not isinstance(err, Exception):
                raise err from back_err  # stops the run, which then says where the copy is
            raise modfiles.ModListError(
                f"the install failed ({err!r}) AND the old copy could not be put back "
                f"({back_err}); it is at {old}, move it to {mod.folder} by hand"
            ) from err
        if not isinstance(err, Exception):
            raise
        raise modfiles.ModListError(f"{err}; the old copy was put back") from err


def _archive(old: Path, dest: Path) -> None:
    """Move an old copy to dest; when that fails, say which of the two is whole."""
    try:
        modops._move_folder(old, dest)
    except (modfiles.ModListError, OSError) as err:
        if not os.path.lexists(dest):
            raise
        raise modfiles.ModListError(
            f"the old copy could not be moved from {old} to {dest}, and either may be "
            f"incomplete, so compare them before you delete one ({err})"
        ) from err


def _clear_staging(run: Path) -> None:
    """Delete what was built for a run, and its folders once no old copy is left in them."""
    # What cannot be deleted stays, and unfinished_runs finds it.
    with contextlib.suppress(OSError):
        built = modops._scan_no_follow(run / "new")[0]
        for name in built:  # Windows does not delete read-only files
            (run / "new" / name).chmod(stat.S_IWRITE | stat.S_IREAD)
        shutil.rmtree(run / "new")
        for folder in (run / "old", run, run.parent):
            folder.rmdir()  # never a folder that holds something


def apply_updates(
    mods: Sequence[ModUpdate],
    build: Builder,
    *,
    data_dir: Path,
    state_dir: Path,
    workshop_dir: Path,
    now: datetime,
    check_running: Callable[[], bool],
    report: Callable[[ModUpdate], None],
) -> None:
    """Install the downloads of these mods, keeping each old copy under <state_dir>/updates.

    Everything is built first, then swapped in one mod at a time. Sets `updated`, `error` and
    `old_copy` on each mod and passes it to report. One mod that fails does not stop the others.
    Raises ModListError or OSError when a folder to work in cannot be made.
    """
    run = modops._unique_timestamp_dir(data_dir / STAGING_REL, now)
    (run / "new").mkdir(parents=True)
    (run / "old").mkdir()
    archive: Path | None = None
    try:
        staged: list[tuple[ModUpdate, dict[str, str]]] = []
        for mod in mods:
            try:
                want = _stage(mod, run / "new" / mod.id, build, workshop_dir)
            except (modfiles.ModListError, OSError, subprocess.SubprocessError) as err:
                mod.error = f"{err}; nothing was changed"
                report(mod)
            else:
                staged.append((mod, want))
        # Before the first swap, so a folder that cannot be made changes nothing.
        if staged:
            archive = modops._unique_timestamp_dir(state_dir / "updates", now)
            archive.mkdir(parents=True)
        for mod, want in staged:
            assert archive is not None
            old = run / "old" / mod.id
            try:
                if check_running():
                    raise modfiles.ModListError(
                        "Barotrauma is running (or process check failed): close the game; "
                        "nothing was changed"
                    )
                _swap_in(mod, run / "new" / mod.id, old, want)
                mod.updated = True
                _archive(old, archive / mod.id)
                mod.old_copy = archive / mod.id
            except (modfiles.ModListError, OSError) as err:
                mod.error = str(err)
            report(mod)
    finally:
        _clear_staging(run)
        if archive is not None and archive.is_dir() and not any(archive.iterdir()):
            archive.rmdir()
