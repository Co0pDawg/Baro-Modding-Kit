"""Record the installed Barotrauma versions and say what changed since the last record.

Reads the vanilla gameversion (Content/ContentPackages/Vanilla.xml), each DLC package's
modversion and gameversion (DLC/*/filelist.xml) and the LuaCs version (luacsversion.txt
in the game folder; absent means LuaCs is not installed).

  --save      Record the installed versions to the state file and print them.
  (default)   Compare the installed versions with the state file and print what changed.

Usage: python -I game_version.py ["<Barotrauma folder>"] [--state FILE] [--save]
The game folder defaults to the BAROTRAUMA_DIR environment variable. The state file defaults
to ~/.barotrauma-modding/game_versions.json. --save writes it atomically and keeps the previous
copy as <state>.bak.
Exit codes: 0 unchanged (or saved), 1 changed, 2 error (including no saved state yet: run --save).
"""
import argparse
import glob
import json
import os
import shutil
import sys
import xml.etree.ElementTree as ET

DEFAULT_STATE = os.path.join(os.path.expanduser("~"), ".barotrauma-modding", "game_versions.json")


def _attr(el, name):
    for k, v in el.attrib.items():
        if k.lower() == name:
            return v
    return None


def read_versions(game_dir):
    """{"vanilla": gameversion, "dlc": {name: {"modversion", "gameversion"}}, "luacs": version or None}
    of the installed game. A missing luacsversion.txt means LuaCs is not installed."""
    vanilla = ET.parse(os.path.join(game_dir, "Content", "ContentPackages", "Vanilla.xml")).getroot()
    dlc = {}
    for path in sorted(glob.glob(os.path.join(game_dir, "DLC", "*", "filelist.xml"))):
        root = ET.parse(path).getroot()
        name = _attr(root, "name") or os.path.basename(os.path.dirname(path))
        dlc[name] = {"modversion": _attr(root, "modversion") or "", "gameversion": _attr(root, "gameversion") or ""}
    try:
        with open(os.path.join(game_dir, "luacsversion.txt"), encoding="utf-8-sig") as fh:
            luacs = fh.read().strip()
    except FileNotFoundError:
        luacs = None
    return {"vanilla": _attr(vanilla, "gameversion") or "", "dlc": dlc, "luacs": luacs}


def load_state(path):
    """The saved versions dict, or None when the file is missing; ValueError when it is unreadable."""
    try:
        with open(path, encoding="utf-8") as fh:
            state = json.load(fh)
    except FileNotFoundError:
        return None
    if not isinstance(state, dict) or not isinstance(state.get("versions"), dict):
        raise ValueError(f"{path} is not a saved version state")
    return state["versions"]


def save_state(path, versions):
    """Write {"versions": ...} atomically, keeping the previous record as <path>.bak.

    Raises ValueError when the path holds anything but a saved state, so a mistyped
    --state never replaces a user's file."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    if load_state(path) is not None:
        shutil.copy2(path, path + ".bak")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"versions": versions}, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def describe(v):
    parts = [f"Vanilla {v.get('vanilla') or '?'}"]
    for name, d in sorted((v.get("dlc") or {}).items()):
        parts.append(f"{name} {d.get('modversion', '')}".strip())
    parts.append(f"LuaCs {v.get('luacs') or 'not installed'}")
    return "; ".join(parts)


def changes(old, new):
    """One line per difference between two read_versions results, in a stable order."""
    out = []
    if old.get("vanilla") != new.get("vanilla"):
        out.append(f"Vanilla: {old.get('vanilla') or '?'} -> {new.get('vanilla') or '?'}")
    old_dlc, new_dlc = old.get("dlc") or {}, new.get("dlc") or {}
    for name in sorted(set(old_dlc) | set(new_dlc)):
        if name not in new_dlc:
            out.append(f"DLC {name}: removed")
        elif name not in old_dlc:
            out.append(f"DLC {name}: added ({new_dlc[name].get('modversion') or '?'})")
        else:
            for key in ("modversion", "gameversion"):
                a, b = old_dlc[name].get(key, ""), new_dlc[name].get(key, "")
                if a != b:
                    out.append(f"DLC {name} {key}: {a or '?'} -> {b or '?'}")
    if old.get("luacs") != new.get("luacs"):
        out.append(f"LuaCs: {old.get('luacs') or 'not installed'} -> {new.get('luacs') or 'not installed'}")
    return out


def use_utf8_output():
    """Make stdout and stderr UTF-8, so names and paths in any language print when piped."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (ValueError, OSError):
                pass


def main(argv=None):
    use_utf8_output()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game_dir", nargs="?", default=os.environ.get("BAROTRAUMA_DIR"),
                        help="Barotrauma folder (default: BAROTRAUMA_DIR)")
    parser.add_argument("--state", default=DEFAULT_STATE, help=f"state file (default: {DEFAULT_STATE})")
    parser.add_argument("--save", action="store_true", help="record the installed versions")
    args = parser.parse_args(argv)
    if not args.game_dir:
        parser.error("no game folder: pass it as the first argument or set BAROTRAUMA_DIR")
    try:
        current = read_versions(args.game_dir)
    except (OSError, ET.ParseError) as ex:
        print(f"error: cannot read the game versions under {args.game_dir}: {ex}", file=sys.stderr)
        return 2
    if args.save:
        try:
            save_state(args.state, current)
        except (OSError, ValueError) as ex:
            print(f"error: cannot write {args.state}: {ex}", file=sys.stderr)
            return 2
        print(f"saved: {describe(current)}")
        return 0
    try:
        saved = load_state(args.state)
    except (OSError, ValueError) as ex:
        print(f"error: cannot read {args.state}: {ex}", file=sys.stderr)
        return 2
    if saved is None:
        print(f"error: no saved state at {args.state}; run with --save first", file=sys.stderr)
        return 2
    diff = changes(saved, current)
    if not diff:
        print(f"unchanged: {describe(current)}")
        return 0
    print(f"changed: {describe(saved)} -> {describe(current)}")
    for line in diff:
        print(f"  {line}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
