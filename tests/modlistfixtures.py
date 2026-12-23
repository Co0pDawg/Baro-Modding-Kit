"""Throwaway Barotrauma install and data folders for baro-mod-list tests."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from pathlib import Path

import modfiles


def _esc(value: str) -> str:
    return modfiles.xml_escape_attr(value)


def make_config_xml(
    packages: Iterable[tuple[str, str | None]],
    *,
    bom: bool = True,
    eol: str = "\r\n",
    trailing_newline: bool = False,
    self_closing_if_empty: bool = False,
) -> bytes:
    """Build a realistic config_player.xml with surrounding settings and <regularpackages>."""
    pkg_list = list(packages)
    if not pkg_list and self_closing_if_empty:
        reg_block = "    <regularpackages />"
    elif not pkg_list:
        reg_block = f"    <regularpackages>{eol}    </regularpackages>"
    else:
        entries: list[str] = ["    <regularpackages>"]
        for key, comment in pkg_list:
            if comment is not None:
                entries.append(f"      <!--{comment}-->")
            entries.append("      <package")
            entries.append(f'        path="{_esc(key)}" />')
        entries.append("    </regularpackages>")
        reg_block = eol.join(entries)

    lines = [
        "<config",
        '  version="1.15.40.0"',
        '  language="English"',
        '  savedcampaignsettings="&lt;campaignsettings PresetName=&quot;&quot; /&gt;">',
        "  <graphicssettings",
        '    width="1920"',
        '    height="1080" />',
        "  <contentpackages>",
        "    <!--Vanilla-->",
        "    <corepackage",
        '      path="Content/ContentPackages/Vanilla.xml" />',
        reg_block,
        "  </contentpackages>",
        "  <player",
        '    name="Test Captain" />',
        "</config>",
    ]
    text = eol.join(lines) + (eol if trailing_newline else "")
    return (modfiles.BOM if bom else b"") + text.encode("utf-8")


def make_separators_xml(
    separators: Iterable[modfiles.Separator],
    *,
    bom: bool = True,
    eol: str = "\r\n",
    trailing_newline: bool = False,
) -> bytes:
    """Build a Separators.xml file in Enhanced Mod List's exact shape."""
    return modfiles.render_separators(
        list(separators), bom=bom, eol=eol, trailing_newline=trailing_newline
    )


