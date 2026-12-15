# Bot AI rules

Checked against the Barotrauma 1.15.38.1 source. File names are under `BarotraumaShared/SharedSource`; AI files are in `Characters/AI` and `Characters/AI/Objectives`. Line numbers move with each update, so search for the member name.

Rules without a mark were confirmed by reading the source. A mark covers the claim it follows: **(played)** happened to us in game. **(tested)** was shown outside the game, on the installed MoonSharp library or by a mod's own tests. **(found)** turned up in a real mod's files or in a code review; we didn't watch it happen in game.

## A. Reaching the AI from Lua

**A1. Don't add objectives with `AIObjectiveManager.AddObjective` from Lua.**
It is a generic method, and MoonSharp hands it null **(played, tested)**; it then returns without a word (`AIObjectiveManager.cs:108-116`). Use `objective.AddSubObjective(child)` on a live objective, or `Objectives.Add(obj)` after registering the `List<AIObjective>` type (unregister it straight after; see rule B8 of the `baro-lua` skill).
Check: read the manager's list back after adding. Make your test stub of `AddObjective` a no-op too, or the tests pass while the game does nothing.

**A2. Look up every class and member in the source of the game version you target.**
A LuaCs clone can bundle older game code. `Turret.ActiveUser` exists in the 1.13.5.0 code bundled with one clone, but in 1.15.38.1 the member is `User` (`Turret.cs:67-81`). Stubs that copy the same wrong name hide the mistake.

**A3. Don't patch compiler-generated lambdas or display classes** (names with `<`, `b__` or `DisplayClass`).
The names change between builds, and the lambda may be dead code: in `FindDivingGear` the first `GetItemPriority` is overwritten by a second before use (`AIObjectiveFindDivingGear.cs:91-106`), so a patch on the first installs and never runs. Patch named methods such as `CheckItem`, `FindTargetItem` or `HandlePotentialItems`.

**A4. Don't assign a Lua function to a C# `Func<>` member** (`ItemFilter`, `GetItemPriority`, `endNodeFilter`, `ExtraNodeFilter`).
LuaCs converts Lua functions only to a short list of delegate types (`LuaConverters.cs`), and these aren't on it. Patch a method instead. Plain members such as `Equip`, `TakeWholeStack`, `DropIfFails` and `AllowGoingOutside` can be set.

**A5. Run AI code only where the AI runs.**
On a multiplayer client `AICharacter.Update` returns before the AI controller (`AICharacter.cs:122-128`), and `Character.Speak` returns too (`Character.cs:4674`). Guard with `CLIENT and Game.IsMultiplayer`.

**A6. Use a clock that stops when the game is paused, and stop it while the bot's AI is off.**
LuaCs `think` runs while paused. The engine skips the AI when the bot is dead, unconscious, incapacitated or `CharacterHealth.Stun > 0`, and on purpose ignores ragdolling (`AICharacter.cs:46-49`), so don't treat ragdolling as being down.

**A7. Give each patch its own `pcall`.**
On failure, turn off that one feature, leave the vanilla result alone and log once. `Turret.CrewAIOperate` runs every frame for each gunner, so an unguarded error floods the log. Key "log once" on the first line of the error, because the traceback differs by call path **(tested)**.

## B. Objectives, priorities and orders

**B1. When you patch a priority, set `instance.Priority` as well as the return value.**
`SortSubObjectives` calls `GetPriority()` and then sorts by the `Priority` property; only `CalculatePriority` stores the return value (`AIObjective.cs:278-290, 413-418`). Objectives are re-sorted about once a second. Give your own objectives a `BasePriority`: the default priority is `BasePriority` plus devotion, and idle sits at 1.

**B2. Choose priorities against the engine's bands.**

| Value | Meaning |
| --- | --- |
| 1 | Idle |
| 50 | `RunPriority`: the bot runs, and drops gear instead of stowing it |
| 59 | Cap for autonomous loops |
| 60 to 69 | Orders, by place in the order list |
| 70 | A forced order |
| 90 | Emergencies |

An order runs only when it is strictly higher than the top autonomous objective (`AIObjectiveManager.cs:257`). `ForceHighestPriority` is cleared each time the priority is calculated (`AIObjective.cs:413-418`), so keep setting it for as long as you need it.

