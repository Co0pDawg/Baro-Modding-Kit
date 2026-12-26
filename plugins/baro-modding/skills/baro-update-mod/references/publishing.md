# Publishing to the Steam Workshop

The agent prepares everything. A person presses Publish: it is public and hard to take back.

## Credit

When the mod builds on someone else's work, put this at the very top of the Workshop page and the README:

- that it isn't your original work
- the original author, linked, then every fork in between, linked
- that the art and design are theirs and will be removed if they ask

Keep a `CREDITS.md` with the Workshop ids and what you used. Your code's licence doesn't cover their art, so say so. Tell the original authors the day you publish. If the mod has no stated terms, ask before you publish, not after. A mod built on DLC content also falls under the game's and the DLC's own terms, so read them.

## The page

- Requirements, including LuaCs and whether it is optional
- Load order, spelled out. If two packages override the same thing, the one higher in the mod list wins. Two that define the same new identifier without an override give an error
- What it isn't compatible with, including the original mod
- Multiplayer: who needs it installed
- Known issues, and where to report bugs (ask for the game version and mod list)

Keep the text in the repo, so it changes with the mod. Steam limits a description to 8,000 characters. Use a square preview image under 1 MB.

## Steps

To publish from the command line instead of the game's Publish tab, use the `baro-workshop-publish` skill: new items go Public by default, and `--visibility private` gives the Hidden-first flow below.

1. Finish the in-game test. `publish.py` warns, without stopping, when the record of in-game checks for exactly the package it would upload is missing, unfinished or has a failed row: make one with `checks.py new`, then a person runs the checks and marks each row in the file. An agent never marks, removes or rewords rows, and tells the person which checks of the test script it left out, never-run ones first. The game's own Publish tab doesn't look at the record, so finish the checks before using it too.
2. Publish as Hidden.
3. The game writes a `steamworkshopid` into `filelist.xml`. Commit it. Without it the next upload creates a second Workshop item.
4. Publish add-ons the same way, and set their Required Items on the Steam page by hand.
5. Turn off your local copy, subscribe to your own mod, and test that.
6. Switch to Public. If you keep a Workshop collection, run `collection.py sync --yes` (in `baro-workshop-publish`) to add it there.

For each update, raise the mod version, write a change note, add a changelog entry and run the in-game checks again on the new package.

`altnames` in `filelist.xml` helps the game find a renamed mod, but only in local copies: a Workshop install replaces that line with its own (`Workshop.cs:493-506`). Choose the name before you publish.
