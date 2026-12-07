# Fybroc 1500 pricing correction (engineering pricing guidance) - exit

**Date:** 2026-08-26
**Mode:** FULL (re-publication of frozen Fybroc pricing + runtime change).
**Branch:** `cleanup/share-ready` (local).
**New current pricing version:** `FYBROC-REV04-MERGE-20260826-V3` (PriceBookVersionId 10,
62,126 rules, 255,148 conditions). The previous version `FYBROC-REV04-MERGE-20260826-V2`
(id 9, 56,355 rules) is kept unchanged with IsCurrent = 0.

## 1. Engineering guidance

Workbook `Fybroc Configuration Rev0.4.xlsx`. The Price Estimator is retired for 1500.

| Sheet / range (guidance) | Block | Actual range |
|---|---|---|
| 1500 Pricing G:I r2-24 | VR-1 base price per size | G:I r5-24 |
| 1500 Pricing B:E r3-119 | base + material price | same |
| K:N r3-119 | pump material adder (VR-1 = STD, 0) | same |
| P:S r5-43 | shaft material (303_SS = STD) | same |
| U:X r3-119 | shaft sleeve (Integral = STD) | same |
| Z:AC r3-100 | gland hardware (303_SS = STD) | same |
| AE:AH r3-43 | power frame hardware (303_SS = STD) | same |
| AJ:AM r3-62 | bearing option (Oil bath = STD; Greased for life also 0) | same |
| AO:AR r3-43 | casing hardware (303_SS = STD) | same |
| AT:AW r3-81 | coupling guard (By_Others = 0) | same |
| AY:BC r3-569 | baseplate by frame size (By_Others = 0) | same |
| BE:BH r3-43 | baseplate hardware (303_SS = 0) | same |
| BJ:BP r3-6843 | mechanical seal (0 = no charge, C/F) | same |
| BR:BW r3-1055 | coupling by HpRPM + frame (By_Others = 0, C/F) | same |
| "BE:BH r3-62" | flange type (ANSI = STD, n/a = cannot combine, C/F) | **BY:CB** r3-62 (the guidance repeats the baseplate-hardware letters) |
| CD:CG r3-43 | cyclone separator (Not supplied = STD) | same |
| CI:CL r3-195 | flush (External / Not Applicable = STD, C/F) | same |
| CN:CQ r3-43 | casing drains | same |
| CS:CV r3-43 | suction discharge taps | same |
| CX:DA r3-43 | seal guard | same |
| DC:DF, DH:DK, DM:DP r3-62 | performance / vibration / sound testing | same |
| DR:DV r3-62 | C-face adaptor (Not included = STD, C/F) | data ends at row 43 |
| 1500 Motors B:M r2-144002 | motor prices, C/F | CPQ Conversion column removed by engineering |
| All Series Pricing B:D r3-62 | pump elastomers, every Fybroc series (FKM = STD) | same |

Row 3 is the block title and row 5 the header; data starts at row 6.

## 2. Gaps found (before)

Probe: a 1500 / 1x1.5x6 STD walk with coupling, baseplate and motor included, resolved
against version V2.

| Gap | Cause |
|---|---|
| Base pump from the Price Estimator `Pricebook` (130 rules), not Rev0.4 B:E | merge overlaid Rev0.4 onto the Price Estimator rows |
| Seal always C/F | runtime matched `SEAL_TYPE[:10]` against SourceOptionValue, which holds Seal Mfg |
| Sleeve line missing | runtime read `IMPELLER_SLEEVE`; the 1500 selection field is `SLEEVE` |
| Baseplate hardware line missing | runtime read `FRAME_HARDWARE`; the field is `BASEPLATEHARDWARE` |
| Flush and C-face adaptor not priced | not in the runtime component lists; the C-face rows were keyed on an empty Frame Size column |
| Cyclone separator STD C/F | selection 'not included' vs sheet 'Not_Supplied_by_Fybroc' |
| Coupling guard STD 'no coupling guard' C/F | sheet uses 'By_Others' |
| Coupling and baseplate always C/F | selection 'coupling included' / 'no coupling' vs sheet 'Supplied_by_Fybroc' / 'By_Others'; no equivalence in the multi-condition lookup |
| C/F and n/a rows not published | `--found-only` compile; flange 'n/a' showed as C/F |
| Tailpipe C/F line on every 1500 | multi-condition components always listed |
| Pump elastomers only on 1500 / 5500 | series-less rows stamped to 1500 + 5500 only |
| Base C/F row could fall back to another material's price | fallback ran after a C/F match; C/F rows are stored with Amount 0 |

## 3. What changed

**Compile / publish** (no schema change):
- `src/compiler/fybroc_rev04_pricing_compiler.py`: 'n/a' rows kept as call_for_price with
  source value 'n/a'.
- `scripts/compile_fybroc_rev04_pricing.py`: C/F and n/a rows kept for every block;
  motor tables keep priced rows only (unmatched motor = C/F at runtime); dedup key
  includes the worksheet for series-less blocks; `--found-only` removed.
- `config/pricing_profiles/fybroc_rev04.json`: C-face keyed by size + option;
  `series_less_scope` (1500 sheet -> 1500, 5500 sheet -> 5500, Pump Elastomers -> all
  Fybroc series, other All-Series adders -> 1500 + 5500).
- `scripts/merge_rev04_over_price_estimator.py`: rewritten. Price Estimator rows kept only
  for series Rev0.4 does not price; every Rev0.4 row added.

**Runtime** (`src/api/v2_routes.py`, Fybroc paths; Dean untouched except the shared base
lookup):
- Base pump: exact Rev0.4 material match first; a matched C/F or n/a row is final; the
  std-material fallback and the legacy seal lookup only use priced rows.
