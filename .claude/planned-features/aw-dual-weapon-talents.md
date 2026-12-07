# Planned: dual-weapon passives for Arcane Warriors (a small mod, built on Windows)

## Why

An Arcane Warrior with two daggers misses often (mage base attack 50, warriors 60) and its
off hand gets almost no attribute damage. Two warrior/rogue passives fix exactly that, but
mages cannot learn them:

- **Dual-Weapon Training** (ability 6): off-hand attribute damage share 0–25% → 25–50%.
- **Dual-Weapon Finesse** (ability 8): +5 attack, +5 defense.

Goal: a one-file-plus-script mod that lets an Arcane Warrior learn them at level-up, with
spell points, in the Arcane Warrior tree. It goes into the dao-modman library like any mod.
Continued on Windows, because the script needs BioWare's toolset compiler.

## What the game data says (checked 2026-12-07)

- `abi_base` has no class column. A talent appears for a class through:
  `abilitytype` (1 talent: warrior/rogue talent points; 2 spell: mage spell points),
  `guitype` (the tab: 9 = Dual Weapon, 110 = "Class: Arcane Warrior" in `guitypes.gda`) and
  `prereqability` (4012 = HIDDEN_ARCANE_WARRIOR, granted with the specialization).
- Proven method: "Single Weapon talents for Arcane Warriors" (Nexus 3479) adds 4 talents as
  rows with `abilitytype` 2, `guitype` 110, `prereqability` 4012 (then chained), in an
  `ABI_Base_*.gda` extension in the override folder. No class table changes.
- Passives: `passive_id` → `passive_abilities.gda` (up to 3 property bonuses), applied by the
  engine (no script reads `passive_id`), so a copy with a new ID keeps them.
- The dual-weapon rows (core `2da.erf`):

  | ID | Label | prereq | Dex > | Level | passive_id | passive effect |
  |---|---|---|---|---|---|---|
  | 6 | DUAL_WEAPON_TRAINING | – | 12 | – | 0 | none: only `HasAbility(..., 6)` in `core_h` |
  | 8 | DUAL_WEAPON_FINESSE | 6 | 16 | – | 5200 | +5 attack, +5 defense |
  | 5 | DUAL_WEAPON_EXPERT | 8 | 26 | 9 | 5201 | +2.5 melee crit (bleed: script, ID 5) |
  | 3036 | DUAL_WEAPON_MASTER | 5 | 36 | 12 | 5202 | −2.5 fatigue (other effects: ID 3036) |

- So a copied Finesse works fully; a copied Training does nothing on its own, because its only
  effect is the script check for ability 6. Hence the script below.

## The mod

### `ABI_base_awdual.gda` (M2DA extension)

Two rows, each a full copy of the original (name/description/tooltip strrefs, icon, …) with:

| New ID | Copy of | abilitytype | guitype | prereqability | Dex > |
|---|---|---|---|---|---|
| 310000 | 6 (Training) | 2 | 110 | 4012 | 12 |
| 310001 | 8 (Finesse) | 2 | 110 | 310000 | 16 |

- IDs: pick an unused range; check the installed mods' `abi_*.gda` first (the Single Weapon
  mod uses 300046–300053).
- Optional later: copies of Expert (crit only) and Mastery (fatigue only).
- Build it with GDApp on Windows, or a G2DA writer in dao-modman (also needed for the parked
  item edits).

### Script: grant ability 6 to Arcane Warriors who learned the copy

```c
// aw_dualweapon_h.nss
#include "core_h"

const int AW_DUAL_WEAPON_TRAINING = 310000;

// Give the real Dual-Weapon Training to a creature that learned the Arcane Warrior copy:
// the off-hand damage code checks for ability 6 by its ID.
void AW_GrantDualWeaponTraining(object oCreature)
{
    if (HasAbility(oCreature, AW_DUAL_WEAPON_TRAINING)
        && !HasAbility(oCreature, ABILITY_TALENT_DUAL_WEAPON_TRAINING))
    {
        AddAbility(oCreature, ABILITY_TALENT_DUAL_WEAPON_TRAINING);
    }
}
```

```c
// aw_dualweapon_event.nss: on equip, before the normal handling
#include "events_h"
#include "aw_dualweapon_h"

void main()
{
    event ev = GetCurrentEvent();
    AW_GrantDualWeaponTraining(GetEventCreator(ev));
    HandleEvent(ev);
}
```

```c
// aw_dualweapon.nss: console fallback, "runscript aw_dualweapon"
#include "aw_dualweapon_h"

void main()
{
    object[] oParty = GetPartyList();
    int i;
    for (i = 0; i < GetArraySize(oParty); i++)
        AW_GrantDualWeaponTraining(oParty[i]);
}
```

- Trigger: equipping (`EVENT_TYPE_EQUIP`), which happens whenever the second dagger goes on;
  plus the console script for the first time or if it ever misses.
- Hook it through **Dain's Fixes' event manager** (`eventmanager_*.gda`, as Dain's own
  modules do), not an `engineevents_*.gda` redirect: Dain's already redirects equip/unequip
  (`engineevents_un_equip.gda`), and two redirects of one event clash. Read the format from
  `eventmanager_df_damaged.gda` and Dain's source (`Dain Fixes/_Core/`).
- If a mod takes the ability away again (respec), the event re-adds it; removing the mod
  leaves ability 6 on the character (harmless: a rogue talent, hidden from the mage tree).

### Package

- `override/aw-dual-weapon/`: `ABI_base_awdual.gda`, `aw_dualweapon_event.ncs`,
  `aw_dualweapon.ncs`, the event manager GDA, sources in `source/`.
- Zipped and imported into dao-modman as a local mod (loose override files).

## Steps on Windows

1. Install the Dragon Age toolset (needs its SQL Server Express database).
2. Create the scripts in the toolset, `#include` against the core headers; compile to `.ncs`.
   Check every function used exists in this game version (`AddAbility`, `GetPartyList`, …).
3. Build `ABI_base_awdual.gda`: copy rows 6 and 8 from `abi_base` (GDApp), change the
   columns above.
4. Write the event manager entry following Dain's format.
5. Zip, import into dao-modman, apply.

## Verification

- Level-up screen of an Arcane Warrior: both talents in the Arcane Warrior tab, chained,
  costing spell points; not visible for other mages.
- After learning the Training copy and equipping two daggers: the character has ability 6
  (`HasAbility` via console, or the off-hand damage in Dain's "True display damage"
  rises from 0–25% to 25–50% of the attribute bonus).
- After the Finesse copy: attack and defense +5 on the character sheet.
- Leliana/Zevran still learn the normal Dual Weapon tree.

## Open questions

- Keep the Dexterity requirements (12/16), or drop them for the Arcane Warrior copies?
- Add Expert/Mastery copies (crit, fatigue), or keep it to the two that matter?
- Is `runscript addtalent 6` (if the game has it) enough to skip the event script entirely?
- Does the Arcane Warrior tab lay out more than four talents cleanly (the Single Weapon mod
  suggests yes)?
