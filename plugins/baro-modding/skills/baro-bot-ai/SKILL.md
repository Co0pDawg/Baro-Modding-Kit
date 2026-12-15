---
name: baro-bot-ai
description: Rules for changing Barotrauma crew bot behaviour from a LuaCs mod - AI objectives, orders, priorities, turrets, item fetching and stowing, diving gear, and living alongside other AI mods. Use when writing, debugging or reviewing a Barotrauma mod that patches or adds bot AI, gives bots orders, or when a bot ignores, drops or abandons something.
---

# Barotrauma bot AI

Rules learned by shipping several bot mods, each checked against the game source. The full list, with the reason and the engine line for each, is `references/rules.md` next to this file. Read the sections that match your task before you design anything.

| Task | Section of `references/rules.md` |
| --- | --- |
| Any Lua AI mod | A. Reaching the AI from Lua |
| Adding objectives, changing priorities, giving orders | B. Objectives, priorities and orders |
| Gunners, ammo, callouts | C. Turrets |
| Fetching, cleaning up, choosing containers | D. Items and containers |
| Suits, masks, oxygen | E. Diving gear |
| Residents, wrecks, other AI mods, frame cost | F. Teams, cost and compatibility |

Also use the `baro-lua` skill for hooks, collections, multiplayer and testing.

## Work in this order

1. **Get the right source.** Read the AI code for the game version you target (`BarotraumaShared/SharedSource/Characters/AI`). The game code bundled in a LuaCs clone can be a much older version.
2. **Find the decision.** Name the exact method that makes the choice you want to change. Patch that named method, as narrowly as you can.
3. **Work out the numbers.** Write down the priority your objective has in each state and compare it with the engine's bands below.
4. **List every way it can end:** done, abandoned, order dismissed, order replaced, bot interrupted by danger, bot down, round over, script reloaded. Release your bookkeeping in all of them.
5. **Test with stubs that behave like the engine,** then in game with a full crew, then with any AI mod your players are likely to run.

## The ones that cost us the most

- **`AIObjectiveManager.AddObjective` does nothing from Lua.** No error either. Use `AddSubObjective` on a live objective, or add to a registered `Objectives` list, then read the list back.
- **Priority bands:** idle 1, autonomous work up to 59, orders 60 to 70, emergencies 90. A running order must be strictly higher than the best autonomous objective to win.
- **Set `instance.Priority` as well as the return value** when you patch a priority. Subobjectives are sorted by the property.
- **While a subobjective exists, the parent's `Act` normally doesn't run.** A stuck subobjective means a bot standing still.
- **`FindSuitableContainer` returning true with no container means "nothing found",** and the bot then drops the item. False means "still looking".
- **Bots run only on the server or in single player.** Never expect objective state on a multiplayer client.
- **`think` keeps running while the game is paused.** Timers built on it go off during a pause.
- **Your hook isn't the only path.** Other AI mods pick and stow items in their own code.

## Before calling it done

- [ ] Every engine member was found in the source for the target game version
- [ ] No patch targets a compiler-generated name (`<`, `b__`, `DisplayClass`)
- [ ] The objective you add shows up when you read the manager's list back
- [ ] Priorities were compared with the bands for normal, ordered and emergency states
- [ ] Tested: order dismissed midway, order replaced, danger interrupt, bot down, paused, round end
- [ ] Tested with full pockets and with the bot already carrying the same kind of item
- [ ] A patch that throws turns off only its own feature and logs once
- [ ] Timed on the installed MoonSharp with a full crew on a large sub
- [ ] Played in game, with what was seen written down