class ModLab:
    """Self-contained temp gameDir, dataDir, and stateDir for testing modlist.py."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.game = root / "Barotrauma"
        self.local = self.game / "LocalMods"
        self.dlc = self.game / "DLC"
        self.data = root / "AppData" / "Barotrauma"
        self.workshop = self.data / "WorkshopMods" / "Installed"
        self.sep_dir = self.data / "ModData" / "Enhanced Mod List"
        self.state = root / "state"
        self.steam = root / "workshop"
        self.items: dict[str, dict[str, str]] = {}
        for folder in (self.local, self.dlc, self.workshop, self.sep_dir, self.state):
            folder.mkdir(parents=True, exist_ok=True)
        self._tick = datetime.fromisoformat("2026-12-22T20:00:00+00:00")

    def next_time(self) -> datetime:
        """Return a strictly increasing timestamp for deterministic backup/profile tests."""
        self._tick += timedelta(seconds=1)
        return self._tick

    def add_local(
        self,
        folder: str,
        name: str,
        *,
        version: str = "1.0.0",
        workshop_id: str | None = None,
        extra_file: tuple[str, bytes] | None = None,
    ) -> str:
        """Create a LocalMods folder with a filelist.xml and return its package key."""
        mod_dir = self.local / folder
        mod_dir.mkdir(parents=True, exist_ok=True)
        wid = f' steamworkshopid="{workshop_id}"' if workshop_id else ""
        (mod_dir / "filelist.xml").write_text(
            f'<?xml version="1.0" encoding="utf-8"?>\n'
            f'<contentpackage name="{_esc(name)}" modversion="{version}"{wid} />\n',
            encoding="utf-8",
        )
        if extra_file is not None:
            rel, content = extra_file
            target = mod_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        return f"LocalMods/{folder}/filelist.xml"

    def add_workshop(
        self,
        workshop_id: str,
        name: str,
        *,
        version: str = "1.0.0",
    ) -> str:
        """Create a WorkshopMods/Installed/<id> package and return its package key."""
        mod_dir = self.workshop / workshop_id
        mod_dir.mkdir(parents=True, exist_ok=True)
        (mod_dir / "filelist.xml").write_text(
            f'<?xml version="1.0" encoding="utf-8"?>\n'
            f'<contentpackage name="{_esc(name)}" modversion="{version}" '
            f'steamworkshopid="{workshop_id}" />\n',
            encoding="utf-8",
        )
        return (
            f"{self.data.as_posix()}/WorkshopMods/Installed/{workshop_id}/filelist.xml"
        )

    def add_dlc(self, folder: str, name: str) -> str:
        """Create a DLC/<folder> package and return its package key."""
        mod_dir = self.dlc / folder
        mod_dir.mkdir(parents=True, exist_ok=True)
        (mod_dir / "filelist.xml").write_text(
            f'<?xml version="1.0" encoding="utf-8"?>\n'
            f'<contentpackage name="{_esc(name)}" modversion="1.0.0" />\n',
            encoding="utf-8",
        )
        return f"DLC/{folder}/filelist.xml"

    def write_config(
        self,
        packages: Iterable[tuple[str, str | None]],
        *,
        bom: bool = True,
        eol: str = "\r\n",
        trailing_newline: bool = False,
        self_closing_if_empty: bool = False,
    ) -> Path:
        """Write config_player.xml into gameDir."""
        path = self.game / "config_player.xml"
        path.write_bytes(
            make_config_xml(
                packages,
                bom=bom,
                eol=eol,
                trailing_newline=trailing_newline,
                self_closing_if_empty=self_closing_if_empty,
            )
        )
        return path

    def write_separators(
        self,
        separators: Iterable[modfiles.Separator],
        *,
        bom: bool = True,
        eol: str = "\r\n",
        trailing_newline: bool = False,
    ) -> Path:
        """Write Separators.xml into dataDir."""
        path = self.sep_dir / "Separators.xml"
        path.write_bytes(
            make_separators_xml(
                separators,
                bom=bom,
                eol=eol,
                trailing_newline=trailing_newline,
            )
        )
        return path

    def add_mod_copy(
        self,
        folder: Path,
        attributes: Mapping[str, str],
        files: Mapping[str, bytes] | None = None,
    ) -> Path:
        """Write a mod folder with these filelist.xml attributes and files."""
        attrs = " ".join(f'{key}="{_esc(value)}"' for key, value in attributes.items())
        for rel, content in {
            "filelist.xml": f"<contentpackage {attrs} />\n".encode(),
            **(files or {}),
        }.items():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_bytes(content)
        return folder

    def add_update(
        self,
        workshop_id: str,
        name: str,
        *,
        old: str = "1.0",
        new: str = "2.0",
        install_time: str | None = "100",
        latest_time: str = "200",
        old_files: Mapping[str, bytes] | None = None,
        new_files: Mapping[str, bytes] | None = None,
        game_version: str = "1.15.40.0",
    ) -> str:
        """Create an installed Workshop mod with a download beside it; return its package key.

        As given by default, the download is newer than the installed copy.
        """
        installed = {"name": name, "steamworkshopid": workshop_id, "modversion": old}
        if install_time is not None:
            installed["installtime"] = install_time
        self.add_mod_copy(self.workshop / workshop_id, installed, old_files)
        self.add_mod_copy(
            self.download(workshop_id),
            {"name": name, "modversion": new, "gameversion": game_version},
            new_files,
        )
        self.items[workshop_id] = {
            "manifest": "11",
            "latest_manifest": "11",
            "latest_timeupdated": latest_time,
        }
        self.write_acf()
        return (
            f"{self.data.as_posix()}/WorkshopMods/Installed/{workshop_id}/filelist.xml"
        )

    def download(self, workshop_id: str) -> Path:
        """Return the folder of a mod in Steam's workshop folder."""
        return self.steam / "content" / "602960" / workshop_id

    def write_acf(self) -> Path:
        """Write Steam's metadata for self.items; an item without a value has no such line."""

        def block(keys: tuple[str, ...]) -> str:
            text = ""
            for item_id, item in self.items.items():
                lines = [f'\t\t\t"{k}"\t\t"{item[k]}"\n' for k in keys if k in item]
                if lines:
                    text += f'\t\t"{item_id}"\n\t\t{{\n{"".join(lines)}\t\t}}\n'
            return text

        path = self.steam / "appworkshop_602960.acf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '"AppWorkshop"\n{\n\t"appid"\t\t"602960"\n'
            f'\t"WorkshopItemsInstalled"\n\t{{\n{block(("manifest", "size"))}\t}}\n'
            '\t"WorkshopItemDetails"\n\t{\n'
            f"{block(('manifest', 'latest_timeupdated', 'latest_manifest'))}\t}}\n}}\n",
            encoding="utf-8",
        )
        return path

    def base_args(self) -> list[str]:
        """Return CLI flags pointing at this temp lab."""
        return [
            "--game-dir",
            str(self.game),
            "--data-dir",
            str(self.data),
            "--state-dir",
            str(self.state),
        ]
