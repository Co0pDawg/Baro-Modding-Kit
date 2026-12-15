"""Screenshot inbox: collect in-game screenshots per mod for its Workshop gallery.

  pull --mod SEL (--last N | --since TIME)
        Copy the newest Steam F12 screenshots of Barotrauma (app 602960) into
        <screenshotRoot>/<NN Mod Name>/ as <YYYYMMDD-HHMMSS>.jpg. TIME is "YYYY-MM-DD HH:MM[:SS]".
  list [--mod SEL]
        Show each mod's screenshots and which are already on the Workshop (.published.json).

You may also drop .png or .jpg files into a mod's screenshot folder yourself; every one counts.
SEL is a text folder number with an optional letter (10, 06d) or a folder name, as for publish.py.
Screenshots are gallery images only; the main preview image is never touched.
Steam's folder comes from the config's steamScreenshots, or is found under the Steam install
(HKCU\\Software\\Valve\\Steam\\SteamPath) at userdata/<id>/760/remote/602960/screenshots.

Usage: python -I screens.py [--config FILE] pull|list ...
Exit codes: 0 OK, 1 nothing to do or a file problem, 2 usage or config error.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import TypedDict

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import layout  # noqa: E402

APP_ID = "602960"
MAX_IMAGE_BYTES = 1_000_000
MAX_WIDTH = 1920
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
PUBLISHED_FILE = ".published.json"
_STEAM_NAME = re.compile(
    r"^(?P<stamp>\d{14})_(?P<index>\d+)\.(?:jpg|jpeg|png)$", re.IGNORECASE
)
PILLOW_HINT = "install Pillow to shrink it (python -m pip install pillow), or make it smaller yourself"


class PrepareError(Exception):
    """An image cannot be made ready for upload."""


class PublishedImage(TypedDict):
    """One gallery image already uploaded."""

    file: str
    sha256: str
    uploaded: str


class PublishedRecord(TypedDict):
    """The contents of a mod's .published.json."""

    workshopId: str | None
    images: list[PublishedImage]
    pending: bool


@dataclass(frozen=True)
class Shot:
    """A Steam screenshot file and the time it was taken."""

    path: Path
    taken: datetime
    index: int


def image_kind(path: Path) -> str | None:
    """Return "png" or "jpg" from the file's first bytes, or None for anything else."""
    with path.open("rb") as fh:
        head = fh.read(8)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    return None


def sha256(path: Path) -> str:
    """Return the file's SHA-256 as hex."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


def steam_root_from_registry() -> Path | None:
    """Return Steam's folder from HKCU\\Software\\Valve\\Steam\\SteamPath, or None off Windows."""
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            value, _ = winreg.QueryValueEx(key, "SteamPath")
    except OSError:
        return None
    return Path(str(value))


def find_steam_screenshots(
    configured: str | None, steam_root: Path | None
) -> tuple[Path, str | None]:
    """Return Barotrauma's Steam screenshot folder and a note when it had to choose one.

    A configured folder wins. Otherwise every userdata/<id>/760/remote/602960/screenshots under
    the Steam folder is a candidate and the most recently modified one is used.
    Raises layout.LayoutError when none is found.
    """
    if configured:
        folder = Path(configured)
        if not folder.is_dir():
            raise layout.LayoutError(f"steamScreenshots {folder} is not a folder")
        return folder, None
    if steam_root is None:
        raise layout.LayoutError(
            "Steam's folder was not found; set steamScreenshots in the config"
        )
    candidates = sorted(
        p
        for p in (steam_root / "userdata").glob(f"*/760/remote/{APP_ID}/screenshots")
        if p.is_dir()
    )
    if not candidates:
        raise layout.LayoutError(
            f"no Barotrauma screenshots under {steam_root / 'userdata'}; set steamScreenshots in the config"
        )
    chosen = max(candidates, key=lambda p: (p.stat().st_mtime, str(p)))
    note = None
    if len(candidates) > 1:
        others = ", ".join(p.parents[3].name for p in candidates if p != chosen)
        note = f"several Steam users have Barotrauma screenshots; using {chosen} (also: {others})"
    return chosen, note