**B3. Don't use `IsOrder(x.SourceObjective)` to ask "is this part of an order?"**
`IsOrder(null)` is true when there is no forced order (`AIObjectiveManager.cs:855-863`), and children made by an `AIObjectiveLoop` never get a `SourceObjective` (`AIObjectiveLoop.cs:228-234`). Check for nil first, and walk the order's own subobjectives.

**B4. Know what a subobjective does to its parent.**
- While one exists, the parent's `Act` isn't called unless the parent sets `ConcurrentObjectives` (`AIObjective.cs:235-246`).
- Selecting an objective resets it and clears its subobjectives.
- Adding one of a type that is already there replaces the old one, unless `allowMultipleInstances` is set (`AIObjective.cs:248-264`).
- `Completed` and `Abandoned` fire once, then are cleared.

Release your own records when the parent leaves the order or objective list, not only on those two events.

**B5. Give orders with `Character.SetOrder`, not only the AI controller's `SetOrder`.**
The manager drops any order that isn't in the character's own list (`AIObjectiveManager.cs:428-450`). A bot holds three orders. Each new one pushes the others down and the lowest falls off (`Character.cs:4548-4617`), so an order given at manual priority 1 is lost to the next order. Use 3 for "do this now".

**B6. Expect added top-level objectives to be wiped.**
When a bot has no orders left, `CreateAutonomousObjectives` clears and rebuilds the list (`AIObjectiveManager.cs:167, 465-469`). Watch for it and add yours again.

**B7. A custom order that targets an item component needs no code to work.**
The default branch builds a repeating `AIObjectiveOperateItem` (`AIObjectiveManager.cs:712-727`). With no target component it builds nothing and logs "Failed to create an objective". If you copied a vanilla order's XML, compare it with the installed `Content/Orders.xml` after every game update.

**B8. Find the order a gunner is following from the order list, not from the running objective.**
While a turret has a target, its objective is forced to the top every tick (`Turret.cs:1854`), so the old order's objective stays in charge even after the player changes orders. Take the order on that turret with the highest `ManualPriority`.

**B9. One bot per operated item is enforced per order id.**
A new operate order dismisses other bots' orders on that item only when the order id matches (`Character.cs:4482-4497`). A custom order id on the same turret doesn't trigger that, so decide yourself which bot wins.

## C. Turrets

**C1. To stop a bot firing while it still aims and reloads, clear the `Shoot` input after `Turret.CrewAIOperate`.**
That input is the bot's only way to fire, and it is set last, after the range, aim and line-of-sight checks (`Turret.cs:1916-1968`). Block `TryLaunch` in a Before patch as a second guard, and leave targeting alone. The "Firing!" line is spoken just before, so mute it too.

**C2. Don't read a turret's target from `SelectedAiTarget`.**
It is set only for creatures (`Turret.cs:1858-1891`), so with an ice spire or an item as the target it can hold an old creature. `CursorPosition` is aimed ahead of a moving target and is relative to the sub (`Turret.cs:1766-1779, 1910-1914`). The private `currentTarget` field is the real answer; `LuaUserData.MakeFieldAccessible` exposes it.

**C3. Bots reload only when the loader has no usable ammo left** (`Turret.cs:1523`).
To swap ammo types, add your own move objective under the operate objective. While it runs the bot isn't aiming or firing, because the parent's `Act` is paused. Release it on timeout, dismissal, reload and round end.

**C4. Give your bot lines their own ids.**
`DisableLine(id)` mutes an id only for calls that pass a minimum interval (`Character.cs:4659-4695`), and the mute is per character. Reusing a vanilla id means your line can be muted by someone else.

## D. Items and containers

**D1. Know what the item search does before you rank anything** (`AIObjectiveGetItem.cs:455-706`).
- It covers docked subs as well, a slice of items per frame.
- Normally it keeps one best item, with no path check. With `EvaluateAllItems`, at `RunPriority` or above, or when fetching several, it keeps a list and path-checks the best one first.
- If nothing is found it waits 5 seconds, then abandons.
- It has no team filter, so residents of a docked outpost can take your crew's items. Your own bots skip items that belong to the outpost unless the search sets `AllowStealing`, which the search for diving gear does in an emergency.

