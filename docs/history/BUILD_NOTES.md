# Build notes (history)

Step-by-step build notes, manifests and validation snapshots from the zip-patch era (M001 - M023), consolidated from 66 files. They are kept for history: the steps describe how each milestone was applied at the time, and several scripts they mention have since been retired (see [RETIRED_SCRIPTS.md](../RETIRED_SCRIPTS.md)). Current status lives in [MilestoneRegister.md](../progress/MilestoneRegister.md) and the roadmap.


## Early phase and compiler foundations

### PHASE1_SCOPE.md

_Source: `docs/PHASE1_SCOPE.md`_

### Phase 1 Scope

Phase 1 creates a metadata-driven SQL Server and FastAPI service for Dean and Fybroc.

For every valid configuration, the service must create or reuse:

- Part Number
- SKU
- Quote Price

When no active price matches, the API returns numeric price `0` and pricing status `not_found`. Missing pricing does not prevent a valid configuration from receiving a Part Number and SKU.

Excel VBA will call the API and write results to each family's own Formal Quote sheet using metadata-based output mappings.

### SQL_API_NEXT_STEP.md

_Source: `docs/SQL_API_NEXT_STEP.md`_

### Connect FastAPI to PumpConfiguratorDB

#### 1. Merge this update into the project

Extract the ZIP into the root of:

`C:\Users\makorede\Downloads\Combine_partnumbering`

Allow the `src` folders to merge.

#### 2. Create the environment file

From the project root:

```powershell
Copy-Item .env.example .env -Force
notepad .env
```

For the SQL Server instance used during deployment:

```text
REPOSITORY_BACKEND=sqlserver
SQL_SERVER=localhost
SQL_DATABASE=PumpConfiguratorDB
SQL_DRIVER=ODBC Driver 18 for SQL Server
SQL_TRUSTED_CONNECTION=true
SQL_ENCRYPT=true
SQL_TRUST_SERVER_CERTIFICATE=true
```

Check the installed driver:

```powershell
Get-OdbcDriver |
    Where-Object Name -Like '*SQL Server*' |
    Select-Object Name, Platform
```

#### 3. Test SQL directly from Python

```powershell
python -c "from src.database.connection import check_database_connection; print(check_database_connection())"
```

#### 4. Run existing tests

```powershell
python -m pytest -q
```

#### 5. Start FastAPI

```powershell
python -m uvicorn src.api.main:app --reload
```

Open another PowerShell window, activate the environment, then run:

```powershell
python .\scripts\sql_api_smoke_test.py
```

Expected behavior:

- `/health` reports SQL Server and `PumpConfiguratorDB`.
- First configuration creates a Part Number and SKU.
- Missing pricing returns `0` and `not_found`.
- Second identical request reuses the same identifiers.

### 01_phase1_dynamic_schema.sql

_Source: `docs/history/01_phase1_dynamic_schema.sql`_

```sql
/*
  Phase 1 metadata-driven schema for Dean, Fybroc, and future families.
  Family behavior is represented as data. No family-specific tables are used.
*/
SET XACT_ABORT ON;
GO

IF NOT EXISTS (SELECT 1 FROM sys.schemas WHERE name = 'cfg') EXEC('CREATE SCHEMA cfg');
IF NOT EXISTS (SELECT 1 FROM sys.schemas WHERE name = 'price') EXEC('CREATE SCHEMA price');
IF NOT EXISTS (SELECT 1 FROM sys.schemas WHERE name = 'quote') EXEC('CREATE SCHEMA quote');
GO

CREATE TABLE cfg.PumpFamily (
    PumpFamilyId int IDENTITY PRIMARY KEY,
    FamilyCode varchar(50) NOT NULL UNIQUE,
    FamilyName nvarchar(200) NOT NULL,
    IsActive bit NOT NULL CONSTRAINT DF_PumpFamily_IsActive DEFAULT (1)
);
GO

CREATE TABLE cfg.ConfigurationVersion (
    ConfigurationVersionId int IDENTITY PRIMARY KEY,
    PumpFamilyId int NOT NULL REFERENCES cfg.PumpFamily(PumpFamilyId),
    VersionNumber int NOT NULL,
    Status varchar(20) NOT NULL,
    EffectiveFrom datetime2 NULL,
    EffectiveTo datetime2 NULL,
    SourceWorkbookHash char(64) NULL,
    CONSTRAINT UQ_ConfigurationVersion UNIQUE (PumpFamilyId, VersionNumber)
);
GO

CREATE TABLE cfg.ConfigurationField (
    ConfigurationFieldId int IDENTITY PRIMARY KEY,
    ConfigurationVersionId int NOT NULL REFERENCES cfg.ConfigurationVersion(ConfigurationVersionId),
    FieldCode varchar(100) NOT NULL,
    FieldName nvarchar(300) NOT NULL,
    SectionCode varchar(100) NULL,
    DisplaySequence int NOT NULL,
    IsRequired bit NOT NULL DEFAULT (0),
    IsActive bit NOT NULL DEFAULT (1),
    CONSTRAINT UQ_ConfigurationField UNIQUE (ConfigurationVersionId, FieldCode)
);
GO

CREATE TABLE cfg.ConfigurationOption (
    ConfigurationOptionId int IDENTITY PRIMARY KEY,
    ConfigurationFieldId int NOT NULL REFERENCES cfg.ConfigurationField(ConfigurationFieldId),
    OptionCode varchar(100) NOT NULL,
    OptionDescription nvarchar(500) NOT NULL,
    HexCode varchar(50) NULL,
    DisplaySequence int NOT NULL DEFAULT (1),
    IsActive bit NOT NULL DEFAULT (1),
    CONSTRAINT UQ_ConfigurationOption UNIQUE (ConfigurationFieldId, OptionCode)
);
GO

CREATE TABLE cfg.ConstraintRule (
    ConstraintRuleId int IDENTITY PRIMARY KEY,
    ConfigurationVersionId int NOT NULL REFERENCES cfg.ConfigurationVersion(ConfigurationVersionId),
    RuleCode varchar(100) NOT NULL,
    RuleType varchar(50) NOT NULL,
    Priority int NOT NULL DEFAULT (100),
    RuleDefinitionJson nvarchar(max) NOT NULL,
    IsActive bit NOT NULL DEFAULT (1),
    CONSTRAINT CK_ConstraintRule_Json CHECK (ISJSON(RuleDefinitionJson) = 1),
    CONSTRAINT UQ_ConstraintRule UNIQUE (ConfigurationVersionId, RuleCode)
);
GO

CREATE TABLE cfg.PartNumberFormat (
    PartNumberFormatId int IDENTITY PRIMARY KEY,
    ConfigurationVersionId int NOT NULL REFERENCES cfg.ConfigurationVersion(ConfigurationVersionId),
    FormatCode varchar(100) NOT NULL,
    FormatDefinitionJson nvarchar(max) NOT NULL,
    IsActive bit NOT NULL DEFAULT (1),
    CONSTRAINT CK_PartNumberFormat_Json CHECK (ISJSON(FormatDefinitionJson) = 1)
);
GO

CREATE TABLE cfg.ConfiguredProduct (
    ConfiguredProductId bigint IDENTITY PRIMARY KEY,
    ConfigurationVersionId int NOT NULL REFERENCES cfg.ConfigurationVersion(ConfigurationVersionId),
    ConfigurationSignature char(64) NOT NULL,
    CanonicalConfigurationJson nvarchar(max) NOT NULL,
    PartNumber varchar(200) NOT NULL,
    SKU varchar(200) NOT NULL,
    CreatedAt datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT CK_ConfiguredProduct_Json CHECK (ISJSON(CanonicalConfigurationJson) = 1),
    CONSTRAINT UQ_ConfiguredProduct_Signature UNIQUE (ConfigurationSignature),
    CONSTRAINT UQ_ConfiguredProduct_PartNumber UNIQUE (PartNumber),
    CONSTRAINT UQ_ConfiguredProduct_SKU UNIQUE (SKU)
);
GO

CREATE TABLE price.PriceBook (
    PriceBookId int IDENTITY PRIMARY KEY,
    PriceBookCode varchar(100) NOT NULL UNIQUE,
    CurrencyCode char(3) NOT NULL,
    EffectiveFrom datetime2 NULL,
    EffectiveTo datetime2 NULL,
    IsActive bit NOT NULL DEFAULT (1)
);
GO

CREATE TABLE price.PricingRule (
    PricingRuleId bigint IDENTITY PRIMARY KEY,
    PriceBookId int NOT NULL REFERENCES price.PriceBook(PriceBookId),
    ConfigurationVersionId int NOT NULL REFERENCES cfg.ConfigurationVersion(ConfigurationVersionId),
    RuleCode varchar(100) NOT NULL,
    Priority int NOT NULL DEFAULT (100),
    ConditionJson nvarchar(max) NOT NULL,
    UnitPrice decimal(19,4) NOT NULL,
    IsActive bit NOT NULL DEFAULT (1),
    CONSTRAINT CK_PricingRule_Json CHECK (ISJSON(ConditionJson) = 1),
    CONSTRAINT CK_PricingRule_Nonnegative CHECK (UnitPrice >= 0),
    CONSTRAINT UQ_PricingRule UNIQUE (PriceBookId, ConfigurationVersionId, RuleCode)
);
GO

CREATE TABLE quote.QuoteTemplateMapping (
    QuoteTemplateMappingId int IDENTITY PRIMARY KEY,
    ConfigurationVersionId int NOT NULL REFERENCES cfg.ConfigurationVersion(ConfigurationVersionId),
    TemplateCode varchar(100) NOT NULL,
    WorkbookSheetName nvarchar(200) NOT NULL,
    OutputMappingJson nvarchar(max) NOT NULL,
    IsActive bit NOT NULL DEFAULT (1),
    CONSTRAINT CK_QuoteTemplateMapping_Json CHECK (ISJSON(OutputMappingJson) = 1)
);
GO

CREATE TABLE quote.GenerationAudit (
    GenerationAuditId bigint IDENTITY PRIMARY KEY,
    ConfiguredProductId bigint NULL REFERENCES cfg.ConfiguredProduct(ConfiguredProductId),
    PumpFamilyCode varchar(50) NOT NULL,
    RequestJson nvarchar(max) NOT NULL,
    ResponseJson nvarchar(max) NOT NULL,
    RequestedBy nvarchar(200) NULL,
    RequestedAt datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT CK_GenerationAudit_RequestJson CHECK (ISJSON(RequestJson) = 1),
    CONSTRAINT CK_GenerationAudit_ResponseJson CHECK (ISJSON(ResponseJson) = 1)
);
GO
```

### CLEAN_REBUILD_STEPS.txt

_Source: `docs/history/CLEAN_REBUILD_STEPS.txt`_

