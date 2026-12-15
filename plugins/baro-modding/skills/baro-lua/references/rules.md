# LuaCs Lua rules

Checked in December 2026 against Barotrauma 1.15.38.1, the LuaCs source (master, 2 December 2026) and the MoonSharp library in LuaCs 1.0.124. LuaCs changes often, so check again if your version is newer.

Rules without a mark were confirmed in the LuaCs or game source. A mark covers the rule or the claim it follows: **(played)** happened to us in game. **(tested)** was shown outside the game, on the installed MoonSharp library or by a mod's own tests. **(found)** turned up in a real mod's files or in a code review; we didn't watch it happen in game. **(code only)** was read in the source and never hit in practice.

## A. C# values in Lua

**A1. Know which shape a C# collection takes.** **(tested)**

| C# type | In Lua | Walk it with |
| --- | --- | --- |
| `List<T>`, array | A table **copy**, 1-based, new on every read | `ipairs`, or a bare `for x in list do` (MoonSharp only) |
| `HashSet`, LINQ result, other `IEnumerable` | An iterator | a bare `for x in coll do` only |
| A list type some mod registered | Live userdata, 0-based, with `Count` and `Add` | `for i = 0, list.Count - 1` |

Adding to a copy changes nothing in the game, and `.Count` on a copy reads as nil. `pairs` on an iterator raises an error, and a LINQ result can be walked only once. Never call `GetEnumerator()`. Use one helper that accepts all three shapes.

**A2. Compare enums as numbers.**
LuaCs registers the game's classes but not its enums (`DefaultLuaRegistrar.cs:166-180`); `InputType` is the exception. `CharacterTeamType` is None 0, Team1 1, Team2 2, FriendlyNPC 3. `LuaUserData.CreateEnumTable` gives you names for the numbers. Our guard that compared a team to a name never matched, and its tests passed because the stub used a string.

**A3. Don't call generic C# methods.** **(tested)**
Given a value or an object, the call succeeds but the method receives null or zero. Given nil, it raises an error. `AIObjectiveManager.AddObjective` is the usual victim. Use a non-generic method or a registered list's `Add`, then read the result back.

**A4. Call delegate fields directly: `f(x)`, never `f:Invoke(x)`.** **(tested)**
A Lua function can be assigned only to the delegate types listed in LuaCs's `LuaConverters.cs`. If the type isn't there, patch a method instead.

**A5. Conversions are strict.** **(tested)**
Nil for a number parameter is an error, and nil for an object parameter arrives as null and may crash inside the game. The string `"7"` isn't accepted as a number, and 3.5 for an integer becomes 4. `out` values come back after the return value: `local ok, value = obj.TryGet(x)`. Check for nil before every C# call.

**A6. Reading a member that doesn't exist raises an error.** **(tested)**
Check names against the game source for your version. Beware of a wide `pcall`: it can hide a misspelled name as a feature that quietly does nothing.

**A7. Compare objects freely, but don't store them.**
Two reads of the same item compare equal and work as a table key **(tested)**. In saves and messages, store an id or a name.

**A8. Write game text as real characters, never as byte escapes.** **(played, tested)**
MoonSharp strings are UTF-16, so `"\226\128\150"` is three characters and never matches `‖`. Our tests passed because the stubs used the same escapes.

**A9. Write for Lua 5.2 and test on MoonSharp.** **(tested)**
- `//`, `utf8`, `string.pack` and `debug.getinfo` aren't available.
- `#` on a table with holes gives different answers.
- `"a" < "B"` is true, where normal Lua says false, so sorted names come out in another order.
- `error()` takes only a string.

## B. Hooks and patches

**B1. Give every hook and patch one stable, unique identifier.**
Adding the same identifier again replaces the old hook. Event names ignore upper and lower case, but for common events such as `think` and `roundStart` the identifier doesn't, so `"MyMod.X"` and `"mymod.x"` are two hooks and removing one leaves the other (`EventService.cs:57, 106-124`). Reloading Lua clears all hooks and patches, so don't write your own unpatch step.

**B2. In a patch callback, a plain `return` keeps the game's result and `return nil` replaces it with null.**
LuaCs tests whether anything was returned at all (`LuaPatcherService.cs:577-612`). To skip the original, set `ptable.PreventExecution = true` in a Before patch and say why in a comment.

**B3. Always pass `parameterTypes` when a method has overloads.**
Otherwise LuaCs picks the one with the most parameters and only logs a warning: "has multiple overloads, assuming ...". If two tie for the most, it throws (`LuaPatcherService.cs:325-402`). Private overloads count too. Search the console for that text.

