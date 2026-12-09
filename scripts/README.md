# scripts/

Command-line tools for loading data, auditing and maintenance. Run every script
from the **repository root**:

```powershell
$env:PYTHONPATH = "."
uv run python scripts/<name>.py [--dry-run]
```

- Database: `localhost`, `PumpConfiguratorDB`, Windows authentication (connection string inside each script).
- Scripts marked **API** call the running API on `127.0.0.1:8080`. Start it first:
  `$env:CONFIGURATION_TOKEN_SECRET="local-dev-configuration-token-secret-0123456789"; uv run python -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080`
- Scripts marked **WB** read the Excel sources in `workbooks/` (not in git; shared separately).
- Scripts marked **writes** change the database. Every Dean loader is Dean-only and checks that Fybroc rows are unchanged.
- One-time scripts that were removed are listed in [docs/RETIRED_SCRIPTS.md](../docs/RETIRED_SCRIPTS.md).
- Every script starts with the same header (Purpose, Source / inputs, Outputs / side effects,
  Run, Exit code) and uses descriptive names. New and edited scripts follow
  [.kiro/steering/script-conventions.md](../.kiro/steering/script-conventions.md).

## 1. Regression gate and audits

Each audit exits non-zero on any failure.

### Fybroc correction gate

| Script | Notes |
|---|---|
| `run_all_fybroc_audits.py` | **Gate.** Runs the 9 audits below and prints `ALL CORRECTIONS INTACT`. Starts its own API when port 8080 is free; otherwise reuses the running one (stop your own API first so the gate tests current code). About 25-30 minutes. |
| `audit_selections_vs_db.py` | WB. Every STD/X selection vs the database, all 10 series. |
| `audit_feasible_constraints.py` | API. Rev0.4 feasible-constraint fail-closed enforcement. |
| `audit_motor_constraints.py` | API. Motor constraints bulk verify. |
| `audit_identifier_parity.py` | API. PN/SKU identity and Python == SQL parity. |
| `audit_bom_engine.py` | API. BOM generation and signature parity. |
| `audit_quote_engine.py` | API. Quote line and total integrity. |
| `audit_free_config.py` | API. Free-edit `resolve-state`: STD seed, allowable options, non-destructive edits. |
| `audit_fybroc_pricing.py` | DB, API, WB. Every Rev0.4 `1500 Pricing` / `1500 Motors` / `All Series Pricing` row vs the published pricebook, plus resolve-API display checks. |
| `audit_fybroc_5500_pricing.py` | DB, API, WB. Every Rev0.4 `5500 Pricing` / `5500 Motors` row (base by size + setting or length, setting groups, shaft x sleeve, tailpipe, coupling, flush, testing, flange, mounting plate, wetted hardware) vs the published pricebook, plus resolve-API display checks. |

### Other Fybroc checks

| Script | Notes |
|---|---|
| `audit_series_batch.py` | API. Exhaustive free-edit audit for one series: `audit_series_batch.py 1500`. |
| `fybroc_excel_oracle.py` | WB. Drives the Excel workbook (COM) as an oracle. |
| `fybroc_oracle_compare.py` | API. Excel oracle vs API/SQL comparison. |
| `fybroc_regression_f170.py` | WB. Exhaustive F170 regression subset. |

### Dean audits

| Script | Notes |
|---|---|
| `audit_dean_config.py` | API. Size-aware STD/X config, fail-closed, no dead ends. |
| `audit_dean_config_accuracy.py` | WB. Every (series, size, field) vs the `Pump Constraints` sheet. |
| `audit_dean_config_accuracy_live.py` | API, WB. Same check through the live API. |
| `audit_dean_std_consistency.py` | API. The full STD seed resolves without conflicts. |
| `audit_dean_codependencies.py` | API, WB. `Codependencies` sheet enforcement. |
| `audit_dean_baseplate_combos.py` | API, WB. Baseplate allowed combinations. |
| `audit_dean_baseplate_coupling.py` | API. Baseplate and coupling always applicable. |
| `audit_dean_flush_plan.py` | API, WB. Flush plan options and combinations. |
| `audit_dean_wet_end_resolve.py` | API. Segment resolve, nearest-combination snap, PN parity. |
| `audit_dean_identifier.py` | API. Dean SQL identifier authority. Slow (over 10 minutes). |
| `audit_dean_pricing.py` | API. Dean pricing. |
| `audit_dean_seal.py` | API, WB. Seal options, per-sheet spec tables, cascade, PN slot, pricing. |
| `audit_dean_seal_options.py` | API. Every Pump Constraints seal option is offered or has a recorded reason. |
| `audit_dean_motor.py` | API, WB. Motor options, combinations, auto-`Included`, frame codes, pricing. |
| `audit_dean_motor_numbering.py` | API, WB. Motor numbering load. |
| `audit_dean_revision.py` | API, WB, writes (self-cleaning). Custom C/F columns, Seal Reference, custom-spec lifecycle. |
| `audit_dean_ui_rearrange.py` | API. Dean UI field grouping. |
| `dean_excel_oracle.py` | WB. Drives the Dean workbook (COM) as an oracle. |
| `dean_oracle_compare.py` | API. Dean Excel oracle vs API/SQL comparison. |

### CPQ audits

All are API, writes, and clean up after themselves.