```text
1. Back up your current project folder.

2. Extract this ZIP into:
   C:\Users\makorede\Downloads\Combine_partnumbering

3. Allow folders to merge and files to overwrite.

4. From the project root, activate the environment:
   .\.venv\Scripts\Activate.ps1

5. Install dependencies:
   pip install -r requirements.txt

6. Create .env:
   Copy-Item .env.example .env -Force

7. Verify the project:
   python .\scripts\verify_project.py

8. Test SQL connectivity:
   python -c "from src.database.connection import check_database_connection; print(check_database_connection())"

9. Run tests:
   python -m pytest -q

10. Start the API:
    python -m uvicorn src.api.main:app --reload
```

### WORKBOOK_DISCOVERY_STEPS.txt

_Source: `docs/history/WORKBOOK_DISCOVERY_STEPS.txt`_

```text
1. Extract this ZIP into the project root and merge folders.
2. Activate the environment.
3. Run: python -m pytest -q
4. Run: python .\scripts\discover_workbooks.py
5. Open: exports\workbook_discovery.json
```

### WORKBOOK_METADATA_STEPS.txt

_Source: `docs/history/WORKBOOK_METADATA_STEPS.txt`_

```text
1. Extract this ZIP into the project root and merge folders.
2. Run: python -m pytest -q
3. Run: python -m scripts.discover_workbooks
4. Run: python -m scripts.extract_workbook_metadata
5. Review:
   exports\workbook_metadata.json
   exports\worksheet_metadata.csv
   exports\defined_names.csv

The extractor streams worksheet XML and does not modify source workbooks.
```

### CONFIGURATION_MODEL_COMPILER_STEPS.txt

_Source: `docs/history/CONFIGURATION_MODEL_COMPILER_STEPS.txt`_

```text
Configuration Model Compiler
============================

1. Extract this ZIP into the project root and merge folders.

2. Apply the new SQL staging script:
   cd .\sql
   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\07_Create_Compiler_Staging.sql
   cd ..

3. Run tests:
   python -m pytest -q

4. Refresh workbook discovery:
   python -m scripts.discover_workbooks

5. Compile configuration candidates:
   python -m scripts.compile_configuration_model

6. Review:
   exports\configuration_model_candidates.json
   exports\configuration_sections_candidates.csv
   exports\configuration_fields_candidates.csv
   exports\configuration_model_issues.csv

The compiler behavior is driven by JSON profiles under:
   config\compiler_profiles

The Python engine contains no Dean or Fybroc branches.
```

### strategy_handler_patch.txt

_Source: `docs/history/strategy_handler_patch.txt`_

```text
# In compile_configuration_model(), update strategy_handlers to:
strategy_handlers = {
    "numbered_rows": compile_numbered_rows,
    "numbered_column_pairs": compile_numbered_column_pairs,
    "column_workflow": compile_column_workflow,
}
```

### compiler_function_patch.txt

_Source: `docs/history/compiler_function_patch.txt`_

```text
# Add these imports near the existing openpyxl imports:
from openpyxl.utils import column_index_from_string


def compile_numbered_column_pairs(
    project_root: Path,
    discovery: dict[str, Any],
    profile: dict[str, Any],
) -> tuple[list[SectionCandidate], list[FieldCandidate], list[CompilationIssue]]:
    family_code = profile["family_code"].upper()
    workbook_role = profile["workbook_role"]
    worksheet_name = profile["worksheet_name"]
    strategy = profile["strategy"]
    profile_path = profile["_profile_path"]

    workbook_path = _resolve_workbook(
        project_root,
        discovery,
        family_code,
        workbook_role,
    )

    workbook = load_workbook(
        workbook_path,
        read_only=True,
        data_only=False,
        keep_vba=workbook_path.suffix.lower() == ".xlsm",
        keep_links=True,
    )

    sections: list[SectionCandidate] = []
    fields: list[FieldCandidate] = []
    issues: list[CompilationIssue] = []

    try:
        if worksheet_name not in workbook.sheetnames:
            return [], [], [
                CompilationIssue(
                    family_code=family_code,
                    severity="Error",
                    issue_code="WORKSHEET_NOT_FOUND",
                    message=f"Worksheet '{worksheet_name}' was not found.",
                    worksheet_name=worksheet_name,
                )
            ]

        worksheet = workbook[worksheet_name]
        section_definitions = strategy["sections"]

        for order, section in enumerate(section_definitions, start=1):
            sections.append(
                SectionCandidate(
                    family_code=family_code,
                    workbook_role=workbook_role,
                    worksheet_name=worksheet_name,
                    section_code=section["section_code"],
                    section_name=section["section_name"],
                    display_order=order * 10,
                    sequence_from=int(section["sequence_from"]),
                    sequence_to=int(section["sequence_to"]),
                    source_profile=profile_path,
                )
            )

        found_sequences: set[int] = set()

        for pair in strategy["column_pairs"]:
            sequence_column = column_index_from_string(pair["sequence_column"])
            label_column = column_index_from_string(pair["label_column"])
            sequence_from = int(pair["sequence_from"])
            sequence_to = int(pair["sequence_to"])
            row_from = int(pair.get("row_from", 1))
            row_to = int(pair.get("row_to", worksheet.max_row or 500))

            for row in range(row_from, row_to + 1):
                raw_sequence = worksheet.cell(row=row, column=sequence_column).value

                if isinstance(raw_sequence, bool):
                    continue

                if isinstance(raw_sequence, int):
                    sequence = raw_sequence
                elif isinstance(raw_sequence, float) and raw_sequence.is_integer():
                    sequence = int(raw_sequence)
                elif isinstance(raw_sequence, str) and raw_sequence.strip().isdigit():
                    sequence = int(raw_sequence.strip())
                else:
                    continue

                if not sequence_from <= sequence <= sequence_to:
                    continue

                if sequence in found_sequences:
                    issues.append(
                        CompilationIssue(
                            family_code=family_code,
                            severity="Warning",
                            issue_code="DUPLICATE_SEQUENCE",
                            message=f"Sequence {sequence} was found more than once.",
                            worksheet_name=worksheet_name,
                            source_reference=worksheet.cell(
                                row=row,
                                column=sequence_column,
                            ).coordinate,
                        )
                    )
                    continue

                label_cell = worksheet.cell(row=row, column=label_column)
                raw_label = label_cell.value

                if raw_label is None or str(raw_label).strip() == "":
                    label = f"Field {sequence}"
                    confidence = "low"
                    issues.append(
                        CompilationIssue(
                            family_code=family_code,
                            severity="Warning",
                            issue_code="FIELD_LABEL_NOT_FOUND",
                            message=f"No label was found for sequence {sequence}.",
                            worksheet_name=worksheet_name,
                            source_reference=label_cell.coordinate,
                        )
                    )
                else:
                    label = str(raw_label).strip()
                    confidence = "high"

                section = _section_for_sequence(sequence, section_definitions)
                if section is None:
                    issues.append(
                        CompilationIssue(
                            family_code=family_code,
                            severity="Error",
                            issue_code="SECTION_NOT_RESOLVED",
                            message=f"No section covers sequence {sequence}.",
                            worksheet_name=worksheet_name,
                            source_reference=label_cell.coordinate,
                        )
                    )
                    continue

                fields.append(
                    FieldCandidate(
                        family_code=family_code,
                        workbook_role=workbook_role,
                        worksheet_name=worksheet_name,
                        section_code=section["section_code"],
                        field_code=f"{normalize_code(label)}_{sequence:03d}",
                        field_name=label,
                        display_order=sequence,
                        source_cell=label_cell.coordinate,
                        source_sequence=sequence,
                        extraction_strategy="numbered_column_pairs",
                        confidence=confidence,
                        source_profile=profile_path,
                    )
                )
                found_sequences.add(sequence)

        minimum = int(strategy["minimum_sequence"])
        maximum = int(strategy["maximum_sequence"])

        for sequence in range(minimum, maximum + 1):
            if sequence not in found_sequences:
                issues.append(
                    CompilationIssue(
                        family_code=family_code,
                        severity="Warning",
                        issue_code="SEQUENCE_NOT_FOUND",
                        message=f"Sequence {sequence} was not located.",
                        worksheet_name=worksheet_name,
                    )
                )

    finally:
        workbook.close()

    return sections, fields, issues
```

### OPTION_SOURCE_PROFILER_STEPS.txt

_Source: `docs/history/OPTION_SOURCE_PROFILER_STEPS.txt`_

```text
Option Source Profiler
======================

This profiler discovers the real option sources before we write final
compiler profiles. It does not publish to SQL.

1. Extract this ZIP into the project root and merge folders.

2. Run tests:
   python -m pytest -q

3. Refresh discovery:
   python -m scripts.discover_workbooks

4. Profile option sources:
   python -m scripts.profile_option_sources

5. Review:
   exports\option_source_profile.json
   exports\option_source_named_ranges.csv
   exports\option_source_validations.csv
   exports\option_source_table_candidates.csv
   exports\option_source_profile_issues.csv

Useful review commands:

Import-Csv .\exports\option_source_table_candidates.csv |
    Sort-Object family_code,workbook_name,worksheet_name,header_row |
    Format-Table family_code,workbook_name,worksheet_name,header_row,
        description_column,code_column,hex_column,confidence -AutoSize

Import-Csv .\exports\option_source_validations.csv |
    Sort-Object family_code,worksheet_name,target_range |
    Format-Table family_code,workbook_name,worksheet_name,target_range,
        source_kind,resolved_source -AutoSize

The next compiler profile will be generated from these confirmed sources.
```

### OPTION_CONSTRAINT_COMPILER_STEPS.txt

_Source: `docs/history/OPTION_CONSTRAINT_COMPILER_STEPS.txt`_

```text
Option & Constraint Compiler
============================

This package replaces the discarded Dean Smart Number compiler.

Design rules:
- Invalid combinations are prevented before Part Number generation.
- ERR, TBD__, and ____ are diagnostics only.
- They are never imported as valid options or segment values.
- The Part Number engine will accept only validated configurations.

1. Extract this ZIP into the project root and merge folders.

2. Apply SQL staging:
   Set-Location .\sql
   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\08_Create_Option_Constraint_Staging.sql
   Set-Location ..

3. Run tests:
   python -m pytest -q

4. Refresh workbook discovery:
   python -m scripts.discover_workbooks

5. Compile option and constraint candidates:
   python -m scripts.compile_option_constraints

6. Review:
   exports\option_constraint_candidates.json
   exports\configuration_option_candidates.csv
   exports\configuration_dependency_candidates.csv
   exports\constraint_rule_candidates.csv
   exports\legacy_invalid_marker_diagnostics.csv
   exports\option_constraint_issues.csv

The first run establishes the generic engine and staging structures.
The Dean/Fybroc profiles will then be refined from the actual workbook
ranges, named ranges, formulas, and validation sources.
```

### IDENTIFIER_ENGINE_STEPS.txt

_Source: `docs/history/IDENTIFIER_ENGINE_STEPS.txt`_

