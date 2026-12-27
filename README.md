# Baro Modding Kit

Skills, rules and tools for modding [Barotrauma](https://barotraumagame.com/) with an AI coding agent. They come from building and updating more than a dozen mods and submarines, and from the mistakes made on the way.

An agent left to itself guesses how the game works, and Barotrauma rarely tells you when the guess is wrong: a misspelled attribute is ignored, a Lua call does nothing, a wire disappears on load. This kit gives the agent the rules we had to learn, the engine code behind them, and tools that catch the mistakes.

## What's in it

| Skill | Use it for | Tools |
| --- | --- | --- |
| [`baro-items`](plugins/baro-modding/skills/baro-items/SKILL.md) | Item XML: overrides, effects, containers, recipes, balance | Rules only |
| [`baro-bot-ai`](plugins/baro-modding/skills/baro-bot-ai/SKILL.md) | Crew bots: orders, priorities, turrets, cleaning up, diving gear | Rules only |
| [`baro-lua`](plugins/baro-modding/skills/baro-lua/SKILL.md) | Lua mods for LuaCs: hooks, multiplayer, speed, testing | Test runner for the game's own Lua interpreter, engine-name check for test stubs, test template, luacheck config |
| [`baro-update-mod`](plugins/baro-modding/skills/baro-update-mod/SKILL.md) | Updating an old mod, checking after a game update, publishing | Mod audit, game version check |
| [`baro-sub-edit`](plugins/baro-modding/skills/baro-sub-edit/SKILL.md) | Submarine files: wiring, circuits, bots, campaign saves | Unpack, pack, check, compare, wire routing |
| [`baro-workshop-publish`](plugins/baro-modding/skills/baro-workshop-publish/SKILL.md) | Publishing and updating mods on the Steam Workshop, gallery screenshots, Workshop collection | Publisher with a dry run, in-game checks record, screenshot inbox, collection sync, description-only update, Steam uploader |
| [`baro-mod-list`](plugins/baro-modding/skills/baro-mod-list/SKILL.md) | Enabling, disabling, reordering and swapping mods, installing Workshop updates, Enhanced Mod List separators, profiles, LocalMods cleanup | Mod-list CLI with dry runs, backups, rollback, profiles and safe folder move |

Not using an AI agent? The rule lists are ordinary documents, and the tools are ordinary command-line scripts:
[item rules](plugins/baro-modding/skills/baro-items/references/rules.md) ·
[bot AI rules](plugins/baro-modding/skills/baro-bot-ai/references/rules.md) ·
[Lua rules](plugins/baro-modding/skills/baro-lua/references/rules.md) ·
[submarine guide](plugins/baro-modding/skills/baro-sub-edit/references/guide.md)

## Publishing to the Workshop

`baro-workshop-publish` uploads a mod the way the game's Publish tab does, from text files you keep in one folder per mod (description, change note, tags in the description's file name), plus a previews folder and per-mod screenshot folders for the Workshop gallery. Your folders go in a config file outside the repo (see [`config.example.json`](plugins/baro-modding/skills/baro-workshop-publish/config.example.json)). It prints the full plan first and uploads only when you add `--yes`. The plan warns about every in-game check that failed or that nobody has marked as run on exactly that package, in a record file made with `scripts/checks.py`; the decision to publish stays yours. When `collectionId` is set, new mods also join your Workshop collection after publish, and `scripts/collection.py` checks and syncs the collection's items and description on demand. `scripts/describe.py` replaces only a published mod's description. The [skill](plugins/baro-modding/skills/baro-workshop-publish/SKILL.md) explains the folder layout, the setup and exactly what an upload changes.

## Managing your mod list

`baro-mod-list` reads and edits Barotrauma's `config_player.xml` together with Enhanced Mod List's `Separators.xml` so load order and section headers stay in sync. It can enable, disable, move, and swap mods between LocalMods and Workshop copies, save and apply named profiles, move unused LocalMods folders out of the way without following junctions, and install the Workshop updates Steam has downloaded without touching the load order. Your game paths go in a config file outside the repo (see [`config.example.json`](plugins/baro-modding/skills/baro-mod-list/config.example.json)) or on the command line. Every command that changes something is a dry run until you add `--yes`, and refuses while Barotrauma is running. The commands that change the list back up both files first, and all but `restore` edit only `<regularpackages>` in `config_player.xml`; `restore` puts the whole file back, game settings included. Saving a profile, moving unused folders and updating mods leave both files alone, so they make no backup; an update keeps the old copy of each mod. The [skill](plugins/baro-modding/skills/baro-mod-list/SKILL.md) lists all commands and safety checks.