| Script | Milestone |
|---|---|
| `audit_cpq_u1.py`, `audit_cpq_u2.py`, `audit_cpq_u3.py`, `audit_cpq_u4.py` | CPQ SPA U1-U4 (accounts, loyalty pricing, engineering review, engineer-authored quotes) |
| `audit_cpq_a1.py`, `audit_cpq_a2.py`, `audit_cpq_a3.py`, `audit_cpq_a5.py`, `audit_cpq_a6.py` | CPQ adjustments (draft lines, customizations, C/F review, completion gate, confirm order) |
| `audit_cpq_custom_codes.py` | Custom-code library (A4) |
| `audit_cpq_quotes_ui.py` | Quotes UI (Phase C) |

## 2. Dean data loaders

All are WB and writes. To reload Dean from the workbooks, run them in this order.
The order follows each script's inputs. It was not re-run end to end during the cleanup.

| # | Script | Loads |
|---|---|---|
| 1 | `load_dean_identifier_to_sql.py` | Numbering sheets (wet end, impeller, power frame, baseplate, flush, motor frame) into a new `stg.SegmentCombinationImport` batch |
| 2 | `load_dean_seal_reference.py` | `cfg.DeanSealReference` (series -> seal sheet) |
| 3 | `load_dean_seal_spec.py` | Per-sheet seal tables `cfg.DeanSealSpec_*` (applies `sql/39`) |
| 4 | `d110_load_dean_config_v01.py` | `cfg.SeriesFieldOption` options and STD, `cfg.FeasibleConstraint`, `cfg.ConstraintFieldMap`. Also runs the motor-option and seal-option loaders |
| 5 | `load_dean_motor_numbering.py` | Motor combinations (appended to batch from step 1), `price.DeanMotorPrice`, motor options |
| 6 | `compile_dean_pricing.py` then `publish_dean_pricing.py` | Dean pricing matrix into `price.*` |

Called by the loaders above, and runnable alone: `load_dean_seal_master.py` (seal options
and STD), `load_dean_motor_options.py` (motor options).

## 3. Fybroc data loaders and publishers

Fybroc data is frozen. These are kept for reference and for a from-scratch rebuild.
All are writes; most are WB.

| Script | Loads |
|---|---|
| `load_all_series.py` | Series field options for all Fybroc series |
| `load_constraints_to_sql.py`, `load_motor_constraints_to_sql.py`, `load_combine_variables_to_sql.py`, `load_item_applicability_to_sql.py`, `load_constraint_field_map.py` | Constraint model |
| `load_segment_combinations_to_staging.py` | Identifier segment combinations |
| `load_fybroc_attributes_to_staging.py`, `publish_fybroc_attributes.py` | Attribute values |
| `load_and_publish_fybroc_dependencies.py`, `load_and_publish_fybroc_series_constraints.py` | Field-option dependencies and series constraints |
| `load_vertical_data.py`, `load_5500_pricing.py`, `load_testing_and_motormods.py` | Vertical series, 5500 pricing, testing and motor modifications |
| `compile_fybroc_rev04_pricing.py`, `merge_rev04_over_price_estimator.py`, `build_fybroc_combined_pricing.py`, `publish_fybroc_base_pump_pricing.py`, `publish_fybroc_combined_pricing.py` | Pricing compile, merge and publish |

A full Fybroc rebuild also needs four retired fix-up scripts. See
[docs/RETIRED_SCRIPTS.md](../docs/RETIRED_SCRIPTS.md).

## 4. Workbook compilers and profilers

These are read-only. They write JSON or CSV into `exports/` (gitignored).

| Script | Output |
|---|---|
| `discover_workbooks.py`, `extract_workbook_metadata.py` | Workbook inventory and metadata |
| `profile_option_sources.py`, `profile_fybroc_model_constraints.py` | Option-source and constraint-sheet profiles |
| `compile_configuration_model.py`, `compile_option_constraints.py`, `compile_identifier_metadata.py` | Generic configuration, option-constraint and identifier models |
| `compile_fybroc_attributes.py`, `compile_fybroc_defined_name_options.py`, `compile_fybroc_dependencies.py`, `compile_fybroc_series_constraints.py`, `compile_fybroc_segment_combinations.py` | Fybroc metadata candidates |
| `compile_fybroc_selections_model.py`, `compile_fybroc_constraint_model.py`, `compile_fybroc_motor_constraint_model.py`, `compile_fybroc_impellertrim_dependency_diff.py` | Fybroc Rev0.3 selections and constraint models |
| `compile_fybroc_rev04_constraint_diff.py`, `build_rev04_diff_doc.py` | Rev0.4 vs Rev0.3 / Price Estimator difference reports |
| `compile_fybroc_base_pump_pricing.py`, `compile_fybroc_seal_pricing.py` | Fybroc pricing compilations (`exports/fybroc_*_pricing.json`, used by tests) |

## 5. Maintenance

| Script | Use |
|---|---|
| `install_database.py` | Copy the database to another server: `backup`, `restore`, `schema` (empty), `compare` |
| `apply_sql23_assemble.py` | Re-apply `sql/23` (the part-number assembler) after editing it |
| `apply_price_adjustment.py` | Apply a percentage adjustment to current published prices (logged in `price.PriceAdjustment`) |

## 6. Excel API client (Fybroc price estimator)

| Script | Use |
|---|---|
| `install_fybroc_vba_client.py` | WB. Install `vba/FybrocApiClient.bas` into the price estimator workbook |
| `install_m0227_fybroc_pricing_bridge.py` | WB. Install the M022.7 pricing bridge |
| `verify_fybroc_excel_api_client.py`, `verify_m0227_fybroc_pricing_bridge.py` | WB. Read-only verification of the two installs |
