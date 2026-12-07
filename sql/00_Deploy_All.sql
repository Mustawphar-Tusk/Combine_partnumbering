-- ============================================================================
-- Master deploy for PumpConfiguratorDB (sqlcmd :r include list).
-- Run with SQLCMD mode enabled, from the sql/ folder:
--     sqlcmd -S localhost -E -i 00_Deploy_All.sql
--
-- WARNING: 01_Create_Database.sql DROPS and recreates PumpConfiguratorDB.
-- Only run this file to build a NEW database.
--
-- This list builds the full schema (tables, procedures, views, functions). The
-- order below was verified on 2026-08-27 by building a scratch database from
-- these files: its schema matched the live database exactly.
--
-- Ordering is dependency-driven. Filenames are spelled in full because several
-- numeric prefixes collide (two 18_, 19_, 20_, 21_, 23_ files exist for
-- different subsystems) - always reference by full name, not number.
--
-- NOT included (dev/test or verification only, run manually if wanted):
--   05_Seed_Development_Data, 06_Test_Suite, 11A_Validate_Segment_Combination_Import,
--   19_Verify_M021_Pricing_Publication, 21_Verify_M022_Combined_Pricing_Publication,
--   25_Verify_Rev04_Pricing_Publication.
--
-- DATA is not loaded here. After the schema exists, the Python loaders in
-- scripts/ fill it from the workbooks in workbooks/ (see README.md, "Rebuild
-- the database").
-- ============================================================================
-- Core database + schema
:r .\01_Create_Database.sql
:r .\02_Create_Core_Tables.sql
:r .\03_Create_Procedures.sql
:r .\04_Create_Views.sql
-- Compiler / staging + identifier engine metadata
:r .\07_Create_Compiler_Staging.sql
:r .\08_Create_Option_Constraint_Staging.sql
:r .\09_Create_Identifier_Engine_Metadata.sql
-- Segment combination metadata (lookup tables + index fix)
:r .\10_Create_Segment_Combination_Metadata.sql
:r .\10A_Fix_Segment_Combination_Index.sql
:r .\11_Create_Segment_Combination_Import_Staging.sql
-- Publication + attribute metadata (AttributeValue underpins fn_LookupIdentifierCode)
:r .\12_Create_Metadata_Publication_And_Attributes.sql
:r .\13_Create_Attribute_Publication_Procedures.sql
:r .\14_Create_Series_Field_Option_Metadata.sql
:r .\15_Create_Field_Option_Dependency_Metadata.sql
-- Configured-product registry (child tables; persistence proc)
:r .\16_Create_Configured_Product_Registry.sql
-- Pricing publication (+ source-series lineage, adjustments, generic conditions)
-- interleaved with constraint metadata (motor/combine/item + field map)
:r .\17_Create_Pricing_Publication.sql
:r .\18_Add_Pricing_Source_Series_Lineage.sql
:r .\18_Create_Motor_Constraint.sql
:r .\19_Create_Combine_Variables.sql
:r .\19_Create_Price_Adjustment.sql
:r .\20_Add_Generic_Pricing_Conditions.sql
:r .\20_Create_Item_Applicability.sql
:r .\21_Create_Constraint_Field_Map.sql
-- IDENTIFIER AUTHORITY (F150): fn_LookupIdentifierCode, usp_GeneratePartNumber,
-- usp_GenerateSKU, usp_ResolveConfiguredProduct, then the authoritative
-- assembler which depends on usp_GenerateSKU + usp_GetOrCreateConfiguredProduct.
:r .\22_Create_Identifier_Generation.sql
:r .\23_Create_Assemble_Configured_Product.sql
-- BOM + Quote engines (U130/U140)
:r .\23_Create_BOM_Engine.sql
:r .\24_Create_Quote_Engine.sql
-- CPQ: quote list, accounts, engineering review, line edit/customization, orders
:r .\26_Create_Quote_List.sql
:r .\27_Create_Account_Identity.sql
:r .\28_Create_Engineering_Review.sql
:r .\29_Create_Quote_Line_Edit.sql
:r .\30_Create_Quote_Line_Customization.sql
:r .\31_Create_Review_Completion_Gate.sql
:r .\32_Create_Order_Confirmation.sql
-- Custom codes, quote parties, Dean seal reference, custom-spec resolution
:r .\33_Create_Custom_Segment_Codes.sql
:r .\34_Create_Quote_Customer_Party.sql
:r .\35_Create_Dean_Seal_Reference.sql
:r .\36_Create_Custom_Spec_Resolution.sql
:r .\37_Customization_List_Resolved.sql
-- Dean seal spec tables (one per SealNumbering sheet)
:r .\39_Create_Dean_Seal_Sheet_Tables.sql
-- Schema baseline: tables/columns/objects that were historically created by
-- scripts outside sql/ (FeasibleConstraint, VocabularyMap, AuditLog,
-- DeanMotorPrice, SizeCode, family-scoped ConstraintFieldMap, ...). Must run last.
:r .\40_Schema_Baseline_Reconcile.sql
