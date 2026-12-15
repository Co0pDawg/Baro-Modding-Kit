# Example: what the mod audit finds

This is a real run on [Outpost Duffel Bag Fix](https://github.com/Co0pDawg/Baro-Outpost-Duffel-Bag-Fix), a small mod of ours. It copies 13 items from Barotrauma 1.15.34.1 and adds one attribute to each. Then the game updated to 1.15.38.1.

```
python audit.py "<game folder>" --mod "<mod folder>" --out audit.md
```

## What it reported

The top of the report, shortened:

```
Game packages: Vanilla 1.15.38.1; Home & Harbor Expansion 1.15.38.1. Mod built for 1.15.34.1.
Mod definitions loaded: 13 items, 0 afflictions.

| a. Unresolved references                     | 0       |
| c. Overridden items (with differences)       | 13 (13) |
| d. Broken asset paths                        | 0       |
| d. Asset paths that match only ignoring case | 22      |
```

Twelve of the 13 items differ only as planned. The entry for the chaos bazooka cell has one line more:

```
### Items/homeandharbor.xml:chaosbazookacell vs DLC/Home & Harbor/Content/Items/Weapons/Weapons.xml

- Item/Sprite @texture: game = '%ModDir%/Content/...', mod = '%ModDir:Home & Harbor Expansion%/Content/...'
- Item/ItemContainer @spawnwithidonce: added in mod = 'true'
- Item: - only in game: <InventoryIcon texture="%ModDir%/Content/Items/Weapons/HandheldWeapons.png" ...>
```

## How to read it

| Line | Meaning |
| --- | --- |
| `@texture` | Expected. The mod has to name the DLC to reach its image. |
| `@spawnwithidonce` | Expected. This is the change the mod makes. |
| `only in game: <InventoryIcon>` | **A real problem.** The update gave this item an inventory icon. The mod's older copy replaces the whole item, so the icon disappears for everyone using the mod. |
| 22 paths that match only ignoring case | Harmless. The game's own files mix these spellings, and it corrects them on loading. |

Nothing in the game would have told us: the mod loads without an error, and the icon is just missing. The fix is to copy the item again from the current game and add the attribute back. This mod was retired instead, because the same update fixed the bug it was made for.
