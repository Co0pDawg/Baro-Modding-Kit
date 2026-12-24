-- Offline test skeleton for a LuaCs mod. Copy it to <your repo>/tests/run_tests.lua, point MOD_FILE at your
-- mod's Lua, and replace the example tests. Run it on reference Lua and on MoonSharp (what the game uses):
--   lua tests/run_tests.lua
--   pwsh -NoProfile -File <this skill>/scripts/run_moonsharp.ps1 -Script tests/run_tests.lua
-- It prints one FAIL line per failed check, a summary, and exits 1 when anything failed, or 2 on Lua 5.1.
-- To check the engine names the stubs use against the installed game (names and enum numbers only):
--   lua tests/run_tests.lua --engine-members engine-members.txt
--   pwsh -NoProfile -File <this skill>/scripts/check_engine.ps1 -Members engine-members.txt
--
-- The stubs below stand in for the engine: they copy how values reach Lua in game (a C# List is a fresh table
-- copy, other collections are iterators, enums are numbers, a missing member is an error), but they are not
-- the engine. Passing here does not prove the mod works: an in-game run is still needed.

-- The game's Lua has table.pack and table.unpack; Lua 5.1 does not. MoonSharp's _VERSION does not tell.
if not (table.pack and table.unpack) then
    io.stderr:write("run_tests.lua needs Lua 5.2 or later, but " .. (arg and arg[-1] or "this interpreter")
        .. " is " .. tostring(_VERSION) .. " without table.pack and table.unpack: "
        .. "run it with the full path of a newer lua\n")
    io.stderr:flush()
    os.exit(2)
end

local script_dir = (arg and arg[0] or ""):match("^(.*)[/\\][^/\\]*$") or "."
-- The file under test, relative to this script. MoonSharp has no package.path, so load files with loadfile.
local MOD_FILE = script_dir .. "/example_mod.lua"

-- Assertions -------------------------------------------------------------------------------------

local passed, failed = 0, 0
local real_print = print

local function check(name, condition, detail)
    if condition then
        passed = passed + 1
    else
        failed = failed + 1
        real_print("FAIL " .. name .. (detail and (": " .. detail) or ""))
    end
end

local function eq(name, got, want)
    check(name, got == want, "got " .. tostring(got) .. ", want " .. tostring(want))
end

-- Runs one test body; an error inside it counts as a failure instead of stopping the run.
local function test(name, body)
    local ok, err = pcall(body)
    check(name .. " (ran without error)", ok, tostring(err))
end

-- Engine stubs -----------------------------------------------------------------------------------

-- The names the stubs claim the game has, as the lines --engine-members writes, and how many objects were
-- made without a type name, so their members are not among them.
local engine_names = {}
local untyped_objects = 0

-- Notes that the C# type `type_name` (its full name, a nested type as Outer+Nested) has these members, and
-- returns them. Use it for a static class; with is_enum the values are its numbers and are checked too.
-- Name only the game's own types: LuaCs's Hook, Timer and Game are not in the game's files.
local function engine_type(type_name, members, is_enum)
    for key, value in pairs(members) do
        local line = type_name .. "\t" .. tostring(key)
        if is_enum then
            if type(value) ~= "number" or value ~= math.floor(value) then
                error(type_name .. "." .. tostring(key) .. " is not a whole number: " .. tostring(value), 2)
            end
            line = line .. "\t" .. string.format("%d", value)
        end
        engine_names[line] = true
    end
    return members
end

-- A C# List or array as Lua sees it: a new table copy on every read, so changing it changes nothing in game.
local function clr_list(values)
    local copy = {}
    for i, value in ipairs(values) do
        copy[i] = value
    end
    return copy
end

-- A game object as Lua sees it: reading or writing a member it does not have is an error, not nil.
-- type_name (optional) is its C# type, for --engine-members.
local function clr_object(members, type_name)
    if type_name then
        engine_type(type_name, members)
    else
        untyped_objects = untyped_objects + 1
    end
    return setmetatable({}, {
        __index = function(_, key)
            if members[key] == nil then
                error("cannot access field " .. tostring(key) .. " of userdata")
            end
            return members[key]
        end,
        __newindex = function(_, key, value)
            if members[key] == nil then
                error("cannot access field " .. tostring(key) .. " of userdata")
            end
            members[key] = value
        end,
    })
end

