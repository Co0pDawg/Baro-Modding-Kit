---
name: baro-lua
description: Rules, test tools and templates for Barotrauma mods written in Lua with LuaCs (Lua For Barotrauma) - hooks and patches, C# collections and enums in MoonSharp, frame budget, multiplayer authority, saving, UI, and offline tests that don't hide engine behaviour. Use when writing, testing, debugging or reviewing a LuaCs mod, or when Lua code passes its tests but fails in game.
---

# Barotrauma LuaCs Lua

`references/rules.md` next to this file has every rule with its reason. The scripts and templates named below are in this skill's own folder.

## Is Lua needed at all?

Find the engine limit that XML can't get past first. Use Lua only for that one thing, and keep the XML part of the mod working when LuaCs isn't installed. Lua runs only where LuaCs is installed: in multiplayer, on the server for game logic and on each client for anything on screen.

## The ones that cost us the most

- **Our tests passed and the game failed, again and again, because the stubs were wrong.** Make stubs behave like the engine (table below).
- **A C# list arrives as a copy.** Changing it changes nothing in the game.
- **Enums are numbers.** `tostring(character.TeamID)` is `"1"`, not `"Team1"`.
- **Generic C# methods lose their argument.** The call seems to work, but the method receives null.
- **`think` runs 60 times a second, even while paused.** Spread heavy work over frames.
- **`t[#t + 1] = x` is very slow in MoonSharp** on big lists: 40,000 appends took about 4.5 seconds against 13 ms with a counter.
- **`return nil` in a patch replaces the game's result.** A plain `return` doesn't.

| In the game | A stub that tells the truth |
| --- | --- |
| `List<T>` or array | A new table copy on every read |
| `HashSet`, LINQ result, other collections | A function iterator, not a table. A LINQ result fails if walked twice |
| Enum | A number |
| Generic method | A function that acts as if it was given null |
| Missing member | An error, not nil |
| Game text | Copied from the game's own text files |

## Test offline

1. Copy `templates/run_tests.lua` into your mod's repo as `tests/run_tests.lua`. It has assertions and engine-like stubs. Set `MOD_FILE` near the top to your own script and replace the example tests. Until you do, it needs `templates/example_mod.lua` beside it.
2. Copy `templates/luacheckrc.lua` to `.luacheckrc` and list the engine globals you use.
3. Run the tests on normal Lua, then on the interpreter the game uses (Windows, PowerShell 7, LuaCs installed):

   ```
   lua tests/run_tests.lua
   pwsh -NoProfile -File <this skill>/scripts/run_moonsharp.ps1 -Script tests/run_tests.lua
   ```

   The second one matters more. Sorting, `#`, number printing and speed all differ. It exits with 0 when the tests pass, 1 when they fail and 2 when it can't find LuaCs or the script; add `-Dll "<path>"` if LuaCs is somewhere unusual.
4. Break the code on purpose and confirm a test fails.
5. Then test in game. Offline tests can't show you the real engine: hooks that never fire, UI, network and saves need a real run.

## Before calling it done

- [ ] Tests pass on both interpreters, and luacheck is clean
- [ ] Every hook and patch has its own identifier and its own `pcall`, and logs a failure once
- [ ] `parameterTypes` is given for every overloaded method you patch
- [ ] State changes happen only on the server or in single player, and server message handlers check who sent the message
- [ ] The worst frame was measured in game with a large sub, not only the average
- [ ] Checked: paused, round end, script reload, a second player, the mod turned off
- [ ] The console shows no Lua errors and no "has multiple overloads" warning
- [ ] The final report says what was tested offline, what in game, and what wasn't
