---
name: baro-workshop-publish
description: Publish or update Barotrauma mods on the Steam Workshop from prepared text files, the way the game's Publish tab does (staged copy, title, description, change note, tags, preview, gallery screenshots), collect in-game screenshots for a mod's Workshop gallery, replace only a published item's description, and keep a Workshop collection in sync (adding new mods and syncing items or description). Use when asked to publish, upload or update a mod on the Workshop, change only its page text, add screenshots to a mod's Workshop page, or inspect or sync a Workshop collection.
---

# Publishing mods to the Steam Workshop

`scripts/publish.py` turns "publish 10, 14 and 16" into one command. It reads the mod's text files and its LocalMods package, prints exactly what it would send, and uploads only with `--yes`. It warns when the mod's in-game checks were not all run on exactly that package; `scripts/checks.py` makes and reads their record. `scripts/screens.py` collects screenshots for the Workshop gallery. `scripts/collection.py` checks and syncs a Workshop collection's items and description. `scripts/describe.py` replaces only the description of a published mod. The upload itself is done by `uploader/`, a small .NET program that uses Steamworks.NET; it is the only part that talks to Steam.

Publishing is public and hard to take back. Always run the dry run first and show it to the person. Only run `--yes` when they have read the plan and asked for it. Never pick between candidate files yourself: when the plan says several files fit, ask which one.

## Setup (once)

1. Copy `config.example.json` to `%APPDATA%\baro-workshop-publish\config.json` and fill in the folders. Personal paths belong there, never in the repo. `steamScreenshots: null` finds Steam's screenshot folder for Barotrauma by itself; when several Steam users have one it takes the most recently changed and says so. `collectionId` (Workshop item id string, optional) and `collectionText` (path to the collection description file, optional) enable automatic collection membership for new mods and `scripts/collection.py`.
2. Build the uploader (needs the .NET 8 SDK and Windows x64):
   ```
   pwsh -NoProfile -File scripts/setup_steamworks.ps1
   dotnet build -c Release uploader/BaroWorkshopUpload.sln
   ```
   The setup script downloads Steamworks.NET Standalone 2025.165.0, checks its SHA-256 and copies `Steamworks.NET.dll` and `steam_api64.dll` into `uploader/lib` (not committed). Run the `dotnet build` line again after every update of the kit: the scripts and the uploader change together, and an old build makes them say `the uploader build is older than the scripts: rebuild it with dotnet build -c Release <path>\BaroWorkshopUpload.sln`.
3. Python 3.10 or later. Pillow (`python -m pip install pillow`) is optional: without it, a gallery screenshot of 1 MB or more is an error instead of being shrunk.

Steam must be running and logged in as an account that owns Barotrauma. The uploader starts the Steam API as Barotrauma (app 602960) by setting `SteamAppId`/`SteamGameId` for its own process, as the game does, so no `steam_appid.txt` is needed.

## The text layout

```
<textRoot>/
  18 Supply Crates/
    18 Supply Crates - description (Gameplay mechanics, QOL).txt    new mod: tags in the parentheses
    18 Supply Crates - change note.txt
    done/                                                                  published text moves here
  14 Locker Labels/
    14 Locker Labels - description 1.0.1.txt     update: optional, only when the page changes
    14 Locker Labels - change note 1.0.1.txt     update: the version must equal filelist.xml's modversion
    14 Locker Labels - in-game checks 1.0.1.md   new mods too: made by checks.py, marked by a person
  06 Tool Pack/
    06d Tool Pack Arm - change note 1.2.1.txt    a folder may hold several packages, one letter each
<previewRoot>/18 Supply Crates.png          the new mod's preview
<previewRoot>/14 Locker Labels - 1.0.1.png        an update's new preview (otherwise the preview is unchanged)
<screenshotRoot>/14 Locker Labels/*.jpg           gallery images (see screens.py)
```

- A selector is the folder number with an optional letter (`10`, `16`, `06d`) or a folder name.
- New mod (its filelist.xml has no `steamworkshopid`): an unversioned description and change note. Update: the change note for exactly the filelist's `modversion`; a description for that version only if the page changes. An update's tags stay as they are on Steam unless that version's description name carries tags (`description 1.0.2 (Item, QOL).txt`) or `--tags` is given.
- Extra variants (`description, 30 modules (Outpost, QOL).txt`, an old unversioned change note) are never guessed between: if more than one file fits, the mod stops and lists them. Pass `--description FILE` / `--change-note FILE`. Files that don't fit are listed as "not used".
- The LocalMods package is the one whose filelist `name` matches the mod name (the name in the draft file names without their number and optional letter, e.g. `06d Tool Pack Arm` -> `Tool Pack Arm`, falling back to the folder name only when there are no drafts; case, `&amp;` and punctuation ignored). Once a mod has been published, the item id in its screenshot folder's `.published.json` picks between packages first. No match or several matches stop the mod with near matches listed; pass `--mod-dir`.
- Tags must be Barotrauma's own Workshop tags (case ignored): submarine, item, monster, mission, outpost, beacon station, wreck, ruin, weapons, medical, equipment, art, event set, total conversion, game mode, gameplay mechanics, environment, item assembly, language, qol, client-side, server-side, outdated, library. Anything else stops the mod.

