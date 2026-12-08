# Fybroc 5500 pricing (engineering pricing guidance) - exit

**Date:** 2026-08-26
**Mode:** FULL (re-publication of Fybroc pricing + runtime change).
**Branch:** `cleanup/share-ready` (local).
**New current pricing version:** `FYBROC-REV04-MERGE-20260826-V4` (PriceBookVersionId 11,
75,023 rules, 292,662 conditions; 66,380 priced, 8,643 C/F). V3 (id 10, 62,087 rules) is
kept unchanged with IsCurrent = 0.

## 1. Guidance and where it lives in Rev0.4 `5500 Pricing`

Row 3 is the block title, row 5 the header, data starts at row 6.

| Guidance | Block | Published as |
|---|---|---|
| B:C r2-366 sizes x settings | 361 size/setting pairs | checked: every pair has a base row |
| F:L r3-12431 base (size + setting/length + material) | 12,426 rows, `n/a` 4,364, `C/F` 650 | `BASE_PUMP` keyed size + material + **setting** (1,402 rows that carry a setting) and size + material + **length** (8,062 rows); `n/a` skipped |
| (same block, col K "Price conversion") | setting group 1-4 / 5-9 / 10-14 / 15-19 | `SETTING_GROUP` lookup rows (2,432): size + setting or size + length -> group. Not a price. |
| N:Q shaft sleeve (No Sleeve = STD 0) | 95 rows | `SLEEVE` size + sleeve |
| S:Z shaft x sleeve x setting (316 SS + No Sleeve = STD 0) | 912 rows (`n/a` = combination not allowed) | `SHAFT_MATERIAL` size + setting group + shaft + sleeve, price = col X (shaft adder) |
| AB:AG tailpipe (`-` = not applicable, C/F) | 52,440 rows | `TAILPIPE` size + pump material + wetted material + tailpipe length |
| AI:AN coupling | 2,488 rows (828 unique) | `COUPLING` size + HpRpm + frame + coupling option |
| AP:AS flush (Not Applicable / External = STD 0) | 114 rows | `FLUSH` size + flush material + flush |
| "N:Q" performance testing | **AU:AX** (the guidance repeats the sleeve letters) | `PERFORMANCE_TESTING` |
| AZ:BC vibration, BE:BH sound level | 57 rows each | `VIBRATION_TESTING`, `SOUND_LEVEL_TESTING` |
| BJ:BM flange (all C/F) | 57 rows | `FLANGE_TYPE` C/F |
| BO:BR mounting plate (Standard Offering = 0, others C/F) | 38 rows | `MOUNTING_PLATE` |
| BT:BY wetted hardware (Match Shaft Material = 0, Select Material C/F) | 456 rows | `WETTED_HARDWARE` mode + shaft wetted hardware + selection |
| `5500 Motors` B:M (CPQ Conversion removed) | 150,624 rows, 139 priced | `MOTOR` (priced rows; others resolve to C/F) |
| `Setting Groups` | E2: "Price does not change within Setting groups" | verified: base price is constant within each of the 272 size/material/groups |

**Shaft x sleeve vs sleeve.** Row 4 of S:Z says the sleeve adder is included there.
The audit proves for all 648 priced rows that col Z = X + Y and that Y equals the N:Q
sleeve adder. So the configurator shows **Sleeve** (N:Q) and **Shaft Material** (X)
as two lines whose sum is col Z; nothing is charged twice.

## 2. Gaps before (V3, probe 5500 / 1x1.5x6 STD)

| Gap | Cause |
|---|---|
| Base price ignored setting/length | only setting 1 rows were compiled (`row_filter Setting = 1`), matched by material |
| Shaft Material always C/F | S:Z block was not compiled |
| Tailpipe always C/F | tailpipe 'Wetted Hardware' is a material; the runtime passed the mode ('match shaft material') |
| Wetted hardware, mounting plate: no line | not compiled / not in the runtime lists |

## 3. What changed