```text
Identifier Engine Foundation
============================

This package replaces the earlier standalone Model Reference & SKU compiler.

One validated configuration produces one canonical ordered segment string.
That same segment string feeds both identifiers:

Part Number:
    D779-00CA-AB-...

SKU:
    D779-V1-00CAAB...

Fybroc follows the same pattern:
    F1530-...
    F1530-V1-...

1. Extract and merge into the project root.

2. Apply SQL metadata:
   Set-Location .\sql
   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\09_Create_Identifier_Engine_Metadata.sql
   Set-Location ..

3. Run tests:
   python -m pytest -q

4. Refresh discovery:
   python -m scripts.discover_workbooks

5. Compile identifier metadata:
   python -m scripts.compile_identifier_metadata

6. Review:
   exports\identifier_metadata_candidates.json
   exports\identifier_model_candidates.csv
   exports\identifier_format_candidates.csv
   exports\identifier_segment_candidates.csv
   exports\identifier_metadata_issues.csv

No identifiers are generated until:
- model reference resolves,
- configuration is valid,
- every required segment resolves,
- segment widths are valid.
```

### SEGMENT_COMBINATION_COMPILER_STEPS.txt

_Source: `docs/history/SEGMENT_COMBINATION_COMPILER_STEPS.txt`_

```text
Segment Combination Compiler
============================

This compiler reads every valid segment combination row and derives
its code using the source ID and padded base-36 conversion.

Fybroc segments included:
- Pump Options: D:O, ID Q, width 4
- Seal Assembly: D:H, ID J, width 2
- Options: D:H, ID J, width 2

1. Extract and merge into the project root.

2. Apply SQL metadata:
   Set-Location .\sql
   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\10_Create_Segment_Combination_Metadata.sql
   Set-Location ..

3. Run tests:
   python -m pytest -q

4. Refresh discovery:
   python -m scripts.discover_workbooks

5. Compile combinations:
   python -m scripts.compile_fybroc_segment_combinations

6. Review:
   exports\fybroc_segment_combinations.json
   exports\segment_combination_candidates.csv
   exports\segment_combination_issues.csv

Review counts:

Import-Csv .\exports\segment_combination_candidates.csv |
    Group-Object segment_code |
    Select-Object Count,Name |
    Sort-Object Name |
    Format-Table -AutoSize

Review issues:

Import-Csv .\exports\segment_combination_issues.csv |
    Format-Table severity,issue_code,worksheet_name,
        source_reference,message -AutoSize

The runtime will match a fully validated set of selections to exactly
one segment-combination row. It will not generate identifiers when
zero or multiple rows match.
```

### FYBROC_SEGMENT_STAGING_LOADER_STEPS.txt

_Source: `docs/history/FYBROC_SEGMENT_STAGING_LOADER_STEPS.txt`_

```text
Fybroc Segment Combination Staging Loader
=========================================

1. Extract and merge into the project root.

2. Create staging tables:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\sql\11_Create_Segment_Combination_Import_Staging.sql

3. Run tests:

   python -m pytest -q

4. Load the CSV:

   python -m scripts.load_segment_combinations_to_staging `
       --file .\exports\segment_combination_candidates.csv

5. Validate:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\sql\11A_Validate_Segment_Combination_Import.sql

Expected total: 138,403 rows.
No data is published into cfg.SegmentCombination at this stage.
```

### FYBROC_DEFINED_NAME_OPTION_STEPS.txt

_Source: `docs/history/FYBROC_DEFINED_NAME_OPTION_STEPS.txt`_

```text
Fybroc Defined Name Option Compiler
===================================

1. Extract this ZIP into the project root and merge folders.

2. Run tests:
   python -m pytest -q

3. Refresh discovery:
   python -m scripts.discover_workbooks

4. Compile Fybroc options:
   python -m scripts.compile_fybroc_defined_name_options

5. Review:
   exports\fybroc_defined_name_options.json
   exports\fybroc_defined_name_option_candidates.csv
   exports\fybroc_defined_name_option_issues.csv

Review summary:

Import-Csv .\exports\fybroc_defined_name_option_candidates.csv |
    Group-Object field_code |
    Select-Object Count,Name |
    Sort-Object Name |
    Format-Table -AutoSize

Review issues:

Import-Csv .\exports\fybroc_defined_name_option_issues.csv |
    Format-Table severity,issue_code,defined_name,message -AutoSize

This compiler imports descriptions only.
It does not guess hex-code columns.
Hex mappings will be compiled separately from the Attributes,
Pump Options, Seal Assembly, Options, and Motor Assy sheets.
```

### FYBROC_CONFIGURATION_ENGINE_CORE_STEPS.txt

_Source: `docs/history/FYBROC_CONFIGURATION_ENGINE_CORE_STEPS.txt`_

```text
Fybroc Configuration Engine Core
================================

This is the first runtime configuration engine.

It currently resolves these SQL-backed combination segments:
- PUMP_OPTIONS
- SEAL_ASSEMBLY
- OPTIONS

It accepts direct codes for:
- SERIES
- SIZE
- PUMP_MATERIAL
- IMPELLER_TRIM
- MOTOR_ASSEMBLY
- MOTOR_MODIFICATIONS
- TESTING

The next compiler will replace those supplied direct codes with
database lookups from authoritative Fybroc attribute mappings.

1. Extract and merge into the project root.

2. Run tests:

   python -m pytest -q

3. Run the SQL-backed example:

   python -m scripts.test_fybroc_configuration_engine

Expected behavior:
- Valid selections return exact segment IDs and values.
- Invalid selections return valid=false.
- No Part Number or SKU is generated when any required segment fails.
```

### DEAN_LAYOUT_FIX_STEPS.txt

_Source: `docs/history/DEAN_LAYOUT_FIX_STEPS.txt`_

```text
Dean Compiler Layout Fix
========================

1. Replace:
   config\compiler_profiles\dean_configuration.json

   with the file in this package.

2. Open:
   src\compiler\configuration_model.py

3. Add the function from:
   compiler_function_patch.txt

   before compile_configuration_model().

4. Ensure this import exists:
   from openpyxl.utils import column_index_from_string

5. Replace the strategy_handlers dictionary using:
   strategy_handler_patch.txt

6. Run:
   python -m pytest -q

7. Recompile:
   python -m scripts.compile_configuration_model

8. Review Dean fields:
   Import-Csv .\exports\configuration_fields_candidates.csv |
       Where-Object family_code -eq "DEAN" |
       Sort-Object {[int]$_.display_order} |
       Format-Table display_order,section_code,field_name,source_cell,confidence -AutoSize

Expected Dean results:
- Fields 1-48 read sequence from B and label from C.
- Fields 49-93 read sequence from I and label from F.
- Notes in K/L and formulas in C/L will no longer be mistaken for later fields.
```


## M009 - M019 platform milestones

### M009_DOCUMENTATION_FRAMEWORK_STEPS.txt

_Source: `docs/history/M009_DOCUMENTATION_FRAMEWORK_STEPS.txt`_

```text
M009 Documentation and Governance Framework
============================================

1. Extract into:
   C:\Users\makorede\Downloads\Combine_partnumbering

2. Merge folders. The docs folder belongs at project root:
   Combine_partnumbering\docs

3. Verify:
   python -m scripts.verify_documentation_framework

4. Test:
   python -m pytest -q

5. Future significant modules must update:
   docs/modules
   docs/milestones
   docs/engineering-journal
   docs/history/BUILD_NOTES.md
   docs/releases
   docs/adr when architecture changes
```

### M009_STEPS.txt

_Source: `docs/history/M009_STEPS.txt`_

```text
M009 Attribute Metadata Platform
================================

1. Extract and merge into:

   C:\Users\makorede\Downloads\Combine_partnumbering

2. Verify documentation:

   python -m scripts.verify_documentation_framework

3. Apply SQL:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\sql\12_Create_Metadata_Publication_And_Attributes.sql

4. Run tests:

   python -m pytest -q

5. Refresh workbook discovery:

   python -m scripts.discover_workbooks

6. Compile Fybroc attributes:

   python -m scripts.compile_fybroc_attributes

7. Review:

   Import-Csv .\exports\fybroc_attribute_candidates.csv |
       Group-Object field_code |
       Select-Object Count,Name |
       Sort-Object Name |
       Format-Table -AutoSize

   Import-Csv .\exports\fybroc_attribute_issues.csv |
       Format-Table severity,issue_code,field_code,message,source_reference -AutoSize

8. Run platform status:

   python -m scripts.platform_status

This package creates the compiler and SQL model.
Publishing candidates into cfg.AttributeValue is the next controlled step
after reviewing candidate counts and issues.
```

### M010_STEPS.txt

_Source: `docs/history/M010_STEPS.txt`_

```text
M010 Generic Metadata Resolution Engine
=======================================

1. Extract and merge into the project root.

2. Apply SQL:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\sql\13_Create_Attribute_Publication_Procedures.sql

3. Run tests:

   python -m pytest -q

4. Load compiled attributes:

   python -m scripts.load_fybroc_attributes_to_staging `
       --file .\exports\fybroc_attribute_candidates.csv

5. Note the printed batch ID.

6. Publish as Testing first:

   python -m scripts.publish_fybroc_attributes `
       --batch-id <BATCH_ID> `
       --version 0.2.0-fybroc-attributes

7. Validate:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -Q "
   SELECT VersionCode, Status
   FROM cfg.MetadataPublication
   ORDER BY MetadataPublicationId;

   SELECT FamilyCode, FieldCode, COUNT(*) AS ValueCount
   FROM cfg.AttributeValue av
   JOIN cfg.PumpFamily pf
     ON pf.PumpFamilyId = av.PumpFamilyId
   GROUP BY FamilyCode, FieldCode
   ORDER BY FamilyCode, FieldCode;
   "

8. After validation, activate through a new publication version or
   rerun publication with --activate using a new unique version code.

Expected FYBROC attribute total: 266.
```

### M010_ACTIVE_INTEGRATION_STEPS.txt

_Source: `docs/history/M010_ACTIVE_INTEGRATION_STEPS.txt`_

```text
M010 Active Publication Integration
===================================

1. Extract and merge into the project root.

2. Run tests:

   python -m pytest -q

3. Run:

   python -m scripts.test_fybroc_generic_engine_active

Expected:
- active_publication_id = 1
- valid = true
- six ATTRIBUTE segments
- three COMBINATION segments
- no validation messages
```

### M011_STEPS.txt

_Source: `docs/history/M011_STEPS.txt`_

```text
M011 Fybroc Motor Assembly Integration
======================================

1. Extract and merge into the project root.

2. Run tests:
   python -m pytest -q

3. Recompile all Fybroc combination segments:
   python -m scripts.compile_fybroc_segment_combinations

4. Review counts:
   Import-Csv .\exports\segment_combination_candidates.csv |
       Group-Object segment_code |
       Select-Object Count,Name |
       Sort-Object Name |
       Format-Table -AutoSize

Expected:
   MOTOR_ASSEMBLY       702
   OPTIONS               96
   PUMP_OPTIONS      138240
   SEAL_ASSEMBLY         67
   TOTAL             139105

5. Load the new CSV:
   python -m scripts.load_segment_combinations_to_staging `
       --file .\exports\segment_combination_candidates.csv

