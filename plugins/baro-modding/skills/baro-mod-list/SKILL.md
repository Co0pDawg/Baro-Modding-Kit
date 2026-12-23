---
name: baro-mod-list
description: Inspect and safely edit Barotrauma's enabled mod list (config_player.xml) together with Enhanced Mod List's Separators.xml, swap between LocalMods and Workshop copies, save and apply named profiles, clean out unused LocalMods folders, and install Workshop mod updates that Steam has downloaded without changing the load order. Use when asked to check, enable, disable, move, reorder, swap, restore, profile, or clean up Barotrauma mods, to install downloaded Workshop updates, or to undo a mod list change.
---

# Managing Barotrauma's mod list

`scripts/modlist.py` reads and edits Barotrauma's `config_player.xml` together with Enhanced Mod List's `Separators.xml`. Every command that changes files prints a plan first and changes nothing until you add `--yes`.

Always run the dry run first and show the plan to the user. Only run `--yes` after they confirm. Never run `--yes` while Barotrauma is open: the game can rewrite `config_player.xml`, also as it exits, and overwrite edits made while it ran.

## Setup (once)

1. Copy `config.example.json` to `%APPDATA%\baro-mod-list\config.json` (or `~/.config/baro-mod-list/config.json` on Linux) and set `gameDir`. Leave `dataDir`, `stateDir` and `workshopDir` at `null` for the defaults. Personal paths belong there, never in the repo.
   - `dataDir` defaults to `%LOCALAPPDATA%\Daedalic Entertainment GmbH\Barotrauma` on Windows (or `~/.local/share/Daedalic Entertainment GmbH/Barotrauma` on Linux). The tool stops when the folder does not exist, because it would otherwise miss `Separators.xml`.
   - `stateDir` defaults to `%APPDATA%\baro-mod-list` and holds `profiles/`, `backups/`, `removed/`, and `updates/`.
   - `workshopDir` is Steam's workshop folder, which only `update` uses. It defaults to `<gameDir>/../../workshop`, the `steamapps/workshop` folder of the library the game is in. `update --workshop-dir` wins over it.