- Seal: multi-condition lookup (size + Seal Mfg/Option/Type/Materials/Elastomers); legacy
  single-value lookup only when no rule matches.
- Adders: Sleeve, Baseplate Hardware, C-Face Adaptor fixed or added; priced row wins over
  C/F; an n/a row shows status `N/A`.
- Multi-condition: Flush added; equivalence groups applied; each component has a driver
  field (no line when not applicable, e.g. no Tailpipe on 1500); Coupling / Baseplate
  'by others' = $0 (every By_Others row in the sheet is 0, checked by the audit).
- Motor line selection shows HP-RPM; `motor_cpq_conversion` removed from the response.
- `config/runtime_profiles/fybroc_value_equivalences.json`: new `pricing_only_fields`
  (Coupling Guard, Coupling Option, Cyclone Separator). The configuration engine reads
  only `fields`, so selectable options are unchanged.

**UI:** `ui/configurator.html` and the SPA (`types.ts`, `ConfiguratorPage.tsx`) show `N/A`
next to `C/F`; `motor_cpq_conversion` removed from the SPA type.

**CPQ Conversion:** there was no database column for it (INFORMATION_SCHEMA search: only
`quote.OrderConfirmation.CpqOrderNumber` matches 'CPQ'). It was derived in the API and
returned as `motor_cpq_conversion`; that code and `scripts/audit_fybroc_motor_cpq.py`
(retired, listed in `docs/RETIRED_SCRIPTS.md`) were removed.

## 4. Published (V3 vs sheet)

| Series | Component | found | C/F | of which n/a |
|---|---|---:|---:|---:|
| 1500 | BASE_PUMP | 109 | 5 | 3 |
| 1500 | SEAL | 2,051 | 4,787 | 0 |
| 1500 | FLANGE_TYPE | 36 | 21 | 10 |
| 1500 | FLUSH | 114 | 76 | 0 |
| 1500 | C_FACE_ADAPTOR | 19 | 19 | 0 |
| 1500 | MOTOR | 151 | (not stored) | |
| all 11 Fybroc series | PUMP_ELASTOMERS | 57 each | | |

All other 1500 blocks match the sheet row for row (counts in the audit output). Price
Estimator rows retained: 1,525 (series 1530, 1550, 1600, 1630, 1650, 2530, 2580, 2630,
3000), unchanged.

## 5. Verification

| Check | Result |
|---|---|
| `scripts/audit_fybroc_pricing.py` (rewritten; every guidance block row, STD zeros, B:E = G:I + K:N for 109 pairs, 151 motor rows, elastomers on 11 series, no Price Estimator row on 1500, 321 resolve display checks on 4 sizes) | **11,043 passed, 0 failed** |
| `scripts/run_all_fybroc_audits.py` (8 audits) | **ALL CORRECTIONS INTACT** |
| `scripts/audit_dean_pricing.py` | 22 / 22 |
| `scripts/audit_dean_seal.py` | 115 / 115 |
| pytest | 108 passed |
| SPA `npm run build` | built |

**Isolation** (row counts before -> after): Dean price book version 8 9,874 rules /
28,649 conditions unchanged; `price.DeanMotorPrice` 34,082; `cfg.SeriesFieldOption`
55,005 (Dean 51,367, Fybroc 3,638); `cfg.FeasibleConstraint` 4,733; `cfg.MotorConstraint`
3,278, all unchanged. Only change: Fybroc V2 IsCurrent 1 -> 0 and new V3.

Example (1500 / 1x1.5x6, STD with coupling + baseplate + motor): Base Pump 4,987 (VR-1),
Seal 1,095, Coupling Guard 447, Coupling 409, Baseplate 1,432, every STD adder $0,
Motor C/F; total 8,370 (was 5,434 with seal, coupling and baseplate C/F).

## 6. Known gaps (not fixed)

- **Flange 'n/a' is still selectable.** The constraint sheet (ConstraintTable2) blocks only
  2x3x13 DIN/ISO. The other n/a sizes (DIN/ISO: 1x1.5x6, 1.5x3x6, 1x1.5x8, 1.5x3x10; JIS:
  1x1.5x6, 1.5x3x6, 1x1.5x8, 1.5x3x10, 2x3x13) now show `N/A` in pricing but can be
  chosen. Blocking them is a constraint change and needs an engineering decision. Base
  n/a materials are already not offered.
- **Impeller Balance 'dynamic balancing'** shows C/F: the sheet label is
  'Supplied_by_Fybroc'. Not in this guidance; a one-line pricing equivalence would fix it.
- **Performance testing 'NPSHr' options** have no sheet row and show C/F.
- **Pricing status** (`found` / `partial`) still considers base and seal only.
- **Series 1530-3000** remain on retained Price Estimator base + seal rows (outside this
  guidance).
- 5500 lost the inert seal / flush copies of the 1500 tables (5500 has no seal table; its
  own flush table is published). 5500 seal was C/F before and after.
- Part B checks 4 sizes; Part A checks every row.

## 7. Reproduce

```
$env:PYTHONPATH="."
uv run python scripts/compile_fybroc_rev04_pricing.py --all
uv run python scripts/merge_rev04_over_price_estimator.py
uv run python scripts/publish_fybroc_combined_pricing.py --input exports/fybroc_merged_pricing.json --version-code FYBROC-REV04-MERGE-20260826-V3 --effective-from 2026-08-26
uv run python scripts/audit_fybroc_pricing.py          # API on 8080
uv run python scripts/run_all_fybroc_audits.py
```

Rollback: set `FYBROC-REV04-MERGE-20260826-V2` (id 9) IsCurrent = 1 and V3 (id 10) = 0,
and revert the commit.