6. Run the active generic engine after updating the test request
   to include MOTOR_ASSEMBLY selections.

Expected first Motor Assembly combination:
   source_id = 1
   segment_value = 001
   resolution_type = COMBINATION
```

### M012_STEPS.txt

_Source: `docs/history/M012_STEPS.txt`_

```text
M012 Constraint Projection Foundation
=====================================

1. Extract and merge into the project root.

2. Run tests:

   python -m pytest -q

3. Test the working projection engine:

   python -m scripts.test_fybroc_constraint_projection

Expected:
- series_count = 16
- valid_motor_partial = true
- invalid_motor_partial = false
- available_flush_values contains only options compatible with
  the submitted Pump Options selections

4. Profile the cross-segment model-constraint workbook:

   python -m scripts.profile_fybroc_model_constraints

5. Review worksheet structure:

   Import-Csv .\exports\fybroc_model_constraint_sheet_profile.csv |
       Format-Table worksheet_name,max_row,max_column,dimensions -AutoSize

6. Review selected source rows:

   $profile = Get-Content `
       .\exports\fybroc_model_constraint_profile.json `
       -Raw | ConvertFrom-Json

   $profile.row_samples |
       Where-Object worksheet_name -in @("MAIN", "FULL LIST") |
       Select-Object worksheet_name,row_number,cells |
       Format-List

The output from step 6 is the basis for the cross-segment
Series/Size/Material/Trim constraint compiler.
```

### M013_STEPS.txt

_Source: `docs/history/M013_STEPS.txt`_

```text
M013 Fybroc Series Constraint Matrix
====================================

1. Extract and merge into the project root.

2. Apply SQL:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\sql\14_Create_Series_Field_Option_Metadata.sql

3. Run tests:

   python -m pytest -q

4. Refresh discovery:

   python -m scripts.discover_workbooks

5. Compile the matrix:

   python -m scripts.compile_fybroc_series_constraints

6. Review counts:

   Import-Csv .\exports\fybroc_series_constraint_candidates.csv |
       Group-Object field_code |
       Select-Object Count,Name |
       Sort-Object Name |
       Format-Table -AutoSize

7. Review issues:

   Import-Csv .\exports\fybroc_series_constraint_issues.csv |
       Format-Table severity,issue_code,message,source_reference -AutoSize

8. Load and publish into the current active publication:

   python -m scripts.load_and_publish_fybroc_series_constraints `
       --file .\exports\fybroc_series_constraint_candidates.csv `
       --publication-id 1

9. Test series projection:

   python -m scripts.test_fybroc_series_projection

Expected:
- 1x1.5x6 is valid for series 1530.
- 6x10x8 is not valid for series 1530.
- The returned sizes and materials come from SQL metadata.
```

### M014_STEPS.txt

_Source: `docs/history/M014_STEPS.txt`_

```text
M014 Unified Available Options Service
======================================

1. Extract and merge into the project root.

2. Run tests:

   python -m pytest -q

3. Run the live service test:

   python -m scripts.test_fybroc_available_options_service

Expected behavior:

SIZE:
- Uses ATTRIBUTE and SERIES filters.
- Returns the 16 valid sizes for Series 1530.
- 1x1.5x6 validates as true.
- 6x10x8 validates as false.

FLUSH:
- Uses SERIES and COMBINATION when a series relation exists.
- Returns only values compatible with the submitted Pump Options state.
- Workbook values such as External_Flush and External Flush*
  are matched through normalization.

MOTOR_FRAME:
- Uses SERIES and COMBINATION.
- Returns only frames compatible with the submitted Motor Assembly state.

This service is the core of the future endpoint:

POST /api/configuration/available-options
```

### M014_1_STEPS.txt

_Source: `docs/history/M014_1_STEPS.txt`_

```text
M014.1 Motor Frame Contextual Normalization
===========================================

1. Extract and merge into the project root.

2. Run tests:

   python -m pytest -q

3. Rerun:

   python -m scripts.test_fybroc_available_options_service

Expected Motor Frame behavior for:
   MOTOR_OPTION = No Motor
   MOTOR_ORIENTATION = Hor T
   Series = 1530

The result should no longer be empty. Returned display values remain
numeric Motor Assembly values such as 143, 145, 182, etc., while the
comparison uses contextual keys such as 143T and 145T.

T and TS frames remain separate.
```

### M014_2_STEPS.txt

_Source: `docs/history/M014_2_STEPS.txt`_

```text
M014.2 Motor Frame Stem Normalization
=====================================

1. Extract and merge into the project root.

2. Run tests:

   python -m pytest -q

3. Rerun:

   python -m scripts.test_fybroc_available_options_service

Expected Motor Frame result:
- count = 12
- values include:
  143, 145, 182, 184, 213, 215,
  254, 256, 284, 286, 324, 326

Source counts should remain:
- SERIES = 12
- COMBINATION = 18

The intersection should now correctly return the 12 frames allowed for Series 1530.
```

### M015_STEPS.txt

_Source: `docs/history/M015_STEPS.txt`_

```text
M015 Allowable Configuration Navigation
=======================================

1. Extract and merge into the project root.

2. Run tests:

   python -m pytest -q

3. Run the live navigator:

   python -m scripts.test_fybroc_allowable_navigation

Expected:

- Start field is SERIES.
- Series options come from active metadata.
- Selecting the issued 1530 token returns SIZE.
- SIZE returns 16 allowable values.
- 1x1.5x6 is present.
- 6x10x8 is absent.
- Selecting the issued 1x1.5x6 token returns PUMP_MATERIAL.
- The client submission model is:
      state_token + option_token
- Arbitrary engineering values accepted = false.

Before exposing this through FastAPI, set a strong secret:

   $env:CONFIGURATION_TOKEN_SECRET =
       "replace-with-at-least-32-random-characters"
```

### M016_STEPS.txt

_Source: `docs/history/M016_STEPS.txt`_

```text
M016 Complete Allowable Configuration Session
==============================================

1. Extract and merge into the project root.

2. Run tests:

   python -m pytest -q

Expected:
- Existing tests remain green.
- New sorted-state regression test passes.
- Incomplete state cannot generate identifiers.

3. Run the complete live session:

   python -m scripts.test_fybroc_complete_configuration_session

The script:
- starts with server-issued Series options
- selects only options returned for the current signed state
- advances through every configured Fybroc field
- finalizes only after the state is complete
- resolves all 10 identifier segments from SQL metadata
- returns Part Number, SKU, signature, segment trace, and navigation trace

Expected top-level output:
- complete = true
- selection_count = 39
- navigation_steps = 39
- part_number begins with F1530-
- sku begins with F1530-V1-
- validation_messages = []
- arbitrary_engineering_values_accepted = false
- identifier_input = completed signed state only

A development token secret is used when the environment variable is
missing. Before API deployment set:

   $env:CONFIGURATION_TOKEN_SECRET = `
       "replace-with-a-secure-random-secret-of-at-least-32-characters"
```

### M016_1_STEPS.txt

_Source: `docs/history/M016_1_STEPS.txt`_

```text
M016.1 Fybroc Vocabulary Reconciliation
=======================================

1. Extract and merge into the project root.

2. In this file:

   config\constraint_profiles\fybroc_series_field_options.json

   ensure field_code_map contains:

       "F_NamePlate": "NAMEPLATE_STANDARD",
       "F_NamePlate2": "NAMEPLATE"

   The package includes a PowerShell-safe patch script below if the
   first entry is not already present.

3. Apply the Nameplate mapping automatically:

   @'
   import json
   from pathlib import Path

   path = Path(
       "config/constraint_profiles/"
       "fybroc_series_field_options.json"
   )
   data = json.loads(path.read_text(encoding="utf-8"))
   mapping = data.setdefault("field_code_map", {})
   mapping["F_NamePlate"] = "NAMEPLATE_STANDARD"
   mapping["F_NamePlate2"] = "NAMEPLATE"
   path.write_text(
       json.dumps(data, indent=2),
       encoding="utf-8",
   )
   print(path)
   '@ | python

4. Recompile the corrected series matrix:

   python -m scripts.compile_fybroc_series_constraints

5. Republish it into the active publication:

   python -m scripts.load_and_publish_fybroc_series_constraints `
       --file .\exports\fybroc_series_constraint_candidates.csv `
       --publication-id 1

6. Run all tests:

   python -m pytest -q

7. Verify every Series 1530 vocabulary intersection:

   python -m scripts.test_fybroc_vocabulary_intersections

Expected:

   "zero_intersection_fields": []

8. Run the full closed session again:

   python -m scripts.test_fybroc_complete_configuration_session

The runtime revision will now include:

   publication:1;series-batch:<latest>;combination-batch:2

Expected final behavior:

- complete = true
- selection_count = 39
- navigation_steps = 39
- Part Number and SKU are generated
- arbitrary_engineering_values_accepted = false
- identifier_input = completed signed state only
```

### M017_STEPS.txt

_Source: `docs/history/M017_STEPS.txt`_

```text
M017 Constraint Dependency Closure
==================================

1. Extract and merge into the project root.

2. Create SQL metadata:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\sql\15_Create_Field_Option_Dependency_Metadata.sql

3. Patch runtime profiles and local integration points:

   python -m scripts.patch_m017_runtime_profiles
   python -m scripts.patch_m017_navigation_context
   python -m scripts.patch_m017_strict_session_test

4. Compile authoritative dependencies:

   python -m scripts.compile_fybroc_dependencies

Review issues:

   Import-Csv .\exports\fybroc_dependency_issues.csv |
       Format-Table severity,issue_code,message,source_reference -AutoSize

There must be no Error rows before publication. Warning rows record
source descriptions that could not be linked and are not published as
allowable options.

5. Publish dependencies:

   python -m scripts.load_and_publish_fybroc_dependencies `
       --file .\exports\fybroc_dependency_candidates.csv `
       --publication-id 1

6. Run tests:

   python -m pytest -q

7. Verify field coverage:

   python -m scripts.test_fybroc_dependency_coverage

Expected:

   field_count = 41
   coverage_complete = true
   unresolved_fields = []

8. Verify live dependency projection:

   python -m scripts.test_fybroc_dependency_projection

Expected:

- Trim values are limited to Series 1530 / Size 1x1.5x6.
- No Motor returns only No Modification.

9. Run the full closed session:

   python -m scripts.test_fybroc_complete_configuration_session

Expected changes:

- selection_count = 41
- navigation_steps = 41
- Impeller Trim is selected from its Size-specific trim set
- No Motor returns No Modification for all three modification slots
- MOTOR_MODIFICATIONS segment value = XXX
- runtime revision contains dependency-batch:<latest>
- silent test fallback is disabled
- arbitrary_engineering_values_accepted = false
```

### M017_1_STEPS.txt