**D2. Don't assume a search hook sees every pick.**
A `GetItem` objective built for one specific item skips the search (`AIObjectiveGetItem.cs:209-299`). The "get item" order does this, and so can other AI mods.

**D3. Follow `FindSuitableContainer`'s contract when you patch it** (`HumanAIController.cs:1033-1100`).

| Returns | Container | Meaning |
| --- | --- | --- |
| false | any | Still scanning, call again next frame |
| true | set | Use this one |
| true | null | Nothing found: unequipping drops the item, cleaning up abandons |

To replace the result, use a Before patch with `PreventExecution` and `ReturnValue`; an After patch can't clear the out parameter **(tested)**. Don't write to the scan index or the ignored-items list, or the scan can loop forever. There are two overloads, so name the parameter types.

**D4. Know how containers are scored.**
10 if the container's restrictions match the item, 5 for a preferred container, 2 for a secondary one, 1 for an item with no preferences and 0.5 for a fallback locker, each multiplied by a distance factor in which vertical distance counts five times.

**D5. Expect a bot to drop what it carries when a plan fails.**
A failed move drops the item by default (`DropIfFails`, `AIObjectiveMoveItem.cs:40, 169-175`), and the cleanup loop drops its items when it is deselected, which any danger or order change does. Test each of those with the bot's hands and pockets full.

**D6. `Equip = false` is only a preference.**
If no pocket is free the bot carries the item in its hands anyway (`AIObjectiveGetItem.cs:392-403`). A pocketed item can also stack onto the bot's own supplies, and moving the "whole stack" then puts those away too. Move items one at a time when that matters.

**D7. The vanilla cleanup numbers leave little room.**
A carried item is about 58, a loose one about 51 in the same room, and half that until a container is found. Only containers tagged `allowcleanup` are emptied, and an order handles at most 100 targets (`AIObjectiveCleanupItem.cs:44-72`, `AIObjectiveCleanupItems.cs`).

**D8. If you choose targets yourself, include distance and a path check.**
Otherwise the bot walks off to something it can't reach, then gives up.

## E. Diving gear

**E1. To keep a suit on during your task, use `KeepDivingGearOn`.**
Put your work under an objective that already sets it, such as Prepare, or use a type that overrides it (`KeepDivingGearOnAlsoWhenInactive` covers a standing order). The default is false, and the bot undresses when the room is safe (`HumanAIController.cs:718-737`). It drops the suit on the floor if it is suffocating, outside, or at `RunPriority` or above.

**E2. Ask `HumanAIController.NeedsDivingGear` instead of reading oxygen and water yourself.**
It also covers pressure, gaps open to the sea, characters that need no air, and which rooms need a full suit rather than a mask (`HumanAIController.cs:1981-1998`).

**E3. Bots strongly prefer a heavy suit rated for their depth plus 500 m** (`AIObjectiveFindDivingGear.cs:48-106, 223-233`).
They take a weaker one if that is all there is. The exception is a bot that already has a suit too weak for the depth: it looks only for a better one. If your mod chooses suits, apply the same test, or the bot may go looking for another.

## F. Teams, cost and compatibility

**F1. Set a sub's team before expecting bots to work on it.**
Orders are refused on a sub that isn't friendly to the bot (`AIObjective.cs:357-388`), which is why bots do nothing on a wreck. Compare `TeamID` as a number: None 0, Team1 1, Team2 2, FriendlyNPC 3 **(tested)**.

**F2. Budget every stage and log the worst frame, not the average.**
AI hooks run on the main thread. One panel froze the game for 70 to 170 ms on each refresh, though it had looked fast in desktop Lua; splitting the work brought its worst step under 20 ms **(played)**. Index by id rather than scanning every item.

**F3. Share state with other mods through the item, such as a tag.**
A tag saves with the item, survives either mod being turned off and is visible to both. A Lua table is none of those.

**F4. Ship a repair path as well as a hook.**
With one popular AI mod's "take diving gear off when safe" setting on, our patched put-away method was never called, because that mod stows suits itself **(played)**. A command that puts things right afterwards covered the cases the hook couldn't.
