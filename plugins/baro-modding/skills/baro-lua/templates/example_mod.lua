-- A tiny LuaCs mod that templates/run_tests.lua tests. Copy the pattern, not the feature.
-- Every CHECK_SECONDS it counts the living crew of the player team and logs a line when the count changes.
-- In a mod it would sit in <ModFolder>/Lua/Autorun/; the game ignores the returned table, the tests use it.

local Mod = {}

Mod.CHECK_SECONDS = 5
-- CharacterTeamType.Team1. Enums reach Lua as plain numbers, so compare by value (Character.cs: None = 0,
-- Team1 = 1, Team2 = 2, FriendlyNPC = 3).
Mod.PLAYER_TEAM = 1

Mod.next_check = 0
Mod.last_count = nil

-- Calls fn for each element of a C# collection. A List or array reaches Lua as a table copy; any other
-- collection (a HashSet, a LINQ result) can only be walked by a bare for. GetEnumerator() works for neither.
function Mod.each(collection, fn)
    if type(collection) == "table" then
        for _, value in ipairs(collection) do
            fn(value)
        end
    else
        for value in collection do
            fn(value)
        end
    end
end

-- Counts the living characters of `team` in a C# collection.
function Mod.count_crew(characters, team)
    local count = 0
    Mod.each(characters, function(character)
        if not character.IsDead and character.TeamID == team then
            count = count + 1
        end
    end)
    return count
end

function Mod.on_think()
    -- think keeps running while the game is paused.
    if Game.Paused or not Game.RoundStarted then
        return
    end
    local now = Timer.GetTime()
    if now < Mod.next_check then
        return
    end
    Mod.next_check = now + Mod.CHECK_SECONDS
    local count = Mod.count_crew(Character.CharacterList, Mod.PLAYER_TEAM)
    if count ~= Mod.last_count then
        Mod.last_count = count
        print("[ExampleMod] crew alive: " .. count)
    end
end

-- A multiplayer client only shows what the server decides, so the mod runs on servers and in singleplayer.
if CLIENT and Game.IsMultiplayer then
    return Mod
end

Hook.Add("think", "examplemod.think", function()
    Mod.on_think()
end)

return Mod