-- Any other C# collection (a LINQ result, an IEnumerable a method returns): usable in `for x in collection do`,
-- with no Count, no indexing and no GetEnumerator(). By default it can be walked only once, like a lazy LINQ
-- query; walking it again is an error, so a mod that walks one twice fails here. Pass { rewalkable = true }
-- for a stored collection such as a HashSet, which every `for` walks from the start.
local function clr_enumerable(values, opts)
    local rewalkable = opts and opts.rewalkable
    local i, done = 0, false
    return function()
        if done then
            if not rewalkable then
                error("collection already walked: store it in a table to walk it twice", 2)
            end
            i, done = 0, false
        end
        i = i + 1
        local value = values[i]
        if value == nil then
            done = true
        end
        return value
    end
end

-- Enums arrive as numbers (Character.cs).
local CHARACTER_TEAM_TYPE = engine_type("Barotrauma.CharacterTeamType",
    { None = 0, Team1 = 1, Team2 = 2, FriendlyNPC = 3 }, true)

local world = {}

-- Clears every global the mod can see and builds fresh stubs. Call it at the start of each test.
local function reset_stubs(opts)
    opts = opts or {}
    world = {
        clock = 0,
        hooks = {},
        timers = {},
        characters = opts.characters or {},
        printed = {},
    }
    CLIENT = opts.client ~= false
    SERVER = opts.server == true
    CharacterTeamType = CHARACTER_TEAM_TYPE
    Game = {
        IsMultiplayer = opts.multiplayer == true,
        IsSingleplayer = opts.multiplayer ~= true,
        RoundStarted = opts.round_started ~= false,
        Paused = opts.paused == true,
    }
    Hook = {
        Add = function(event_name, id, fn)
            world.hooks[event_name] = world.hooks[event_name] or {}
            world.hooks[event_name][id] = fn
        end,
        Remove = function(event_name, id)
            if world.hooks[event_name] then
                world.hooks[event_name][id] = nil
            end
        end,
    }
    Timer = {
        GetTime = function() return world.clock end,
        -- Timer.Wait(fn, milliseconds): run fn once the clock passes the delay.
        Wait = function(fn, ms)
            world.timers[#world.timers + 1] = { at = world.clock + ms / 1000, fn = fn }
        end,
    }
    -- CharacterList is a List<Character>: every read returns a new table copy. Any other member is an error,
    -- as on the game's own static class; add the members your mod uses, each as a function that returns the
    -- member's value (for a method, the method itself).
    local static_members = engine_type("Barotrauma.Character", {
        CharacterList = function() return clr_list(world.characters) end,
    })
    Character = setmetatable({}, {
        __index = function(_, key)
            if static_members[key] then
                return static_members[key]()
            end
            error("cannot access field " .. tostring(key) .. " of static userdata Character", 2)
        end,
        __newindex = function(_, key)
            error("cannot set field " .. tostring(key) .. " of static userdata Character", 2)
        end,
    })
end

-- Fires every callback added for `event_name`, as the game does each frame for "think".
local function fire(event_name, ...)
    for _, fn in pairs(world.hooks[event_name] or {}) do
        fn(...)
    end
end

-- Moves the stub clock forward and runs the Timer.Wait callbacks that came due.
local function advance(seconds)
    world.clock = world.clock + seconds
    local due, later = {}, {}
    for _, t in ipairs(world.timers) do
        if t.at <= world.clock then
            due[#due + 1] = t
        else
            later[#later + 1] = t
        end
    end
    world.timers = later
    for _, t in ipairs(due) do
        t.fn()
    end
end

local function make_character(team, is_dead)
    return clr_object({ TeamID = team, IsDead = is_dead == true }, "Barotrauma.Character")
end

-- Loads the mod with print captured; returns the module table the file returns.
local function load_mod()
    world.printed = {}
    print = function(line) world.printed[#world.printed + 1] = tostring(line) end
    local chunk = assert(loadfile(MOD_FILE))
    local ok, mod = pcall(chunk)
    print = real_print
    if not ok then
        error(mod, 0)
    end
    return mod
end

local function capture(fn)
    print = function(line) world.printed[#world.printed + 1] = tostring(line) end
    local ok, err = pcall(fn)
    print = real_print
    if not ok then
        error(err, 0)
    end
end

-- Tests ------------------------------------------------------------------------------------------

test("count_crew reads both collection shapes and compares teams as numbers", function()
    reset_stubs()
    local mod = load_mod()
    local list = {
        make_character(CharacterTeamType.Team1),
        make_character(CharacterTeamType.Team1, true),
        make_character(CharacterTeamType.Team2),
        make_character(1),
    }
    eq("living team 1, list", mod.count_crew(clr_list(list), mod.PLAYER_TEAM), 2)
    eq("living team 1, other collection", mod.count_crew(clr_enumerable(list), mod.PLAYER_TEAM), 2)
    eq("living team 2", mod.count_crew(clr_enumerable(list), CharacterTeamType.Team2), 1)
    eq("empty list", mod.count_crew(clr_enumerable({}), mod.PLAYER_TEAM), 0)
end)

test("singleplayer load adds one think hook and logs only when the count changes", function()
    reset_stubs({ characters = { make_character(1), make_character(1) } })
    local mod = load_mod()
    check("think hook added", world.hooks.think ~= nil and world.hooks.think["examplemod.think"] ~= nil)
    capture(function() fire("think") end)
    eq("first think logs", world.printed[1], "[ExampleMod] crew alive: 2")
    capture(function() fire("think") end)
    eq("same frame time: no second log", #world.printed, 1)
    world.characters[2].IsDead = true
    advance(mod.CHECK_SECONDS - 1)
    capture(function() fire("think") end)
    eq("before the interval: no check", #world.printed, 1)
    advance(1)
    capture(function() fire("think") end)
    eq("after the interval: new count logged", world.printed[2], "[ExampleMod] crew alive: 1")
end)

test("no checks before the round starts", function()
    reset_stubs({ round_started = false, characters = { make_character(1) } })
    load_mod()
    capture(function() fire("think") end)
    eq("nothing logged", #world.printed, 0)
end)

test("no checks while the game is paused", function()
    reset_stubs({ paused = true, characters = { make_character(1) } })
    load_mod()
    capture(function() fire("think") end)
    eq("nothing logged", #world.printed, 0)
end)

test("a misspelled member is an error, as it is in game", function()
    reset_stubs()
    local character = make_character(1)
    check("read raises", not pcall(function() return character.TeamId end))
    check("write raises", not pcall(function() character.Dead = true end))
    check("static read raises", not pcall(function() return Character.CharacterLst end))
    check("static write raises", not pcall(function() Character.CharacterList = {} end))
end)

test("a lazy collection walks once; a HashSet walks again", function()
    local function walk(collection)
        local n = 0
        for _ in collection do
            n = n + 1
        end
        return n
    end
    local lazy = clr_enumerable({ 1, 2 })
    eq("first walk", walk(lazy), 2)
    check("second walk raises", not pcall(walk, lazy))
    local set = clr_enumerable({ 1, 2 }, { rewalkable = true })
    eq("set first walk", walk(set), 2)
    eq("set second walk", walk(set), 2)
end)

test("a multiplayer client registers nothing", function()
    reset_stubs({ client = true, multiplayer = true })
    load_mod()
    eq("no hooks", next(world.hooks), nil)
end)

test("Timer.Wait stub runs a callback once its delay passes", function()
    reset_stubs()
    local ran = 0
    Timer.Wait(function() ran = ran + 1 end, 1500)
    advance(1)
    eq("not yet", ran, 0)
    advance(1)
    eq("ran once", ran, 1)
    advance(5)
    eq("still once", ran, 1)
end)

for i = 1, #(arg or {}) do
    if arg[i] == "--engine-members" then
        local path = assert(arg[i + 1], "--engine-members needs a file name")
        local lines = {}
        for line in pairs(engine_names) do
            lines[#lines + 1] = line .. "\n"
        end
        table.sort(lines)
        real_print(string.format("engine members: %d names; %d objects made by clr_object without a type "
            .. "are not in them", #lines, untyped_objects))
        if #lines == 0 then
            -- An older list left in place would be checked as if it were this run's.
            os.remove(path)
            local left = io.open(path, "r")
            if left then
                left:close()
                error("cannot delete the older list " .. path)
            end
            real_print("engine members: nothing to write, " .. path .. " was not made: give the stubs type names")
        else
            local file = assert(io.open(path, "w"))
            assert(file:write(table.concat(lines)))
            assert(file:close())
        end
    end
end

real_print(string.format("%d passed, %d failed", passed, failed))
os.exit(failed == 0 and 0 or 1)
