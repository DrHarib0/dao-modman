# Dual-weapon talents for Arcane Warriors (a small mod, built on Windows)

**Status (2026-12-07): built and working in game.** The mod lives in its own repository,
locally at `Documents\dao-mods\aw-dual-weapon` (not on GitHub yet); its README describes
the mod, the build and compatibility. This file keeps the findings and what is left.

## Why

An Arcane Warrior with two daggers misses often (mage base attack 50, warriors 60) and its
off hand gets almost no attribute damage. The warrior/rogue Dual-Weapon talents fix that,
but mages cannot learn them. The mod adds copies of all four to the "Class: Arcane Warrior"
tab, bought with spell points. It is a mod of its own, imported into dao-modman like any
other; it is not part of dao-modman.

## What the game data says (checked 2026-12-07)

- `abi_base` has no class column. A talent appears for a class through:
  `abilitytype` (1 talent: warrior/rogue talent points; 2 spell: mage spell points),
  `guitype` (the tab: 9 = Dual Weapon, 110 = "Class: Arcane Warrior" in `guitypes.gda`) and
  `prereqability` (4012 = HIDDEN_ARCANE_WARRIOR, granted with the specialization).
- Proven method: "Single Weapon talents for Arcane Warriors" (Nexus 3479) adds talents as
  rows in an `ABI_Base_*.gda` extension in the override folder. No class table changes.
- Passives: `passive_id` → `passive_abilities.gda`, applied by the engine, so a copy with a
  new ID keeps them.
- The attribute requirement sits in two unnamed columns: `b15c2b51` (attribute, 2 =
  Dexterity) and `7cfe85d1` (value). No `abi_base.xls` ships, so only 35 of the 51 columns
  have known names: the table cannot be rebuilt from a spreadsheet, rows are cloned byte for
  byte instead.
- The dual-weapon rows (core `2da.erf`):

  | ID | Label | prereq | Dex | Level | passive_id | effect |
  |---|---|---|---|---|---|---|
  | 6 | DUAL_WEAPON_TRAINING | – | 12 | – | 0 | none: only `HasAbility(..., 6)` in `core_h` |
  | 8 | DUAL_WEAPON_FINESSE | 6 | 16 | – | 5200 | +5 attack, +5 defense |
  | 5 | DUAL_WEAPON_EXPERT | 8 | 26 | 9 | 5201 | +2.5 melee crit; bleed checks ID 5 |
  | 3036 | DUAL_WEAPON_MASTER | 5 | 36 | 12 | 5202 | −2.5 fatigue; other effects check ID 3036 |

## What was built

- **`ABI_base_awdual.gda`**: IDs 316000–316003 (Training, Finesse, Expert, Mastery),
  `abilitytype` 2, `guitype` 110, chained from 4012. Expert and Mastery need Dexterity 20 and
  24 instead of 26 and 36, and their copies have `passive_id` 0, so the original's bonus
  counts once. 310000+ was dropped: Dain's Fixes uses 310010–310031; 316000–316999 is free in
  all 59 ability tables of the author's setup.
- **Originals**: the game checks Training, Expert and Mastery by their original IDs, so whoever
  learned a copy also gets the original (Finesse works as a copy alone).
- **Trigger: a PRCSCR table** (`prcscr_awdual.gda`, `AreaListName` `any`), which runs
  `aw_dualweapon_area` on every area load, instead of the planned equip event. Dain's Equip
  and Event Manager tables have undocumented values (Dain ships only `.ncs`), and an
  `engineevents_*` redirect would clash with Dain's. PRCSCR rows of all mods merge, and both
  Dain's Fixes and Character Respecialization use the same mechanism. Cost: the originals
  arrive on the next area load; `runscript aw_dualweapon` does it at once.
- **Safety check after a respec**: a mage without 4012 loses the copies (one talent point back
  each) and the originals (free, nothing back), on the next area load.
- **Build**: `build_gda.py` clones the rows from the game's `abi_base.gda` and the PRCSCR layout
  from `prcscr_o_shale.gda` (Stone Prisoner offer); `daofiles.py` carries dao-modman's ERF and
  2DA readers, so plain Python is enough. Built tables and `.ncs` stay out of the repository.

## Verified in game

- All four talents in the Arcane Warrior tab, chained, costing spell points.
- `runscript aw_dualweapon` reports the originals it added; after reloading an earlier save and
  changing area, it reports 0 added, so the area script had granted them.

## Left to do

- Test the safety check: respec (on a copy of the save) without picking Arcane Warrior again,
  change area, check the copies are gone and the points back.
- Character Respecialization patch (`Documents\dao-mods\aw-dual-weapon-respec-patch`): adds
  the copies to the mod's mage list, so a respec refunds them, and removes the originals. It
  replaces that mod's `wrk_respec_module.ncs` (tied to v1.6) and contains its code: kept
  separate and unpublished until its author answers (asked 2026-12-07). Not compiled yet.
- Tag v1.0, publish the repository on GitHub, and upload to Nexus (the built tables are copied
  BioWare data: releases only).
- Possibly: a dao-modman G2DA writer, which would also serve the parked item edits.
