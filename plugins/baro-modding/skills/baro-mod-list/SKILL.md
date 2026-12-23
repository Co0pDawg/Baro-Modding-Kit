---
name: baro-mod-list
description: Inspect and safely edit Barotrauma's enabled mod list (config_player.xml) together with Enhanced Mod List's Separators.xml, swap between LocalMods and Workshop copies, save and apply named profiles, and clean out unused LocalMods folders. Use when asked to check, enable, disable, move, reorder, swap, back up, restore, profile, or clean up Barotrauma mods.
---

# Managing Barotrauma's mod list

`scripts/modlist.py` reads and edits Barotrauma's `config_player.xml` together with Enhanced Mod List's `Separators.xml`. Every command that changes files prints a plan first and changes nothing until you add `--yes`.

Always run the dry run first and show the plan to the user. Only run `--yes` after they confirm. Never run `--yes` while Barotrauma is open: the game rewrites `config_player.xml` on exit and overwrites edits made while it ran.

## Setup (once)

1. Copy `config.example.json` to `%APPDATA%\baro-mod-list\config.json` (or `~/.config/baro-mod-list/config.json` on Linux) and set `gameDir`. Personal paths belong there, never in the repo.
   - `dataDir` defaults to `%LOCALAPPDATA%\Daedalic Entertainment GmbH\Barotrauma` on Windows (or `~/.local/share/Daedalic Entertainment GmbH/Barotrauma` on Linux).
   - `stateDir` defaults to `%APPDATA%\baro-mod-list` and holds `profiles/`, `backups/`, and `removed/`.
2. Or skip the config file and pass `--game-dir` (plus optional `--data-dir` and `--state-dir`) on any command.
3. Python 3.10 or later. Standard library only; nothing to install.

## Commands

```
python -I scripts/modlist.py status
python -I scripts/modlist.py status --json
python -I scripts/modlist.py enable "Purple Grow Light" --section "Gear & Equipment"
python -I scripts/modlist.py enable "Turret Ammo Orders" --local --after "Number Key Replies" --yes
python -I scripts/modlist.py disable "Purple Grow Light" --yes
python -I scripts/modlist.py move "Sonar Hotkeys" --before "Enhanced Autopilot" --yes
python -I scripts/modlist.py swap "Turret Ammo Orders" --yes
python -I scripts/modlist.py swap "Prosthetics Plus" --to local --yes
python -I scripts/modlist.py profile save campaign-main --yes
python -I scripts/modlist.py profile list
python -I scripts/modlist.py profile show campaign-main
python -I scripts/modlist.py profile apply campaign-main --yes
python -I scripts/modlist.py clean
python -I scripts/modlist.py clean --remove OldTestMod TurretAmmoOrders --yes
python -I scripts/modlist.py backups list
python -I scripts/modlist.py restore --yes
python -I scripts/modlist.py restore 20261222-201500 --yes
```

### Selecting mods

A `MOD` selector can be a filelist `name` (loose match ignoring case and punctuation), a `LocalMods` folder name, a Workshop item id, or the full package key. When nothing matches or several mods match, the command stops and lists the candidates; it never guesses.

When both a `LocalMods` copy and a Workshop copy are installed, `enable` stops and lists both unless you pass `--local`, `--workshop` or the full key of one of them. A local and a Workshop copy are paired by the `steamworkshopid` in the local `filelist.xml`, or by name when it has none; the output says when a pair is by name only. Enabling a mod whose twin copy is already enabled stops and tells you to use `swap`.

### Placement

- `--after MOD` or `--before MOD`: places the mod next to that enabled mod and joins its section.
- `--section TITLE`: appends after the section's last enabled mod. An empty section uses its `after` fallback.
- None given on `enable`: appends to the bottom of the list in the last enabled mod's section. The plan says so.

## Load-order rules

- **A separator is only a label.** It appears above the first of its enabled mods. The real load order is `<regularpackages>` in `config_player.xml`, so both files must stay in the same order with each section's enabled mods contiguous.
- **Higher in the list wins an override.** Moving a mod above or below another mod that edits the same item or prefab can change which mod wins. Check overrides before reordering mods that touch the same items.
- **Read while running is allowed, with a caveat.** `status`, `clean` (list), `profile list/show`, and `backups list` work while Barotrauma runs, but `config_player.xml` on disk may be older than what is open in the game menu.

## What a write does

This is what `enable`, `disable`, `move`, `swap` and `profile apply` do. `restore`, `profile save` and `clean --remove` differ as described below the list.

1. Prints the full plan: what changes, its section, and its neighbours above and below. Without `--yes`, stops there.
2. With `--yes`, checks whether Barotrauma is running (and fails closed if the process check itself fails).
3. Refuses when `status` already shows a separator or duplicate-key problem, so you repair that first. `profile apply` is exempt because it replaces both lists. It also refuses a change that would leave such a problem behind, a file that changed on disk after the command read it, and a file that holds something a rewrite would drop (an unknown attribute or element, or a comment that is not a mod's name); `status` names it.
4. Copies `config_player.xml` and `Separators.xml` (if present) into `<stateDir>/backups/<timestamp>/`, keeping the newest 20 backups.
5. Rewrites only the `<regularpackages>...</regularpackages>` block of `config_player.xml` as text. Everything outside that block stays byte-identical (encoding, BOM, line endings, attribute layout).
6. Writes each file through a sibling temporary file and `os.replace`. If a write fails or is stopped with Ctrl-C, both files are put back.
7. Re-reads both files from disk and checks that they hold exactly what was written.

**`restore` puts back the whole `config_player.xml`, not only the mod list.** Game settings changed since the backup (volume, graphics, keys) are reverted too; the plan has a note when that applies, so show it to the user. It works even when the current files are damaged or have list problems. It makes a backup of both files first, so `restore` without a timestamp undoes the last write, and running it again redoes it. For an older state, take the timestamp from `backups list`.

`profile save` writes only `<stateDir>/profiles/<NAME>.json` and `clean --remove` only moves folders or links in `LocalMods`. Neither changes the two list files, so neither makes a backup. Both run dry without `--yes` and refuse while Barotrauma is running. `profile save` also refuses a list with problems. `clean` does not, with one exception: when `config_player.xml` holds a mod list entry the tool cannot read, both the listing and `--remove` stop, because that entry may be an enabled mod.

If `Separators.xml` does not exist (Enhanced Mod List is not installed or has never run), commands change only `config_player.xml` and say so.

### What it never does

- Never edits game files while Barotrauma is running, and has no command-line flag to bypass that check.
- Never permanently deletes a mod folder. `clean --remove --yes` moves normal folders to `<stateDir>/removed/<timestamp>/<folder>`, and only unlinks a junction or symlink while recording its target in `link-target.txt` there. When `stateDir` is on another drive, the folder is copied and every file's content compared before the original is cleared.
- Never follows a junction or symlink during `clean`, and refuses enabled folders (also one that an enabled link points at), dot-folders (like `.modstore`), folders referenced by a saved profile (unless `--even-if-in-profile`), and paths outside `LocalMods`.
- Never lets a profile name escape `<stateDir>/profiles/` (only letters, digits, spaces, `-`, and `_` are allowed).

## Not yet proven

- The first real `--yes` write against a live Barotrauma install has not been run yet; do the first real write with the user watching and verify what Enhanced Mod List does with our `Separators.xml` on the next game start.
- With mods above the first separator, a write gives that separator an `after` naming the mod above it. How Enhanced Mod List reads that has not been checked.