_Source: `docs/history/M017_1_STEPS.txt`_

```text
M017.1 Complete Deterministic Scenario
======================================

1. Extract and merge into the project root.

2. Verify the scenario profile:

   python -m scripts.verify_fybroc_session_test_preferences

Expected:

   navigation_field_count = 41
   preference_count = 41
   missing_preferences = []
   extra_preferences = []
   incomplete_preferences = []
   complete = true

3. Run tests:

   python -m pytest -q

4. Run the full session:

   python -m scripts.test_fybroc_complete_configuration_session

Expected:

- complete = true
- selection_count = 41
- navigation_steps = 41
- No Motor is selected
- all three Motor Modification selections are No Modification
- MOTOR_MODIFICATIONS segment value = XXX
- no silent fallback occurs
```

### M017-compiler-validation.json

_Source: `docs/validation/M017-compiler-validation.json`_

```json
{
  "validated_against": [
    "Fybroc Attributes and Constraints.xlsx",
    "Fybroc Nomenclature_V5.xlsm",
    "Price Estimator-Fybroc.xlsm"
  ],
  "dependency_candidate_count": 13178,
  "series_size_trim_relation_count": 4693,
  "motor_context_modification_relation_count": 8485,
  "issue_count": 0,
  "error_count": 0,
  "warning_count": 0,
  "verified_scenario": {
    "series": "1530",
    "size": "1x1.5x6",
    "impeller_trim_count": 19,
    "impeller_trims": [
      "4.000",
      "4.125",
      "4.250",
      "4.375",
      "4.500",
      "4.625",
      "4.750",
      "4.875",
      "5.000",
      "5.125",
      "5.250",
      "5.375",
      "5.500",
      "5.625",
      "5.750",
      "5.875",
      "6.000",
      "6.125",
      "6.250"
    ],
    "no_motor_allowable_modifications": [
      "No Modification"
    ]
  }
}
```

### M018_STEPS.txt

_Source: `docs/history/M018_STEPS.txt`_

```text
M018 Identifier Persistence and Reuse
=====================================

1. Extract and merge into the project root.

2. Create the registry tables, view, and persistence procedure:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\sql\16_Create_Configured_Product_Registry.sql

3. Run tests:

   python -m pytest -q

4. Run create-and-reuse verification:

   python -m scripts.test_fybroc_persistence_reuse

Expected:

- same_registry_id = true
- second_call_was_created = false
- registry_count = 1
- selection_count = 41
- segment_count = 10
- reuse_verified = true

The first call may show was_created = true on the first run and false on later
runs because the configured product is intentionally reused.

5. Run concurrent reuse verification:

   python -m scripts.test_fybroc_persistence_concurrency

Expected:

- worker_count = 8
- unique_registry_ids = 1
- registry_count = 1
- selection_count = 41
- segment_count = 10
- concurrency_reuse_verified = true

6. Inspect the registry:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -Q `
       "SELECT * FROM cfg.vw_ConfiguredProductRegistry ORDER BY ConfiguredProductRegistryId;"

Persistence remains behind the completed signed-state boundary. No direct
field/value persistence endpoint is introduced.
```

### M018_1_STEPS.txt

_Source: `docs/history/M018_1_STEPS.txt`_

```text
M018.1 – Fix sp_getapplock Compilation
======================================

The first M018 run created the tables but failed while compiling
cfg.usp_PersistConfiguredProduct.

Cause:
SQL Server EXEC parameters accept constants or variables, not a
CONCAT(...) function call directly.

1. Extract and merge this patch into the project root.

2. Rerun the corrected idempotent migration:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -b `
       -i .\sql\16_Create_Configured_Product_Registry.sql

3. Verify the procedure and view:

   sqlcmd -S localhost -d PumpConfiguratorDB -E -C -Q `
       "SELECT
            OBJECT_ID('cfg.usp_PersistConfiguredProduct') AS ProcedureId,
            OBJECT_ID('cfg.vw_ConfiguredProductRegistry') AS ViewId;"

Both values must be non-null.

4. Continue with:

   python -m pytest -q
   python -m scripts.test_fybroc_persistence_reuse
   python -m scripts.test_fybroc_persistence_concurrency
```

### M018_MANIFEST.txt

_Source: `docs/history/M018_MANIFEST.txt`_

```text
/mnt/data/M018_Identifier_Persistence_and_Reuse/M018_MANIFEST.txt
/mnt/data/M018_Identifier_Persistence_and_Reuse/M018_STEPS.txt
/mnt/data/M018_Identifier_Persistence_and_Reuse/docs/adr/ADR-0016-Database-Owned-Identifier-Reuse.md
/mnt/data/M018_Identifier_Persistence_and_Reuse/docs/engineering-journal/2026-08-M018.md
/mnt/data/M018_Identifier_Persistence_and_Reuse/docs/milestones/M018-Identifier-Persistence-and-Reuse.md
/mnt/data/M018_Identifier_Persistence_and_Reuse/docs/validation/M018-package-validation.txt
/mnt/data/M018_Identifier_Persistence_and_Reuse/scripts/test_fybroc_persistence_concurrency.py
/mnt/data/M018_Identifier_Persistence_and_Reuse/scripts/test_fybroc_persistence_reuse.py
/mnt/data/M018_Identifier_Persistence_and_Reuse/sql/16_Create_Configured_Product_Registry.sql
/mnt/data/M018_Identifier_Persistence_and_Reuse/src/configuration_engine/fybroc_persistence_runtime.py
/mnt/data/M018_Identifier_Persistence_and_Reuse/src/configuration_engine/persistence.py
/mnt/data/M018_Identifier_Persistence_and_Reuse/src/configuration_engine/persistent_session.py
/mnt/data/M018_Identifier_Persistence_and_Reuse/tests/test_persistence_payload.py
/mnt/data/M018_Identifier_Persistence_and_Reuse/tests/test_persistent_session.py
```

### M018-package-validation.txt

_Source: `docs/validation/M018-package-validation.txt`_

```text
M018 Package Validation
=======================

- Python files syntax-checked: 7
- New M018 isolated unit tests: 3 passed
- Reconstructed milestone test suite after M017 profile patches: 36 passed
- Live SQL persistence and concurrency tests require the user's local SQL Server.
```

### M019_STEPS.txt

_Source: `docs/history/M019_STEPS.txt`_

```text
M019 Closed FastAPI Configuration Service
=========================================

1. Extract and merge into the project root.

2. Install API dependencies:

   python -m pip install -r .\requirements-m019.txt

3. Set a secure local token secret for this PowerShell session:

   $env:CONFIGURATION_TOKEN_SECRET = `
       "replace-with-a-secure-random-secret-of-at-least-32-characters"

4. Run all tests:

   python -m pytest -q

5. Verify the OpenAPI request contract:

   python -m scripts.verify_m019_api_contract

Expected configuration operations:

   /api/v1/families/{family_code}/configurations/start
   /api/v1/families/{family_code}/configurations/advance
   /api/v1/families/{family_code}/configurations/finalize

Expected request fields:

   Start:    []
   Advance:  [optionToken, stateToken]
   Finalize: [stateToken]

6. Run the real database-backed API smoke workflow:

   python -m scripts.test_closed_fastapi_service

Expected:

   navigation_steps = 41
   selection_count = 41
   segment_count = 10
   same_registry_id = true
   second_call_was_created = false
   arbitrary_engineering_values_accepted = false
   closed_api_verified = true

7. Start the local API:

   python -m uvicorn src.api.app:app `
       --host 127.0.0.1 `
       --port 8000

8. Open the interactive API documentation locally:

   http://127.0.0.1:8000/docs

9. Health checks:

   Invoke-RestMethod `
       http://127.0.0.1:8000/health/live

   Invoke-RestMethod `
       http://127.0.0.1:8000/health/ready

10. Start a Fybroc configuration:

   Invoke-RestMethod `
       -Method Post `
       -Uri (
           "http://127.0.0.1:8000/" +
           "api/v1/families/FYBROC/" +
           "configurations/start"
       ) `
       -ContentType "application/json" `
       -Body "{}"

Security notes:

- Bind to 127.0.0.1 for the current local Phase 1 service.
- Do not commit the real CONFIGURATION_TOKEN_SECRET.
- The state token is an integrity control, not client authentication.
- Network authentication and remote deployment are separate work.
```

### M019_1_STEPS.txt

_Source: `docs/history/M019_1_STEPS.txt`_

```text
M019.1 – Fix API Router Import Collision
========================================

Cause
-----

The project already contains this package:

    src\api\routes\__init__.py

That package shadows the M019 module:

    src\api\routes.py

Python therefore resolves:

    from src.api.routes import router

to the existing routes package rather than the new FastAPI router
module.

Resolution
----------

The router module is now named:

    src\api\http_routes.py

and app.py imports:

    from src.api.http_routes import router

Apply
-----

1. Extract and merge this patch into the project root.

2. Confirm the new file exists:

   Test-Path .\src\api\http_routes.py

Expected:

   True

3. Verify the import without starting the server:

   python -c "from src.api.app import app; print(app.title)"

Expected:

   Pump Configurator API

4. Start the local API:

   python -m uvicorn src.api.app:app `
       --host 127.0.0.1 `
       --port 8000

5. Open:

   http://127.0.0.1:8000/docs

The existing src\api\routes package is left unchanged.
```

### M019_MANIFEST.txt

_Source: `docs/history/M019_MANIFEST.txt`_

```text
M019 Closed FastAPI Configuration Service
=========================================

src/api/__init__.py
src/api/app.py
src/api/dependencies.py
src/api/errors.py
src/api/models.py
src/api/presenters.py
src/api/routes.py
src/api/runtime_registry.py
src/api/settings.py

tests/test_api_settings.py
tests/test_closed_api_contract.py

scripts/test_closed_fastapi_service.py
scripts/verify_m019_api_contract.py

requirements-m019.txt
config/api.env.example

docs/api/M019-Closed-API-Contract.md
docs/milestones/M019-Closed-FastAPI-Configuration-Service.md
docs/adr/ADR-0017-Closed-HTTP-Configuration-Boundary.md
docs/history/ENGINEERING_JOURNAL.md

M019_STEPS.txt
M019_MANIFEST.txt
```

### M019-package-validation.json

_Source: `docs/validation/M019-package-validation.json`_

```json
{
  "package": "M019 Closed FastAPI Configuration Service",
  "date": "2026-08-04",
  "syntax_validation": "passed",
  "isolated_api_contract_tests": {
    "passed": 8,
    "failed": 0
  },
  "configuration_operations": [
    "start",
    "advance",
    "finalize"
  ],
  "request_contract": {
    "start": [],
    "advance": [
      "stateToken",
      "optionToken"
    ],
    "finalize": [
      "stateToken"
    ]
  },
  "arbitrary_engineering_field_value_payload": false,
  "finalize_requires_completed_signed_state": true,
  "persistence_boundary": "PersistentAllowableConfigurationSession"
}
```


