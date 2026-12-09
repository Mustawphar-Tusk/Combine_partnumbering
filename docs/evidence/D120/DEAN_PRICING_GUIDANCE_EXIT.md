# Dean pricing per engineering guidance: exit evidence

Date: 2026-08-26. Maintenance change (owner instruction), not a milestone advance.

## What changed

| Item | Change |
|---|---|
| `config/pricing_profiles/dean_std_options.json` | New. Std Options group to field code, value aliases, credit options, custom options/values, priceless values, baseplate lug fields. |
| `scripts/compile_dean_pricing.py` | Rewritten (file name kept). Reads Std Options, COUPLINGS, Shaft Configuration, Base Plates. |
| `src/api/v2_routes.py` | Dean pricing branch rewritten. Fybroc code path untouched. |
| `scripts/audit_dean_pricing.py` | Rewritten: every published rule vs the Matrix, plus API pricing. |
| Price book | `DEAN-MATRIX-20260826-V2` (id 12, current, 32,586 rules). V1 (id 8, 9,874 rules) kept, not current. |

## Pricing rules implemented

- Number = list price + option price. `X`/`x`/`STD` = $0 (included). `C/F` = price set by an application engineer. Blank = not applicable, not published.
- A priced `None` option (Casing Material None, Casing Drain None, Casing Taps No Taps) is published as `OPTION_CREDIT` with a positive amount and subtracted at runtime (list - None price). The sheet stores the Casing Material values as negatives; the absolute value is used. The publisher rejects negative amounts.
- Custom matrix columns are not published: `Custom`, Casing Drain socket-weld options, Seal Chamber Overbore, Bearing Lubrication GFL.
- Custom configurator values price C/F: `C/F`, `(XX) Titanium` (casing and impeller material), Crating `Seal Reference Table`.
- Priceless values are $0: Casing Gasket Grafoil, Bearing Lubrication Sealed.
- Runtime order for a selected Std Options field: custom value, matrix rule, OPTION_CREDIT, priceless value, model STD ($0), otherwise C/F with detail "not in price matrix".
- Shaft Configuration is priced from its own sheet (pump material + shaft material + configuration), not from the Std Options markers.
- Couplings from COUPLINGS (series + frame size + type). Coupling type NONE is $0.
- Baseplate from Base Plates (series + frame size + type + drip pan). Economy = Formed. Drip pan Stainless when the sheet material says `w/ SS Drip Pan`, otherwise NONE. Baseplate type NONE is $0. Lugs: Required = C/F, Not Required = $0.

## Verification

Commands (API on 127.0.0.1:8080 for the Dean audits; port free for the gate):

```
uv run python scripts/compile_dean_pricing.py
$env:PYTHONPATH="."; uv run python scripts/publish_dean_pricing.py --version-code DEAN-MATRIX-20260826-V2 --effective-from 2026-08-26
$env:PYTHONPATH="."; uv run python scripts/audit_dean_pricing.py
$env:PYTHONPATH="."; uv run python scripts/audit_dean_seal.py
$env:PYTHONPATH="."; uv run python scripts/audit_dean_config.py
$env:PYTHONPATH="."; uv run python scripts/run_all_fybroc_audits.py
uv run python -m pytest -q
```

| Check | Result |
|---|---|
| Compile | 32,586 candidates (BASE_PUMP 288, OPTION_ADDER 28,910, OPTION_CREDIT 864, COUPLING 676, BASEPLATE 1,038, SHAFT_CONFIG 810 after dedupe) |
| `audit_dean_pricing` | 37 passed, 0 failed. Rule count equals Matrix cell count; 0 missing, 0 extra, 0 differing; no negative amounts. API: 53 + 50 + third-model option values priced per the guidance, coupling/baseplate/shaft from sheet, lugs Required = C/F. |
| `audit_dean_seal` | 115 passed, 0 failed |
| `audit_dean_config` | 28 passed, 0 failed |
| pytest | 108 passed |
| Fybroc gate | see the commit message / register entry (ALL CORRECTIONS INTACT required) |

Isolation (before == after): Fybroc price version id 11 = 75,023 rules; `price.DeanMotorPrice` 34,082; `cfg.SeriesFieldOption` 55,005; `cfg.FeasibleConstraint` 4,746; `cfg.MotorConstraint` 3,278. No schema change.

## Known gaps and open items (not verified or not resolved)

- Matrix source conflicts (first row kept): 8 duplicate keys disagree: PH2140 405TS and PH2180 364T/365T/364TS/365TS coupling rows; DeanLine Support Base (G4 188 vs G5 305); RTA3146 Formed 326TS (G968 2209 vs G978 1878).
- Bearing Frame Cooling `Steel Tube` has 165 numeric prices in the sheet, while the guidance calls this group "priceless". The sheet numbers are published. Engineering to confirm.
- Configurator options absent from the Matrix price $0 only when they are the model STD, otherwise C/F ("not in price matrix"): Flange `125# Flat`, Casing Material `(20) Cast Iron`.
- Matrix options the configurator cannot select (not exercised): Aux Nameplate `Required`, Casing Taps `NPT Suction`, Impeller Material `(41)`.
- Pump Configuration "Pump Only" does not remove Baseplate/Coupling pricing. This is the existing Dean rule (only Motor is bundle-gated); it was not changed.
- Motor and Seal pricing stay on their own workbooks and are unchanged.
- The API audit exercises DL200, CNV206 and one model with coupling and shaft rules, not every series.
