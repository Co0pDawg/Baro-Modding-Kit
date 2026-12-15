---
name: baro-items
description: Rules for Barotrauma item XML and item logic - overrides and variants, status effects, containers, recipes, quality, prices and crafting loops, tags and Home & Harbor extensions, wearables, weapons, and what reaches items already in a save. Use when creating, changing, balancing, debugging or reviewing Barotrauma items, or when an XML change has no effect in game.
---

# Barotrauma items

`references/rules.md` next to this file has every rule with its reason and the engine line behind it. Read the sections that match your task.

| Task | Section of `references/rules.md` |
| --- | --- |
| Changing a vanilla item, or making a variant of one | A. Overrides and variants |
| Effects, battery and fuel drains, on-hit effects | B. Status effects |
| Guns, melee, speed, quality | C. Weapons, stats and quality |
| Containers, slots, stacks, wearables | D. Containers and wearing |
| Recipes, prices, loops | E. Crafting and prices |
| Tags, outposts, existing saves | F. Tags, DLC and saves |

## The ones that cost us the most

- **A misspelled or outdated attribute is ignored without any message.** An empty error console proves nothing. Test that each change does something.
- **A hand-copied override freezes the item in time.** It undoes everything the game changed since you copied it. Generate overrides with a script.
- **Items already in a save can keep their old numbers.** Some attributes are saved with each item, and the saved value usually wins.
- **Effect numbers are per second.** `Condition="-5"` on a one-time event can take almost nothing unless you add `disabledeltatime="true"`.
- **`OnUse` fires only when somebody uses the item.** A light, beacon or worn item never drains that way.
- **Melee weapons apply `OnUse` when they hit.** `OnImpact` is for projectiles and thrown items.
- **On some semi-automatic guns, `reload` isn't the fire rate.** Look for an effect that sets `ReloadTimer`.
- **A vanilla tag brings behaviour with it.** It decides what fits, what bots do, what outposts stock and which extra parts the DLC adds.

## Work in this order

1. **Find the vanilla counterpart** in the installed game's `Content` folder and compare every number with it.
2. **Check each attribute exists** in the component's class in the game source, as a `[Serialize]` property or read by name. The `baro-update-mod` skill's audit script lists attributes no vanilla item uses.
3. **Choose the smallest change:** a new item, then a variant, then a generated override. Give each vanilla item one owner across your mods.
4. **Make the change, then use the item in game once** and read the actual result: condition after one use, shots in ten seconds, items left after one craft.
5. **Test an old save** made before the change, not only a new game.

## Before calling it done

- [ ] Every attribute was found in the source or on a vanilla item
- [ ] Overrides come from the current vanilla item, and a check fails on any difference you didn't plan
- [ ] Every battery, tank or magazine the slot accepts both works and drains
- [ ] Nothing can be bought or crafted, then broken down for more than it cost
- [ ] Each vanilla tag on the item is there on purpose
- [ ] An old save was loaded, and identifiers are unchanged or have aliases
- [ ] Tested with and without the DLC if the mod supports both
- [ ] Used in game, with what was seen written down
