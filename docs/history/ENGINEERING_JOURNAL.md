# Engineering journal (M010 - M019)

Short per-milestone journal entries, consolidated from 14 files that were in `docs/engineering-journal/`. Later milestones record their decisions in `docs/evidence/<milestone>/` and the milestone register.


### 2026-07.md

_Source: `docs/engineering-journal/2026-07.md`_

### Engineering Journal – July 2026

#### 2026-07-16 – M009 Started

##### Completed Before M009

- 138,403 Fybroc segment combinations compiled and validated.
- SQL-backed Configuration Engine generated Part Number and SKU.
- 16 tests passed.

##### M009 Decisions

- Introduce atomic Metadata Publication.
- Add ATTRIBUTE as a generic resolver type.
- Remove remaining direct codes from runtime.
- Treat documentation as part of Definition of Done.

### 2026-07-M010.md

_Source: `docs/engineering-journal/2026-07-M010.md`_

### Engineering Journal – M010

#### Objective

Complete publication of Fybroc attribute metadata and remove direct runtime identifier codes.

#### Decisions

- Runtime segment strategy is selected from metadata.
- ATTRIBUTE and COMBINATION use the same resolver interface.
- Attribute publication is versioned and atomic.

### 2026-08-M012.md

_Source: `docs/engineering-journal/2026-08-M012.md`_

### Engineering Journal – August 2026

#### M012 – Constraint Projection Foundation

##### Completed

- Added SQL-backed partial-combination validation.
- Added available-next-value projection.
- Added active attribute-option projection.
- Added Fybroc model-constraint workbook profiler.

##### Next

- Inspect `fybroc_model_constraint_profile.json`.
- Define the authoritative Series/Size/Material/Trim relationship.
- Compile cross-segment model constraints.

### 2026-08-M013.md

_Source: `docs/engineering-journal/2026-08-M013.md`_

### Engineering Journal – M013

#### Objective

Compile cross-segment Fybroc series applicability.

#### Outcome

The `MAIN` worksheet is normalized into versioned Series/Field/Option relations and exposed through SQL-backed projection.

### 2026-08-M014.md

_Source: `docs/engineering-journal/2026-08-M014.md`_

### Engineering Journal – M014

#### Objective

Unify attribute, series, and combination projection.

#### Outcome

The runtime now exposes one Available Options Service suitable for FastAPI, Excel, and future web clients.

### 2026-08-M014.1.md

_Source: `docs/engineering-journal/2026-08-M014.1.md`_

### Engineering Journal – M014.1

The unified Available Options Service correctly exposed an integration mismatch between the series matrix and Motor Assembly metadata. Contextual Motor Frame normalization was added without changing source data.

### 2026-08-M014.2.md

_Source: `docs/engineering-journal/2026-08-M014.2.md`_

### Engineering Journal – M014.2

A diagnostic comparison showed `JM` versus derived `T` keys. The correction now uses the numeric frame stem across series and Motor Assembly metadata, leaving orientation enforcement to the Motor Assembly combination table.

### 2026-08-M015.md

_Source: `docs/engineering-journal/2026-08-M015.md`_

### Engineering Journal – M015

Implemented closed allowable-configuration navigation using signed state
and option tokens. The application now progresses only through choices
returned by authoritative metadata projection.

### 2026-08-M016.md

_Source: `docs/engineering-journal/2026-08-M016.md`_

### Engineering Journal – M016

Implemented full allowable configuration completion and metadata-driven
identifier generation from a signed completed state. Added a regression
fix for canonically sorted token selection keys.

### 2026-08-M016.1.md

_Source: `docs/engineering-journal/2026-08-M016.1.md`_

### Engineering Journal – M016.1

The complete session exposed vocabulary differences between Fybroc
series constraints and nomenclature combination tables. Added a
declarative equivalence profile, explicit combination-only states,
corrected the Nameplate source-field mapping, and included the series
import batch in runtime token revisioning.

### 2026-08-M017.md

_Source: `docs/engineering-journal/2026-08-M017.md`_

### Engineering Journal – M017

The first complete session proved token closure but exposed unrestricted
attribute catalogs. M017 adds dependency compilation for Impeller Trim
and Motor Modifications, restores three modification slots, and gates
generation on complete field coverage.

### 2026-08-M017.1.md

_Source: `docs/engineering-journal/2026-08-M017.1.md`_

### Engineering Journal – M017.1

Completed the deterministic Fybroc session profile after strict
fallback removal exposed missing test preferences. All 41 navigation
fields now have explicit regression expectations.

### 2026-08-M018.md

_Source: `docs/engineering-journal/2026-08-M018.md`_

### Engineering Journal – M018

Implemented durable configured-product persistence after completion of the
Fybroc allowable-navigation and dependency-closure workflow. Added
transactional reuse, selection and segment trace storage, request auditing,
and integration tests for repeated and concurrent persistence.

### 2026-08-M019.md

_Source: `docs/engineering-journal/2026-08-M019.md`_

### Engineering Journal – M019

Implemented a FastAPI application factory, lifespan-owned runtime
registry, closed Pydantic request models, three family-scoped
configuration endpoints, safe error responses, health endpoints,
OpenAPI contract verification, and a live TestClient smoke workflow.

The service does not expose any endpoint that accepts engineering
field/value selections.
