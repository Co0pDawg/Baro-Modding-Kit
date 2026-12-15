---
name: baro-sub-edit
description: Edit Barotrauma submarine files (.sub) safely by script - unpack and repack, check IDs, wires, pin limits, power links and circuit boxes, compare two versions, and route wires along the sub's own channels. Use when building, modifying, wiring, debugging or reviewing a Barotrauma submarine file, or when updating the sub inside a campaign save.
---

# Barotrauma submarine editing

A `.sub` is gzip-compressed XML. Change it with small scripts, check every change with the tools here, and leave the final test to a person in game. `references/guide.md` next to this file is the full guide: file format, wiring and circuit behaviour, bots and waypoints, campaign saves, publishing.

## The tool

`scripts/sub.py` in this skill's folder needs Python 3.10 or later and nothing else. Give it the game folder with `--game`, or set `BAROTRAUMA_DIR`.

| Command | What it does |
| --- | --- |
| `sub.py unpack My.sub -o work.xml` | Unpacks to XML, byte for byte |
| `sub.py check work.xml --game "<game folder>"` | Checks IDs, references, pin limits, power links and circuit boxes |
| `sub.py diff before.sub after.sub` | Lists everything that changed: items, rooms, walls, waypoints, settings, connections and redrawn wires. Renumbered IDs don't count as changes |
| `sub.py channels work.xml` | Lists long diagonal wires |
| `sub.py route work.xml -o routed.xml` | Redraws those wires in right angles along the sub's existing wire lines |
| `sub.py pack work.xml -o My-new.sub` | Packs the XML back into a `.sub` |

- It never replaces a file unless you pass `--force`, and then it keeps a dated backup beside it. Move those backups out of a mod's folder before you publish.
- If the sub uses items from mods, add `--mod "<mod folder>"` once for each mod. Without it those items are reported as unknown. The sub must also list each mod in its `requiredcontentpackages`.
- `check` reads every item in the game first. Add `--prefabs cache.json` to keep the result for next time; that file is rebuilt in place when the game version changes, and any other existing file is refused.
- Exit codes: 0 fine, 1 problems found, 2 the file or command was wrong.
- Known gap: a mod's own component inside a circuit box is reported as a failure even when it is fine.

## Work in this order

1. **Close the game, or at least the sub editor and any campaign using the sub.** Back up the file.
2. **Unpack, and run `check` before changing anything.** Note the problems that were already there.
3. **Change it with a small script that finds things by content** (identifier plus position, or label text), never by ID. The game renumbers IDs when it loads a sub, then saves the new ones.
4. **Run `check` and `diff`.** The diff should show exactly what you meant to change and nothing else.
5. **Run `channels`** after adding wires or moving what they connect to, then `route` if needed. `route` changes only how wires are drawn.
6. **Pack, then test in game.** Say clearly what the tools checked and what still needs a person.

## Failures the game doesn't report clearly

- A pin normally takes 5 wires, but some differ: a reactor's `power_out` takes 1. Extra wires are dropped on load.
- Power joins an output to an input. Two inputs wired together carry nothing, unless one is a junction box or a docking port.
- In a circuit box, components must come before wires in the XML, or the wires are dropped.
- A campaign keeps its own copy of the sub. Changing your mod's file doesn't change a running campaign. [Campaign Sub Updater](https://github.com/Co0pDawg/Baro-Campaign-Sub-Updater) is a separate tool for that.

## Before calling it done

- [ ] The file was unchanged since you last read it, and a backup exists
- [ ] `check` shows no new problems
- [ ] `diff` shows only the changes you meant
- [ ] New and moved wires follow the sub's wire lines
- [ ] New circuit logic was tested, including when signals arrive in a different order
- [ ] Bots can still reach what they need, if doors or waypoints changed
- [ ] Played in game, with what was seen written down
