"""A throwaway Workshop layout for the publisher tests: config, text folders, LocalMods, previews."""

from __future__ import annotations

import json
import re
from pathlib import Path

import checks
import layout

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
GAME_VERSION = "1.15.38.1"


class Desk:
    """Builds the folders publish.py reads, under one tmp root."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.text = root / "Workshop Text"
        self.previews = root / "Workshop Previews"
        self.shots = root / "Workshop Screenshots"
        self.game = root / "Barotrauma"
        self.local = self.game / "LocalMods"
        for folder in (self.text, self.previews, self.shots, self.local):
            folder.mkdir(parents=True, exist_ok=True)
        (self.game / "Barotrauma.deps.json").write_text(
            json.dumps(
                {
                    "targets": {
                        ".NETCoreApp,Version=v8.0": {f"Barotrauma/{GAME_VERSION}": {}}
                    }
                }
            ),
            encoding="utf-8",
        )
        self.config_path = root / "config.json"
        self.config_path.write_text(
            json.dumps(
                {
                    "gameDir": str(self.game),
                    "localMods": str(self.local),
                    "textRoot": str(self.text),
                    "previewRoot": str(self.previews),
                    "screenshotRoot": str(self.shots),
                    "steamScreenshots": None,
                }
            ),
            encoding="utf-8",
        )

    @property
    def config(self) -> layout.Config:
        """The loaded config."""
        return layout.load_config(self.config_path)

    def draft(
        self, folder: str, name: str, body: str = "Text.\r\n", where: str = ""
    ) -> Path:
        """Write a CRLF draft file into textRoot/<folder>[/<where>]."""
        path = self.text / folder / where / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body.encode("utf-8"))
        return path

    def mod(
        self,
        folder: str,
        name: str,
        version: str = "1.0.0",
        workshop_id: str | None = None,
        extra: str = "",
    ) -> Path:
        """Write a LocalMods package with a filelist.xml."""
        path = self.local / folder
        path.mkdir(parents=True, exist_ok=True)
        wid = f' steamworkshopid="{workshop_id}"' if workshop_id else ""
        (path / "filelist.xml").write_bytes(
            (
                '\ufeff<?xml version="1.0" encoding="utf-8"?>\r\n'
                f'<contentpackage name="{name}" modversion="{version}" corepackage="False"{wid}{extra}>\r\n'
                '  <Item file="%ModDir%/Items/a.xml" />\r\n'
                "</contentpackage>\r\n"
            ).encode()
        )
        return path

    def record(
        self,
        selector: str,
        *rows: str,
        package: Path | None = None,
        game: str = GAME_VERSION,
        listed: str | None = None,
        left_out: tuple[str, ...] = ("Not included: unknown (no test script given)",),
    ) -> Path:
        """Write the checks record for the mod's package as a person marked it.

        `rows` are whole record lines; without any, one passed check. `package` names the
        LocalMods folder when the mod's name does not pick one. `listed` is the Checks line's
        ids (default: those of the rows), and `left_out` the Not included lines.
        """
        rows = rows or ("- [x] A1: Load a round",)
        if listed is None:
            checked = [row for row in rows if not row.startswith((">", "#"))]
            idents = re.findall(r"\]\s*([^\s:]+)", "\n".join(checked))
            listed = ", ".join(dict.fromkeys(idents))
        mod = layout.resolve_selector(self.text, selector)
        mods = layout.local_mods(self.local)
        [local] = (
            layout.package_at(mods, package)
            if package is not None
            else layout.match_local_mod(mods, mod.name)
        )
        path = mod.folder / f"{mod.prefix} - in-game checks {local.version}.md"
        lines = [
            f"Package: sha256:{checks.package_hash(local.folder)}",
            f"Game: {game}",
            f"Checks: {listed}",
            *left_out,
            *rows,
        ]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def set_collection(
        self,
        collection_id: str | None = None,
        collection_text: Path | None = None,
    ) -> None:
        """Update collectionId and collectionText in the fixture config file."""
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        data["collectionId"] = collection_id
        data["collectionText"] = (
            str(collection_text) if collection_text is not None else None
        )
        self.config_path.write_text(json.dumps(data), encoding="utf-8")

    def preview(self, name: str, data: bytes = PNG) -> Path:
        """Write a preview image into previewRoot."""
        path = self.previews / name
        path.write_bytes(data)
        return path
