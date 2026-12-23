---
name: baro-update-mod
description: Bring an old or broken Barotrauma mod up to date, or check your own mods after a game update - audit the XML against the installed game and DLC, separate intended changes from outdated copies, rebuild overrides, credit the original authors and prepare a Workshop release. Use when updating, forking, auditing, maintaining or publishing a Barotrauma mod.
---

# Updating a Barotrauma mod

Assume the mod is broken until you have checked it. A clean error console doesn't mean it works: the game ignores attributes it doesn't know. Use the `baro-items`, `baro-lua` and `baro-bot-ai` skills for the rules on each kind of change, `references/publishing.md` next to this file when you release, and the `baro-workshop-publish` skill to upload from the command line (new items go Public by default; pass `--visibility private` for the Hidden-first flow).

## The tools

Both scripts are in this skill's `scripts` folder, need only Python 3.10 or later, and never change the game or the mod. Give the game folder as the first argument or set `BAROTRAUMA_DIR`.

```
python audit.py "<game folder>" --mod "<mod folder>" --out audit.md
python game_version.py "<game folder>" --save     # remember the installed versions
python game_version.py "<game folder>"            # later: says what changed (exit code 1 if anything did)
```

The audit reports:

- references to items, afflictions and particles that don't exist
- items defined twice
- how each override differs from the vanilla item today
- missing images and sounds, and names that differ only in upper and lower case (the game corrects these, so fixing them is optional)
- elements and attributes no vanilla file uses
- items that DLC extensions will change because of a tag

If the mod uses files from other mods, the audit looks for those in the game's own folders and the Workshop install folder. Add `--mods-dir "<folder>"` for any other place.

Read each line as a lead, not a verdict. An attribute vanilla never uses can still be valid: look it up in the component's class in the game source.

## Work in this order

1. **Keep the original.** Commit the mod exactly as downloaded to its own branch, and never edit that branch.
2. **Write down where it came from:** every author and fork in the chain, their stated terms, and whether they are still active. Ask before you republish someone's work.
3. **Read `filelist.xml` first.** Content files it doesn't list are never loaded, however important they look. Lua is the exception: LuaCs finds scripts through `ModConfig.xml` or the `Lua` folder, so look there too.
4. **Run the audit,** and read the game's changelog from the mod's `gameversion` to now.
5. **Sort the differences.** Compare the mod's copy, the vanilla item of that time and the vanilla item now. What differs from both was intended. The rest is just old.
6. **Show the person a list** of what is broken, what is outdated and what you suggest, before changing numbers.
7. **Rebuild overrides with a script** that starts from the current vanilla item, and add a check that fails on any unplanned difference.
8. **Keep identifiers the same** so items in existing saves survive.
9. **Run the audit again, then test in game** from `LocalMods` with the Workshop copy turned off. The `baro-mod-list` skill's `swap` command switches between the two copies.

## After each game update

1. Run `game_version.py` to see what changed.
2. Run the audit and compare it with the last report. Anything new came from the update.
3. Rebuild overrides and run your checks and Lua tests.
4. Check your workarounds: the game may have fixed the bug.
5. Play the parts the changelog mentions, then run `game_version.py --save`.

## Before calling it done

- [ ] Every audit line is fixed or explained
- [ ] Optional changes are a separate package the player can turn off
- [ ] Two of your own mods never override the same vanilla item
- [ ] An old save loads with its items intact
- [ ] Tested with the DLC on and off, if the mod supports both
- [ ] Credits name the original author and every fork