## The in-game checks record

The record shows which in-game checks a person ran on exactly the package to upload. Whatever is missing or failed in it is a warning in the plan, in the dry run and with `--yes`. It never stops the mod or changes the exit code: whether to publish is the person's decision. The plan's first line says it too (`READY (in-game checks FAILED)` or `READY (in-game checks not complete)`), and the lines are:

- `CHECK FAILED: F6: text | note`, one for each failed row, before the others;
- `CHECKS WARNING: ...` for everything else.

1. Put the finished package in LocalMods, then make the record. Rows come from `--row`, or by id from the tables of a test script that have a `#` column, start each row with `|` and are not in a code fence (the `Area` and `Do` cells, or every cell after the id in a table without them). When the mod has a test script, always pass it, so the record can say what was left out:
   ```
   python -I scripts/checks.py new 14 --row "F6: Hold a two-handed item in each hand mode"
   python -I scripts/checks.py new 14 --testing <repo>/TESTING.md --ids F6,U0
   ```
2. A person does each check in the game and marks its row in the file:
   ```
   - [ ] F6: text                       not run: a warning
   - [x] F6: text                       passed
   - [fail] F6: text | what happened    failed: a warning of its own
   - [skip] F6: text | reason           not run on purpose; without a reason a warning
   ```
3. `python -I scripts/checks.py status 14` says whether the checks are complete and lists each open or failed row.

The record also holds a `Checks:` line with every id chosen and, from the test script, `Not included:` with every id left out and `Not included, never run in game:` with those whose row says it was not run ("not run", "never been tested", "untested" and the like). `Not included, maybe never run in game:` has the rows whose section says that in the text above the table, which may cover only some of them. Without a script it says `Not included: unknown (no test script given)`. `new`, `status` and the plan print these, the never-run ones first. They inform and don't stop the mod: the person decides.

**An agent may create the record, but must never mark a row**, not even for a check it believes passes: the marks say what a person saw in the game. No command marks rows either. **An agent must also never remove, reword or comment out a row, or edit the `Checks:` and `Not included` lines.** Before the person tests, show them which checks you left out, the never-run ones first, and ask whether any should be added.

**With the dry run, show the person every `CHECK FAILED` and `CHECKS WARNING` line**, failed ones first, then the skipped rows with their reasons and the checks left out. Never say or write that a check passed when its row does not say so. When they have seen these and say publish, publish: don't refuse, and don't ask them to mark rows first.

- There is a warning when there is no record for the filelist's `modversion`, the record cannot be read or holds a line that is not a row, a heading, a `>` note or one of the lines `new` wrote, a row is hidden in a note or heading, the rows are not exactly those on the `Checks:` line, a row is not run or failed, a skip has no reason after its last ` | `, or no row passed.
- There is also one when any uploaded file changed after the record was made (`Package:` is a hash over them), and the counts then say that the passes are for an earlier state of the package. To test the new package, make a new record: `checks.py new 14 --again --force` writes the same checks, all not run, and keeps the `Not included` lines. If the test script changed too, use `--testing` and `--ids` again, so those lines are current. Without `--force`, `new` keeps a record that has marked rows. Only `name`, `modversion`, `gameversion`, `steamworkshopid`, `expectedhash` and `installtime` on the root of `filelist.xml` may change, because publishing rewrites them; a failed first upload is retried on the same record.
- A record made on another game version (`Game:`) is a warning. So is a record of another `modversion` still in the folder, with its failed and open rows named: decide whether they belong on this version's record.
- When several LocalMods packages match, pass the same `--mod-dir` to `checks.py` as to `publish.py`.
- If the package changes between the plan and the upload, the new warning is printed just before the upload, which goes on.
- After a publish, a complete record moves to `done/`. Any other stays where it is, unchanged, and `publish.py` says so: the person can still finish it, and the next version's plan names its failed and open rows.
- A package file that cannot be read still stops the mod, with or without a record.
- The game's own Publish tab does not look at the record.

## Commands

