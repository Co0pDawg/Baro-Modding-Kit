"""Inspect and safely edit Barotrauma's enabled mod list and Enhanced Mod List separators.

  modlist.py status [--json]
  modlist.py enable MOD [--after MOD | --before MOD | --section TITLE] [--local | --workshop] [--yes]
  modlist.py disable MOD [--yes]
  modlist.py move MOD (--after MOD | --before MOD | --section TITLE) [--yes]
  modlist.py swap MOD [--to local|workshop] [--yes]
  modlist.py profile save NAME [--yes] | list | show NAME | apply NAME [--yes]
  modlist.py clean [--remove FOLDER [FOLDER ...]] [--even-if-in-profile] [--yes]
  modlist.py backups list
  modlist.py restore [TIMESTAMP] [--yes]

Every writing command runs as a dry run by default and changes files only with --yes,
never while Barotrauma is running.

Exit codes: 0 ok, 1 problem or refusal, 2 usage or config error.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

_SCRIPTS = str(Path(__file__).resolve().parent)
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import modfiles
import modops


def game_state() -> bool | None:
    """Return whether Barotrauma is running, or None when the process check fails."""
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
            errors="replace",  # tasklist writes OEM bytes, which may not decode
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as err:
        print(
            f"could not check whether Barotrauma is running: {err}",
            file=sys.stderr,
        )
        return None
    if out.returncode != 0:
        detail = (out.stderr or out.stdout).strip() or f"exit {out.returncode}"
        print(
            f"could not check whether Barotrauma is running: {detail}",
            file=sys.stderr,
        )
        return None
    if os.name == "nt":
        return "barotrauma.exe" in out.stdout.lower()
    return any(
        # Under Proton and Wine the process keeps its Windows name.
        Path(line.strip()).name.lower() in ("barotrauma", "barotrauma.exe")
        for line in out.stdout.splitlines()
    )


def game_running() -> bool:
    """Return True when Barotrauma is running or the process check fails."""
    return game_state() is not False


def _format_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024.0 or unit == "GB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{size} B"


def _twin_note(mod: modfiles.EnabledModInfo, enabled_norm_keys: set[str]) -> str:
    if not mod.twins:
        return ""
    parts: list[str] = []
    for tm in mod.twins:
        twin = tm.twin
        twin_enabled = modfiles.normalize_key(twin.key) in enabled_norm_keys
        state = "also enabled" if twin_enabled else f"{mod.kind} copy enabled"
        ident = (
            twin.folder_name
            if twin.kind == "local"
            else (twin.workshop_id or twin.folder_name)
        )
        by_note = ", paired by name" if tm.by == "name" else ""
        parts.append(f"{twin.kind} twin {ident}: {state}{by_note}")
    return f" ({'; '.join(parts)})"


def _format_enabled_line(
    mod: modfiles.EnabledModInfo, enabled_norm_keys: set[str]
) -> str:
    ident = ""
    if mod.kind == "local":
        ident = modfiles.key_local_folder(mod.entry.key) or ""
    elif mod.kind == "workshop":
        ident = modfiles.key_workshop_id(mod.entry.key) or ""
    elif mod.kind == "dlc" and mod.installed is not None:
        ident = mod.installed.folder_name
    id_part = f" [{ident}]" if ident else ""
    missing = " [MISSING FILELIST]" if not mod.filelist_exists else ""
    twin = _twin_note(mod, enabled_norm_keys)
    return f"  {mod.index + 1:2d}. [{mod.kind}] {mod.name}{id_part}{twin}{missing}"


def format_status_text(
    analysis: modfiles.StateAnalysis,
    game_dir: Path,
    data_dir: Path,
    *,
    running: bool | None,
) -> list[str]:
    """Format the human-readable `status` output; running is None when the check failed."""
    lines: list[str] = []
    sep_doc = analysis.separators_doc
    sep_summary = (
        f"{len(sep_doc.separators)} separators"
        if sep_doc is not None
        else "no Separators.xml"
    )
    lines.append(f"Mod list: {len(analysis.enabled)} enabled ({sep_summary})")
    lines.append(f"  gameDir: {game_dir}")
    lines.append(f"  dataDir: {data_dir}")
    if running:
        lines.append(
            "note: Barotrauma is running; config_player.xml may be older than the in-game mod list"
        )
    elif running is None:
        lines.append(
            "note: could not check whether Barotrauma is running; if it is, "
            "config_player.xml may be older than the in-game mod list"
        )
    if sep_doc is None:
        lines.append(
            f"note: Separators.xml not found at {modfiles.separators_path(data_dir)}; showing flat load order"
        )

    enabled_norm_keys = analysis.enabled_keys
    lines.append("")
    if sep_doc is None or not sep_doc.separators:
        for mod in analysis.enabled:
            lines.append(_format_enabled_line(mod, enabled_norm_keys))
    else:
        filled = {mod.section_index for mod in analysis.enabled}
        printed_sections: set[int] = set()
        previous: modfiles.EnabledModInfo | None = None
        for mod in analysis.enabled:
            sec_idx = mod.section_index
            if previous is not None and sec_idx == previous.section_index:
                pass  # still under the same header
            elif sec_idx is None:
                above = previous is None
                lines.append(
                    f"== ({'above first separator' if above else 'no section'})"
                )
            else:
                # Print any empty separators whose position falls just before this section.
                for empty_idx in range(sec_idx):
                    if empty_idx not in printed_sections and empty_idx not in filled:
                        lines.append(
                            f"== {sep_doc.separators[empty_idx].title} (empty)"
                        )
                        printed_sections.add(empty_idx)
                lines.append(f"== {mod.section_title}")
                printed_sections.add(sec_idx)
            previous = mod
            lines.append(_format_enabled_line(mod, enabled_norm_keys))

        for rem_idx, sep in enumerate(sep_doc.separators):
            if rem_idx not in printed_sections:
                lines.append(f"== {sep.title} (empty)")

    if analysis.inactive_separator_keys:
        lines.append("")
        lines.append(
            f"Notes (not problems): {len(analysis.inactive_separator_keys)} "
            "disabled mod key(s) still listed in Separators.xml:"
        )
        for title, key in analysis.inactive_separator_keys:
            lines.append(f"  - [{title}] {key}")

    if analysis.problems:
        lines.append("")
        lines.append(f"Problems ({len(analysis.problems)}):")
        for prob in analysis.problems:
            lines.append(f"  PROBLEM: {prob}")
    else:
        lines.append("")
        lines.append("Problems: none")

    lines.append("")
    if analysis.config_doc.unknown is not None:
        lines.append(
            "LocalMods not enabled: unknown, because the mod list holds something this "
            "tool does not know (see the problem above)"
        )
    elif analysis.unused_local:
        lines.append(f"LocalMods not enabled ({len(analysis.unused_local)}):")
        for loc in analysis.unused_local:
            label = loc.name or "(no filelist.xml)"
            extras: list[str] = []
            if loc.is_junction_link:
                extras.append(f"junction -> {loc.link_target}")
            elif loc.is_link:
                extras.append(f"symlink -> {loc.link_target}")
            for tm in analysis.catalog.twins.get(loc.key, []):
                state = (
                    "enabled"
                    if modfiles.normalize_key(tm.twin.key) in enabled_norm_keys
                    else "installed"
                )
                by_note = ", paired by name" if tm.by == "name" else ""
                extras.append(
                    f"workshop twin {tm.twin.workshop_id or tm.twin.folder_name} {state}{by_note}"
                )
            extra_str = f" ({'; '.join(extras)})" if extras else ""
            lines.append(f"  - {loc.folder_name}: {label}{extra_str}")
    else:
        lines.append("LocalMods not enabled: none")
    return lines


def format_status_json(
    analysis: modfiles.StateAnalysis,
    game_dir: Path,
    data_dir: Path,
    *,
    running: bool | None,
) -> dict[str, object]:
    """Build the JSON object for `status --json`.

    When the process check failed (running is None) gameRunning is true, the safe reading,
    and gameRunningCheckFailed too. unusedLocalMods is null when the mod list holds
    something unknown, which may be one of those mods.
    """
    enabled_norm_keys = analysis.enabled_keys
    enabled_list = [
        {
            "position": m.index + 1,
            "kind": m.kind,
            "name": m.name,
            "key": m.entry.key,
            "section": m.section_title,
            "filelistExists": m.filelist_exists,
            "twins": [
                {
                    "kind": tm.twin.kind,
                    "key": tm.twin.key,
                    "name": tm.twin.name,
                    "workshopId": tm.twin.workshop_id,
                    "folder": tm.twin.folder_name,
                    "pairedBy": tm.by,
                    "enabled": modfiles.normalize_key(tm.twin.key) in enabled_norm_keys,
                }
                for tm in m.twins
            ],
        }
        for m in analysis.enabled
    ]
    sections = (
        [
            {
                "id": s.id,
                "title": s.title,
                "after": s.after,
                "mods": list(s.mods),
            }
            for s in analysis.separators_doc.separators
        ]
        if analysis.separators_doc is not None
        else None
    )
    unused_local = (
        None
        if analysis.config_doc.unknown is not None
        else [
            {
                "folder": loc.folder_name,
                "name": loc.name,
                "key": loc.key,
                "hasFilelist": loc.has_filelist,
                "isJunction": loc.is_junction_link,
                "isSymlink": loc.is_link and not loc.is_junction_link,
                "linkTarget": loc.link_target,
                "workshopTwins": [
                    {
                        "workshopId": tm.twin.workshop_id,
                        "key": tm.twin.key,
                        "pairedBy": tm.by,
                        "enabled": modfiles.normalize_key(tm.twin.key)
                        in enabled_norm_keys,
                    }
                    for tm in analysis.catalog.twins.get(loc.key, [])
                ],
            }
            for loc in analysis.unused_local
        ]
    )
    return {
        "gameDir": str(game_dir),
        "dataDir": str(data_dir),
        "gameRunning": running is not False,
        "gameRunningCheckFailed": running is None,
        "separatorsPresent": analysis.separators_doc is not None,
        "enabled": enabled_list,
        "sections": sections,
        "inactiveSeparatorKeys": [
            {"section": title, "key": key}
            for title, key in analysis.inactive_separator_keys
        ],
        "problems": list(analysis.problems),
        "unusedLocalMods": unused_local,
    }


def _print_change_plan(plan: modops.ChangePlan) -> None:
    print(f"== {plan.action}: {'READY' if plan.ok else 'STOPPED'}")
    for line in plan.summary:
        print(f"  {line}")
    for warn in plan.warnings:
        print(f"  note: {warn}")
    for prob in plan.problems:
        print(f"  STOP: {prob}")


def _run_change_plan(
    plan: modops.ChangePlan,
    analysis: modfiles.StateAnalysis | None,
    game_dir: Path,
    data_dir: Path,
    state_dir: Path,
    *,
    yes: bool,
    check_running: Callable[[], bool],
    now_fn: Callable[[], datetime],
    writer: Callable[[Path, bytes], None] | None,
) -> int:
    _print_change_plan(plan)
    if not yes:
        if plan.ok:
            print("\ndry run: nothing was changed (add --yes to apply)")
            return 0
        print("\ndry run: stopped due to problems above; nothing was changed")
        return 1
    if not plan.ok:
        return 1
    if plan.no_op:
        print("\nno changes needed; nothing was written")
        return 0
    if check_running():
        print(
            "STOP: Barotrauma is running (or process check failed): "
            "close the game before modifying mod list files"
        )
        return 1
    try:
        result = modops.apply_change_plan(
            plan,
            analysis,
            game_dir,
            data_dir,
            state_dir,
            now=now_fn(),
            writer=writer,
        )
    except (modfiles.ModListError, OSError) as err:
        print(f"FAILED: {err}", file=sys.stderr)
        return 1

    wrote = (
        "config_player.xml and Separators.xml"
        if result.wrote_separators
        else "config_player.xml"
    )
    print(f"\napplied: updated {wrote}")
    print(f"backup:  {result.backup_dir}")

    post_fatal = [
        *result.post_analysis.config_problems,
        *result.post_analysis.separator_problems,
    ]
    if analysis is None:  # a restore brings back the list as it was, problems included
        for prob in post_fatal:
            print(f"  note: the restored list has a problem: {prob}")
    elif post_fatal:
        print(
            "verification FAILED after write (run 'status' before you try again):",
            file=sys.stderr,
        )
        for prob in post_fatal:
            print(f"  PROBLEM: {prob}", file=sys.stderr)
        return 1
    for note in (*result.notes, *result.post_analysis.disk_problems):
        print(f"  note: {note}")
    print(
        f"verified: {len(result.post_analysis.enabled)} enabled packages, "
        f"{wrote} read back as written"
    )
    return 0


def _run_clean(
    args: argparse.Namespace,
    analysis: modfiles.StateAnalysis,
    game_dir: Path,
    state_dir: Path,
    *,
    check_running: Callable[[], bool],
    now_fn: Callable[[], datetime],
) -> int:
    if not args.remove:
        if analysis.config_doc.unknown is not None:
            print(f"  STOP: {modops.UNKNOWN_LIST_BLOCKS_CLEAN}")
            return 1
        eligible, in_profiles = modops.list_clean_candidates(
            analysis, game_dir, state_dir
        )
        if not eligible:
            print(
                "Unused LocalMods folders (not enabled and not in any saved profile): none"
            )
        else:
            print(
                f"Unused LocalMods folders ({len(eligible)} — not enabled and not in any saved profile):"
            )
            for item in eligible:
                mod = item.mod
                label = mod.name or "(no filelist.xml)"
                if mod.is_junction_link:
                    size_str = f"junction -> {mod.link_target}"
                elif mod.is_link:
                    size_str = f"symlink -> {mod.link_target}"
                else:
                    size_str = _format_bytes(item.size_bytes)
                twin_str = (
                    f" | {item.workshop_twin_status}"
                    if item.workshop_twin_status
                    else ""
                )
                print(
                    f"  - {mod.folder_name}: {label} | {size_str} | modified {item.last_modified}{twin_str}"
                )
        if in_profiles:
            print(
                f"\nHeld by saved profiles ({len(in_profiles)}; pass --even-if-in-profile to remove):"
            )
            for item in in_profiles:
                print(
                    f"  - {item.mod.folder_name}: used by {', '.join(item.used_in_profiles)}"
                )
        return 0

    clean_plan = modops.plan_clean_remove(
        analysis,
        game_dir,
        state_dir,
        args.remove,
        even_if_in_profile=args.even_if_in_profile,
    )
    print(f"== clean --remove: {'READY' if clean_plan.ok else 'STOPPED'}")
    for action in clean_plan.actions:
        if action.is_link:
            kind = "junction" if action.is_junction else "symlink"
            print(
                f"  unlink {kind}: {action.folder_name} (target untouched: {action.link_target})"
            )
        else:
            print(
                f"  move: {action.source} -> {state_dir / 'removed' / '<timestamp>' / action.folder_name}"
            )
    for warn in clean_plan.warnings:
        print(f"  note: {warn}")
    for prob in clean_plan.problems:
        print(f"  STOP: {prob}")
    if not args.yes:
        if clean_plan.ok:
            print("\ndry run: nothing was moved or unlinked (add --yes to apply)")
            return 0
        return 1
    if not clean_plan.ok:
        return 1
    if check_running():
        print(
            "STOP: Barotrauma is running (or process check failed): "
            "close the game before removing LocalMods folders"
        )
        return 1
    try:
        batch_dir, result_lines = modops.apply_clean_remove(
            clean_plan, analysis, state_dir, now=now_fn()
        )
    except (modfiles.ModListError, OSError) as err:
        print(f"FAILED: {err}", file=sys.stderr)
        return 1
    print(f"\nremoved batch: {batch_dir}")
    for line in result_lines:
        print(f"  {line}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--config",
        type=Path,
        default=argparse.SUPPRESS,
        help=f"config file (default: {modfiles.default_config_path()})",
    )
    common.add_argument(
        "--game-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help="Barotrauma install folder (default: gameDir in the config file, else BAROTRAUMA_DIR)",
    )
    common.add_argument(
        "--data-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help="Barotrauma user data folder (contains WorkshopMods/ and ModData/)",
    )
    common.add_argument(
        "--state-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help=f"state folder for profiles, backups and removed mods (default: {modfiles.default_state_dir()})",
    )

    parser = argparse.ArgumentParser(
        prog="modlist.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--config", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--game-dir", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--data-dir", type=Path, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--state-dir", type=Path, default=None, help=argparse.SUPPRESS)

    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser(
        "status",
        parents=[common],
        help="show enabled mods, sections, problems, and unused LocalMods",
    )
    p_status.add_argument(
        "--json", action="store_true", help="output status as one JSON object"
    )

    p_enable = sub.add_parser(
        "enable",
        parents=[common],
        help="enable an installed mod in config_player.xml and Separators.xml",
    )
    p_enable.add_argument(
        "mod", metavar="MOD", help="mod name, folder, Workshop id, or full key"
    )
    place_en = p_enable.add_mutually_exclusive_group()
    place_en.add_argument(
        "--after", metavar="MOD", help="place immediately after this enabled mod"
    )
    place_en.add_argument(
        "--before", metavar="MOD", help="place immediately before this enabled mod"
    )
    place_en.add_argument(
        "--section", metavar="TITLE", help="append to this separator section"
    )
    kind_en = p_enable.add_mutually_exclusive_group()
    kind_en.add_argument(
        "--local", action="store_true", help="select the LocalMods copy"
    )
    kind_en.add_argument(
        "--workshop", action="store_true", help="select the Workshop copy"
    )
    p_enable.add_argument(
        "--yes", action="store_true", help="apply the change (default is dry run)"
    )

    p_disable = sub.add_parser(
        "disable", parents=[common], help="disable an enabled mod"
    )
    p_disable.add_argument(
        "mod", metavar="MOD", help="mod name, folder, Workshop id, or full key"
    )
    p_disable.add_argument(
        "--yes", action="store_true", help="apply the change (default is dry run)"
    )

    p_move = sub.add_parser(
        "move",
        parents=[common],
        help="move an enabled mod to a new position or section",
    )
    p_move.add_argument("mod", metavar="MOD", help="enabled mod to move")
    place_mv = p_move.add_mutually_exclusive_group(required=True)
    place_mv.add_argument(
        "--after", metavar="MOD", help="move immediately after this enabled mod"
    )
    place_mv.add_argument(
        "--before", metavar="MOD", help="move immediately before this enabled mod"
    )
    place_mv.add_argument(
        "--section", metavar="TITLE", help="move to the end of this separator section"
    )
    p_move.add_argument(
        "--yes", action="store_true", help="apply the change (default is dry run)"
    )

    p_swap = sub.add_parser(
        "swap",
        parents=[common],
        help="swap an enabled mod between its local and Workshop copies in place",
    )
    p_swap.add_argument("mod", metavar="MOD", help="enabled mod to swap")
    p_swap.add_argument(
        "--to",
        choices=("local", "workshop"),
        default=None,
        help="target copy (default: flip to the other copy)",
    )
    p_swap.add_argument(
        "--yes", action="store_true", help="apply the change (default is dry run)"
    )

    p_profile = sub.add_parser(
        "profile",
        parents=[common],
        help="save, list, inspect, or apply named mod-list profiles",
    )
    prof_sub = p_profile.add_subparsers(dest="profile_cmd", required=True)
    p_psave = prof_sub.add_parser(
        "save", parents=[common], help="save current mod list as NAME"
    )
    p_psave.add_argument("name", metavar="NAME", help="profile name")
    p_psave.add_argument(
        "--yes", action="store_true", help="write the profile (default is dry run)"
    )

    prof_sub.add_parser("list", parents=[common], help="list saved profiles")

    p_pshow = prof_sub.add_parser(
        "show", parents=[common], help="show contents of profile NAME"
    )
    p_pshow.add_argument("name", metavar="NAME", help="profile name")

    p_papply = prof_sub.add_parser(
        "apply", parents=[common], help="apply saved profile NAME"
    )
    p_papply.add_argument("name", metavar="NAME", help="profile name")
    p_papply.add_argument(
        "--yes", action="store_true", help="apply the profile (default is dry run)"
    )

    p_clean = sub.add_parser(
        "clean", parents=[common], help="list or safely move unused LocalMods folders"
    )
    p_clean.add_argument(
        "--remove",
        nargs="+",
        metavar="FOLDER",
        help="LocalMods folder name(s) to move to removed/ (or unlink if junction/symlink)",
    )
    p_clean.add_argument(
        "--even-if-in-profile",
        action="store_true",
        help="allow removing a folder referenced by a saved profile",
    )
    p_clean.add_argument(
        "--yes", action="store_true", help="perform the removal (default is dry run)"
    )

    p_backups = sub.add_parser(
        "backups", parents=[common], help="list timestamped backups"
    )
    bk_sub = p_backups.add_subparsers(dest="backups_cmd", required=True)
    bk_sub.add_parser("list", parents=[common], help="list backups newest first")

    p_restore = sub.add_parser(
        "restore",
        parents=[common],
        help="restore config_player.xml and Separators.xml from a backup",
    )
    p_restore.add_argument(
        "timestamp",
        nargs="?",
        default=None,
        metavar="TIMESTAMP",
        help="backup timestamp to restore (default: the newest that holds a config_player.xml)",
    )
    p_restore.add_argument(
        "--yes", action="store_true", help="apply the restore (default is dry run)"
    )

    return parser


def main(
    argv: list[str] | None = None,
    *,
    is_game_running: Callable[[], bool] | None = None,
    now_fn: Callable[[], datetime] | None = None,
    writer: Callable[[Path, bytes], None] | None = None,
) -> int:
    """Run the baro-mod-list command line."""
    modfiles.use_utf8_output()
    parser = _build_parser()
    args = parser.parse_args(argv)
    check_running = is_game_running or game_running
    clock = now_fn or (lambda: datetime.now().astimezone())

    try:
        cfg = modfiles.resolve_paths(
            config_path=args.config,
            game_dir=args.game_dir,
            data_dir=args.data_dir,
            state_dir=args.state_dir,
        )
    except modfiles.ModListError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    game_dir = Path(cfg["gameDir"])
    data_dir = Path(cfg["dataDir"])
    state_dir = Path(cfg["stateDir"])

    # Commands that do not need config_player.xml:
    if args.command == "backups" and args.backups_cmd == "list":
        try:
            items = modops.list_backups(state_dir)
        except OSError as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        if not items:
            print(f"No backups in {modops.backups_dir(state_dir)}")
            return 0
        print(f"Backups in {modops.backups_dir(state_dir)} ({len(items)}):")
        for item in items:
            files = ", ".join(item.files) or "no list file"
            made = f"  {item.created_at}" if item.created_at else ""
            reason = f" — {item.reason}" if item.reason else ""
            origin = ""
            if not item.is_of(game_dir / "config_player.xml"):
                origin = f" (other install: {item.config_path or 'not recorded'})"
            print(f"  {item.timestamp}{made}  [{files}]{reason}{origin}")
        return 0

    if args.command == "profile" and args.profile_cmd == "list":
        try:
            profs = modops.list_profiles(state_dir)
        except (modfiles.ModListError, OSError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        if not profs:
            print(f"No profiles in {modops.profiles_dir(state_dir)}")
            return 0
        print(f"Profiles in {modops.profiles_dir(state_dir)} ({len(profs)}):")
        for prof in profs:
            sep_info = (
                f"{len(prof.separators)} sections"
                if prof.separators is not None
                else "no separators"
            )
            print(
                f"  {prof.name}: {len(prof.packages)} packages, {sep_info} "
                f"(saved {prof.saved_at or 'unknown'})"
            )
        return 0

    if args.command == "profile" and args.profile_cmd == "show":
        try:
            prof = modops.load_profile(state_dir, args.name)
        except modfiles.ModListError as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        print(
            f"Profile: {prof.name} ({len(prof.packages)} packages, "
            f"saved {prof.saved_at or 'unknown'})"
        )
        if prof.separators is None:
            for idx, pkg in enumerate(prof.packages, 1):
                print(f"  {idx:2d}. {pkg.comment or pkg.key} ({pkg.key})")
        else:
            pkg_by_key = {p.key: p for p in prof.packages}
            listed: set[str] = set()
            for sep in prof.separators:
                print(f"== {sep.title}")
                for key in sep.mods:
                    if key in pkg_by_key:
                        p = pkg_by_key[key]
                        print(f"  - {p.comment or p.key} ({p.key})")
                        listed.add(key)
            unlisted = [p for p in prof.packages if p.key not in listed]
            if unlisted:
                print("== (not in any separator)")
                for p in unlisted:
                    print(f"  - {p.comment or p.key} ({p.key})")
        return 0

    if args.command == "restore":
        try:
            restore_plan = modops.plan_restore(
                game_dir, data_dir, state_dir, args.timestamp
            )
        except OSError as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        return _run_change_plan(
            restore_plan,
            None,
            game_dir,
            data_dir,
            state_dir,
            yes=args.yes,
            check_running=check_running,
            now_fn=clock,
            writer=writer,
        )

    # Load current game state for all other commands.
    try:
        cfg_doc = modfiles.load_config_player(game_dir)
        sep_doc = modfiles.load_separators(data_dir)
        catalog = modfiles.build_catalog(game_dir, data_dir)
        analysis = modfiles.analyze_state(game_dir, cfg_doc, sep_doc, catalog)
    except (modfiles.ModListError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    if args.command == "status":
        running = is_game_running() if is_game_running is not None else game_state()
        if args.json:
            print(
                json.dumps(
                    format_status_json(analysis, game_dir, data_dir, running=running),
                    indent=2,
                )
            )
        else:
            print(
                "\n".join(
                    format_status_text(analysis, game_dir, data_dir, running=running)
                )
            )
        return 1 if analysis.problems else 0

    if args.command == "enable":
        kind_filter = "local" if args.local else ("workshop" if args.workshop else None)
        plan = modops.plan_enable(
            analysis,
            args.mod,
            after=args.after,
            before=args.before,
            section=args.section,
            kind_filter=kind_filter,
        )
        return _run_change_plan(
            plan,
            analysis,
            game_dir,
            data_dir,
            state_dir,
            yes=args.yes,
            check_running=check_running,
            now_fn=clock,
            writer=writer,
        )

    if args.command == "disable":
        plan = modops.plan_disable(analysis, args.mod)
        return _run_change_plan(
            plan,
            analysis,
            game_dir,
            data_dir,
            state_dir,
            yes=args.yes,
            check_running=check_running,
            now_fn=clock,
            writer=writer,
        )

    if args.command == "move":
        plan = modops.plan_move(
            analysis,
            args.mod,
            after=args.after,
            before=args.before,
            section=args.section,
        )
        return _run_change_plan(
            plan,
            analysis,
            game_dir,
            data_dir,
            state_dir,
            yes=args.yes,
            check_running=check_running,
            now_fn=clock,
            writer=writer,
        )

    if args.command == "swap":
        plan = modops.plan_swap(analysis, args.mod, to_kind=args.to)
        return _run_change_plan(
            plan,
            analysis,
            game_dir,
            data_dir,
            state_dir,
            yes=args.yes,
            check_running=check_running,
            now_fn=clock,
            writer=writer,
        )

    if args.command == "profile" and args.profile_cmd == "save":
        save_plan = modops.plan_profile_save(analysis, state_dir, args.name)
        print(f"== profile save {args.name}: {'READY' if save_plan.ok else 'STOPPED'}")
        if save_plan.ok:
            sep_str = (
                f"{len(save_plan.separators)} sections"
                if save_plan.separators is not None
                else "no separators"
            )
            action_word = "overwrite" if save_plan.overwrites else "create"
            print(f"  file:     {save_plan.target_path} ({action_word})")
            if save_plan.overwrites:
                print(f"  replaced: kept as {save_plan.previous_path}")
            print(f"  snapshot: {len(save_plan.packages)} packages, {sep_str}")
        for warn in save_plan.warnings:
            print(f"  note: {warn}")
        for prob in save_plan.problems:
            print(f"  STOP: {prob}")
        if not args.yes:
            if save_plan.ok:
                print("\ndry run: nothing was written (add --yes to save profile)")
                return 0
            return 1
        if not save_plan.ok:
            return 1
        if check_running():
            print(
                "STOP: Barotrauma is running (or process check failed): "
                "close the game so config_player.xml matches the in-game list before saving"
            )
            return 1
        try:
            saved_path = modops.apply_profile_save(
                save_plan, analysis, data_dir, clock()
            )
        except (modfiles.ModListError, OSError) as err:
            print(f"FAILED: {err}", file=sys.stderr)
            return 1
        print(f"\nsaved profile {args.name!r} -> {saved_path}")
        return 0

    if args.command == "profile" and args.profile_cmd == "apply":
        plan = modops.plan_profile_apply(analysis, game_dir, state_dir, args.name)
        return _run_change_plan(
            plan,
            analysis,
            game_dir,
            data_dir,
            state_dir,
            yes=args.yes,
            check_running=check_running,
            now_fn=clock,
            writer=writer,
        )

    if args.command == "clean":
        try:
            return _run_clean(
                args,
                analysis,
                game_dir,
                state_dir,
                check_running=check_running,
                now_fn=clock,
            )
        except (modfiles.ModListError, OSError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