**B4. Wrap each hook and patch body in its own `pcall`.**
If a callback throws, LuaCs logs it and the game carries on with its normal behaviour, every frame. Turn off only the feature that failed, and log once.

**B5. Give each reflection call its own `pcall`** (`RegisterType`, `MakeFieldAccessible`, `MakeMethodAccessible`, `CreateEnumTable`).
They throw when a game update renames the member. Log which one failed and turn off only what needs it.

**B6. Patch named methods, not compiler-generated ones** (`<`, `b__`, `DisplayClass`). The names change with any edit to the class.

**B7. You can't patch code inside DLC plugins while the sandbox is on.**
LuaCs patches only the game's own assemblies. Registering a DLC type to read it depends on the LuaCs version: 1.0.124 lists the Home & Harbor types as allowed, other versions may not, and we haven't tried it in game. Work through the public game types they build on.

**B8. If you must edit a game list, register its exact type, edit, then unregister.**
Registration is global: it changes what every other mod gets when it reads that list type. Keep it to the one call that needs it, and unregister even when the edit fails.

**B9. Run an engine routine only where the engine itself runs it.** **(played)**
One of our mods called an outpost generation step at another time and the hallways landed in the wrong place. Patching the step's own entry point fixed it.

## C. Time and speed

**C1. `think` runs on every 60 Hz step, even while the game is paused.**
`Timer.GetTime()` keeps counting too. Skip your work when `Game.Paused` is true. In a multiplayer round the game never pauses.

**C2. Spread scanning, grouping, sorting, comparing and redrawing over frames.** **(played, tested)**
Budgeting only the scan wasn't enough: grouping 1,000 records took 63 ms in MoonSharp against 4.6 ms in desktop Lua. Always time on the installed MoonSharp, and print the worst frame so the number can be checked in game.

**C3. Keep a counter when building big tables:** `n = n + 1; t[n] = x`. **(tested)**
`#t` walks the table again each time, so the cost grows with the square of the length.

**C4. Update indexes when something changes instead of rebuilding them.** **(played)**
One mod re-read every item each time a bot put something away and froze a busy outpost for 60 to 125 ms.

**C5. Cache type lookups.**
`LuaUserData.IsTargetType` searches every loaded assembly on each call, and throws on nil. Do it once per item prefab. It also matches subclasses: a `Door` is a `Pickable`.

## D. Multiplayer, ids and saving

**D1. Change game state only on the server or in single player.**
`CLIENT` is also true in single player, so test `SERVER or Game.IsSingleplayer`.

**D2. On the server, check who sent a message and whether they are allowed to.**
`Networking.Receive` gives the server `(message, client)`. Treat everything in the message as untrusted.

**D3. Don't use a stored id to mean "the same item".**
The game gives a removed item's id to the next new one. In one mod, a new item could have inherited a removed item's owner **(found)**. Hold the object and check `Removed`.

**D4. Look items up again right before you buy, sell, move or delete them.**
A list built a few frames ago can hold ids that are gone or now belong to something else. Don't expect the server to catch it.

**D5. Setting `item.Tags` is saved but not sent to other players.** **(code only)**
Send your own message, and set it on each side.

**D6. Write files only to the save folder or your own mod folder.**
LuaCs refuses other places and program file types such as `.exe`, `.dll` and `.js`. It checks the default save folder, so a player's custom save path can be refused **(code only)**. Wrap writes in `pcall` and report a failure once.

## E. Loading and lifetime

**E1. `Lua/ForcedAutorun` isn't forced.**
Current LuaCs treats it exactly like `Lua/Autorun`, and only for enabled mods (`ModConfigService.cs:385, 407`). Older guides say otherwise.

**E2. With a `ModConfig.xml`, list every script that should run in it.** The folder scan is skipped when that file exists.

**E3. Use unique `require` names** such as `"MyMod.core"`. The module cache is shared by every mod, so two mods with a `"core"` collide.

**E4. Clean up UI, timers and lists in `Hook.Add("stop", ...)`, and handle `roundEnd`.**
On a client `roundEnd` fires before the round is taken down, so items and characters are still there **(code only)**.

**E5. Make the script safe to run twice.** A reload runs every script again.

## F. UI

**F1. Build a panel once, then change its text and visibility.** **(played)**
A layout group places its children on its next update, so a panel rebuilt on each refresh flickers, and it is slow. If you do add children, call `Recalculate()` before the first draw.

**F2. Show the player what happened.** A button that can fail should say why on the panel, not only in the console.