def steam_shots(folder: Path) -> list[Shot]:
    """Return the screenshots directly in the folder (not thumbnails/), oldest first."""
    shots = []
    for path in folder.iterdir():
        if not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        m = _STEAM_NAME.match(path.name)
        if m is not None:
            taken = datetime.strptime(m.group("stamp"), "%Y%m%d%H%M%S")
            index = int(m.group("index"))
        else:
            taken = datetime.fromtimestamp(path.stat().st_mtime).replace(microsecond=0)
            index = 0
        shots.append(Shot(path=path, taken=taken, index=index))
    return sorted(shots, key=lambda s: (s.taken, s.index, s.path.name))


def pick_shots(
    shots: list[Shot], last: int | None = None, since: datetime | None = None
) -> list[Shot]:
    """Return the newest `last` shots, or those taken at or after `since`, oldest first."""
    if since is not None:
        return [s for s in shots if s.taken >= since]
    if last is None or last < 1:
        raise ValueError("last must be 1 or more")
    return shots[-last:]


def mod_folder(screenshot_root: Path, mod: layout.ModText) -> Path:
    """Return the mod's screenshot folder: <screenshotRoot>/<NN Mod Name>."""
    return screenshot_root / mod.prefix


def copy_shots(shots: list[Shot], dest: Path) -> list[tuple[Path, Path | None]]:
    """Copy shots into dest as <YYYYMMDD-HHMMSS>.<ext>; same-second names get -2, -3.

    Returns (source, copy) pairs; copy is None when an identical file is already there.
    """
    dest.mkdir(parents=True, exist_ok=True)
    copied: list[tuple[Path, Path | None]] = []
    for shot in shots:
        ext = ".png" if shot.path.suffix.lower() == ".png" else ".jpg"
        base = shot.taken.strftime("%Y%m%d-%H%M%S")
        source_hash = sha256(shot.path)
        n = 1
        while True:
            target = dest / f"{base}{'' if n == 1 else f'-{n}'}{ext}"
            if not target.exists():
                shutil.copy2(shot.path, target)
                copied.append((shot.path, target))
                break
            if sha256(target) == source_hash:
                copied.append((shot.path, None))
                break
            n += 1
    return copied


def gallery_images(folder: Path) -> list[Path]:
    """Return the .png and .jpg files directly in a mod's screenshot folder, by name."""
    if not folder.is_dir():
        return []
    return sorted(
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES
    )


def load_published(folder: Path) -> PublishedRecord:
    """Return the folder's .published.json, or an empty record when there is none.

    Raises layout.LayoutError when the file exists but cannot be read.
    """
    path = folder / PUBLISHED_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return PublishedRecord(workshopId=None, images=[], pending=False)
    except (OSError, ValueError) as err:
        raise layout.LayoutError(f"cannot read {path}: {err}") from err
    if not isinstance(data, dict) or not isinstance(data.get("images"), list):
        raise layout.LayoutError(f"{path} is not a published-images record")
    wid = data.get("workshopId")
    return PublishedRecord(
        workshopId=str(wid) if wid else None,
        images=list(data["images"]),
        pending=bool(data.get("pending")),
    )


def unpublished(folder: Path, record: PublishedRecord) -> list[Path]:
    """Return gallery images whose name and content were never uploaded."""
    names = {i["file"] for i in record["images"]}
    hashes = {i["sha256"] for i in record["images"]}
    return [
        p
        for p in gallery_images(folder)
        if p.name not in names and sha256(p) not in hashes
    ]


def record_published(
    folder: Path,
    workshop_id: str,
    images: list[Path],
    when: datetime,
    pending: bool = False,
) -> None:
    """Add uploaded images and the item id to the folder's .published.json (written atomically).

    pending marks an item that was created but whose first upload did not finish.
    """
    record = load_published(folder)
    record["workshopId"] = workshop_id
    record["pending"] = pending
    stamp = when.isoformat(timespec="seconds")
    for image in images:
        record["images"].append(
            PublishedImage(file=image.name, sha256=sha256(image), uploaded=stamp)
        )
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / PUBLISHED_FILE
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    try:
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def prepare(
    images: list[Path], out_dir: Path, limit: int = MAX_IMAGE_BYTES
) -> list[Path]:
    """Return upload-ready paths: originals that are PNG/JPG under `limit`, else JPEG copies in out_dir.

    A copy is scaled to at most 1920 px wide and saved at JPEG quality 90, then lower (and
    smaller) until it is under the limit. The originals are never changed.
    Raises PrepareError when Pillow is missing for an image that needs it, or an image cannot
    get under the limit.
    """
    ready = []
    for image in images:
        if image.stat().st_size < limit and image_kind(image) is not None:
            ready.append(image)
            continue
        ready.append(_shrink(image, out_dir, limit))
    return ready