## Guides

- [What the mod audit finds](docs/audit-example.md): a real run that caught an outdated item the game never complained about.
- [Sort your mod list into separators](docs/mod-list-separators.md): a prompt that has an agent group your enabled mods under headers, using the Enhanced Mod List mod. For players too, with no modding needed.

## Install

**Claude Code**, inside a session:

```
/plugin marketplace add Co0pDawg/Baro-Modding-Kit
/plugin install baro-modding@baro-modding-kit
```

**Any other agent:** each folder in `plugins/baro-modding/skills` works by itself. Copy the ones you want to wherever your agent reads skills. If it doesn't support skills, tell it in your project instructions to read that folder's `SKILL.md` before working on that kind of change.

Then ask for what you want in plain words: "audit this mod against the current game", "why does this battery never drain?", "check my sub's wiring".

## What you need

- Barotrauma installed. The tools read item data from your own copy; none of it is included here.
- Python 3.10 or later for the mod and submarine tools. Nothing else to install, except PowerShell 7 to install Workshop updates with `baro-mod-list`.
- For the Workshop publisher: Windows x64, the .NET 8 SDK and Steam. Its setup script fetches [Steamworks.NET](https://github.com/rlabrecque/Steamworks.NET) (checked against a pinned hash); Pillow is optional, for shrinking large screenshots.
- For Lua mods: [LuaCs](https://github.com/evilfactory/LuaCsForBarotrauma), plus Lua 5.2 and [luacheck](https://github.com/lunarmodules/luacheck) to test outside the game. The runner for the game's own Lua interpreter needs Windows and PowerShell 7; the engine-name check needs PowerShell 7 and the installed game.

Setting `BAROTRAUMA_DIR` to your game folder saves passing it each time. On Windows:

```
setx BAROTRAUMA_DIR "C:\Program Files (x86)\Steam\steamapps\common\Barotrauma"
```

On Linux, in your shell profile:

```
export BAROTRAUMA_DIR="$HOME/.local/share/Steam/steamapps/common/Barotrauma"
```

## How far to trust it

- The item, bot AI and Lua rules were checked against the source of Barotrauma **1.15.38.1** in December 2026. Most were only read in the source. Marks show which ones we also met in game, tested outside it, or found in a mod's files. The submarine guide comes mostly from building subs, and only parts of it were checked that way. Updates will make some of them wrong, so the skills tell the agent to look things up again.
- The tools were run on real mods and submarines, but they can't replace playing. Test in game, and back up your saves and subs first.
- Of the changes `baro-mod-list` makes, disabling a mod, swapping copies and applying a profile have been checked in the game itself so far. Enabling was run on a real install, but the game was not started after it. Moving, restoring, cleaning up and updating were checked on copies of real files only.
- The audit reports leads, not verdicts.

## Related

- [Campaign Sub Updater](https://github.com/Co0pDawg/Baro-Campaign-Sub-Updater): move a running campaign to a newer version of its submarine
- [Sub building guide](https://github.com/Co0pDawg/Baro-Sub-Building-Guide): the submarine guide by itself

## Contributing

Corrections are very welcome, above all "this changed in version X". For a rule, say what went wrong, how you confirmed it (file and member name, or what you saw in game) and the game version. For a tool, add a test; `python -m pytest tests` runs them all. Please don't add game files or other people's mod files.

## License

[MIT](LICENSE) for everything in this repo. Barotrauma belongs to its owners, and this is an unofficial fan project.

<sub>🤖 Generated with [Claude Code](https://claude.com/claude-code), built with [Orc-istration](https://github.com/Co0pDawg/Orc-istration) 🧌 in [Orca ADE](https://github.com/stablyai/orca) 🐋</sub>
