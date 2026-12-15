-- luacheck config template for a LuaCs mod. Copy it to your repo as .luacheckrc (or tests/.luacheckrc), rename
-- the folder patterns below to your own, then run from the repo root:
--   luacheck --config .luacheckrc <ModFolder>/Lua tests/run_tests.lua
-- MoonSharp (the interpreter LuaCs uses) is close to Lua 5.2.
std = "lua52"
max_line_length = 120

-- Engine globals LuaCs provides; a mod reads them but must not assign them. Add the ones your mod uses.
local luacs_globals = {
    "CLIENT",
    "SERVER",
    "Game",
    "Hook",
    "Timer",
    "LuaUserData",
    "Submarine",
    "Character",
    "CharacterTeamType",
    "Item",
    "ItemPrefab",
    "Identifier",
    "Networking",
    "File",
    "json",
    -- Client GUI and input.
    "GUI",
    "Vector2",
    "PlayerInput",
    "Keys",
}

-- The test runner assigns stubs for the same globals and swaps print to capture log lines.
local test_globals = { "print" }
for _, name in ipairs(luacs_globals) do
    test_globals[#test_globals + 1] = name
end

-- Your mod's Lua folder (rename "MyMod").
files["MyMod/Lua"] = {
    read_globals = luacs_globals,
}

-- The test runner, and this kit's own templates (they live side by side in templates/).
files["tests/run_tests.lua"] = { globals = test_globals }
files["run_tests.lua"] = { globals = test_globals }
files["example_mod.lua"] = { read_globals = luacs_globals }
