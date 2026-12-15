# Item rules

Checked against the Barotrauma 1.15.38.1 source in December 2026. File names are under `BarotraumaShared/SharedSource` unless a path says otherwise. Line numbers move with each update, so search for the member name.

Every rule was confirmed by reading the source. A mark says what else backs it: **(played)** happened to us in game. **(tested)** was shown outside the game, on the installed MoonSharp library or by a mod's own tests. **(found)** turned up in a real mod's files or in a code review; we didn't watch it happen in game.

## A. Overrides and variants

**A1. Check that every attribute you use exists.** **(found)**
Unknown attributes are skipped silently (`SerializableProperty.cs:944`), and so are unknown property names in a status effect. We found dead attributes from old game versions and a misspelled `holdtrigger` in published mods. Look the name up in the component's class. It is real if it is a `[Serialize]` property, or if the class reads it by name (search for `GetAttribute` with that name, as with `disabledeltatime` or `slots`). A current vanilla item using it on the same element is good evidence too.
By contrast, an unknown component element logs an error, and a bad slot name fails to load.

**A2. Generate overrides; don't copy them by hand.** **(found)**
An override replaces the whole item, so an old copy brings back old recipes, prices and tags. Write a script that copies the current vanilla item and applies only your changes, and a check that fails on any other difference. Run both after every game update.
To update someone's old override, compare three versions: the mod's, the vanilla item from when it was made, and vanilla now. Only what differs from both vanilla versions was intended.

**A3. A variant follows whichever version of its parent is active.**
If another mod overrides the parent, your variant inherits that (`PrefabCollection.cs:206-210`). Copy the item in full if it must not change. An item can't be a variant of itself: that fails with "Inheritance cycle detected".

**A4. Know how a variant merges** (`IImplementsVariants.cs:66-185`). **(found)**
- A child element merges with the parent's child of the same name and position, attribute by attribute. An attribute you leave out is inherited, so set unwanted ones to zero.
- An element named in `<ClearAll>` has the parent's copies removed at the end, along with anything you merged into them. Redefining the element once doesn't bring it back.
- An empty element deletes the parent's.
- A value starting with `*` or `+` multiplies or adds to the parent's number.
- Remember inherited names: our two-shelf locker showed the parent's name until we cleared `nameidentifier`.

## B. Status effects

**B1. Numbers are per second unless you say otherwise.**
For a one-time cost or damage, add `disabledeltatime="true"`. To set an exact value rather than add to it, use `setvalue="true"` (`StatusEffect.cs:3250-3255`). Some callers, such as a melee hit, already apply the full number once, but adding the flag there does no harm. When a design says "20%", write down of what: vitality, current health or damage.

**B2. `OnUse` fires only when the item is used and the component's use succeeds** (`Item.cs:3861-3901`). **(found)**
A placed beacon, a worn item or a light nobody is triggering never gets there. Drain on `OnActive`, on the same component where vanilla puts its drain. The vanilla flashlight does it on its `Holdable`.

**B3. Melee weapons apply `OnUse`, `OnSuccess` and `OnFailure` when they hit, not when they swing** (`MeleeWeapon.cs:518-563`). **(found)**
`OnImpact` works only on projectiles and thrown items. A published melee poison used `OnImpact` and had never applied.

**B4. A slot accepting an item doesn't mean the tool works with it.** **(found)**
`Containable` says what fits. `RequiredItems` says what the component runs on. The drain effect says what gets used up. List every accepted item in all three. We found tanks that fit but couldn't fire, and batteries that fit and never drained.

**B5. A rope pulls its user only in water while ragdolled, or toward a living, conscious target** (`Rope.cs:367`).
On land the pull on the user is a tenth of the normal force. XML alone can't make a grappling hook pull someone across dry land.

## C. Weapons, stats and quality

**C1. Before changing a gun's fire rate, search its XML for `ReloadTimer`.** **(found)**
Semi-automatic mod guns often set it from a status effect, which overwrites what `reload` gave. Change that number. One of our fire-rate changes shipped doing almost nothing because we edited `reload`.

**C2. Each quality stat works only where code reads it.**

| Stat | Read by |
| --- | --- |
| `FiringRateMultiplier`, `FirepowerMultiplier` | `RangedWeapon` |
| `StrikingPowerMultiplier`, `StrikingSpeedMultiplier` | `MeleeWeapon` |
| Repair tool stats | `RepairTool` |
| `RepairSpeed` | `Repairable` |
| Explosion radius and damage | Explosions: the exploding item's quality plus its launcher's |
| `Condition` | Every item (its maximum condition) |

Turrets don't read the firing rate or firepower stats. Because a turret is the launcher of its shells, the explosion stats on a turret do count. A melee stat on a gun does nothing **(found)**.

**C3. Know how speed changes combine** (`Character.cs`: `StackSpeedMultiplier`, `OnWearablesChanged`).
For `SpeedMultiplier` effects and afflictions, only the worst penalty and the best boost count. For wearable stats, the same stat on several worn items is added up first, and that total then joins the same contest. `PropulsionSpeed` is separate: it only scales underwater scooters and the like. For suits, copy vanilla's approach: these stats with the heavy gait.