- `src/compiler/fybroc_rev04_pricing_compiler.py`: `required_fields`, `field_aliases`,
  `lookup_value_header` options.
- `scripts/compile_fybroc_rev04_pricing.py`: passes them; one block may feed several
  specs with different keys.
- `config/pricing_profiles/fybroc_rev04.json`: 5500 base by setting and by length,
  setting-group lookups, shaft x sleeve, tailpipe material alias, wetted hardware.
- `src/api/v2_routes.py` (Fybroc):
  - 5500 base = size + material + setting (standard setting) or + length (custom
    length); a match or C/F is final, no material-only fallback.
  - derived keys: `SETTING_GROUP` (lookup), `SHAFT_WETTED_HARDWARE` = shaft material,
    `WETTED_HARDWARE_SELECTION` = shaft material when 'match shaft material',
    `TAILPIPE_WETTED_MATERIAL` = shaft material or the selected material.
  - `SHAFT_MATERIAL` priced by size + setting group + shaft + sleeve where the table
    has that shape; a non-allowed combination is C/F (1500 unchanged).
  - new lines: Mounting Plate, Wetted Hardware.
  - multi-condition helpers moved above the base-pump lookup (no behaviour change).
- `config/runtime_profiles/fybroc_value_equivalences.json`: pricing-only `Hast-C` =
  `Hastelloy C` for the tailpipe material.
- `scripts/audit_fybroc_5500_pricing.py` (new) added to the gate.

## 4. Verification

| Check | Result |
|---|---|
| `scripts/audit_fybroc_5500_pricing.py` (every block row vs DB, STD zeros, group rules, Z = X + Y, B:C coverage, 139 motors, 464 resolve display checks on 3 sizes) | **78,153 passed, 0 failed** |
| `scripts/run_all_fybroc_audits.py` (9 audits incl. 1500 pricing) | ALL CORRECTIONS INTACT (§6) |
| `scripts/audit_dean_pricing.py` | 22 / 22 |
| pytest | 108 passed |
| Isolation (before -> after) | Dean version 8 9,874 rules; `price.DeanMotorPrice` 34,082; `cfg.SeriesFieldOption` 55,005; `cfg.FeasibleConstraint` 4,746; `cfg.MotorConstraint` 3,278 - unchanged |

Example (5500 / 1x1.5x6, VR-1, setting 6, Carp-20 shaft, coupling + tailpipe):
Base Pump 12,963 (group 5-9), Shaft Material 2,871, Coupling 465, Tailpipe 6" 1,763,
STD adders $0, Flange C/F, Motor C/F.

## 5. Known gaps

- Flange type is C/F for every 5500 size (as the sheet states).
- Wetted hardware 'Select Material' and mounting plate options other than Standard
  Offering are C/F (as the sheet states).
- Tailpipe prices exist only for 316 SS / Carp-20 / Hast-C / Titanium wetted
  material; an FRP wrapped shaft or a 303 SS selection has no tailpipe row -> C/F.
- 5500 motor: 139 of 150,624 combinations priced (by source).
- Part B checks 3 sizes; Part A checks every row.

## 6. Gate

`scripts/run_all_fybroc_audits.py`: **ALL CORRECTIONS INTACT**, 9/9 audits, including
`audit_fybroc_pricing.py` (1500) 11,103/0 and `audit_fybroc_5500_pricing.py` 78,153/0.

## 7. Reproduce

```
$env:PYTHONPATH="."
uv run python scripts/compile_fybroc_rev04_pricing.py --all
uv run python scripts/merge_rev04_over_price_estimator.py
uv run python scripts/publish_fybroc_combined_pricing.py --input exports/fybroc_merged_pricing.json --version-code FYBROC-REV04-MERGE-20260826-V4 --effective-from 2026-08-26
uv run python scripts/audit_fybroc_5500_pricing.py      # API on 8080
uv run python scripts/run_all_fybroc_audits.py
```

Rollback: set V3 (id 10) IsCurrent = 1 and V4 (id 11) = 0, and revert the commit.