## M022 shared pricing platform

### README_M0223.txt

_Source: `docs/history/README_M0223.txt`_

```text
M022.3 — Generic Multi-Condition Pricing Metadata

Copy the package contents into the Combine_partnumbering project root.
The scripts/ and sql/ paths are already project-relative.

Run:

python .\scripts\apply_m0223_generic_pricing_patch.py

python -m py_compile .\src\compiler\pricing_metadata_compiler.py
python -m py_compile .\src\pricing_engine\publisher.py

python .\scripts\compile_fybroc_base_pump_pricing.py

Expected:
Candidates : 436
Issues     : 0

Inspect the new condition payload:

python -c "import json,pprint; d=json.load(open(r'exports\fybroc_base_pump_pricing.json',encoding='utf-8')); print('COUNT:',len(d['candidates'])); pprint.pp(d['candidates'][0]['conditions'])"

Deploy the additive staging column, then redeploy the patched procedure:

sqlcmd -S localhost -d PumpConfiguratorDB -E -C -I -b -i .\sql\20_Add_Generic_Pricing_Conditions.sql
sqlcmd -S localhost -d PumpConfiguratorDB -E -C -I -b -i .\sql\17_Create_Pricing_Publication.sql

Run the new tests:

python -m pytest .\tests\test_m022_generic_pricing_conditions.py -q

Expected: 3 passed

Then full regression:

python -m pytest -q

The suite count will be greater than 66 because M022 adds three tests. All tests must pass.

Finally prove the frozen M021 V2 publication is unchanged:

sqlcmd -S localhost -d PumpConfiguratorDB -E -C -I -b -i .\sql\19_Verify_M021_Pricing_Publication.sql

Expected:
PriceBookVersionId 4
FYBROC-BASE-20260807-V2
436 rules
872 conditions
421 found
15 call_for_price
PASSED

IMPORTANT: Do not run the pricing publisher yet. M022.3 changes capability only; it does not create V3.
```

### README_M0224A.txt

_Source: `docs/history/README_M0224A.txt`_

```text
M022.4A — Fybroc SEAL Pricing Compiler

This package adds only new compiler/profile/test files. It does NOT publish SQL pricing metadata and does NOT change the active V2 price book.

Files:
  config\pricing_profiles\fybroc_seal.json
  src\compiler\fybroc_seal_pricing_compiler.py
  scripts\compile_fybroc_seal_pricing.py
  tests\test_m022_fybroc_seal_pricing.py

The compiler:
- uses the existing BASE_PUMP compilation to limit pricing to series/size pairs already represented in the current pricing source;
- uses Price Estimator-Fybroc Table4 to convert SIZE to pricing Group 1/2/3;
- uses the Nomenclature Seal Assembly sheet to obtain canonical runtime seal combinations;
- maps canonical runtime seal vocabulary to legacy Table79/Table137 pricing keys through config/pricing_profiles/fybroc_seal.json;
- emits five generic conditions per SEAL rule:
    SIZE
    SEAL_OPTION
    SEAL_TYPE
    SEAL_MATERIALS
    SEAL_ELASTOMERS
- preserves numeric prices and C/F as call_for_price;
- does not include Customer Supplied / No Seal variants yet;
- does not publish a new price-book version.

Run from the project root with .venv active:

python -m py_compile `
    .\src\compiler\fybroc_seal_pricing_compiler.py

python -m py_compile `
    .\scripts\compile_fybroc_seal_pricing.py

python .\scripts\compile_fybroc_seal_pricing.py

Then inspect:

python -c "import json,pprint; d=json.load(open(r'exports\fybroc_seal_pricing.json',encoding='utf-8')); print('COUNT:',len(d['candidates']),'ISSUES:',d['issue_count']); pprint.pp(d['candidates'][0])"

Run focused tests:

python -m pytest `
    .\tests\test_m022_fybroc_seal_pricing.py `
    -q

Then full regression:

python -m pytest -q

Do NOT run the pricing publisher after this step. We will first review:
- candidate count;
- issue count;
- found/call_for_price counts;
- per-series counts;
- focused 1530 proof cases;
- full regression.

Note on vocabulary:
The profile contains explicit source/runtime elastomer equivalences:
  Viton (Standard) -> FKM*
  EPR              -> EPR
  Teflon           -> PTFE

These equivalences are declarative profile metadata, not hardcoded resolver logic.
```

### README_M0224B.txt

_Source: `docs/history/README_M0224B.txt`_

```text
M022.4B — Complete Fybroc SEAL Component Compiler

This patch extends M022.4A to include the four non-mechanical
SEAL_OPTION states already proven by the runtime equivalence metadata.

Confirmed runtime equivalences:
  Installed_by_Fybroc
      -> Customer Supplied

  Supplied_by_Fybroc
      -> Mechanical Seal Included*

  NoSeal_Single_Seal_Gland
      -> No Seal (Single Seal Gland by Fyboc)

  NoSeal_Double_Seal_Gland
      -> No Seal (Double Seal Gland by Fyboc)

  NoSeal_NoSealGland
      -> No Seal (No Seal Gland)

Legacy D81 component behavior:
  Customer Supplied
      -> Table79 "Supplied by others; Installed by Fybroc"
      -> C/F

  Each no-seal runtime variant
      -> Table79 "No Seal"
      -> 0 for the SEAL component

The three no-seal options remain distinct runtime conditions.
Only their SEAL-component list price collapses to the single legacy
"No Seal" D81 price row. Any gland-specific cost discovered in another
legacy component remains a separate future component compiler concern.

Expected compiler baseline:
  Candidates       2448
  Issues           0
  Found            2140
  Call for price   308

Expected option counts:
  Mechanical Seal Included*                 2160
  Customer Supplied                           72
  No Seal (Single Seal Gland by Fyboc)        72
  No Seal (Double Seal Gland by Fyboc)        72
  No Seal (No Seal Gland)                     72

Expected series counts:
  1500            646
  1530 (ANSI)     544
  1550            442
  1600            204
  1630            204
  1650            204
  3000            204

This patch also includes a safe alias repair script because the current
runtime equivalence profile contains the legacy text:
  No Seal (No SealGland)

while the current Nomenclature workbook contains:
  No Seal (No Seal Gland)

The repair preserves the old alias and adds the current workbook value.

Run from project root:

python .\scripts\fix_fybroc_no_seal_alias.py

python -m py_compile `
    .\src\compiler\fybroc_seal_pricing_compiler.py

python -m py_compile `
    .\scripts\compile_fybroc_seal_pricing.py

python .\scripts\compile_fybroc_seal_pricing.py

python -m pytest `
    .\tests\test_m022_fybroc_seal_pricing.py `
    -q

Expected focused tests:
  9 passed

Then:
  python -m pytest -q

Expected if no other tests were added:
  78 passed

DO NOT publish a new price-book version yet.
Review the compile/test results first.
```

### README_M0225.txt

_Source: `docs/history/README_M0225.txt`_

```text
M022.5 — Combined BASE_PUMP + SEAL Versioned Publication

This package does not modify the shared publisher. It reuses:
  src.pricing_engine.publisher.publish_compiled_pricing

New artifacts:
  src\pricing_engine\compilation_merge.py
  scripts\build_fybroc_combined_pricing.py
  scripts\publish_fybroc_combined_pricing.py
  tests\test_m022_combined_pricing.py
  sql\21_Verify_M022_Combined_Pricing_Publication.sql

Expected combined compilation:
  BASE_PUMP rules      436
  SEAL rules          2448
  TOTAL rules         2884

  BASE_PUMP conditions  872
  SEAL conditions     12240
  TOTAL conditions    13112

  Found               2561
  Call for price       323

Recommended version:
  FYBROC-CONFIG-20260807-V3

Recommended effective date:
  2026-08-07

Run before publication:

python -m py_compile `
    .\src\pricing_engine\compilation_merge.py

python -m py_compile `
    .\scripts\build_fybroc_combined_pricing.py

python -m py_compile `
    .\scripts\publish_fybroc_combined_pricing.py

python .\scripts\build_fybroc_combined_pricing.py

python -m pytest `
    .\tests\test_m022_combined_pricing.py `
    -q

Expected focused tests:
  4 passed

Then:
  python -m pytest -q

Expected if no other tests were added:
  82 passed

ONLY AFTER those gates pass, publish:

python .\scripts\publish_fybroc_combined_pricing.py `
    --version-code FYBROC-CONFIG-20260807-V3 `
    --effective-from 2026-08-07

Expected publication:
  Staged                2884
  Published Rules       2884
  Published Conditions  13112
  Found                 2561
  Call For Price         323

Then reconcile:

sqlcmd `
    -S localhost `
    -d PumpConfiguratorDB `
    -E `
    -C `
    -I `
    -b `
    -i .\sql\21_Verify_M022_Combined_Pricing_Publication.sql

Do not change the API meaning of `price` during M022.5.
M022.6 will add component-aware and aggregate pricing semantics.
```

### README_M0226.txt

_Source: `docs/history/README_M0226.txt`_

```text
M022.6 — Component-aware + Aggregate Pricing Runtime

Purpose
-------
V3 contains BASE_PUMP + SEAL rules. The API must now resolve both
components without silently changing the meaning of the M021 top-level
pricing fields.

Backward compatibility
----------------------
The existing top-level `price` / legacy pricing metadata remains a
projection of BASE_PUMP during M022.6.

A new nested `pricing` object exposes the configured list-price result:

  pricing.totalAmount
  pricing.knownAmount
  pricing.status
  pricing.currencyCode
  pricing.priceBookCode
  pricing.priceBookVersionId
  pricing.versionCode
  pricing.components[]

This allows the Excel bridge to migrate explicitly in a later milestone.

Aggregation rules
-----------------
all components found:
  totalAmount = sum(component amounts)
  status = found

any call_for_price:
  totalAmount = 0
  knownAmount = sum(found components)
  status = call_for_price

any not_found:
  totalAmount = 0
  knownAmount = sum(found components)
  status = not_found

any error:
  totalAmount = 0
  status = error

mixed price-book/version metadata:
  totalAmount = 0
  status = error

Runtime component membership is metadata-driven from:
  config\pricing_runtime\fybroc.json

Current FYBROC components:
  BASE_PUMP
  SEAL

Apply
-----
Extract package into the project root with overwrite, then run:

python .\scripts\apply_m0226_component_pricing_patch.py

Syntax gate:

python -m py_compile `
    .\src\pricing_engine\aggregate.py

python -m py_compile `
    .\src\pricing_engine\runtime_profile.py

python -m py_compile `
    .\src\api\runtime_registry.py

python -m py_compile `
    .\src\api\models.py

python -m py_compile `
    .\src\api\presenters.py

Focused tests:

