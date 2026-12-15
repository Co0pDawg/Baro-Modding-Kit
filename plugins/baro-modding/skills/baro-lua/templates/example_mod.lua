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

-- Counts the living characters of `team`. `characters` is a C# collection: MoonSharp runs it in a generic
-- for directly (a for over pairs() or a call to GetEnumerator() does not work in game).
function Mod.count_crew(characters, team)
    local count = 0
    for character in characters do
        if not character.IsDead and character.TeamID == team then
            count = count + 1
        end
    end
    return count
end

function Mod.on_think()
    if not Game.RoundStarted then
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