def _shrink(image: Path, out_dir: Path, limit: int) -> Path:
    try:
        from PIL import Image
    except ImportError as err:
        size = image.stat().st_size
        raise PrepareError(
            f"{image} is {size} bytes (limit {limit}): {PILLOW_HINT}"
        ) from err
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{image.stem}.jpg"
    n = 2
    while target.exists():
        target = out_dir / f"{image.stem}-{n}.jpg"
        n += 1
    with Image.open(image) as opened:
        picture = opened.convert("RGB")
    if picture.width > MAX_WIDTH:
        picture = picture.resize(
            (MAX_WIDTH, round(picture.height * MAX_WIDTH / picture.width))
        )
    for _ in range(8):
        for quality in (90, 80, 70, 60, 50):
            buffer = io.BytesIO()
            picture.save(buffer, format="JPEG", quality=quality, optimize=True)
            if buffer.tell() < limit:
                target.write_bytes(buffer.getvalue())
                return target
        picture = picture.resize(
            (max(1, round(picture.width * 0.8)), max(1, round(picture.height * 0.8)))
        )
    raise PrepareError(f"{image} could not be brought under {limit} bytes")


def _parse_since(text: str) -> datetime:
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise argparse.ArgumentTypeError(f"not a time: {text!r} (use YYYY-MM-DD HH:MM)")


def _cmd_pull(config: layout.Config, args: argparse.Namespace) -> int:
    mod = layout.resolve_selector(Path(config["textRoot"]), args.mod)
    source, note = find_steam_screenshots(
        config["steamScreenshots"], steam_root_from_registry()
    )
    if note:
        print(f"note: {note}")
    shots = pick_shots(steam_shots(source), last=args.last, since=args.since)
    if not shots:
        print(f"no screenshots to copy from {source}")
        return 1
    dest = mod_folder(Path(config["screenshotRoot"]), mod)
    for src, copy in copy_shots(shots, dest):
        print(f"{src.name} -> {copy}" if copy else f"{src.name}: already in {dest}")
    return 0


def _cmd_list(config: layout.Config, args: argparse.Namespace) -> int:
    root = Path(config["screenshotRoot"])
    if args.mod:
        folders = [
            mod_folder(
                root, layout.resolve_selector(Path(config["textRoot"]), args.mod)
            )
        ]
    else:
        folders = (
            sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []
        )
    for folder in folders:
        images = gallery_images(folder)
        if not images and not args.mod:
            continue
        record = load_published(folder)
        waiting = set(unpublished(folder, record))
        print(
            f"{folder.name}: {len(images)} image(s), {len(waiting)} not yet on the Workshop"
        )
        for image in images:
            state = "new" if image in waiting else "published"
            print(f"  {image.name}  {image.stat().st_size} bytes  {state}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the screens command line."""
    layout.use_utf8_output()
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--config",
        type=Path,
        help=f"config file (default: {layout.default_config_path()})",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    pull = sub.add_parser(
        "pull", help="copy the newest Steam screenshots into a mod's folder"
    )
    pull.add_argument("--mod", required=True, help="mod selector, e.g. 10 or 06d")
    which = pull.add_mutually_exclusive_group(required=True)
    which.add_argument("--last", type=int, help="the N newest screenshots")
    which.add_argument(
        "--since",
        type=_parse_since,
        help='screenshots taken at or after "YYYY-MM-DD HH:MM"',
    )
    lister = sub.add_parser(
        "list", help="show each mod's screenshots and what is published"
    )
    lister.add_argument("--mod", help="only this mod")
    args = parser.parse_args(argv)
    if args.command == "pull" and args.last is not None and args.last < 1:
        parser.error("--last must be 1 or more")
    try:
        config = layout.load_config(args.config)
        if args.command == "pull":
            return _cmd_pull(config, args)
        return _cmd_list(config, args)
    except layout.LayoutError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    except OSError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