python -m pytest `
    .\tests\test_m022_aggregate_pricing.py `
    .\tests\test_m022_api_pricing_contract.py `
    -q

Expected:
  7 passed

Full regression:

python -m pytest -q

Expected if no other tests were added:
  89 passed

Important
---------
M022.6 does not change SQL pricing publication V3.
It does not change the identifier/persistence order.
It does not make pricing failure block part/SKU persistence.
It does not yet switch the Excel VBA bridge from the legacy top-level
price to pricing.totalAmount.

After the test gate passes, perform a live FastAPI finalize proof against
V3 before changing the Excel client.
```

### README_M02261.txt

_Source: `docs/history/README_M02261.txt`_

```text
M022.6.1 — Presenter backward-compatibility hotfix

The failure:
  AttributeError:
  'PricingResult' object has no attribute 'total_amount'

Cause:
  M022.6 made the presenter expect the new aggregate pricing shape,
  while the frozen M021 regression still passes the historical
  single-component PricingResult directly.

Fix:
  The presenter now supports both shapes:
    ConfigurationPricingResult -> aggregate + components
    PricingResult              -> one-component compatibility view

Run:

python .\scripts\apply_m02261_presenter_compat_hotfix.py

python -m py_compile `
    .\src\api\presenters.py

python -m pytest `
    .\tests\test_m021_pricing_regression.py::test_m021_finalize_presenter_includes_pricing `
    .\tests\test_m022_presenter_backward_compat.py `
    -q

Expected:
  3 passed

Then:

python -m pytest `
    .\tests\test_m022_aggregate_pricing.py `
    .\tests\test_m022_api_pricing_contract.py `
    -q

Expected:
  7 passed

Finally:

python -m pytest -q

Expected if no other tests were added:
  91 passed
```

### README_M0226_LIVE_PROOF.txt

_Source: `docs/history/README_M0226_LIVE_PROOF.txt`_

```text
M022.6 Live FastAPI V3 Pricing Proof

Prerequisite:
  API already running at http://127.0.0.1:8000
  Active price book:
    FYBROC-CONFIG-20260807-V3
    PriceBookVersionId 5

Copy this package into the Combine_partnumbering project root.

Run:

python .\scripts\prove_m0226_live_v3_pricing.py

The script:
- starts a FYBROC configuration session;
- uses server-issued allowable options and signed option tokens only;
- forces the pricing proof values:
    SERIES            1530 (ANSI)
    SIZE              1x1.5x6
    PUMP_MATERIAL     VR-1*
    SEAL_OPTION       Mechanical Seal Included*
    SEAL_TYPE         8B2 Single Outside*
    SEAL_MATERIALS    Carbon vs. Ceramic*
    SEAL_ELASTOMERS   FKM*
- uses the existing deterministic session test preferences for other
  fields when available, otherwise chooses the first server-issued
  allowable option;
- requires the session to complete with 41 selections;
- finalizes/persists the product;
- proves:
    top-level price = BASE_PUMP = 4854
    SEAL = 749
    pricing.totalAmount = 5603
    pricing.knownAmount = 5603
    aggregate status = found
    BASE_PUMP and SEAL both use PriceBookVersionId 5
    both use FYBROC-CONFIG-20260807-V3.

If a required proof option is not server-allowable in the selected
configuration context, the script stops and prints the options that
the server actually issued. It never submits a raw unissued selection.
```

### README_M0227.txt

_Source: `docs/history/README_M0227.txt`_

```text
M022.7 FYBROC EXCEL PRICING BRIDGE

Approved mapping:
  BASE_PUMP -> Price Check!Q80
  SEAL      -> Price Check!Q81

Safe order:
  1. Close the Fybroc API workbook in Excel.
  2. Merge this package into the project root.
  3. python .\scripts\apply_m0227_excel_pricing_patch.py
  4. python -m pytest .\tests\test_m0227_excel_pricing_bridge_source.py -q
  5. python .\scripts\install_m0227_fybroc_pricing_bridge.py
  6. python .\scripts\verify_m0227_fybroc_pricing_bridge.py
  7. python -m pytest -q

Do not run git add . yet. The working tree already contains uncommitted
M021/M022 pricing work and should be reviewed deliberately before commit.
```

### README_M0227_HOTFIX.txt

_Source: `docs/history/README_M0227_HOTFIX.txt`_

```text
M022.7 APPLY-PATCH HOTFIX

The first M022.7 patcher correctly stopped without writing because the reset
anchor appears twice in FybrocApiClient.bas: once in Start Configuration and
once in Clear API Result.

This corrected patcher expects exactly two reset occurrences and patches both.

Replace:
  scripts\apply_m0227_excel_pricing_patch.py

Then run:
  python .\scripts\apply_m0227_excel_pricing_patch.py
  python -m pytest .\tests\test_m0227_excel_pricing_bridge_source.py -q

Stop after those two commands and review the output before installing into
the Excel workbook.
```

### README_M0227_VERIFY.txt

_Source: `docs/history/README_M0227_VERIFY.txt`_

```text
M022.7 Read-Only Fybroc Pricing Bridge Verifier

This supplements the existing M020.4 verifier.

It checks:
- original M020 sheets/names
- M022.7 pricing named ranges
- Price Check!F5 API part-number override
- Price Check!D80 -> Q80 pricing override
- Price Check!D81 -> Q81 pricing override
- _API_Config!B20 preserved original F5 formula
- M022.7 VBA helper procedures
- BASE_PUMP -> Q80 VBA writeback
- SEAL -> Q81 VBA writeback
- Q80:Q81 stale-price clearing

The workbook is opened read-only with macros disabled.

Run:

python .\scripts\verify_m0227_fybroc_pricing_bridge.py

Expected ending:

READ-ONLY VERIFICATION PASSED
```


## M023 Dean source reconciliation, applicability and dependencies

### M023_1_STEPS.txt

_Source: `docs/history/M023_1_STEPS.txt`_

```text
M023.1 — DEAN SOURCE RECONCILIATION
==================================

1. Merge this patch into the project root:
   C:\Users\makorede\Downloads\Combine_partnumbering

2. From the activated virtual environment, run:

   python .\scripts\compile_dean_source_reconciliation.py

3. Run the focused tests:

   pytest -q .\tests\test_m023_dean_source_reconciliation.py

4. If the compiler reports zero errors, inspect:

   Import-Csv .\exports\m023_dean_field_reconciliation.csv |
       Group-Object classification |
       Select-Object Name, Count

   Import-Csv .\exports\m023_dean_model_reconciliation.csv |
       Group-Object classification |
       Select-Object Name, Count

   Import-Csv .\exports\m023_dean_reconciliation_issues.csv |
       Format-Table -AutoSize

5. Do NOT publish Dean runtime metadata yet.
   M023.1 is the reconciliation boundary.
   Next milestone: M023.2 Dean Applicability Compiler.
```

### M023_1_MANIFEST.json

_Source: `docs/history/M023_1_MANIFEST.json`_

```json
[
  {
    "path": "M023_1_STEPS.txt",
    "sha256": "dc4e566466002ce7ec28b769e5e8ea0f2bd4fc98e771ca8f3b804a4cb7a97aca",
    "bytes": 917
  },
  {
    "path": "config/reconciliation_profiles/dean.json",
    "sha256": "72f7f1d867cfbcf54609c4b51b804f17b1b378483bf09f3d4b77bfed65d5506e",
    "bytes": 1037
  },
  {
    "path": "docs/milestones/M023_1_DEAN_SOURCE_RECONCILIATION.md",
    "sha256": "5431b26c3661b3055e43f2da27f4b55293b5b246966cfc795b5c9f3aa07262e4",
    "bytes": 2385
  },
  {
    "path": "scripts/compile_dean_source_reconciliation.py",
    "sha256": "3c2ad8093bc2ddbb8cdd075a91f5662e9f59958a027df97c266eee1910741e39",
    "bytes": 2553
  },
  {
    "path": "src/compiler/configuration_source_reconciliation.py",
    "sha256": "2b0061d0c183f1a2ae415e2fb17eccc8ea205d7c983424772c6216f199f71cbd",
    "bytes": 30319
  },
  {
    "path": "tests/test_m023_dean_source_reconciliation.py",
    "sha256": "d3f4e7484d83b35d8aa19cdaf985815d6dcae3bbaaa6dcac543ff32a24a5c602",
    "bytes": 6358
  }
]
```

### M023_1_1_STEPS.txt

_Source: `docs/history/M023_1_1_STEPS.txt`_

```text
M023.1.1 — DEAN RECONCILIATION CORRECTION
=========================================

1. Extract this ZIP into the project root:
   C:\Users\makorede\Downloads\Combine_partnumbering

2. Allow the files to overwrite the M023.1 versions.

3. Run:

   python .\scripts\compile_dean_source_reconciliation.py

4. Then run:

   pytest -q .\tests\test_m023_dean_source_reconciliation.py

5. Show the model classifications:

   Import-Csv .\exports\m023_dean_model_reconciliation.csv |
       Group-Object classification |
       Select-Object Name, Count

6. Show remaining issues:

   Import-Csv .\exports\m023_dean_reconciliation_issues.csv |
       Format-Table -AutoSize

Expected behavior:
- zero reconciliation Errors
- sequence 53 shown as an expected gap, not an error
- PHP mappings reconciled by alias
- A415/A416 PH3170 Logic rows reconciled to authoritative PH2170
- RA3246 authoritative values remain A799 / A800
- RA3146 A770-A774 become supplemental-ready model references
- Deanline MDL1-* remains review-only

Do not publish Dean runtime metadata yet. The next milestone is M023.2 — Dean Applicability Compiler.
```

### M023_1_1_MANIFEST.json

_Source: `docs/history/M023_1_1_MANIFEST.json`_

```json
[
  {
    "path": "M023_1_1_STEPS.txt",
    "sha256": "34c2181c8cda0d87f09f5b0a6bd5423105a6bced45363623c6e53850fc409874",
    "bytes": 1125
  },
  {
    "path": "config/reconciliation_profiles/dean.json",
    "sha256": "70530d39fd93dddd01d32471a891814816ca26e3a42ee124f5847df7e3fc3f8a",
    "bytes": 3330
  },
  {
    "path": "docs/milestones/M023_1_1_DEAN_RECONCILIATION_CORRECTION.md",
    "sha256": "a7c76827057b72137144c5fbcd1229e79ec72ed3559696e81440e91fca7f279c",
    "bytes": 2765
  },
  {
    "path": "scripts/compile_dean_source_reconciliation.py",
    "sha256": "b0a1be2c6b4e9927c7bb107049382e2500f050a57ce4846dfbb79806c61eef69",
    "bytes": 2822
  },
  {
    "path": "src/compiler/configuration_source_reconciliation.py",
    "sha256": "a6dfd6af7a2d128c3895a5842bc434de301775a75d1840ccc998adfa69a90608",
    "bytes": 38546
  },
  {
    "path": "tests/test_m023_dean_source_reconciliation.py",
    "sha256": "f6a4d94deb8a2fd93017c3c67e9fab9823c909359b8e7dcf1b266d4f922f61fe",
    "bytes": 11407
  }
]
```

### M023_2_STEPS.txt

_Source: `docs/history/M023_2_STEPS.txt`_

```text
M023.2 — DEAN APPLICABILITY COMPILER
====================================

