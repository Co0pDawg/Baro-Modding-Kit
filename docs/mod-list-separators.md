# Sort your Barotrauma mod list into separators with an AI agent

The [Enhanced Mod List](https://steamcommunity.com/sharedfiles/filedetails/?id=3850942783) mod adds separators (section headers) to Barotrauma's mod list. You can add and drag them by hand, but with 50+ mods it is quicker to have an agent sort the whole list for you.

We did this with 60 mods and ended up with 12 sections. Every item override still went to the same mod as before.

## What you need

- Barotrauma on Windows, with LuaCs and Enhanced Mod List installed and enabled. This was done on Barotrauma 1.15.38.1 and Enhanced Mod List 1.0.5.
- An AI agent that can read and edit files on your PC, such as Claude Code.
- Every mod you want sorted already enabled. Separators only cover enabled mods.

## Steps

1. Start the game once with Enhanced Mod List enabled, then **close it completely**. The game writes these files itself, so changes made while it is open can be lost.
2. Paste the prompt below into your agent.
3. Check the sections it proposes and ask for any changes.
4. Let it apply them, then start the game and look at your mod list.

## The prompt

This is a fuller version of the prompt we used. It adds what the agent had to work out for itself, and hasn't been run from start to finish in this form.

```text
I use the Barotrauma mod "Enhanced Mod List" (Workshop id 3850942783), which adds
separators to the mod list. Sort all my enabled mods into sensible separators.

Files (Windows):
- Load order: config_player.xml in the Barotrauma game folder, under
  <contentpackages><regularpackages>. Find the game folder through Steam.
- Separators: %LOCALAPPDATA%\Daedalic Entertainment GmbH\Barotrauma\ModData\Enhanced Mod List\Separators.xml
- Workshop mods: %LOCALAPPDATA%\Daedalic Entertainment GmbH\Barotrauma\WorkshopMods\Installed\<id>\
- Local mods: LocalMods\ in the game folder

Before changing anything:
1. Read each enabled mod's filelist.xml to see its name and what it adds. Don't guess
   from the name alone.
2. Find the mods that depend on order: two mods overriding the same item, add-ons and
   their base mod, and any load order rule a mod states. The mod higher in the list wins
   an override.
3. Show me the sections and the mods in each, top to bottom. List any enabled mod you
   are unsure about. Wait for my OK.

Rules for the new order:
- For every item that more than one mod overrides, the same mod must win before and
  after. Compare the old and new order and show me the result.
- Keep each add-on on the same side of its base mod as it is now.
- Don't enable, disable, add or remove any mod.

When I say OK:
1. Check that Barotrauma is closed. If it is running, stop and tell me.
2. Make a dated backup of both files.
3. Try the change on copies first. Check that the same set of mods is there and that the
   mods in Separators.xml are in the same order as in config_player.xml.
4. Reorder the <package> entries in config_player.xml. Move each one together with the
   name comment above it, and leave the rest of the file alone.
5. Write Separators.xml in this format:

   <?xml version="1.0" encoding="utf-8"?>
   <ModListSeparators>
     <Separator id="(new GUID, 32 hex digits, no dashes)" title="Crew AI &amp; Orders" after="(key of the mod just above this separator; leave out for the first one)">
       <Mod key="(the mod's path, exactly as in config_player.xml)" />
     </Separator>
   </ModListSeparators>

6. Read both files back, confirm they match, and tell me where the backups are.
```

## How it works

- **A separator is only a label.** It doesn't move mods. The real load order is in `config_player.xml`, so the agent has to reorder that file too.
- **A separator appears above the first of its mods that is enabled.** That is why a section's mods must sit together in the load order.
- **`after` is the fallback.** If none of a section's mods are enabled, the mod uses `after` to place the header.
- **Enhanced Mod List takes over from there.** It rewrites `Separators.xml` as you change the list, so you can use the game's menu as normal afterwards.

## Sections that worked for us

Top to bottom:

1. Framework & Performance
2. Interface & Controls
3. Crew AI & Orders
4. Outposts & Campaign
5. Wrecks, Beacons & Creatures
6. Audio & Visuals
7. Weapons & Ammo
8. Gear & Equipment
9. One section for each big mod with add-ons (we had Mining Sonar Plus and EK Utility)
10. Official DLC
11. Submarines & Assemblies

Use these as a starting point. Keeping the same override winners matters more than tidy sections.

## Changing it later

You don't need the agent for small changes:

- **Add:** select a mod and click **+ Separator**. It goes above that mod.
- **Move:** drag it like a mod.
- **Rename:** double-click it.
- **Delete:** right-click it.

A newly enabled mod joins whichever section you drop it in. A DLC that you turn off and on in the game's Extra Content tab goes to the bottom of the list, so move it back afterwards.

For later changes (enabling, disabling, moving, swapping LocalMods/Workshop copies, updating Workshop mods, profiles, and backups), use the [`baro-mod-list`](../plugins/baro-modding/skills/baro-mod-list/SKILL.md) skill.

## If something goes wrong

- **Headers bunched at the top or bottom:** the mod paths in `Separators.xml` don't match `config_player.xml`. Don't drag anything yet, since that saves the broken layout. Close the game and ask the agent to compare the two files.
- **A mod behaves differently:** the override check covers items, not how Lua or C# mods affect each other. Move that mod back to where it was.
- **Undo everything:** close the game and put both backups back.