**C4. Melee and thrown handle positions aren't scaled with the item; plain `Holdable` ones are.** **(played)**
If you scale a melee sprite, scale its handles yourself or the weapon floats beside the hand. Sprite depth is limited to 0.001 to 0.999.

## D. Containers and wearing

**D1. In `slots`, a comma means "or" and a plus means "both at once".**
`RightHand,LeftHand` is either hand. `RightHand+LeftHand` is two-handed.

**D2. A slot holds the smaller of the item's stack limit and the container's.** **(found)**
The item has a general limit (`maxstacksize`), one for carried stacks (`maxstacksizecharacterinventory`) and one for stacks inside held or worn containers. Copy vanilla's values for a similar item, or backpacks end up holding double.

**D3. A container with `SpawnWithId` refills every time the save loads.**
Add `SpawnWithIdOnce="true"` to stop that. The other side of it: containers players already own won't get new starting contents, so you need an upgrade step.

**D4. To keep a worn item visible over other clothing, set `CanBeHiddenByOtherWearables="false"` on its sprite,** and name the exceptions in `CanBeHiddenByItem`. **(played)**

**D5. Expect repeated typed slots to fill together.**
With two slots of one type, an item placed in one goes into every empty one, and `GetItemInLimbSlot` returns only the first (`CharacterInventory.cs:254-261, 580-740`).

**D6. Give a swappable prosthetic exactly one `ItemContainer`.**
Everything in any of its containers becomes a tool mode. Put pouches and magazines inside the tools themselves.

## E. Crafting and prices

**E1. `RequiredSkill` doesn't stop anyone crafting.** **(found)**
It changes only the time and the quality odds (`Fabricator.cs:770-884`). To restrict an item, use `requiresrecipe`, a different fabricator or the price.

**E2. For an ingredient that must be used up, set `usecondition="false"`.**
If `mincondition` is below 1 and `usecondition` is left on, the ingredient only loses condition and stays. With `mincondition="0"` it isn't touched at all, so the recipe gives something for nothing (`Fabricator.cs:441-446`).

**E3. Crafted quality needs a `<Quality>` element in the item's own XML, and normally a `RequiredSkill` for the skill bonus.** **(found)** Talents can add quality as well.
Items that stack get a fixed bonus at skill thresholds; others get a roll. An item extension can't supply this element for crafting.

**E4. `hideinmenus` doesn't hide an item from the fabricator.** **(found)** Use `requiresrecipe` or `hideifnorecipe`.

**E5. Close every "buy or craft, then break down" loop.** **(found)**
For each craftable item, compare what deconstructing returns with what it cost. Check `amount` on recipes, outputs that ignore condition, and cheap inputs that return a better material.
Keep the returned value well under the cheapest shop price. Under 0.9 times the price is a starting point, not a guarantee: daily specials halve the price by default, shop prices vary by about 5%, and talents add output. Use `canbespecial="false"` on risky shop entries.

**E6. The sell price ignores quality and condition.** A masterwork sells for the same as a normal one, so don't balance around a price difference. Condition only decides whether it can be sold: below 90% the shop refuses it, unless the item sets `AllowSellingWhenBroken` (`CargoManager.cs:566`).

**E7. Old `<Price locationtype="...">` entries still work** (`PriceInfo.cs:149-153`). Use `storeidentifier` in new work, but don't assume old entries are dead when auditing a mod.

## F. Tags, DLC and saves

**F1. Add a vanilla tag only when you want everything that comes with it.** **(found)**
Tags such as `weldingfuel`, `oxygensource`, `reactor` and `deepdiving` change what fits where and how bots behave. Home & Harbor also adds components to every item with a matching tag. One hand truck tagged `reactor` became a reactor and burned the fuel rods it carried.

**F2. An item extension adds components and nothing else** (`ItemExtensionPrefab.cs:44-76`).
It can't change another item's recipe, price, tags or crafting quality. Those need an override.

**F3. Home & Harbor outposts stock items by tag.** **(played)**
An item with a vanilla tag can turn up in outpost supplies as if it were the vanilla one. One campaign had collected over 800 mod items that way. Drop the tag, or exclude your items in the DLC's resource definitions, and check an outpost in game.

**F4. To list an item in a Home & Harbor device catalog, put a `<CatalogItem catalog="..." category="...">` inside it.**
The base game's loader skips the element. We haven't confirmed in game that it is harmless with the DLC turned off.

**F5. Don't change identifiers after release.**
An item whose identifier is gone disappears from saves. `aliases` on the new item rescues saved items, but not shop stock or deliveries still on the way: those look up the exact identifier and are dropped.

**F6. Check whether a number you change is saved with each item.** **(found)**
Attributes marked `IsPropertySaveable.Yes` keep the old value on items already in a save, for example a light's range and colour or a ranged weapon's damage modifier. The exception: if the item became an override, or stopped being one, since the save was made, most values come from the XML again (`Item.cs:4726`). Accept it and say so in your notes, or add an upgrade step.

**F7. Recheck old workarounds after each game update.**
Vanilla fixes bugs too. A workaround for duffel bags piling up in outposts became unnecessary in 1.15.38.1, going by its changelog and source.