2. Or skip the config file and pass `--game-dir` (plus optional `--data-dir` and `--state-dir`) on any command, or set `BAROTRAUMA_DIR` to the game folder. A flag wins over the config file, and the config file over `BAROTRAUMA_DIR`.
3. Python 3.10 or later. Standard library only; nothing to install. `update --yes` also needs PowerShell 7 (`pwsh`); every other command, and `update` without `--yes`, works without it.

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
python -I scripts/modlist.py update
python -I scripts/modlist.py update --json
python -I scripts/modlist.py update "Enhanced Autopilot" 3822006749 --yes
python -I scripts/modlist.py backups list
python -I scripts/modlist.py restore --yes
python -I scripts/modlist.py restore 20261222-201500 --yes
```

### Selecting mods

A `MOD` selector can be a filelist `name` (loose match ignoring case and punctuation), a `LocalMods` folder name, a Workshop item id, or the full package key. When nothing matches or several mods match, the command stops and lists the candidates; it never guesses. (`update` leaves out only that name, installs the others and exits with 1.) That includes a Workshop id when both the local and the Workshop copy of the mod are enabled: name one by its full key.

When both a `LocalMods` copy and a Workshop copy are installed, `enable` stops and lists both unless you pass `--local`, `--workshop` or the full key of one of them. A local and a Workshop copy are paired by the `steamworkshopid` in the local `filelist.xml`, or by name when it has none; the output says when a pair is by name only. Enabling a mod whose twin copy is already enabled stops and tells you to use `swap`. `enable` and `swap` refuse a core package, which is selected in the game's menu.

### Placement

- `--after MOD` or `--before MOD`: places the mod next to that enabled mod and joins its section.
- `--section TITLE`: appends after the section's last enabled mod. An empty section uses its `after` fallback.
- None given on `enable`: appends to the bottom of the list in the last enabled mod's section. The plan says so.

### Updating Workshop mods

`update` compares the installed copy of each enabled Workshop mod (`WorkshopMods/Installed/<id>`; also one selected as the core package) with the copy Steam has downloaded, and with `--yes` installs the newer ones in place. The mod keeps its key, so the load order and the separators stay as they are. It never contacts Steam, so it can only know of versions Steam already knows of: it prints how old that knowledge is, and starting Steam refreshes it. Name mods to update only those; a mod that is installed but not enabled can be named too, and with a local and a Workshop copy it always means the Workshop one.

It prints every mod that is not `current`, with the versions it can tell:

- `update ready`: the download is the latest version, and newer than the installed copy.
- `waiting for Steam`: Steam knows of a newer version but has not downloaded it. Let Steam finish, then run it again.
- `unknown`, with the reason: no metadata, no download, no installed copy, a `filelist.xml` that cannot be read, a copy the game did not finish, or no way to tell which copy is newer.

Like the game, it goes by the time: a copy is behind when Steam's update time is later than the `installtime` in its `filelist.xml`, which can also be a date in words. The game takes a copy without a usable `installtime` (such as a folder copied in by hand) as up to date. `update` compares `modversion` there, and says so. When the installed copy has the higher version (you put a newer build there by hand) or the two cannot be compared, it is `unknown` and stays as it is.

- **It refuses, and says why:** a mod made for a game version below 0.18.3.0 (it needs the game's old path fixes), a folder that is or holds a link or junction, a download with no name, one that is not the size Steam says it is, and a mod with no installed copy yet (the game does first installs). The other mods still go ahead. The exit code is 1 when a mod you named cannot be updated or an install failed.
- **Files the new version no longer has:** old `.lua`, `.cs`, `.dll` and `.xml` files are dropped, because stale code can still load. All others are kept, since the mod may have written them (settings, logs), unless the new version has a folder where the file was, or a file where its folder was. The plan lists both groups; `--json` lists every file. A mod that saves its settings as `.xml` in its own folder loses them this way: copy them back from the old copy.
- **Files the new version does have** replace the installed ones, as in the game, also when the mod had changed them.
- **Steps of `--yes`:** it builds all new folders in `<dataDir>/WorkshopMods/baro-mod-list-staging/`, the way the game would (`scripts/build_install.ps1`). Then, for each mod, it checks that the game is closed, swaps the folders, and compares every installed file with what was built. If a swap or that check fails, the old copy goes back.
- **Old copies** move to `<stateDir>/updates/<timestamp>/<id>/` and are never deleted. To undo an update, close the game, move the installed folder away and move the old one back. The game may then install the update again.
- **After an interrupted run**, the next `update` says where the old copy is. When nothing is installed in its place, it also exits with 1: move the copy back before starting the game.
- At the end it checks that `config_player.xml` and `Separators.xml` did not change.
- In `--json`, `updated` says what this run installed; `state` and `installedVersion` are from before it. `listFilesUnchanged` is null when nothing was installed. An unreadable `.acf` gives an error and no JSON.

## Load-order rules

- **A separator is only a label.** It appears above the first of its enabled mods. The real load order is `<regularpackages>` in `config_player.xml`, so both files must stay in the same order with each section's enabled mods contiguous.
- **Higher in the list wins an override.** Moving a mod above or below another mod that edits the same item or prefab can change which mod wins. Check overrides before reordering mods that touch the same items.
- **Turning a DLC off and on moves it to the bottom.** Seen on 2026-12-22 with the game's Extra Content tab. `move` or `profile apply` puts it back.
- **Read while running is allowed, with a caveat.** `status`, `clean` (list), `update` (list), `profile list/show`, and `backups list` work while Barotrauma runs, but `config_player.xml` on disk may be older than what is open in the game menu.

## What a write does

This is what `enable`, `disable`, `move`, `swap` and `profile apply` do. `restore`, `profile save` and `clean --remove` differ as described below the list, and `update` as described above.

1. Prints the full plan. For one mod: what changes, its section, and its neighbours above and below. For `profile apply`: the mods added and removed, whether the order changes, the sections added, removed or renamed, and each mod that changes section. Without `--yes`, stops there.
2. With `--yes`, checks whether Barotrauma is running (and fails closed if the process check itself fails).
3. Refuses when `status` already shows a separator or duplicate-key problem, so you repair that first. `profile apply` is exempt because it replaces both lists, but it stops when a mod in the profile has no readable `filelist.xml`. It also refuses a change that would leave such a problem behind, a file that changed on disk after the command read it, and a file that holds something a rewrite would drop (an unknown attribute or element, or a comment that is not a mod's name); `status` names it.
4. Copies `config_player.xml` and `Separators.xml` (if present) into `<stateDir>/backups/<timestamp>/`, keeping the newest 20 backups of this install. The timestamp is in UTC (early versions used local time); `backups list` sorts by the real time and shows the local time next to it.
5. Rewrites only the `<regularpackages>...</regularpackages>` block of `config_player.xml` as text. Everything outside that block stays byte-identical (encoding, BOM, line endings, attribute layout).
6. Writes each file through a sibling temporary file and `os.replace`. If a write fails or is stopped with Ctrl-C, both files are put back.
7. Re-reads the written files from disk and checks that they hold exactly what was written. If the write landed but a later check failed, the message says so and names the backup: run `status` before you try again, since repeating a `swap` would undo it.

**`restore` puts back the whole `config_player.xml`, not only the mod list.** Game settings changed since the backup (volume, graphics, keys) are reverted too; the plan has a note when that applies, so show it to the user. It works even when the current files are damaged or have list problems. It makes a backup of both files first, so `restore` without a timestamp undoes the last write, and running it again redoes it. The exception is a restore that brought back a deleted `config_player.xml`: the backup made then has no config, so the next `restore` skips it, says so, and takes the one before. For an older state, take the timestamp from `backups list`, which shows the files each backup holds. Several installs can share one `stateDir`: `restore` picks only backups of this install and refuses a timestamp of another one.

`profile save` writes only `<stateDir>/profiles/<NAME>.json`, `clean --remove` only moves folders or links in `LocalMods`, and `update` only replaces folders in `WorkshopMods/Installed`. None of them changes the two list files, so none makes a backup of them. All run dry without `--yes` and refuse while Barotrauma is running. `profile save` also refuses a list with problems, including an enabled mod whose `filelist.xml` is missing or unreadable. `clean` does not, with one exception: any content the tool does not know in the mod list block of `config_player.xml` (an entry, an attribute, a comment that names no mod) stops both the listing and `--remove`, because it may be an enabled mod.

Saving over an existing profile keeps the replaced one as `<NAME>.previous.json` beside it, one level deep; `profile list` does not show it. To get it back, rename it to `<NAME>.json`. `clean` does not protect folders that only the replaced profile uses; if one was removed, move it back from `<stateDir>/removed/` before applying that profile.

If `Separators.xml` does not exist (Enhanced Mod List is not installed or has never run), commands change only `config_player.xml` and say so.

### What it never does

- Never edits game files while Barotrauma is running, and has no command-line flag to bypass that check.
- Never permanently deletes a mod folder. `update --yes` moves the old copy to `<stateDir>/updates/`. `clean --remove --yes` moves normal folders to `<stateDir>/removed/<timestamp>/<folder>`, and only unlinks a junction or symlink while recording its target in `link-target.txt` there. When `stateDir` is on another drive, the folder is copied and every file's content compared before the original is cleared; if anything in it changed meanwhile, the original stays.
- Never follows a junction or symlink during `clean`, and refuses enabled folders (also one that an enabled link points at, and the selected core package), dot-folders (like `.modstore`), folders referenced by a saved profile (unless `--even-if-in-profile`), and paths outside `LocalMods`.
- Never lets a profile name escape `<stateDir>/profiles/` (only letters, digits, spaces, `-`, and `_` are allowed).

## Not yet proven

- Checked on a live install so far (Barotrauma 1.15.41.0 on Windows): `disable` of one local mod, then `enable --after` to put it back; and `swap` and `profile apply`.
  - After the `disable`, the game loaded the list and showed the mod as disabled. Enhanced Mod List showed the first three headers with the right mods; the headers further down were not looked at. Both files were unchanged after the game exited.
  - The `enable` gave back both original files byte for byte, but the game was not started after it.
  - On 2026-12-22 the game loaded a list written by `swap` and one written by `profile apply`, and kept that order when it exited.
- `update --yes` has only been run on copies of real mods. A prototype of the same method installed six updates on a real install on 2026-12-22, and the game then started and loaded them. The folders `build_install.ps1` makes were compared byte for byte with the ones the game had made; the few differences were files the mods write themselves and copies the current game's installer had not made.
- Not checked in the game yet: `move`, `restore`, `clean --remove`, `update --yes`, and a list with a section that has no enabled mods. Do the first of each with the user watching, then check the mod list on the next game start.
- With mods above the first separator, a write gives that separator an `after` naming the mod above it. How Enhanced Mod List reads that has not been checked.
