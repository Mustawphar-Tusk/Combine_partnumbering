# Retired scripts

These 83 scripts were removed from `scripts/` in the share-ready cleanup (2026-08-27).
Each one was a one-time step whose result is already in the database, `sql/`
or `docs/evidence/`, or a tool replaced by a newer script. None of them was
referenced by running code, the Fybroc gate, CI or the test suite.

They are still in git history. To bring one back:

```
git checkout 0232c97 -- scripts/<name>.py
```

`0232c97` is the last commit that still contains all of them. Data loaders
(`load_*`, `publish_*`) were deliberately **kept** in `scripts/`, because they are
the path for rebuilding data from the workbooks.

**Rebuilding Fybroc from scratch** (not expected, Fybroc data is frozen) would
need these, in this order, after the Fybroc loaders in `scripts/README.md`:
`load_vertical_data.py` (kept), then `fix_width_constraint.py`,
`fix_vertical_vocabmap.py`, `reindex_vertical_combinations.py` and
`fix_fybroc_no_seal_alias.py` (restore them as shown above).

## Schema/code patch already in sql/ or src/ (9)

| Script | What it did | Last changed |
|---|---|---|
| `apply_f150_identifier_generation.py` | F150 - Apply SQL Identifier Generation procedures and test. | 2026-08-24 |
| `apply_f150_sku_enforcement.py` | F150 - Enforce SKU uniqueness and create SKU lookup procedures. | 2026-08-24 |
| `apply_u140_quote_engine.py` | U140 - Apply Quote Engine schema additions. | 2026-08-24 |
| `apply_sql34_quote_party.py` | U4 - Apply sql/34_Create_Quote_Customer_Party.sql (additive). | 2026-10-28 |
| `d110_add_family_scoping.py` | D110 step 1: add PumpFamilyId scoping to the two currently-global constraint tables (cfg.FeasibleConstraint, cfg.ConstraintFieldMap), backfilling ALL existing r... | 2026-09-21 |
| `d110_add_option4.py` | D110 step: add a 4th leg (Option4Field/Option4Value, nullable) to cfg.FeasibleConstraint so the single Dean 4-field codependency (Table100: Seal Option x Gland ... | 2026-09-21 |
| `d110_add_sizecode.py` | D110-STDX step: add a nullable SizeCode column to cfg.SeriesFieldOption so Dean option applicability can be modeled PER MODEL (series + size), which the workboo... | 2026-09-21 |
| `d110_fix_cfm_pk.py` | D110: make cfg.ConstraintFieldMap PK composite (ConstraintFieldName, PumpFamilyId) so the same constraint label can exist per family (e.g. | 2026-09-21 |
| `fix_f170_lookup.py` | Fix the identifier lookup to handle asterisk-suffixed standard values. | 2026-08-24 |

## One-time migration of existing rows (3)

| Script | What it did | Last changed |
|---|---|---|
| `migrate_normalize_configured_products.py` | F160 follow-up migration: reset regenerable configured-product test rows so they repopulate with NORMALIZED (deterministic, sort_keys) signatures. | 2026-09-10 |
| `migrate_sku_from_partnumber.py` | Migration: re-derive every cfg.ConfiguredProduct SKU from its Part Number. | 2026-09-10 |
| `annotate_rev04_config_authority.py` | Record Fybroc Rev0.4 as the authoritative CONFIG source (non-disruptive). | 2026-09-28 |

## Fybroc data fix-ups applied after initial load (4)

| Script | What it did | Last changed |
|---|---|---|
| `fix_fybroc_no_seal_alias.py` | Added the Fybroc 'no seal' value alias so the seal option matched its pricing/identifier rows. | 2026-08-11 |
| `fix_vertical_vocabmap.py` | Fix VocabularyMap gaps for vertical series seal and motor. | 2026-08-25 |
| `fix_width_constraint.py` | Fix the width constraint and reload vertical data. | 2026-08-25 |
| `reindex_vertical_combinations.py` | Re-index vertical combination tables to use SFO-normalized vocabulary. | 2026-08-25 |

## Superseded Dean pipeline (old workbook no longer present) (5)

| Script | What it did | Last changed |
|---|---|---|
| `d110_load_dean_config.py` | D110 - publish the authoritative Dean configuration model to SQL for the DEAN family (PumpFamilyId=1), reusing the Fybroc constraint infrastructure. | 2026-09-21 |
| `export_dean_logic_metadata.py` | Dumped the old PumpConfiguration_Logic.xlsm sheets to exports/dean_pumpconfiguration_logic.json and output/ traces. | 2026-08-11 |
| `compile_dean_applicability.py` | CLI wrapper: compiled M023 Dean option applicability from the old 'Pump Options' sheet (module src/compiler/model_option_applicability_compiler.py is kept). | 2026-08-11 |
| `compile_dean_dependencies.py` | CLI wrapper: compiled M023 Dean dependency tuples (module src/compiler/dependency_tuple_compiler.py is kept). | 2026-08-11 |
| `compile_dean_source_reconciliation.py` | CLI wrapper: reconciled Dean Data Sheet Rev 2 vs old Logic workbook into m023 exports (module kept in src/compiler). | 2026-08-11 |

## Excel-bridge era investigation (M020-M022) (14)

| Script | What it did | Last changed |
|---|---|---|
| `discover_fybroc_pricing_components.py` | M021 investigation: inventoried pricing components in the Fybroc Price Estimator workbook. | 2026-08-11 |
| `discover_fybroc_quote_targets.py` | M020 investigation: located the Price Estimator cells the Excel API client writes quote values into. | 2026-08-06 |
| `discover_fybroc_seal_mapping.py` | M022 investigation: mapped Fybroc seal selections to Price Estimator seal pricing rows. | 2026-08-11 |
| `discover_fybroc_seal_pricing.py` | M022 investigation: profiled the Price Estimator seal pricing tables. | 2026-08-11 |
| `trace_fybroc_api_writeback_chain.py` | M020 investigation: traced the Excel formula chain fed by the API write-back cells. | 2026-08-06 |
| `trace_fybroc_part_number_targets.py` | M020 investigation: traced which workbook cells build the Fybroc part number. | 2026-08-06 |
| `prove_fybroc_seal_alignment.py` | M022 proof: checked seal pricing alignment between workbook and compiled pricing (output in exports/). | 2026-08-11 |
| `prove_m0226_live_v3_pricing.py` | These values define the pricing proof. Every selection is still made | 2026-08-11 |
| `prepare_fybroc_excel_api_bridge.py` | M020: prepared a copy of the Price Estimator workbook for the VBA API bridge (output/M020/). | 2026-08-06 |
| `verify_shared_pricing_resolver.py` | M021 check: exercised the shared pricing resolver against compiled pricing. | 2026-08-11 |
| `workbook_inventory.py` | Early inventory of workbook sheets/defined names into output/inventory/. | 2026-08-06 |
| `platform_status.py` | Early smoke check: printed DB connectivity and table counts. | 2026-08-06 |
| `verify_project.py` | Early check that a fixed list of project files existed. | 2026-08-06 |
| `sql_api_smoke_test.py` | Early smoke test of the v1 API on port 8000. | 2026-08-06 |

## Fybroc F100-F140 one-time compilers/diffs (28)

| Script | What it did | Last changed |
|---|---|---|
| `compile_fybroc_business_object_inventory.py` | F100.5 - Fybroc Business Object Classification. | 2026-08-21 |
| `compile_fybroc_v5_v6_structural_diff.py` | F110.1 - Fybroc V5/V6 Nomenclature Structural Diff. | 2026-08-20 |
| `compile_fybroc_value_domain_diff.py` | F110.2b - Fybroc V5/V6 Value-Domain Diff (Seal Assembly / Options / Motor Assy). | 2026-08-20 |
| `compile_fybroc_v6_attributes.py` | F110.3 - Fybroc Nomenclature V6 Attributes Compiler. | 2026-08-21 |
| `compile_fybroc_v6_motor_assy.py` | F110.9 - Fybroc Nomenclature V6 Motor Assembly Compiler. | 2026-08-28 |
| `compile_fybroc_v6_options_horizontal.py` | F110.8a - Fybroc Nomenclature V6 Options Horizontal Compiler. | 2026-08-21 |
| `compile_fybroc_v6_options_vertical.py` | F110.8b - Fybroc Nomenclature V6 Options Vertical Compiler. | 2026-08-21 |
| `compile_fybroc_v6_pump_options_horizontal.py` | F110.5a - Fybroc Nomenclature V6 Pump Options Horizontal Compiler. | 2026-08-21 |
| `compile_fybroc_v6_pump_options_vertical.py` | F110.5b - Fybroc Nomenclature V6 Pump Options Vertical Compiler. | 2026-08-21 |
| `compile_fybroc_v6_seal_assembly_horizontal.py` | F110.6 - Fybroc Nomenclature V6 Seal Assembly Horizontal Compiler. | 2026-08-21 |
| `compile_fybroc_v6_setting_length_vertical.py` | F110.7 - Fybroc Nomenclature V6 Setting-Length Vertical Compiler. | 2026-08-21 |
| `compile_fybroc_v6_smart_number.py` | F110.4 - Fybroc Nomenclature V6 Smart Number Compiler. | 2026-08-21 |
| `compile_fybroc_v6_testing.py` | F110.10 - Fybroc Nomenclature V6 Testing Compiler. | 2026-08-21 |
| `compile_fybroc_attributes_hex_diff.py` | F110.2a - Fybroc V5/V6 Attributes Hex-Code Diff. | 2026-08-20 |
| `compile_fybroc_attributevalue_sql_diff.py` | F120.5b - Fybroc AttributeValue (SQL) vs V6 Attributes Hex-Code Diff. | 2026-08-21 |
| `compile_fybroc_selections_sql_diff.py` | F120.5a - Fybroc Rev0.3 Selections vs SQL SeriesFieldOption Diff. | 2026-08-21 |
| `compile_fybroc_formula_inventory.py` | Fybroc Authoritative Formula Inventory. | 2026-08-28 |
| `compile_fybroc_items_hierarchy_model.py` | F120.1 - Fybroc Rev0.3 Items + Hierarchy Compiler. | 2026-08-28 |
| `compile_fybroc_adders.py` | F130.2 - Fybroc Price Estimator Adders Compiler. | 2026-08-24 |
| `compile_fybroc_component_pricing.py` | F130.3 - Fybroc Price Estimator Component Pricing Compiler. | 2026-08-24 |
| `compile_fybroc_pricebook.py` | F130.1 - Fybroc Price Estimator Pricebook Compiler. | 2026-08-24 |
| `compile_fybroc_pricing_precedence.py` | F130.5 - Fybroc Pricing Precedence & Source Lineage Compiler. | 2026-08-24 |
| `compile_fybroc_pricing_diff.py` | F130.6 - Fybroc Pricing Diff (Rev0.3 vs Price Estimator). | 2026-08-24 |
| `compile_fybroc_rev03_pricing.py` | F120.7 - Fybroc Rev0.3 Pricing Sheets Compiler. | 2026-08-21 |
| `compile_fybroc_rev03_todo_mainpage.py` | F120.6 - Fybroc Rev0.3 To Do + Main Page + Hierarchy + Combine Variables Compiler. | 2026-08-21 |
| `compile_fybroc_f140_corrections.py` | F140.1 - Fybroc Metadata Corrections Compiler. | 2026-08-24 |
| `extract_fybroc_sql_metadata_snapshot.py` | F120.0 - Extract current SQL metadata for Fybroc (read-only). | 2026-08-20 |
| `compile_fybroc_series_configuration_map.py` | Fybroc Per-Series Configuration Map. | 2026-08-28 |

## Manual test harness superseded by tests/ + audits (20)

| Script | What it did | Last changed |
|---|---|---|
| `test_all_series.py` | Test all 7 Fybroc series end-to-end. | 2026-08-25 |
| `test_series_bulk.py` | Bulk Series Test Harness — One Series at a Time. | 2026-08-25 |
| `test_closed_fastapi_service.py` | M019 manual check of the closed (token) FastAPI service. | 2026-08-06 |
| `test_fybroc_allowable_navigation.py` | M01x manual harness for allowable navigation (covered by tests/test_allowable_navigation.py). | 2026-08-06 |
| `test_fybroc_available_options_service.py` | M01x manual harness for available options (covered by tests/test_available_options_service.py). | 2026-08-06 |
| `test_fybroc_complete_configuration_session.py` | M017 manual harness for a complete configuration session (covered by tests/test_complete_allowable_session.py). | 2026-08-06 |
| `test_fybroc_configuration_engine.py` | M01x manual harness for the configuration engine (covered by tests/test_configuration_engine.py). | 2026-08-06 |
| `test_fybroc_constraint_projection.py` | M01x manual harness for constraint projection (covered by tests/test_constraint_projection.py). | 2026-08-06 |
| `test_fybroc_dependency_coverage.py` | M01x manual harness for dependency coverage (covered by tests/test_constraint_coverage.py). | 2026-08-06 |
| `test_fybroc_dependency_projection.py` | M01x manual harness for dependency projection. | 2026-08-06 |
| `test_fybroc_generic_engine_active.py` | M01x manual harness for the generic engine (covered by tests/test_generic_configuration_engine.py). | 2026-08-06 |
| `test_fybroc_persistence_concurrency.py` | M018 manual harness for concurrent persistence. | 2026-08-06 |
| `test_fybroc_persistence_reuse.py` | M018 manual harness for configured-product reuse (covered by audit_identifier_parity.py). | 2026-08-06 |
| `test_fybroc_series_projection.py` | M01x manual harness for series projection. | 2026-08-06 |
| `test_fybroc_vocabulary_intersections.py` | M01x manual harness for vocabulary intersections (covered by tests/test_value_equivalences.py). | 2026-08-06 |
| `verify_all_series.py` | Verify all Fybroc series across all source workbooks. | 2026-08-25 |
| `verify_fybroc_session_test_preferences.py` | Checked config/runtime_profiles session-test preferences (covered by tests/test_fybroc_session_test_preferences.py). | 2026-08-06 |
| `verify_documentation_framework.py` | M009 check of the documentation framework (covered by tests/test_documentation_framework.py). | 2026-08-06 |
| `verify_m019_api_contract.py` | M019 check of the v1 API contract (covered by tests/test_closed_api_contract.py). | 2026-08-06 |
| `audit_1500_batch.py` | Exhaustive 1500 batch audit: every field, every selectable option. | 2026-09-15 |

## Removed earlier in the same cleanup (12)

Removed one commit earlier than the scripts above. Restore with
`git checkout 35bfa8e -- <path>`.

| Path | What it did |
|---|---|
| `scripts/archive/apply_m0223_generic_pricing_patch.py` | Rewrote pricing source files for M022.3 generic multi-condition pricing (already applied). |
| `scripts/archive/apply_m02261_presenter_compat_hotfix.py` | M022.6.1 presenter backward-compatibility hotfix (already applied). |
| `scripts/archive/apply_m0226_component_pricing_patch.py` | Rewrote source files for M022.6 component-aware pricing (already applied). |
| `scripts/archive/apply_m0227_excel_pricing_patch.py` | Patched `vba/FybrocApiClient.bas` for the M022.7 pricing bridge (already applied; the `.bas` carries the M022.7 marker). |
| `scripts/archive/patch_fybroc_nameplate_field_mapping.py` | One-shot edit of the Fybroc nameplate field mapping. |
| `scripts/archive/patch_m014_m015_runtime_construction.py` | One-shot source edit for M014/M015 runtime construction. |
| `scripts/archive/patch_m017_navigation_context.py` | One-shot source edit for M017 navigation context. |
| `scripts/archive/patch_m017_runtime_profiles.py` | One-shot edit of M017 runtime profiles. |
| `scripts/archive/patch_m017_strict_session_test.py` | One-shot edit of the M017 strict session test. |
| `scripts/debug_seal.py` | Debug scratch: listed seal options in the combination table. |
| `scripts/get_field_order.py` | Debug scratch: printed a field order. |
| `scripts/get_hierarchy.py` | Debug scratch: printed the field hierarchy. |

## Retired after engineering updates

| Script | Why | Restore |
|---|---|---|
| `audit_fybroc_motor_cpq.py` | Guarded the "CPQ Conversion2" motor descriptor from Rev0.4 `1500 Motors`. Engineering removed that column (Fybroc pricing correction, 2026-12), and the API no longer returns `motor_cpq_conversion`. Its gate slot is covered by `audit_fybroc_pricing.py`. | `git checkout a283850 -- scripts/audit_fybroc_motor_cpq.py` |