```
python -I scripts/checks.py new 14 --row "F6: ..."  record the checks to run on the package now in LocalMods
python -I scripts/checks.py new 14 --again --force  the same checks again, all not run, after the package changed
python -I scripts/checks.py status 14              whether the checks are complete, and each open or failed one
python -I scripts/publish.py 10 14 16 06d          dry run: one plan per mod, every problem listed
python -I scripts/publish.py 14 --yes              upload the mods whose plan has no problem
python -I scripts/publish.py 14 --only-check-steam read the item's current title, tags, visibility and version
python -I scripts/screens.py pull --mod 14 --last 3          the 3 newest F12 screenshots
python -I scripts/screens.py pull --mod 14 --since "2026-12-15 20:00"
python -I scripts/screens.py list
python -I scripts/describe.py ID FILE              dry run: sizes and a diff of a published mod's description
python -I scripts/describe.py ID FILE --yes        replace only that description, then read it back
python -I scripts/collection.py status             list collection items and own mods not in it
python -I scripts/collection.py sync               dry run: what would be added and whether description differs
python -I scripts/collection.py sync --yes         add missing own mods to the collection
python -I scripts/collection.py sync --description --yes  also update the collection description from collectionText
```

The person can also drop `.png` or `.jpg` files into `<screenshotRoot>/<NN[x] Mod Name>/` (named like the drafts' prefix, package letter included) directly. Every image there that is not yet in `.published.json` is added to the gallery on the next upload; nothing is ever removed from the gallery. Images of 1 MB or more are shrunk to JPEG copies (at most 1920 px wide) in a temporary folder; the originals are never changed. Screenshots never replace the main preview.

A mod stops (the others go on, and the exit code is 1) when, among other checks: Barotrauma is running (or the process check fails); a selector or LocalMods package cannot be resolved or is repeated; a title or `modversion` is missing/invalid or the title is over 128 bytes; the description or change note is not valid UTF-8, empty, or over 8000 bytes (CRLF counted); a tag is unknown or the tag list is empty; the versions disagree or the change note is already in `done/`; a package file cannot be read; a new mod has no preview; a "new" mod already has a Workshop id in `.published.json` or published text in `done/` (add `steamworkshopid` back to `filelist.xml`, or delete the record if the Workshop item was removed on purpose); an update's Workshop item belongs to another Steam account; a preview is not a PNG/JPEG under 1 MB or a gallery image cannot be read or shrunk; or any file choice is ambiguous. The in-game checks record never stops a mod.

## What an upload does

Mirroring the game's Publish tab (Barotrauma 1.15.38.1, `PublishTab.cs`, client `Steam/Workshop.cs`):

1. Copies the LocalMods package to a temporary staging folder, skipping dot-files, dot-folders and `*.tmp` files. Only the staged `filelist.xml` is changed: `name` = title, `modversion`, `gameversion` = the installed game's version (from `Barotrauma.deps.json`); `expectedhash` and `installtime` are removed (an empty hash skips the game's load check; a wrong one is fatal).
2. New mod: creates the Workshop item, prints its id, and writes its `steamworkshopid` into the LocalMods `filelist.xml` at once, so a failed upload is retried as an update instead of creating a second item. If that write fails, nothing is uploaded. After any failed first upload, publish.py checks the filelist: if the id is there it prints the full retry command; if not, it says to add the id by hand first. It also marks the item as pending in `.published.json`, so the retry goes on even if Steam cannot list the half-made item yet.
3. Sets title, description (if any), language (english), metadata `gameversion=…;modversion=…`, tags (if given), visibility (new items public like the game, updates unchanged unless `--visibility`), content, preview (if any), and adds gallery images. Then submits with the change note and shows progress.
4. After success: writes `modversion`, `steamworkshopid` and `gameversion` into the LocalMods `filelist.xml` (other attributes and the file's formatting kept, `expectedhash`/`installtime` dropped as the game does), moves the used description and change note, and the checks record if it is complete, into `done/`, records the gallery images in `.published.json`, adds a newly published public item to `collectionId` when configured, and prints the item's link. The collection step never fails the publish: when it fails it prints a `collection: FAILED` line with the command that finishes the job, and the exit code stays as it was. If one of the local after-steps fails after the upload, the others still run and the mod is reported as failed with the step named. If Steam says the Workshop legal agreement needs accepting, the item stays hidden until it is accepted on that page.

It never publishes to another app, never removes items from a collection, and never removes gallery images.

## Description only

`scripts/describe.py ID FILE` changes the page text of a mod that is already published and sends nothing else: no title, content, preview, tags, version or change note. It needs no config file and touches no LocalMods or draft file.

- The dry run prints the item's title, both sizes and a diff. Check that the title and the file belong together before adding `--yes`.
- `--yes` sends the text (`SetItemDescription` + `SubmitItemUpdate` with no change note), then reads the item again and compares it exactly. `NOT CONFIRMED` (exit 1) means Steam accepted the update but the read-back did not match. After `FAILED`, run the dry run again to see what Steam has.
- It stops while Barotrauma is running, for another account's item, for a collection (use `collection.py`), and for a file that is not UTF-8, is empty or is over 7999 bytes. It does nothing when Steam already has exactly the same text.
- **Line endings count.** Steam stores the text byte for byte, so a CRLF is 2 bytes and an LF is 1. The file is sent as it is, never converted; when a CRLF file is over the limit, the message says how big it would be with LF. The limit here is 7999, not 8000, because Steam returns the text in an 8000-byte buffer that includes a terminating NUL, so the last byte of an 8000-byte text could not be read back.

## Collection

Set `collectionId` (Workshop item id string) and optionally `collectionText` (path to a UTF-8 description file) in `config.json`, or pass `collection.py` the `--collection ID` and (for `sync`) `--description-file FILE` options; `publish.py` reads only the config:

- **New mods on publish:** when `collectionId` is set and a new mod is in the plan, publish.py reads the collection first (one read-only `check`, skipped while the game runs). A retry of a failed first upload (marked pending) counts as new; other updates do not touch the collection, so an update that switches a mod to public does not join it: run `collection.py sync --yes` afterwards. The plan shows one of:
  - `collection: not configured` when `collectionId` is not set;
  - `collection: will add to <id> '<title>'`, or `collection: will add to <id>` when the collection was not read;
  - either of those followed by ` if the item is public` for a pending retry without `--visibility`, since only Steam knows the item's visibility then;
  - either of those followed by `; could not check the collection (<reason>)` when the read failed (a timeout, Steam not running, an old uploader build); the add still runs after the upload and the uploader checks the collection itself;
  - `collection: will NOT add to <id>: <reason>` when the id is not one to add to: `'<title>' is not a Workshop collection; check collectionId`, `'<title>' does not belong to the logged-in Steam account`, or `Steam reports an error for it (<error>)`;
  - `collection: will NOT add to <id>: the item is <visibility>; collection.py sync adds it once it is public` for a friends, private or unlisted item.

  After a successful new-item publish, the after-step calls `BaroWorkshopUpload collection --id <collectionId> --add <newId>` and prints `collection: added to <id>` or `collection: already in <id>`. Only public items join: a friends, private or unlisted item prints `collection: not added to <id>: the item is <visibility>; collection.py sync adds it once it is public`. A failure prints `collection: FAILED (<reason>); run collection.py sync --yes to add it`, with `fix collectionId, then ` before `run` when the plan found the id is not one to add to (`rebuild, then ` when the uploader build is older than the scripts), and `could not check the collection (<reason>); ` at the start of the reason when the plan-time read failed. It never fails the publish and leaves the exit code unchanged.
- **Status (`collection.py status`):** read-only. Queries the collection and every LocalMods `steamworkshopid` in one `check` call, then lists the collection's items and your own public mods (`ownedByUser` true, visibility public) that are not in it. Own mods that are not public are listed on stderr as left out. Mods Steam could not read (an error, or an id Steam did not return) are listed under `Could not read`, and then status never says none are missing.
- **Sync (`collection.py sync`):** dry run by default. Prints which of your own public mods would be added and whether `collectionText` differs from Steam's current description (line endings, trailing spaces on each line and blank lines at the start and end are ignored). Add `--yes` to apply the additions; add `--description --yes` to also replace the collection's description in a description-only update (`SetItemDescription` + `SubmitItemUpdate`), made with no change note (the expected Steam behavior is that no change-note entry is posted; confirm on first use). Mods Steam could not read are listed under `Could not read`; sync still adds the ones it could read, then exits 1.
- **Guards:** both commands refuse while Barotrauma is running (same process check as `publish.py`) and refuse unless the target is a Workshop collection (file type Collection, `isCollection` in `check`), so a mod id pasted as `collectionId` is never given dependencies. `sync` also refuses unless the collection's `ownedByUser` is true; `status` only warns when it is false. Sync validates the description file with strict UTF-8 and Steam's 8000-byte limit (CRLF counted), never adds the collection to itself, and skips items already in the collection. Never removes items.

## Not yet proven

- Uploading while the game is running: refused until someone has tested that the Steam API can run in both at once.
- The first real upload: do a low-risk update with the person watching, then a new item, then a gallery upload.
- `describe.py --yes` has not run against Steam yet. Do one low-risk item first, and check that its Change Notes tab has no new entry. Steam may still move the item's "Updated" date. How Steam itself enforces the 8000 limit (bytes, and whether it refuses or cuts) is not tested.
- The `collection` verb's writes (`AddDependency`, the description-only update) have not run through the uploader yet, only through a one-off script; run the first `collection.py sync --yes` with the person watching. After the first `sync --description --yes`, check the collection's Change Notes tab for a new entry and that `collection.py sync` then says the description matches.