Prerequisite:
M023.1.1 must have completed with:
  Errors: 0

Merge this ZIP into:
  C:\Users\makorede\Downloads\Combine_partnumbering

Run:
  python .\scripts\compile_dean_applicability.py

Then:
  pytest -q .\tests\test_m023_dean_applicability.py

Then show compact results:

  Get-Content .\exports\m023_dean_applicability_summary.json

  Import-Csv .\exports\m023_dean_applicability_marker_summary.csv |
      Format-Table -AutoSize

  Import-Csv .\exports\m023_dean_applicability_issues.csv |
      Where-Object { $_.severity -ne "Info" } |
      Format-Table -Wrap -AutoSize

  Import-Csv .\exports\m023_dean_applicability_review.csv |
      Group-Object review_type |
      Select-Object Name, Count

Notes:
- This compiler does NOT reopen Dean Data Sheet Rev 2.xlsm.
- It reads PumpConfiguration_Logic.xlsm once.
- STD and X are runtime-ready applicability markers.
- O and unknown markers remain blocked for review.
- Deanline MDL1-* models remain blocked.
```

### M023_2_MANIFEST.json

_Source: `docs/history/M023_2_MANIFEST.json`_

```json
[
  {
    "path": "M023_2_STEPS.txt",
    "sha256": "4ad8e0d50cafa53a7358e11436c60e07d71c3641ca19c71aa989ad1f4e8576a9",
    "bytes": 1043
  },
  {
    "path": "config/applicability_profiles/dean.json",
    "sha256": "9df237879a5c8276aaff831a1399dfe977a930d67059456f6e3cc94a0cba1291",
    "bytes": 1301
  },
  {
    "path": "docs/milestones/M023_2_DEAN_APPLICABILITY.md",
    "sha256": "e55ad61310ae7dc2ce30f39f1565cbdcb44dd11d87f44e8b83b169ad1e08cc3d",
    "bytes": 2022
  },
  {
    "path": "scripts/compile_dean_applicability.py",
    "sha256": "46abb29ed19331e8421a6496a8c076dc03c54bd9466e7cc165464b17653de9d7",
    "bytes": 2627
  },
  {
    "path": "src/compiler/model_option_applicability_compiler.py",
    "sha256": "7928f5effcce1192434b113f0aadf2198e72e902a00d00d2ff1e1f674a65d687",
    "bytes": 23790
  },
  {
    "path": "tests/test_m023_dean_applicability.py",
    "sha256": "2a90e7cee71eb72f1c11d8713ae1bd2e383211e69cbc2928436c896cc7098dbe",
    "bytes": 8573
  }
]
```

### M023_2_1_STEPS.txt

_Source: `docs/history/M023_2_1_STEPS.txt`_

```text
M023.2.1 — DEAN APPLICABILITY CORRECTION
========================================

This correction fixes two issues found by the real Dean run:

1. Performance:
   PumpConfiguration_Logic is loaded normally (read_only=False) for fast
   random cell access.

2. Reconciled Logic model keys:
   M023.1 can reconcile a Pump Options key such as PH3170|... to the
   authoritative Rev2 key PH2170|...
   M023.2 now indexes BOTH keys, so those original Pump Options rows resolve
   correctly without changing the authoritative D-number identity.

It also fixes the M023.2 unit-test fixture, which had applicability values on
row 4 but accidentally omitted A4/B4/C4.

Run after merging:
  python .\scripts\compile_dean_applicability.py

Then:
  pytest -q .\tests\test_m023_dean_applicability.py

Then show:
  Get-Content .\exports\m023_dean_applicability_summary.json

  Import-Csv .\exports\m023_dean_applicability_issues.csv |
      Where-Object { $_.severity -ne "Info" } |
      Format-Table -Wrap -AutoSize

  Import-Csv .\exports\m023_dean_applicability_review.csv |
      Group-Object review_type |
      Select-Object Name, Count
```

### M023_2_1_MANIFEST.json

_Source: `docs/history/M023_2_1_MANIFEST.json`_

```json
[
  {
    "path": "src/compiler/model_option_applicability_compiler.py",
    "sha256": "7425c869e621646dc52386503514a02f173b3f1efcf256f6f6f0fe3150f5ee64",
    "bytes": 24766
  },
  {
    "path": "tests/test_m023_dean_applicability.py",
    "sha256": "14be8af351849e6bd14feba95cd5e2f558300c68cc2a982fdeee1033e3c8d9c8",
    "bytes": 10997
  },
  {
    "path": "M023_2_1_STEPS.txt",
    "sha256": "ffc51a52ebe03947421a413796934a27d462eb3748527e80a691181f63d692df",
    "bytes": 1133
  },
  {
    "path": "M023_2_1_TEST_RESULT.txt",
    "sha256": "b54e85311b91f52ae866c2b23db2a309322d5e9ffc1ddd5a48b3c28a98a62def",
    "bytes": 1259
  }
]
```

### M023_2_1_TEST_RESULT.txt

_Source: `docs/history/M023_2_1_TEST_RESULT.txt`_

```text
.....                                                                    [100%]
5 passed in 0.17s
Spreadsheet runtime warmup failed during python startup
Traceback (most recent call last):
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/patches/warm_spreadsheet_runtime_on_startup.py", line 26, in warm_spreadsheet_runtime_on_startup
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/spreadsheet_warmup.py", line 785, in warm_spreadsheet_runtime
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/spreadsheet_warmup.py", line 720, in _warm_feature_flows
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/spreadsheet_warmup.py", line 704, in _warm_collaboration_flows
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/generated/interface/models.py", line 32317, in hydrate_crdt_from_proto
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/rpc/remote.py", line 749, in __call__
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/rpc/client.py", line 150, in call
artifact_tool.rpc.client.RemoteError: hydrateCrdtFromProto requires an empty collaborative document.
```

### M023_3_STEPS.txt

_Source: `docs/history/M023_3_STEPS.txt`_

```text
M023.3 — DEAN DEPENDENCY COMPILER
=================================

Prerequisites:
  M023.1 errors = 0
  M023.2 publication gate = PASS

Merge into:
  C:\Users\makorede\Downloads\Combine_partnumbering

Run:
  python .\scripts\compile_dean_dependencies.py

Then:
  pytest -q .\tests\test_m023_dean_dependencies.py

Then show:

  Get-Content .\exports\m023_dean_dependency_summary.json

  Import-Csv .\exports\m023_dean_dependency_issues.csv |
      Format-Table -Wrap -AutoSize

  Import-Csv .\exports\m023_dean_dependency_review.csv |
      Group-Object review_type |
      Select-Object Name, Count

This compiler reads ZERO Excel workbooks.
```

### M023_3_MANIFEST.json

_Source: `docs/history/M023_3_MANIFEST.json`_

```json
[
  {
    "path": "M023_3_STEPS.txt",
    "sha256": "41b3b2931d2d35884ea5a71c5eb9c6f5c767db3eb83b90110f825033802eaf59",
    "bytes": 646
  },
  {
    "path": "config/dependency_profiles/dean.json",
    "sha256": "cc9c1954ff3ea92fac27fbcfb4ce80502f93c5823dfa10defb528be2cf373bd6",
    "bytes": 594
  },
  {
    "path": "docs/milestones/M023_3_DEAN_DEPENDENCIES.md",
    "sha256": "978f34ff33d095a207fc2300fecc7e4667bac470146708bd9e56cd6c08a74506",
    "bytes": 1407
  },
  {
    "path": "scripts/compile_dean_dependencies.py",
    "sha256": "ff3a44d6281afc0ecfe41ed12244ba7c5c666ac2e71fc5c2d870656996813c22",
    "bytes": 1892
  },
  {
    "path": "src/compiler/dependency_tuple_compiler.py",
    "sha256": "dadd45e243d5625a1df90011320a6231a466c452494257fd9af42f8250cccb66",
    "bytes": 16201
  },
  {
    "path": "tests/test_m023_dean_dependencies.py",
    "sha256": "8cbd62e8712981f1f73fb39bc675ea90bb58d574c5af5fcd4a0e7f8f9ebc32b3",
    "bytes": 10172
  },
  {
    "path": "M023_3_TEST_RESULT.txt",
    "sha256": "b2a5fb356d26e148eed79679c8487ec658def237f2c79c1f1ab657d870d53d7b",
    "bytes": 1250
  }
]
```

### M023_3_TEST_RESULT.txt

_Source: `docs/history/M023_3_TEST_RESULT.txt`_

```text
....                                                                     [100%]
4 passed in 0.04s
Spreadsheet runtime warmup failed during python startup
Traceback (most recent call last):
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/patches/warm_spreadsheet_runtime_on_startup.py", line 26, in warm_spreadsheet_runtime_on_startup
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/spreadsheet_warmup.py", line 785, in warm_spreadsheet_runtime
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/spreadsheet_warmup.py", line 720, in _warm_feature_flows
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/spreadsheet_warmup.py", line 704, in _warm_collaboration_flows
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/generated/interface/models.py", line 32317, in hydrate_crdt_from_proto
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/rpc/remote.py", line 749, in __call__
  File "/tmp/tmp.L2TH2Y5coc/artifact_tool_v2-2.8.22/artifact_tool/rpc/client.py", line 150, in call
artifact_tool.rpc.client.RemoteError: hydrateCrdtFromProto requires an empty collaborative document.
```


## Early status snapshots (superseded by docs/progress/MilestoneRegister.md)

### Dashboard.md

_Source: `docs/progress/Dashboard.md`_

### Platform Progress Dashboard

| Area | Status |
|---|---|
| Database Foundation | Complete |
| Workbook Discovery | Complete |
| Configuration Model | Complete |
| Option Source Profiling | Complete |
| Fybroc Option Catalog | Complete |
| Identifier Architecture | Complete |
| Fybroc Segment Combinations | Complete |
| SQL Staging Validation | Complete |
| Runtime Configuration Engine | Complete for initial Fybroc slice |
| Documentation Framework | In Progress |
| Attribute Metadata Platform | In Progress |
| Resolver Registry | Planned in M009 |
| Constraint Projection | Planned for M010 |
| BOM Engine | Planned |
| Pricing Engine | Planned |
| FastAPI | Planned |
| Excel Integration | Planned |
| Web UI | Planned |

Current tests: **16 passed**.

### TestingSummary.md

_Source: `docs/testing/TestingSummary.md`_

### Testing Summary

Current result:

```text
16 passed
1 warning
```

Known warning: one test uses deprecated `openpyxl.create_named_range` behavior.

### v0.2.0.md

_Source: `docs/releases/v0.2.0.md`_

### Release Notes – v0.2.0

#### M009 Additions

- Metadata publication model
- Fybroc attribute compiler
- Attribute staging and publication
- SQL attribute resolver
- Generic resolver registry
- Platform status command
- Documentation framework
