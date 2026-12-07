# Architecture notes

Short architecture, module and staging notes written with the M009 documentation framework, consolidated from 8 files (`docs/architecture/`, `docs/modules/`, `docs/database/`). The detailed, current references are [database_architecture.md](../database_architecture.md) and [docs/README.md](../README.md).


### SystemArchitecture.md

_Source: `docs/architecture/SystemArchitecture.md`_

### System Architecture

```text
Engineering Workbooks
        |
        v
Workbook Discovery
        |
        v
Metadata Extraction and Compilation
        |
        v
Staging Validation
        |
        v
SQL Metadata Repository
        |
        v
Generic Configuration Engine
        |
        +-- Attribute Resolver
        +-- Combination Resolver
        +-- Constraint Resolver
        +-- Identifier Builder
        +-- BOM Resolver
        +-- Pricing Resolver
        |
        v
FastAPI / Excel / Web UI
```

The runtime interprets approved metadata. It does not execute Excel or contain family-specific engineering rules.

### RuntimeArchitecture.md

_Source: `docs/architecture/RuntimeArchitecture.md`_

### Runtime Architecture

Every identifier segment uses a resolution strategy.

#### ATTRIBUTE
One display value maps to one identifier code.

#### COMBINATION
An ordered selection set maps to one source ID and one padded base-36 segment.

#### Identifier Assembly

```text
Part Number = Base Identifier + Ordered Segment String
SKU         = Base Identifier + Version + Compact Segment String
```

### MetadataPipeline.md

_Source: `docs/architecture/MetadataPipeline.md`_

### Metadata Pipeline

1. Discover authoritative workbooks.
2. Inspect named ranges, validations, tables, formulas, and source coordinates.
3. Compile normalized fields, options, model references, identifiers, and segment combinations.
4. Export reviewable JSON and CSV artifacts.
5. Load candidates into isolated SQL staging.
6. Validate counts, uniqueness, JSON, widths, and lineage.
7. Publish approved metadata.
8. Generate runtime profiles and documentation.

#### Current Fybroc Combination Metadata

| Segment | Count | Source IDs | Source Rows |
|---|---:|---:|---:|
| PUMP_OPTIONS | 138,240 | 1–138,240 | 15–138,254 |
| SEAL_ASSEMBLY | 67 | 1–67 | 14–80 |
| OPTIONS | 96 | 1–96 | 12–107 |

### ConfigurationEngine.md

_Source: `docs/modules/ConfigurationEngine.md`_

### Configuration Engine

#### Purpose
Resolve validated selections into ordered identifier segments and deterministic Part Numbers and SKUs.

#### Current Capabilities
- SQL-backed PUMP_OPTIONS resolution
- SQL-backed SEAL_ASSEMBLY resolution
- SQL-backed OPTIONS resolution
- Ordered segment assembly
- Part Number and SKU generation

#### Current Limitation
Simple attributes remain direct in the initial sample. M009 replaces them with SQL Attribute Resolver lookups.

### ResolverRegistry.md

_Source: `docs/modules/ResolverRegistry.md`_

### Resolver Registry

#### Purpose

Select a segment resolver by metadata-defined resolution type.

#### Initial Types

- ATTRIBUTE
- COMBINATION

#### Rule

The core engine must not branch on pump family.

### AttributeMetadataCompiler.md

_Source: `docs/modules/AttributeMetadataCompiler.md`_

### Attribute Metadata Compiler

#### Purpose

Compile one-to-one Fybroc identifier attributes from the `Attributes` worksheet.

#### Source Columns

| Field | Display | Code |
|---|---|---|
| SERIES | F | G |
| SIZE | I | J |
| PUMP_MATERIAL | L | M |
| IMPELLER_TRIM | O | P |
| MOTOR_MODIFICATIONS | R | S |
| TESTING | U | V |

#### Outputs

- `exports/fybroc_attribute_candidates.json`
- `exports/fybroc_attribute_candidates.csv`
- `exports/fybroc_attribute_issues.csv`

### SegmentCombinationCompiler.md

_Source: `docs/modules/SegmentCombinationCompiler.md`_

### Segment Combination Compiler

Compiles valid workbook rows into exact runtime combination metadata, including source ID, padded base-36 value, ordered selections, and lineage.

### SegmentCombinationStaging.md

_Source: `docs/database/SegmentCombinationStaging.md`_

### Segment Combination Staging

Latest validated import:
- Import batch: 1
- Family: FYBROC
- Expected: 138,403
- Loaded: 138,403
- Duplicate source-ID groups: 0
- Duplicate combination groups: 0
- Invalid widths: 0
- Invalid JSON: 0
