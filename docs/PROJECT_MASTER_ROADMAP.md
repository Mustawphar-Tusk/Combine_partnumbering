# Pump Configurator Master Roadmap

**Roadmap Version:** 1.33  
**Roadmap Date:** 2026-08-26  
**Project:** Dean + Fybroc Pump Configurator  
**Status:** ACTIVE  
**Current Milestone:** DEAN SEAL CONFIGURATION COMPLETE (v1.33): SealNumbering.xlsx Master replaces DEAN seal selection options (Seal Chamber Config untouched); cfg.DeanSealSpec (315,196 permutations across the 7 sheets named by the Seal Reference Table) maps seal selections to code + price; seal code now occupies a PN slot between power-frame and flush; C.F./TBD prices surface as call-factory. Evidence docs/evidence/DEAN_SEAL/DEAN_SEAL_EXIT.md. Previous: DEAN REVISION — Pump Constraints Custom fields + Seal Reference Table + custom-spec lifecycle COMPLETE. Re-ingested the revised `PumpConfiguration_Logic_0.1` Pump Constraints (Codependencies parser moved row 6→8; 738 tuples → 246 non-seal enforced vs 256, seal 492 deferred per Option A; 39 groupings now carry a Custom→C/F option; DEAN SeriesFieldOption 50320→50478). New additive `cfg.DeanSealReference` (sql/35) capturing the per-series Seal Reference Table (col 594; 37 series; shaft-size keys + Misc./X) — NOT in the PN. Custom-spec lifecycle: configurator Custom pop-up sets a `<SEG>__CUSTOM` flag (PN placeholder + forces engineering review via A3 /unresolved); engineer resolves via new `POST /custom-segment-codes/resolve` + `cfg.usp_ResolveCustomSpec` (sql/36) which mints-or-reuses the governed per-grouping base-36 code (A4 `cfg.CustomSegmentCode`, family-wide reuse by spec SHA) and stamps the A2 customization row; the resolved code OCCUPIES the grouping's PN segment slot at its native width (same PN shape, new custom value: e.g. wet-end `D784-1SYB-EE01-...`). Seal groupings have no numbering width yet → code deferred (409), spec still captured (pending engineering's seal numbering). `scripts/audit_dean_revision.py` 15/15; `audit_dean_config` 28/0; python==SQL PN parity sound (standard builds byte-unchanged; the batch parity audit's non-deterministic count is a documented HTTP under-load flake — verified clean via offline + HTTP reproduction); Fybroc gate 9/9 ALL CORRECTIONS INTACT on merits (audit_fybroc_motor_cpq flaked on an HTTP timeout, re-run 37/0 isolated); isolation watermarks unchanged (non-DEAN SFO 3638, non-DEAN/DEAN SegmentCombinationImport 300608/140976, non-DEAN FeasibleConstraint 4487). On branch `feature/cpq-spa`. Evidence: `docs/evidence/DEAN_REVISION/DEAN_REVISION_EXIT.md`. **CHANGE v1.32:** recorded Dean revision complete; the parked CPQ SPA U5 (real Entra + cutover) and seal codependency/numbering enforcement remain next on explicit go-ahead. Prior: CPQ SPA U4 — ENGINEER-AUTHORED QUOTES COMPLETE. An application engineer can create a quote from scratch, attach structured customer CONTACT + SHIP_TO, add configured lines (custom fields included), and self-serve complete it end to end (option A) into a confirmed CPQ order + PDF — no distributor hand-off. Additive-only, Fybroc frozen. New `quote.QuoteParty` + draft-only upsert/get procs (sql/34); new `author_quote` capability (engineering+admin) + real auth guard on the v2 quote-authoring endpoints; new endpoints PUT/GET `/quotes/{id}/parties` + POST `/quotes/{id}/engineer-complete` (reuses the A5/A6 review-case machinery with the engineer as author AND resolver: submit→auto-claim→resolve C/F→complete→confirm, idempotent, Draft→Submitted on confirm); order document + jsPDF now carry contact + ship-to; SPA customer/ship-to cards + "Complete & confirm" + Download PDF, plus the reference-demo quote presentation. `audit_cpq_u4` 17/17 self-cleaning; Fybroc gate 9/9 ALL CORRECTIONS INTACT on merits (audit_fybroc_pricing flaked on an HTTP timeout in the batch, re-run GREEN 47/0 in isolation); frozen watermarks unchanged (FeasibleConstraint 4743, non-Dean SFO 3638, non-DEAN/DEAN SegmentCombinationImport 300608/140976). On branch `feature/cpq-spa`. Evidence: `docs/evidence/CPQ_U4/CPQ_U4_EXIT.md`. **CHANGE v1.31:** recorded CPQ SPA U4 complete; next permitted CPQ SPA U5 (real Entra validation + hardening + cutover) on explicit go-ahead. Prior: CPQ SPA Pre-U4 ADJUSTMENTS COMPLETE (owner `docs/design/CPQ_SPA_ADJUSTMENTS_REQUEST.md`): A1 editable/resumable draft quote lines (sql/29), A2 multiple per-grouping customization requests (sql/30), A3 C/F-forces-review + explicit unresolved list (read-only), A5 completion gate + reviewed-revision return + Request Further Review (sql/31), A6 Confirm Order + identical PDF both parties retry-safe (sql/32), A7 reference configurator presentation (docs/reference/cpq_demo/cpq-style.css, UI), and A4 governed per-grouping custom-code MIRROR model (sql/33 cfg.CustomSegmentCode + base-36 fns + usp_GetOrCreateCustomSegmentCode) — mirrors the authoritative PN (never edits it), collision-safe next-after-max base-36 mint, family-wide reuse, fail-closed. Per-adjustment audits all green (a1 11/11, a2 11/11, a3 6/6, a5 11/11, a6 11/11, custom_codes 11/11); Fybroc gate 9/9 ALL CORRECTIONS INTACT; frozen invariants unchanged (FeasibleConstraint 4743, non-Dean SFO 3638, non-DEAN+DEAN SegmentCombinationImport 300608/140976, 0 real-custom collisions); authoritative PN byte-unchanged by A4. On branch `feature/cpq-spa`. Evidence: `docs/evidence/CPQ_ADJUSTMENTS/CPQ_ADJUSTMENTS_EXIT.md`. **CHANGE v1.30:** recorded pre-U4 adjustments complete; next permitted CPQ SPA U4 on explicit go-ahead. Prior: CPQ SPA U3 — Engineering Review Queue + Brand/Site Routing COMPLETE (additive `sql/28_Create_Engineering_Review.sql`: acct.ReviewCase/ReviewCaseLine/ReviewEvent + 7 procs; brand derived SERVER-SIDE from persisted quote lines, site resolved via acct.BrandSiteRouting DEAN→IND / FYBROC→TEL, routing exception on missing/ambiguous — never silent fallback; engineer brand/site isolation enforced on API+DB via acct.EngineerMembership — cross-team access by direct id = 404; new acct endpoints submit-for-review + engineering cases claim/resolve-line/request-changes/complete + admin oversight; SPA Applications workspace at /app. audit_cpq_u3 20/20 self-cleaning; Fybroc gate 9/9 ALL CORRECTIONS INTACT clean run; frozen watermarks unchanged 4743 / 3638 / 300608). On branch `feature/cpq-spa`. Evidence: `docs/evidence/CPQ_U3/CPQ_U3_EXIT.md`. **CHANGE v1.29:** recorded CPQ SPA U3 complete; next permitted CPQ SPA U4 (acceptance of reviewed revision + quote PDF) on explicit go-ahead. Prior: CPQ SPA U2 — Quote Configuring/Creating UI + Server-Owned Loyalty Math COMPLETE (React SPA configurator bound to resolve-state/resolve + quotes list/workspace/lookup served at `/app`; ONE additive read-only endpoint `GET /api/v2/quotes/{id}/pricing` computes loyalty-adjusted totals server-side from `acct.LoyaltyTier.RateBp` — rate never owned by UI, D4; discount on merchandise subtotal of fully-priced lines only; standard 0 / loyalty15 15% / loyalty30 30%; staff rate 0. No v2 route changed, no DB migration. audit_cpq_u2 18/18 self-cleaning; Fybroc gate all 9 pass on merits — audit_free_config flaked on an HTTP timeout in the batch run, re-run GREEN 32/0 in isolation; isolation watermarks unchanged 4743 / 3638 / 300608 / 1196). On branch `feature/cpq-spa`. Evidence: `docs/evidence/CPQ_U2/CPQ_U2_EXIT.md`. **CHANGE v1.28:** recorded CPQ SPA U2 complete; next permitted CPQ SPA U3 (engineering review/queue) on explicit go-ahead. Prior: CPQ SPA U1 — SPA Shell + Identity + Distributor Onboarding + Admin Approval COMPLETE (new `acct` schema via additive `sql/27_Create_Account_Identity.sql`; new React+TS+Vite `spa/` served at `/app` parallel to legacy `/ui`; new `acct` API router + `ROLE_DISTRIBUTOR`; built against dev-mock auth, real Entra deferred to U5; API-enforced authorization + account ownership; audit_cpq_u1 22/22 self-cleaning, Fybroc gate 9/9, isolation watermarks unchanged FeasibleConstraint 4743 / non-Dean SFO 3638 / non-DEAN SegmentCombinationImport 300608 / non-DEAN ConfiguredProduct 1196). On branch `feature/cpq-spa`. Evidence: `docs/evidence/CPQ_U1/CPQ_U1_EXIT.md`. **CHANGE v1.27:** recorded CPQ SPA U1 complete; next permitted CPQ SPA U2 (quote configuring/creating UI + loyalty math) on explicit go-ahead. Prior: D155 — Dean Codependencies Certification COMPLETE (PCL v0.1 `Codependencies` sheet B1:BA171 enforced: 256 non-seal tuples = 251 two-leg + 5 three-leg in cfg.FeasibleConstraint, matches the authoritative workbook; 519 seal tuples deferred per A1 crosswalk gap; fail-closed, no dead ends; FYBROC 4487 unchanged; audit_dean_codependencies 13/0, audit_dean_config 28/0, Fybroc gate 9/9). Prior: D145 — Dean UI Selection-Hierarchy Rearrangement COMPLETE; D140 — Dean Excel Oracle COMPLETE. Next permitted: D150 — Exhaustive Dean Regression — do NOT start without explicit go-ahead.  

---

# 1. Purpose

This document is the authoritative development roadmap for the Pump Configurator project.

It exists to prevent development drift, preserve project trajectory, define milestone exit gates, and provide a stable checkpoint that can be used to resume work after interruptions or unrelated investigations.

Development should follow this roadmap unless the roadmap itself is explicitly revised and versioned.

When work becomes distracted or uncertain, the recovery question is:

> What is the next unfinished exit criterion of the current roadmap milestone?

A new feature, experiment, bug, deployment idea, or architectural discussion does not automatically change the current milestone.

---

# 2. Final Project Objective

Deliver one centrally governed Dean and Fybroc pump configuration platform supporting:

- Dean pump configuration
- Fybroc pump configuration
- Engineering constraints
- Configuration dependencies
- Part Number generation
- SKU generation
- Pricing
- Adders
- Motors
- Seals
- Baseplates
- Couplings
- Testing/documentation selections
- Reusable BOMs
- Quotes
- Excel clients
- React web client
- SQL persistence
- FastAPI application services
- Microsoft Entra authentication
- Central Azure deployment
- Telford and Indianapolis access
- Auditing
- Versioned engineering metadata
- Automated regression testing

The final architecture is:

```text
Engineering Excel Sources
          |
          v
Versioned Metadata Compilers
          |
          v
Published SQL Metadata
          |
          v
SQL Configuration / Identifier / Pricing Engines
          |
          v
FastAPI
      /         \
     v           v
 Excel          React
      \         /
       v       v
Configured Product
       |
       +-- Part Number
       +-- SKU
       +-- BOM
       +-- Pricing

# 3. Project Governance Rules

The following rules apply throughout the project.

- No milestone is skipped.
- A milestone is complete only after its exit gate passes.
- New Excel workbooks are candidate sources until reconciled and explicitly promoted.
- Newer filenames do not automatically supersede older workbooks.
- Excel engineering logic remains authoritative during migration until SQL/API parity is proven.
- Dean/Fybroc behavior must be metadata-driven.
- Do not hardcode family-specific engineering rules inside FastAPI routes.
- SQL Server will become authoritative for final configured-product identity.
- Final production Part Number generation will occur in SQL.
- Final production SKU generation will occur in SQL.
- Excel and React must receive identical engineering results.
- Real Microsoft Excel will be used as a regression oracle where formulas or VBA materially determine expected behavior.
- Authoritative workbooks must never be modified by automated regression tests.
- Excel regression tests must operate on disposable workbook copies.
- No destructive database cleanup occurs until replacement functionality has proven parity.
- Correctness precedes UI development.
- Configuration correctness precedes BOM and quote development.
- Each milestone ends with:
- targeted tests
- full regression
- evidence artifacts
- explicit exit-gate decision
- Git checkpoint
- Failed exit gates keep the project in the same milestone.
- The mandatory per-milestone exit audit is defined in
  `.kiro/steering/milestone-exit-audit.md` (always-on process rule): deliverables
  inventory, milestone-specific audit, cross-family regression gate, isolation
  check, build/verify, evidence doc, roadmap+register update, git checkpoint,
  explicit PASS/FAIL decision, then wait for user go-ahead. Run it before
  declaring any milestone done and before starting the next.
- Every configured engineering result must retain source/version lineage.
- CORRECTIONS ARE PERMANENT AND MUST NOT REGRESS. Every correction made in a
  milestone is guarded by a re-runnable audit. The consolidated regression
  runner `scripts/run_all_fybroc_audits.py` must pass (exit 0, "ALL CORRECTIONS
  INTACT") before any milestone is declared done and before starting the next
  milestone. If a later change makes it fail, that change conflicts with an
  established correction and must be reconciled — never override the correction.
  Current guarded corrections: Selections X/STD applicability + V6 flange
  authority (audit_selections_vs_db.py); Feasible Constraint fail-closed +
  allow-list ordering (audit_feasible_constraints.py); all four Motor Constraint
  relationships (audit_motor_constraints.py).



# 4. Completed Foundation
Historical Fybroc Foundation

- Existing Fybroc work established:

- configuration metadata extraction
- constraints
- nomenclature
- identifier generation
- FastAPI V1
- state/option token workflow
- Excel VBA API bridge
- configured-product persistence
- configuration signature
- Part Number persistence/reuse
- SKU persistence/reuse
- pricing architecture
- seal pricing
- combined pricing publication
- Price Check Q80/Q81 bridge


# 5. Standard Milestone Execution Method

Every milestone follows this lifecycle.

1. CHECKPOINT
        |
        v
2. INVENTORY
        |
        v
3. ANALYZE
        |
        v
4. DESIGN
        |
        v
5. IMPLEMENT
        |
        v
6. TARGETED TEST
        |
        v
7. FULL REGRESSION
        |
        v
8. EVIDENCE
        |
        v
9. EXIT GATE
        |
        +---- FAIL ---> remain in milestone
        |
       PASS
        |
        v
10. GIT CHECKPOINT
        |
        v
11. ROADMAP UPDATE
        |
        v
NEXT MILESTONE

Every milestone must identify:

Objective
Inputs
Deliverables
Tests
Evidence
Exit gate
Git checkpoint
Next permitted milestone


# 6. PHASE F — FYBROC COMPLETION

Fybroc will be completed before Dean implementation continues.

The complete Fybroc source set is:

- Fybroc Attributes and Constraints.xlsx
- Fybroc Nomenclature_V5.xlsm
- Price Estimator-Fybroc.xlsm
- Fybroc Configuration Rev0.3.xlsx
- Nomenclature_V6.xlsm

Legacy files remain regression/reference sources until F180.


# F100 — Fybroc Source Inventory & Reconciliation

Status: CURRENT

Objective

Fully inventory all five Fybroc engineering workbooks before modifying the current runtime.

Required inspection

Extract and classify:

worksheets
hidden worksheets
Excel tables
named ranges
formulas
data validation
lookup ranges
external links
VBA modules
VBA procedures/functions
configuration fields
option domains
constraints
dependencies
hierarchy
combination logic
feasible constraints
motor constraints
nomenclature rules
identifier mappings
pricing tables
pricing formulas
adders
testing rules
quote/specification mappings
Deliverables
FYBROC_SOURCE_INVENTORY
FYBROC_SOURCE_LINEAGE
FYBROC_SOURCE_CONFLICT_REGISTER
FYBROC_FIELD_INVENTORY
FYBROC_PRICING_SOURCE_INVENTORY
Exit Gate

PASS only when every relevant engineering object in all five workbooks has been classified and no workbook remains structurally unexplained.

Next

F110

F110 — V5 to V6 Nomenclature Reconciliation
Objective

Determine exactly how Nomenclature V6 differs from V5.

Required analysis

Compare:

Smart Number
Attributes
Pump Options
Pump Options - Horizontal
Pump Options - Vertical
Seal Assembly
Seal Assembly - Horizontal
Setting-Length-Vertical
Options
Options - Horizontal
Options - Vertical
Motor Assy
Testing
identifier segment sequence
identifier codes
combination rules
source fields
orientation behavior
Classification

Each difference must be classified:

UNCHANGED
NEW
CHANGED
DEPRECATED
CONFLICT
NEEDS_ENGINEERING_REVIEW
Deliverables
FYBROC_V5_V6_DIFF
FYBROC_IDENTIFIER_SEGMENT_DIFF
FYBROC_HORIZONTAL_VERTICAL_RULES
FYBROC_TESTING_RULE_DIFF
Exit Gate

No unexplained V5/V6 nomenclature difference.

Next

F120

F120 — Fybroc Rev0.3 Configuration Model
Objective

Compile the newer configuration intelligence into a normalized engineering model.

Required sources

From Fybroc Configuration Rev0.3:

Items
Constraints
Hierarchy
Combine Variables
Selections
Constraint Index
Feasible Constraints
Motor Constraints
Compare against current SQL metadata
cfg.AttributeValue
cfg.SeriesFieldOption
cfg.FieldOptionDependency
current compiler outputs
Deliverables
FYBROC_CONFIGURATION_MODEL
FYBROC_CONSTRAINT_DIFF
FYBROC_DEPENDENCY_DIFF
FYBROC_MOTOR_CONSTRAINT_DIFF
FYBROC_COMBINATION_DIFF
Exit Gate

Every new rule is either:

represented in current metadata
added to the new model
explicitly marked deprecated
explicitly placed in engineering review

No selectable value may bypass an established constraint.

Next

F130

F130 — Fybroc Pricing & Adders Reconciliation
Objective

Establish a complete and traceable Fybroc pricing truth.

New-source review

Fybroc Configuration Rev0.3:

Pricing Index
1500 Pricing
5500 Pricing
Existing-source review

Price Estimator-Fybroc:

Price Check
Pricebook
Adders
motor pricing
seal pricing
coupling pricing
baseplate pricing
relevant horizontal pricing
relevant vertical pricing
remaining formula-driven adders
Deliverables
FYBROC_PRICING_DIFF
FYBROC_ADDER_REGISTER
FYBROC_PRICE_PRECEDENCE
FYBROC_PRICE_FORMULA_REGISTER
FYBROC_PRICE_SOURCE_LINEAGE

Every price/add-on must identify:

source workbook
worksheet
source range/cell/table
applicability
condition
precedence
amount/formula
publication version
Exit Gate

No price or adder used by the business remains unexplained.

Next

F140

F140 — Fybroc Metadata Corrections & Publication
Objective

Correct the configuration metadata based on F100-F130.

Supported series
1500
1530
1600
1630
2530
3000
5500
Required corrections

Include where applicable:

orientation
size
material
impeller
pump options
seal assembly
general options
vertical setting length
motor assembly
motor modifications
testing
pricing
adders
Exit Gate

For every supported series:

valid options project correctly
invalid options fail closed
dependency transitions work
no unexplained empty-option state exists
Next

F150

F150 — SQL Fybroc Identifier Authority
Objective

Move configured-product identity authority into SQL Server.

SQL responsibilities

SQL will generate:

canonical configuration identity
configuration signature
Part Number
SKU V2
configured-product reuse decision
Part Number

Must remain engineering-readable and match approved workbook nomenclature.

SKU V2

Target format:

<BaseIdentifier>-V<Version>-<8-character deterministic token>

Example:

F1530-V1-4F8X2N7C

The full SHA-256 signature remains the authoritative identity key.

Migration rule

Keep the existing Python identifier engine as a parity oracle until SQL passes regression.

Exit Gate

For all approved Fybroc regression cases:

SQL Part Number = approved legacy/workbook Part Number.

SKU V2 must be deterministic and collision protected.

Next

F160

F160 — Excel Oracle Harness
Objective

Use actual Microsoft Excel calculation and approved VBA as an automated engineering oracle.

Process

For each test:

copy authoritative workbook to disposable location
open through Excel COM
populate configuration
recalculate
invoke only inspected safe macros where required
capture outputs
compare against SQL/API
close without modifying source workbook
Capture
valid options
Part Number
identifier segments
base price
seal price
motor price
adders
total price
specifications
quote-relevant results
Exit Gate

Repeatable Excel-oracle tests operate safely against disposable workbook copies.

Next

F170

F170 — Exhaustive Fybroc Regression
Objective

Prove Fybroc configuration completeness.

Test dimensions
every supported series
horizontal
vertical
all sizes
material families
standard configurations
optional configurations
seals
motors
motor modifications
coupling
baseplate
testing
pricing
adders
invalid combinations
boundary cases
configuration reuse
Part Number
SKU
API response
performance
Exit Gate

Zero unexplained engineering failures.

All accepted deviations must be formally documented.

Next

F180

F180 — Fybroc Signoff & Freeze
Objective

Establish a production-grade Fybroc engineering publication.

Deliverables
approved metadata publication
approved pricing publication
regression package
source lineage
known limitations
engineering signoff
Git checkpoint
Exit Gate

Fybroc declared configuration-complete.

Next

D100



# 7. PHASE D — DEAN COMPLETION

Dean begins only after F180.

Dean authoritative source candidates:

Dean Data Sheet Rev 2.xlsm
PumpConfiguration_Logic.xlsm
Copy of Motor Numbering.xlsm
Dean Pricing Matrix.xlsx
D100 — Dean Source Reconciliation

Deep-inventory and reconcile all four workbooks.

Deliverables:

DEAN_SOURCE_INVENTORY
DEAN_SOURCE_LINEAGE
DEAN_FIELD_DIFF
DEAN_PRICING_SOURCE_INVENTORY
DEAN_CONFLICT_REGISTER

Exit gate:

All Dean engineering sources classified and reconciled.

D110 — Dean Configuration & Dependency Completion

Complete the Dean configuration model.

Revisit the five unresolved M023.3 dependency groups only after analyzing the newly added Dean sources.

Include:

applicability
dependencies
motor
seal
flush
barrier
cooling
throttle bushing
bearing-frame cooling
couplings
baseplate
shaft configuration
testing/documentation
additional options

Exit gate:

No unexplained dependency remains.

D120 — Dean Pricing & Adders

Compile:

standard options
motor pricing
coupling pricing
baseplate pricing
shaft configuration pricing
seal pricing
engineering adders
workbook formula-derived pricing

Exit gate:

Complete traceable pricing publication.

D130 — SQL Dean Identifier Authority

SQL must generate:

Series + Size
      |
      v
Authoritative A-number
      |
      v
A### -> D###
      |
      v
Remaining engineering segments
      |
      v
Dean Part Number
      |
      v
SKU V2

Exit gate:

SQL output matches approved Dean workbook output.

D140 — Dean Excel Oracle

Implement Dean workbook COM regression parity.

Exit gate:

SQL/API results consistently match approved Excel results.

D150 — Exhaustive Dean Regression

Test all supported Dean configuration domains.

Exit gate:

Zero unexplained engineering failures.

D160 — Dean Signoff & Freeze

Freeze approved Dean configuration and pricing publication.

Exit gate:

Dean declared configuration-complete.

Next

U100


# 8. PHASE U — UNIFIED APPLICATION

Begins only after F180 and D160.

U100 — Canonical Product Model

Implement:

canonical configuration JSON
manufacturing sites
TEL = Telford
IND = Indianapolis
active configured-product schema consolidation
historical lineage
selection-row deprecation plan

Exit gate:

Both families persist through one product model.

U110 — Unified Configuration Dictionary

Compile complete Dean/Fybroc runtime dictionaries.

Exit gate:

Both families load completely from published metadata.

U120 — FastAPI V2

Target endpoints:

GET /api/v2/families/{family}/configuration-dictionary
POST /api/v2/families/{family}/configurations/evaluate
POST /api/v2/families/{family}/configurations/validate
POST /api/v2/families/{family}/configured-products/resolve

Keep V1 temporarily for compatibility.

Exit gate:

Both families operate successfully through V2.

U130 — Reusable BOM Engine

Implement:

BOMHeader
BOMLine
configured-product BOM relationship
BOM versioning
BOM reuse

Exit gate:

Repeated identical configured products reuse the appropriate BOM.

U140 — Quote Engine

Correct the current quote architecture.

Align QuoteLine with the active configured-product registry.

Persist:

configured product
family
site
Part Number
SKU
ConfigurationJson
BOM
quantity
unit price
extended price
pricing lineage
publication lineage

Exit gate:

Complete quote is reproducibly persisted and rendered.

U150 — Excel Runtime V2

Replace slow chained V1 navigation.

Target flow:

Excel change
    |
    v
Current configuration JSON
    |
    v
ONE evaluate request
    |
    v
FastAPI cached metadata
    |
    v
Updated allowable options

Exit gate:

Excel configuration interaction meets agreed responsiveness target.

U160 — React Configurator

Build one React UI consuming the same V2 API as Excel.

Exit gate:

Equivalent configuration in React and Excel produces identical results.

U170 — Security & Audit

Implement:

Microsoft Entra ID
application roles
authorization
secure secrets
audit
engineering publication roles
pricing roles
sales/configurator roles

Exit gate:

Security model approved.

# 9. PHASE T — CENTRAL TESTING & UAT
T100 — CI/CD

Automate:

uv sync --locked
tests
SQL migration validation
application build
deployment
Git/version traceability
T110 — Azure TEST Environment

Deploy:

central TEST FastAPI/React
Azure SQL TEST
Entra authentication
shared Telford/Indianapolis access
T120 — Telford UAT

Fybroc plant acceptance.

T130 — Indianapolis UAT

Dean plant acceptance.

T140 — Cross-Family UAT

Confirm centralized operation and family/site behavior.

T150 — UAT Correction Cycle

Correct documented UAT defects only.

Do not introduce uncontrolled new features.

Exit gate:

UAT release threshold achieved.

T105 — UAT-Readiness Hardening (prep for T110+)
----------------------------------------------
Architecture-review follow-ups (2026-08-26). The core design is UAT-aligned
(env-driven config, versioned+reversible data publications, family isolation,
executable regression gate). These close the gaps that make DEV -> UAT promotion
and redeploy safe and repeatable. None change the core approach.

  T105.1  Guard the dev auth bypass — fail-closed. The Entra-ID auth bypass must
          engage ONLY when APP_ENVIRONMENT == 'development'; any other/unset value
          must require real token validation (never silently bypass in UAT/PROD).
          Add a startup assertion + a test.
  T105.2  Schema migration tooling. Replace manual application of sql/*.sql with a
          versioned migrator (sqlpackage/DACPAC or Alembic) so any environment's
          schema can be brought to a known version by ONE command, matching the
          already-versioned data publications. (CI only checks files are non-empty
          today — it does not verify SQL parses or applies.)
  T105.3  Wire the regression gate into CI as a required pre-UAT check. CI today
          runs: uv sync, pytest, a non-empty SQL file check, and an import check —
          it does NOT run run_all_fybroc_audits.py (needs live SQL Server + API).
          Add a CI job (service container or ephemeral DB) that runs the audit gate
          and requires "ALL CORRECTIONS INTACT" before promotion.
  T105.4  Secrets management. Move CONFIGURATION_TOKEN_SECRET + DB credentials to a
          secret store (Azure Key Vault) for UAT/PROD; .env for local only.
  T105.5  Promotion + rollback runbook. Document the DEV -> UAT promotion: deploy
          code -> apply schema migration -> run compiler/publisher against the UAT
          DB -> run run_all_fybroc_audits.py -> sign off. Rollback = flip the prior
          PriceBookVersion/publication IsCurrent back (old versions are retained).
  T105.6  Price-adjustment reapply policy. Decide whether a manual
          price.usp_ApplyPriceAdjustment should auto-reapply after a republish, so a
          UAT price tweak is not silently lost on the next publish. The audit log
          (price.PriceAdjustment / PriceAdjustmentRow) already preserves what was
          applied; wiring auto-reapply into the publish flow is the open decision.

Exit gate (T105): auth bypass fail-closed + migration command exists + CI runs the
audit gate + secrets externalized + promotion/rollback runbook written.

10. PHASE P — PRODUCTION
P100 — Performance & Concurrency
Validate:

configuration latency
identifier generation
pricing
quote creation
concurrent users
Excel interaction
web interaction
P110 — Resilience & Recovery

Implement and test:

backups
restore
migration rollback
application rollback
failure recovery
P120 — Monitoring

Implement:

Application Insights
API errors
SQL monitoring
audit monitoring
operational dashboards
P130 — Security Review

Final security validation.

P140 — Production Infrastructure

Provision central Azure production environment.

P150 — Production Metadata Publication

Publish approved Dean and Fybroc metadata/pricing versions.

P160 — Production Cutover

Release centrally to:

Telford
Indianapolis
P170 — Training & Documentation

Deliver:

user guide
engineering guide
pricing administration guide
support guide
deployment guide
recovery guide
architecture documentation
P180 — Stabilization

Resolve controlled post-launch defects.

P190 — Project Closeout

Final deliverables:

architecture
source lineage
database documentation
API documentation
regression suites
engineering publications
deployment documentation
operational ownership
final Git release/tag

Project status:

COMPLETE


# 11. Roadmap Milestone Summary

Milestone	Description	Status

M024.1	uv migration	COMPLETE
M024.2	architecture baseline	COMPLETE
F100	Fybroc source inventory	COMPLETE
F110	V5/V6 nomenclature reconciliation	COMPLETE
F120	Rev0.3 configuration model	COMPLETE
F130	Fybroc pricing/adders	COMPLETE
F140	Fybroc metadata corrections	COMPLETE (exited 2026-08-28)
F150	SQL Fybroc identifier	COMPLETE — SQL-authoritative PN/SKU, python parity 44/44
F160	Fybroc Excel Oracle	COMPLETE — fybroc_oracle_compare.py 6/6 (Excel==API)
F170	Fybroc exhaustive regression	COMPLETE — gate ALL CORRECTIONS INTACT + 10-series batch 0 errors
F180	Fybroc signoff	SIGNOFF PREPARED — awaiting engineering signature. The signoff document is stale: it names pricing version FYBROC-REV04-MERGE-20260914-V1; the current Fybroc version is FYBROC-REV04-MERGE-20260826-V4 (id 11, 75,023 rules). Refresh it before it is signed. (docs/evidence/F180/FYBROC_SIGNOFF.md)
D100	Dean source reconciliation	COMPLETE — 5 workbooks classified; PumpConfiguration_Logic authority (docs/evidence/D100/DEAN_D100_EXIT.md)
D110	Dean configuration completion	COMPLETE — model published to SQL (family 1), audit 45/45, Fybroc gate intact (docs/evidence/D110/DEAN_D110_EXIT.md)
D120	Dean pricing/adders	COMPLETE — Dean Pricing Matrix re-extracted per engineering pricing guidance (v1.37): DEAN_STANDARD version DEAN-MATRIX-20260826-V2 (32,586 rules), audit_dean_pricing 37/0, Fybroc gate intact. Open pricing items for engineering are listed in Section 12A. (docs/evidence/D120/DEAN_D120_EXIT.md, docs/evidence/D120/DEAN_PRICING_GUIDANCE_EXIT.md)
D130	SQL Dean identifier	COMPLETE — SQL generates the Dean Part Number (additive @FamilyCode='DEAN' branch in cfg.usp_AssembleConfiguredProduct); A#->D# + segment codes loaded family-scoped (204 model refs + 428,742 seg rows), identifier audit 8/8, pricing 22/22, config 29/29, Fybroc gate 7/7 intact. Seal excluded (external accdb); some models blocked by external STD Standard Confs accdb (disclosed). (docs/evidence/D130/DEAN_D130_EXIT.md)
D140	Dean Excel Oracle	COMPLETE (2026-08-26) — Re-based onto the NEW authority PumpConfiguration_Logic_0.1.xlsm (supersedes prior Dean numbering/config sources). Identifier numbering re-loaded (206 model refs + 106,892 seg rows in one DEAN batch; old 428,742-row batch removed) and resolver re-based (new field orders, table-backed flush + motor-frame, unbuilt-segment placeholders). Excel COM numbering-table oracle proves SQL/API codes == workbook live codes (dean_oracle_compare 15/15 seg matched, 0 failed). identifier 8/8, config 28/28, pricing 22/22, Fybroc gate ALL CORRECTIONS INTACT 7/7, Fybroc rows unchanged (isolation). Disclosed gaps: seal omitted-not-discarded + 519 skipped seal codependencies (A1); external Standard Confs STD gap (A2); Cooling/Barrier un-built + Motor main code inert (F1/F2/F3). (docs/evidence/D140/DEAN_D140_EXIT.md)
D145	Dean UI selection-hierarchy rearrangement	COMPLETE — presentation-only; authoritative Dean Data Sheet Rev 2 order + 10-group render via additive field_groups; C/F for unbuilt authoritative fields; bundle-excluded components omitted; identity fields owned by Series/Size selectors; Fybroc flat/byte-unchanged; PN/parity unchanged. Milestone audit scripts/audit_dean_ui_rearrange.py 40/40; Fybroc gate ALL CORRECTIONS INTACT 9/9; Dean baselines unchanged (48063/256/206/37). (docs/evidence/D145/DEAN_D145_UI_REARRANGE_EXIT.md)
D155	Dean Codependencies Certification	COMPLETE (2026-08-26) — PCL v0.1 Codependencies sheet (B1:BA171, 775 tuples) certified enforced: 256 non-seal tuples (251 two-leg + 5 three-leg) in cfg.FeasibleConstraint, matches the authoritative workbook exactly; 519 seal tuples deferred (A1 seal-vocab crosswalk, engineering-blocked, disclosed); fail-closed + no dead ends; FYBROC 4487 unchanged. New re-runnable audit scripts/audit_dean_codependencies.py 13/0 (expectations derived from re-parsing the workbook); audit_dean_config 28/0; Fybroc gate ALL CORRECTIONS INTACT 9/9. Verify-only (no data/schema/code change). (docs/evidence/D155/DEAN_D155_CODEPENDENCIES_EXIT.md)
D150	Dean exhaustive regression	NOT STARTED — next permitted Dean milestone; needs an explicit go-ahead. (The register notes an earlier 'Complete' was over-reported.)
D160	Dean signoff	NOT STARTED — follows D150.
U100	canonical product model	COMPLETE as designed (docs/evidence/U100/CANONICAL_PRODUCT_MODEL.md) — RE-VERIFY against the current Dean PN (7 groups, 4-char motor code, seal slot, custom segment codes).
U110	unified configuration dictionary	COMPLETE per the register — RE-VERIFY the dictionary against the Dean changes since it was written (docs/evidence/U110/).
U120	FastAPI V2	OPERATIONAL — V2 endpoints live, including accounts, quotes, engineering review, orders, customization, custom codes and Dean seal reference. docs/api/V2-API-Contract.md is stale (v2.1, 2026-08-25) and must be refreshed.
U130	reusable BOM	COMPLETE for the engine (docs/evidence/U130/FYBROC_U130_EXIT.md; BOM audit is in the Fybroc gate). The full physical parts breakdown is deferred. Dean BOM has no separate evidence.
U140	quote engine	COMPLETE for the engine (docs/evidence/U140/FYBROC_U140_EXIT.md; audit_quote_engine 22/22). RE-VERIFY Dean line pricing now that Dean Matrix V2 is published.
U150	Excel V2	COMPLETE per the register (docs/evidence/U150/) — not re-verified in this update.
U160	React UI	IN PROGRESS — React SPA built and served at /app (CPQ Phase C, U1–U4 and Adjustments A1–A7, 11 pages). New features were added to improve the CPQ; overall functionality is NOT complete (owner). Remaining: the owner-defined feature scope, SPA U5 (retire the legacy /ui, accessibility, concurrency, regression). See Section 12A part B.
U170	security/audit	PARTIAL — role model, audit log and dev identities exist. Real Entra ID token validation is NOT implemented (src/api/auth.py _validate_entra_token returns HTTP 501). Planned in SPA U5 and T105.1.
T100	CI/CD	COMPLETE — GitHub Actions CI runs uv sync --locked, pytest (94 pass; 14 tests that need the gitignored workbooks skip on CI) and scripts/verify_project_ci_checks.py. Green on main in both GitHub repositories. It does NOT run run_all_fybroc_audits (T105.3).
T105	UAT-readiness hardening	PARTIAL — T105.2 partly addressed (sql/00_Deploy_All.sql + scripts/install_database.py backup/restore/schema/compare, verified on a scratch database; no versioned migrator). T105.1, .3, .4, .5, .6 NOT STARTED. Note T105.1 gap: auth.py treats an unset APP_ENVIRONMENT as 'development' (fail-open).
T110	Azure TEST	NOT STARTED — target is Azure Container Apps; the pathway is defined in Section 12B. A stand-in preview exists on Render + Vercel + ngrok (external_testing/); it depends on a developer PC being up and runs the legacy UI.
T120	Telford UAT	NOT STARTED
T130	Indianapolis UAT	NOT STARTED
T140	cross-family UAT	NOT STARTED
T150	UAT corrections	NOT STARTED
P100	performance	PENDING
P110	recovery	PENDING
P120	monitoring	PENDING
P130	security review	PENDING
P140	production infrastructure	PENDING
P150	production publication	PENDING
P160	cutover	PENDING
P170	documentation/training	PENDING
P180	stabilization	PENDING
P190	closeout	PENDING


# 12. Current Project Checkpoint

MASTER ROADMAP
Version:            1.39

Current Phase:      D — Dean Completion (Fybroc frozen; CPQ SPA built in parallel)
Current Milestone:  CPQ SPA improvement work is IN PROGRESS: new features
                    were implemented to improve how the CPQ works, and the
                    overall CPQ functionality is NOT complete yet (Section 12A,
                    part B). Pricing for Dean and Fybroc is implemented from
                    all engineering pricing documentation, and the part-number
                    codes for pump groupings and their spec values are correct
                    (owner-confirmed). Next permitted Dean milestone: D150
                    (Exhaustive Dean Regression) — do NOT start without an
                    explicit go-ahead. The Azure Container Apps deployment
                    pathway is defined in Section 12B.
Status:             D100 + D110 + D120 + D130 + D140 + D145 + D155 complete.
                    F180 signoff is prepared and awaits engineering signature.
                    Everything completed, parked and remaining is listed in
                    Section 12A so a new team member can pick up the work.
                    (Earlier checkpoint detail is preserved in the CHANGE
                    entries below.)

## 12A. Team handoff: completed, in progress, remaining

Written for a new team member. Keep it current: when a milestone exits, move its row
from "Remaining" to "Completed" and bump the version in Section 12.

### How to get running

Follow [SETUP.md](../SETUP.md) (short) or docs/Pump_Configurator_Project_Guide.pdf (full,
with the daily Git + uv workflow). In short: clone from Git, `uv sync --locked`, restore the
database from the owner's `.bak` with `scripts/install_database.py restore`, create `.env`,
`npm run build` in `spa/`, start the API. Git does not contain `workbooks/`, the `.bak` or
`.env`; the project owner supplies the first two.

### A. Completed

| Area | What is done | Evidence |
|---|---|---|
| Platform foundation | M001–M024.2: repository and database, workbook discovery, configuration compiler, identifier architecture, SQL staging, runtime engine, publication, constraints, closed FastAPI service, shared versioned pricing, uv migration, architecture baseline | docs/progress/MilestoneRegister.md |
| Fybroc | F100–F170 complete (config, constraints, SQL-authoritative PN/SKU, Excel oracle, exhaustive regression). Pricing re-done from Rev0.4 for 1500 and 5500: current version FYBROC-REV04-MERGE-20260826-V4 (75,023 rules). Gate: 9 audits, "ALL CORRECTIONS INTACT" | docs/evidence/REV04_PRICING/, scripts/run_all_fybroc_audits.py |
| Dean configuration and numbering | D100–D155: sources reconciled, 206 models, options and STD, codependencies (256 non-seal tuples enforced), SQL-authoritative PN (7 groups), Excel oracle, UI hierarchy | docs/evidence/D100 … D155 |
| Pricing (Dean and Fybroc) | Pricing is implemented for both families from all the pricing documentation provided by engineering. Dean: Pricing Matrix per engineering guidance, DEAN-MATRIX-20260826-V2 (32,586 rules), audit_dean_pricing 37/0 checks every Matrix cell against the database and the API. Fybroc: Rev0.4 1500 and 5500 pricing, FYBROC-REV04-MERGE-20260826-V4 (75,023 rules), audit_fybroc_pricing 11,103/0 and audit_fybroc_5500_pricing 78,153/0. Open engineering questions about individual price cells are in part C, item 5 | docs/evidence/D120/DEAN_PRICING_GUIDANCE_EXIT.md, docs/evidence/REV04_PRICING/ |
| Part-number codes | Owner-confirmed: every field shows the correct code (the segment codes inside the part number) for its pump grouping and for the associated spec value. Backed by the identifier audits (F150 Python/SQL parity 44/44, dean_oracle_compare 15/15 segments matched, audit_dean_wet_end_resolve 32/0, audit_dean_baseplate_combos 23/0). Documented exceptions, not defects in the build: the Cooling Plan and Barrier Plan numbering tables are empty in the engineering workbook (F1, F2) so those segments stay placeholders; the seal segment position and width await owner confirmation; 21 large motor frames have no combination and resolve to 0000 | docs/evidence/D140/, docs/evidence/DEAN_SEAL/, docs/evidence/DEAN_MOTOR/ |
| Dean seal and motor | Seal configuration (cfg.DeanSealSpec, 315,196 rows, seal code in the PN, audit_dean_seal 115/0). Motor numbering (34,084 combinations) and motor price (491 numeric, 33,593 C/F), audit 27/0 | docs/evidence/DEAN_SEAL/, docs/evidence/DEAN_MOTOR/ |
| Dean custom specs | C/F options on 39 groupings, custom-spec lifecycle, seal reference table, governed custom segment codes | docs/evidence/DEAN_REVISION/, docs/evidence/CPQ_ADJUSTMENTS/ |
| CPQ SPA, parts built so far (React, /app) | Phase C quotes UI; U1 accounts, distributor onboarding, loyalty tiers, brand-site routing; U2 configurator and quote workspace with server-owned loyalty math; U3 engineering review queue; Adjustments A1–A7 and A4 (editable lines, customizations, completion gate, order confirmation and PDF, custom codes); U4 engineer-authored quotes with contact and ship-to. These pieces pass their audits, but the CPQ as a whole is NOT complete (see part B) | docs/evidence/CPQ_U1 … CPQ_U4, CPQ_ADJUSTMENTS, PHASE_C |
| Engineering hygiene | Share-ready cleanup; 97 scripts renamed to readable names with a uniform header (rename-only, proven equivalent); install tooling (scripts/install_database.py: backup, restore, schema, compare); SETUP.md and the project guide PDF; GitHub CI fixed and green; `main` is the default branch on both GitHub repositories | docs/RETIRED_SCRIPTS.md, scripts/README.md, SETUP.md |

### B. In progress

**CPQ SPA improvement (in progress, not complete).** New features were implemented to improve
how the CPQ works. The overall CPQ functionality is not finished. Built and audited so far:
accounts and distributor onboarding, loyalty pricing, the configurator and quote workspace,
the engineering review queue, editable quote lines and customizations, order confirmation with
PDF, governed custom segment codes, and engineer-authored quotes (see part A). What is known to
be missing or limited:

| Gap | Detail |
|---|---|
| SPA U5 | Real Entra ID sign-in (today only dev identities work), accessibility, concurrency and regression tests, and the cutover that retires the legacy `/ui` |
| Routing | A quote that mixes Dean and Fybroc lines becomes a routing exception; cross-team reassignment is not enabled |
| Pricing scope | Freight and tax are outside the loyalty-discount base; engineer-authored quotes get 0% loyalty; Dean line pricing needs re-verification now that Dean Matrix V2 is published |
| Custom codes | The BASEPLATE_OPTIONS custom-code space is full (ZZ), so minting fails closed |
| Remaining scope | The owner has said the CPQ is not complete. The remaining feature list must be written down by the owner and added here as milestones (suggested ids: SPA U5, then U6 onward) |

Run the SPA locally with `npm install` and `npm run build` in `spa/`; the API serves it at `/app`.
Its design notes are in docs/design/CPQ_SPA_BASELINE_AND_GAP.md (section 6 is the live phase plan).

**Parked, ready on an explicit go-ahead.** These are prepared and waiting on a decision:

| Item | State | Waiting on |
|---|---|---|
| F180 Fybroc signoff | Document prepared; stale against current pricing | Refresh the document, then engineering signature |
| D150 Dean exhaustive regression | Not started; this is the next permitted Dean milestone | Owner go-ahead |
| Seal codependency enforcement and seal numbering width | 519 seal tuples are not enforced; the 4-leg Seal x Gland x Flush x Barrier rule is not enforced | Engineering seal-vocabulary crosswalk (A1) |
| Azure Container Apps deployment | Pathway defined in Section 12B; nothing is provisioned yet | Owner decision on the database option, and the sign-in work (SPA U5 / T105.1) before any public exposure |

### C. Remaining work, in a suggested order

| # | Item | Type | Blocked by | Done when |
|---|---|---|---|---|
| 1 | Refresh the F180 signoff document and obtain the signature | Dev + engineering | Signature | Signed document names the current pricing version |
| 2 | D150 Dean exhaustive regression | Dev | Go-ahead | Gate ALL CORRECTIONS INTACT plus a Dean batch with 0 errors, evidence doc written |
| 3 | D160 Dean signoff and freeze | Dev + engineering | D150 | Signed document |
| 4 | Engineering answers for Dean (docs/evidence/DEAN_ENGINEERING_QUESTIONS.md): A1 seal vocabulary crosswalk, A2 Standard Confs, C1–C3 motor frame / motor options / motor and seal C/F, D1 RTA3146 price, D2 baseplate keying, E1 two models without A#/D#, F1 Cooling Plan numbering, F2 Barrier Plan numbering, F3 motor main code (partly superseded by Motor Numbering.xlsm; confirm) | Engineering input | Engineering | Each item marked RESOLVED with the decision and date |
| 5 | Dean pricing open items: Bearing Frame Cooling "Steel Tube" has 165 sheet prices but the guidance says priceless; Flange "125# Flat" and Casing Material "(20) Cast Iron" are not in the Matrix; Matrix options the configurator cannot select (Aux Nameplate "Required", Casing Taps "NPT Suction", Impeller Material "(41)"); 8 Matrix duplicate keys that disagree (PH2140 405TS, PH2180 364T/365T/364TS/365TS couplings, DeanLine Support Base 188 vs 305, RTA3146 Formed 326TS 2,209 vs 1,878); "Pump Only" still prices baseplate and coupling | Engineering input | Engineering | Decisions recorded, compiler and profile updated, new price version published |
| 6 | Seal codependency enforcement and seal numbering | Dev | Item 4 (A1) | 519 seal tuples enforced, audits green |
| 7 | Finish the CPQ SPA: define the remaining feature scope with the owner, then SPA U5 (real Entra ID token validation, accessibility, concurrency and regression tests, cutover that retires legacy /ui) and the gaps in part B | Dev + owner | Owner scope and go-ahead | CPQ functionality accepted by the owner, U170 complete, legacy UI retired |
| 8 | Re-verify the U-phase: U100, U110, U130, U140, U150 against current Dean behavior; refresh docs/api/V2-API-Contract.md (it predates the quote, account, review, order and custom-code endpoints) | Dev | None | Evidence docs updated, contract matches the live API |
| 9 | T105 UAT-readiness: .1 make the dev auth bypass fail-closed (an unset APP_ENVIRONMENT must NOT mean development), .2 a versioned schema migrator, .3 run the audit gate in CI, .4 secrets in Key Vault, .5 promotion and rollback runbook, .6 price-adjustment reapply policy | Dev + ops | None | Exit gate in the T105 section above |
| 10 | T110 Azure TEST on Azure Container Apps (pathway in Section 12B), then T120 Telford UAT, T130 Indianapolis UAT, T140 cross-family UAT, T150 corrections | Ops + business | Items 7 and 9 for anything beyond a locked-down test | Signed UAT results |
| 11 | P100–P190: performance, recovery, monitoring, security review, production infrastructure, production publication, cutover, training, stabilization, closeout | Ops | UAT | Section 14 completion definition |
| 12 | Housekeeping: reconcile docs/progress/MilestoneRegister.md with this table (its Phase U and Phase T tables say Complete or Ready where the evidence says partial); explain the missing sql/38; refresh docs/RESUME_POINT.md (it is stale); correct "about 800 MB" to about 400 MB for the backup in SETUP.md and the PDF; fast-forward the local `main` branch on any clone that still points at the old commit | Dev | None | Documents agree with the code |

### D. Working rules for everyone

1. **uv only.** Run Python with `uv run`; add packages with `uv add`; never `pip install`. Use `npm` only in `spa/`.
2. **Milestone exit audit before moving on.** A milestone is not complete, and the next must not start, until: (1) deliverables are listed with checkable success conditions; (2) a re-runnable milestone audit exits non-zero on any failure; (3) `uv run python scripts/run_all_fybroc_audits.py` prints "ALL CORRECTIONS INTACT" (about 25 minutes; port 8080 must be free); (4) isolation counts of the other family's tables are shown before and after; (5) build and tests pass and temporary files are removed; (6) an evidence doc is written in docs/evidence/<MILESTONE>/; (7) this roadmap (version and CHANGE note) and the register are updated; (8) the work is committed and pushed; (9) PASS or FAIL is stated per criterion, and the next milestone waits for a go-ahead.
3. **Small changes stay small.** A one-function or config fix gets a targeted check (the one audit that covers it), a focused commit and no ceremony. A milestone, a schema or loader change, anything that republishes data, or anything crossing the Dean/Fybroc boundary gets the full exit audit.
4. **Corrections are permanent.** Never weaken a prior correction to make new work pass. A regression in the Fybroc gate blocks the work.
5. **Fybroc is frozen** except by explicit owner instruction. Dean changes must be additive and family-scoped.
6. **Scripts** follow one pattern: file name `<verb>_<family>_<subject>.py`, a header docstring (Purpose, Source / inputs, Outputs / side effects, Run, Exit code), descriptive names, no milestone codes in new names.
7. **Git.** Branch from `main`, commit small, run `uv run pytest` first, never commit `.env`, workbooks or `.bak` files, and ask before pushing. CI must be green.
8. **Say what could not be verified.** A command that exits 0 is not proof; read the result line, and list gaps plainly in the evidence doc.

### E. Where things live

| Need | Go to |
|---|---|
| Set up a machine | SETUP.md, docs/Pump_Configurator_Project_Guide.pdf |
| Every script, loader and audit | scripts/README.md |
| Per-milestone status | docs/progress/MilestoneRegister.md |
| Evidence for each milestone | docs/evidence/ |
| Open engineering questions | docs/evidence/DEAN_ENGINEERING_QUESTIONS.md |
| Database tables | docs/database_architecture.md |
| Retired scripts and how to restore them | docs/RETIRED_SCRIPTS.md |


## 12B. Deployment pathway: Azure Container Apps

Status: **DEFINED, NOT PROVISIONED.** Nothing in this section has been run on Azure; the steps
come from the repository as it is today (Dockerfile, settings, auth) and standard Azure
procedure. This is the planned T110 (Azure TEST) route and replaces the Render + Vercel + ngrok
stand-in in `external_testing/`. Verify each step in a test resource group before relying on it.

### Target architecture

```
 Browser ──► Azure Container Apps (FastAPI, port 8080, serves /app and /ui)
                  │  image from Azure Container Registry
                  │  secrets: DB password, CONFIGURATION_TOKEN_SECRET
                  ▼
             Azure SQL (PumpConfiguratorDB)
```

One container serves the API, the SPA at `/app` and the legacy UI at `/ui`, so there is no
separate front-end host. Logs go to Log Analytics; Application Insights comes with P120.

### What the repository already provides

| Piece | State |
|---|---|
| Dockerfile | Exists. Python 3.14 slim image with ODBC Driver 18, installs from `requirements.txt`, listens on `$PORT` (default 8080). Built for the Render stand-in |
| Database login | `src/api/settings.py` supports SQL authentication through `DB_USERNAME` and `DB_PASSWORD` (both or neither), plus `DB_SERVER`, `DB_DATABASE`, `DB_DRIVER`. Windows authentication (the local default) cannot be used from a container. Microsoft Entra / managed-identity database login is NOT supported yet |
| Secrets | `CONFIGURATION_TOKEN_SECRET` (32+ characters) is required; the app refuses to start without it |
| Data | The database is copied with a backup (see SETUP.md). Workbooks are not needed at runtime and `.dockerignore` keeps them out of the image |

### Changes needed before the first deployment

| # | Change | Why |
|---|---|---|
| 1 | Build the SPA inside the image (multi-stage: a Node stage runs `npm ci` and `npm run build`, the final stage copies `spa/dist`). Add `spa/node_modules` and `spa/dist` to `.dockerignore` | `spa/dist` is gitignored, so today's image has no `/app` |
| 2 | Install Python packages from `uv.lock` (`uv sync --locked --no-dev`) instead of `requirements.txt`, or regenerate `requirements.txt` from the lock file and check it matches | The lock file is the source of truth; `requirements.txt` may drift |
| 3 | Check that nothing the API reads at runtime lives in a folder `.dockerignore` excludes (`docs/`, `tests/`, `vba/`) by running the container locally against a test database | Avoids a first-boot failure in Azure |
| 4 | Set `APP_ENVIRONMENT` explicitly. See "Sign-in" below | The login bypass depends on it |

### Steps

1. **Resource group and registry** (Azure CLI, placeholders in angle brackets):
   ```powershell
   az group create -n <rg> -l <region>
   az acr create -g <rg> -n <acrname> --sku Basic --admin-enabled true
   az acr build -r <acrname> -t pump-configurator:<tag> .
   ```
2. **Database.** Choose one, then load the data:
   | Option | Data load | Notes |
   |---|---|---|
   | Azure SQL Managed Instance | Native restore of the `.bak` from Blob Storage (`RESTORE DATABASE ... FROM URL`). The `scripts/install_database.py` backup is the same file | Closest to the SQL Server 2025 source and the path proven in this project; costs more |
   | Azure SQL Database | A BACPAC export/import, or `sql/00_Deploy_All.sql` plus a data copy. A `.bak` cannot be restored here | Cheaper; compatibility with the schema (compatibility level, `READ_COMMITTED_SNAPSHOT`) has NOT been tested |

   Create a least-privilege SQL login for the app (read, write and EXECUTE on schema `cfg`, as in
   `external_testing/DEPLOYMENT.md` Part A). Do not use an admin login.
3. **Container Apps environment and app:**
   ```powershell
   az containerapp env create -g <rg> -n <env> -l <region>
   az containerapp create -g <rg> -n pump-configurator-api --environment <env> `
       --image <acrname>.azurecr.io/pump-configurator:<tag> `
       --registry-server <acrname>.azurecr.io --registry-username <user> --registry-password <pwd> `
       --target-port 8080 --ingress external --min-replicas 1 --max-replicas 2 `
       --secrets db-password=<sql-password> token-secret=<32+ char secret> `
       --env-vars DB_SERVER=<server>.database.windows.net DB_DATABASE=PumpConfiguratorDB `
                  DB_USERNAME=<sql-login> DB_PASSWORD=secretref:db-password `
                  CONFIGURATION_TOKEN_SECRET=secretref:token-secret `
                  API_ENVIRONMENT=<value> APP_ENVIRONMENT=<value>
   ```
   Use the registry admin login only for TEST; switch to a managed identity with the AcrPull role
   for UAT and production. Move the two secrets to Azure Key Vault references (T105.4) before UAT.
4. **Network access to the database.** Allow the app's outbound address in the SQL firewall for
   TEST. For UAT and production use a VNet-integrated environment with a private endpoint.
5. **Smoke test.** Open `https://<app-fqdn>/docs` (the app booted), then `/app` (the SPA loads),
   then call a resolve endpoint for one Dean and one Fybroc model and compare the part number and
   price with the local system.
6. **Regression.** Point a local API at the Azure database (set `DB_SERVER`, `DB_USERNAME`,
   `DB_PASSWORD`, `DB_DATABASE`) and run `run_all_fybroc_audits.py`. Many scripts hard-code a
   `localhost` connection, so full audits against Azure need those scripts to accept a server
   setting first (a small follow-up, not yet done).

### Sign-in: a blocker for any public exposure

- `src/api/auth.py` treats an unset `APP_ENVIRONMENT` as `development`. In that mode the API
  returns a mock **admin** user, and any caller can send an `X-Dev-Assume-Role` header to become
  any role. Anyone who can reach the URL has full access.
- Any other value for `APP_ENVIRONMENT` switches to real token validation, which is not
  implemented: every request that carries a token gets HTTP 501.
- So until SPA U5 / T105.1 delivers Entra ID validation, a TEST deployment must stay private:
  restrict ingress to known IP ranges, or turn on the Container Apps built-in authentication with
  Microsoft Entra so only your organisation's users reach the site. Treat this as a gate, not a
  suggestion.
- Also fix the default so an unset `APP_ENVIRONMENT` is NOT development (T105.1) before UAT.

### Release, rollback and CI/CD

- Each deployment creates a new revision. Roll back by sending traffic to the previous revision.
  Data rolls back by setting the previous `PriceBookVersion` or publication back to current (old
  versions are kept).
- Later (T105.5): a GitHub Actions workflow that signs in to Azure with OIDC, runs
  `az acr build`, then `az containerapp update`. Today CI only tests and checks files.
- The promotion runbook (deploy code, apply schema, publish data, run the audit gate, sign off)
  is T105.5; this section is its Azure-specific part.

### Done when (T110 exit)

The container runs in Azure against an Azure-hosted copy of the database, `/docs`, `/app` and a
Dean and a Fybroc resolve all work, access is restricted as above, secrets are not in the image or
in Git, and the regression gate is green against that database.


CHANGE (v1.39): Roadmap updated with owner statements and the Azure route (docs only; no
code, data or schema change). Recorded: pricing is implemented for Dean and Fybroc from all
engineering pricing documentation; every field shows the correct part-number code for its pump
grouping and spec value (owner-confirmed, with the documented exceptions F1, F2 and the seal
slot); the CPQ SPA received new features to improve how the CPQ works and its overall
functionality is NOT complete (now IN PROGRESS, Section 12A part B, U160 row). Added Section 12B,
the Azure Container Apps deployment pathway (T110), with the pre-deployment changes, the database
choice, the sign-in gate (dev bypass is open until Entra validation exists), and rollback.

CHANGE (v1.38): Roadmap brought up to date for team handoff (docs only; no code,
data or schema change). Section 11 rows corrected to match the evidence: F180 (signoff
document stale vs pricing V4), D120 (V2, 32,586 rules), D150/D160, U100–U170 (U160 is
PARTIAL: SPA built, U5 open; U170 is PARTIAL: Entra validation returns 501), T100 (CI
green after the test-skip and verify_project_ci_checks.py fixes), T105 (partial: install
tooling, fail-open auth default found) and T110. Section 12 checkpoint rewritten and the new
Section 12A lists what is completed, parked, remaining (12 ordered items), the working rules
and where things live. Known disagreement left for the team to reconcile (12A item 12):
docs/progress/MilestoneRegister.md still shows Phase U as Complete and Phase T as Ready.

CHANGE (v1.37): DEAN pricing per engineering pricing guidance (Dean maintenance,
owner instruction; not a milestone advance). Dean Pricing Matrix 'Std Options',
'COUPLINGS', 'Shaft Configuration', 'Base Plates' re-extracted: number = list +
price, X = STD $0, C/F = engineer, blank not published; a priced 'None' option is
an OPTION_CREDIT (list - None price); custom options (Custom, Socket Weld, Overbore,
GFL) not published, custom values (C/F, (XX) Titanium, Seal Reference Table) price
C/F; Grafoil and Sealed are $0; Economy = Formed baseplate; lugs Required = C/F.
New version DEAN-MATRIX-20260826-V2 (id 12, 32,586 rules; V1 kept). Profile
config/pricing_profiles/dean_std_options.json; compile_dean_pricing.py rewritten;
v2_routes.py Dean branch rewritten; audit_dean_pricing.py rewritten. See
docs/evidence/D120/DEAN_PRICING_GUIDANCE_EXIT.md.

CHANGE (v1.36): FYBROC 5500 pricing per engineering pricing guidance (Fybroc
maintenance, owner instruction). Rev0.4 '5500 Pricing' / '5500 Motors' /
'Setting Groups': base price = size + setting (or custom length) + material;
setting-group lookups; shaft x sleeve x setting group (Sleeve N:Q + Shaft X ==
col Z, verified); tailpipe keyed by wetted MATERIAL; wetted hardware and
mounting plate lines; STD zeros; C/F and n/a/'-' per sheet. New version
FYBROC-REV04-MERGE-20260826-V4 (id 11, 75023 rules; V3 kept). New audit
audit_fybroc_5500_pricing 78153/0 added to the gate; gate 9/9 ALL CORRECTIONS
INTACT; isolation counts unchanged. See
docs/evidence/REV04_PRICING/REV04_5500_PRICING_GUIDANCE_EXIT.md.

CHANGE (v1.35): FYBROC 1500 pricing correction per engineering pricing guidance
(Fybroc maintenance, not a milestone advance; explicit owner instruction to
change frozen Fybroc pricing). Price Estimator retired for 1500: base + every
adder from Rev0.4 '1500 Pricing' / '1500 Motors' / 'All Series Pricing'. New
version FYBROC-REV04-MERGE-20260826-V3 (id 10, 62126 rules; V2 kept, not
current). C/F and n/a rows now published; runtime fixes for seal, sleeve,
baseplate hardware, flush, C-face, cyclone, coupling guard, coupling/baseplate
(incl. by-others $0), N/A status, no Tailpipe on 1500; Pump Elastomers on all
series; CPQ Conversion removed (engineering) and audit_fybroc_motor_cpq retired.
audit_fybroc_pricing rewritten 11043/0; gate ALL CORRECTIONS INTACT; Dean
pricing 22/22, seal 115/115; isolation counts unchanged. Follow-up (owner):
'n/a' cells are garbage - 39 n/a price rules deleted and never published, the 13
'1500 Pricing' n/a combinations made unselectable (PricingNA_1500_* feasible
constraints, 4487 -> 4500 Fybroc rows, sheet rows unchanged), Impeller Balance
bridged; audit_fybroc_pricing 11103/0, gate ALL CORRECTIONS INTACT. See
docs/evidence/REV04_PRICING/REV04_1500_PRICING_GUIDANCE_EXIT.md.

CHANGE (v1.34): Dean PN DROPS Additional Options + Testing & Documentation
(D110; ENGINEERING DECISION 2026-08-26; Dean-only PN format change, Fybroc
untouched). Per engineering, Additional Options and Testing & Documentation are
NOT part-number drivers for Dean -> removed the two trailing dash-groups from the
Dean PN, which now ends at the motor group (9 groups -> 7). Example RA3146:
D770-004L-GA01-000S-00000-0000-000000-00-000000 -> D770-004L-GA01-000S-00000-0000-
000000. Implemented in BOTH the Python resolver (src/api/dean_identifier.py: py_pn
+ assemble_pn no longer append -{addl}-{testing}{documentation}; segments still
resolved into payload/debug for reference) AND the SQL assembler
(sql/23_Create_Assemble_Configured_Product.sql DEAN branch CONCAT drops
'-',@d_addl,'-',@d_test,@d_doc; still read for back-compat; re-applied via sqlcmd),
so python==SQL parity holds. Fybroc branch untouched. Cleared 30 stale DEAN
configured products (old 9-group PN; signature-keyed reuse; 0 quote/BOM refs) so
they re-persist in the new format; FYBROC ConfiguredProduct 1196 untouched.
Verified: RA3146/RA2096/CNV206/R5140/RM5140 all 7 groups, parity_ok=True, no '?'.
Regression: audit_dean_wet_end_resolve 32/0, audit_dean_baseplate_combos 23/0,
audit_dean_baseplate_coupling 301/0, audit_dean_flush_plan 15/0,
audit_dean_std_consistency 7/7, audit_dean_config 28/0, audit_dean_codependencies
13/0, run_all_fybroc_audits ALL CORRECTIONS INTACT 9/9 (identifier_parity +
bom_engine + quote_engine PASS - shared SQL proc changed DEAN-branch-only, Fybroc
PN unaffected). FYBROC watermarks unchanged (4487/28/3638, stg 300608). Additional
Options + Testing/Documentation remain selectable config areas, just not PN
drivers. D150 still parked. See docs/evidence/D110/DEAN_D110_PN_DROP_ADDL_TESTING.md.

CHANGE (v1.33): Dean segment PN NEAREST-COMBINATION SNAP (D110; Dean-only runtime
fix in dean_identifier.py + one-time stale-product cleanup; Fybroc frozen). A
chosen Dean series (RA3146) resolved to D770-????-EE01-... : the wet-end 4-char
segment was '????'. Root cause: RA3146's Pump-Constraints STD-seeded wet-end combo
(CASING_MOUNTING='Yoke Foot' with Ductile Iron) is NOT one of the 49,987
enumerated Wet End Numbering combos (that sheet codes the config only with Not
Required/Required), so the exact CombinationKey lookup missed -> _err '????'. Two
authoritative sheets disagree (Pump Constraints STD vs the Numbering combination
table); same class can hit POWER_FRAME + BASEPLATE. FIX (option A, extended to
Power Frame + Baseplate): the DISPLAYED config keeps its authoritative
Pump-Constraints STD; only the PART NUMBER snaps to the NEAREST enumerated
combination's code. Added _seg_parts() + _nearest_seg_code() in dean_identifier.py
(score: anchor field weighted, then #position matches, tie->earliest row;
case-insensitive compare since CombinationKey tokens are original-cased - a bug
caught in verification that otherwise picked 0000); resolve_segments().table()
falls back to the nearest code for WET_END_OPTIONS/POWER_FRAME_OPTIONS/
BASEPLATE_OPTIONS when the exact combo isn't enumerated (never invents a code;
selections not mutated; SQL assembler reads the payload code so python==SQL parity
holds). One-time cleanup: reuse is signature-keyed, so pre-fix persisted products
kept returning stale '????'/'0000' PNs - deleted 122 DEAN products with '????' in
PN (0 quote/BOM refs) + 3 stale '0000' session products; FYBROC ConfiguredProduct
1196 untouched. Verified: RA3146 -> D770-004L-GA01-000S-... parity_ok=True (004L =
correct dist-1 nearest). New audit scripts/audit_dean_wet_end_resolve.py 32/0 (8
models incl RA3146 + row-167+: segments resolve to valid enumerated codes, PN no
'?', python==SQL parity). Regression: audit_dean_baseplate_combos 23/0,
audit_dean_baseplate_coupling 301/0, audit_dean_flush_plan 15/0,
audit_dean_std_consistency 7/7, audit_dean_config 28/0, audit_dean_codependencies
13/0, run_all_fybroc_audits ALL CORRECTIONS INTACT 9/9 (audit_identifier_parity
PASS - Fybroc PN parity intact despite dean_identifier change). FYBROC watermarks
unchanged (4487/28/3638, stg 300608). Disclosed: the snap is numbering-only; where
displayed STD and the coded combo differ on a field it reflects a Pump Constraints
vs Numbering source disagreement (engineering reconciliation item). D150 still
parked. See docs/evidence/D110/DEAN_D110_SEGMENT_NEAREST_SNAP.md.

CHANGE (v1.32): Dean BASEPLATE allowed-combination ENFORCEMENT (D110; Dean-only
runtime change, Fybroc frozen; no DB/schema/loader change). Implemented the
Baseplate Numbering sheet's allowed-combination table (cols C-M, rows 16-1169 =
1153 permutations of the 9 baseplate fields -> 2-char code) as an enforced
allow-list, matching the flush/wet-end/power-frame pattern. The data was already
in place from prior work (BASEPLATE_OPTIONS segment loaded in
stg.SegmentCombinationImport batch 9: 1153 combos, all 9 fields in SelectionsJson,
0 Custom; field_map + SEGMENT_FIELD_ORDER cover the 9 fields; the 9 fields already
configurable/displayed/STD-seeded per v1.31); the ONLY missing piece was
enforcement. FIX: added "BASEPLATE_OPTIONS" to the combo_allowlists loop in
v2_routes._load_constraint_context (now WET_END_OPTIONS, POWER_FRAME_OPTIONS,
FLUSH_PLAN, BASEPLATE_OPTIONS) -> _apply_constraints restricts each baseplate field
to values reachable in >=1 of the 1153 enumerated combinations (fails open
per-field, STD-protected, Dean-only). New audit scripts/audit_dean_baseplate_combos.py
23/0 (options DB==sheet 9 fields incl C/F; 1153 combos == sheet, all 9 fields in
SelectionsJson, 0 Custom, code set matches; live: dependent fields subset of
reachable under Formed, NONE within domain, on-sheet Formed combo resolves no
conflict). Regression: audit_dean_baseplate_coupling 301/0, audit_dean_flush_plan
15/0, audit_dean_std_consistency 7/7, audit_dean_config 28/0,
audit_dean_codependencies 13/0, run_all_fybroc_audits ALL CORRECTIONS INTACT 9/9.
Runtime-only (no DB write) -> FYBROC watermarks unchanged (4487/28/3638, stg
300608). Disclosed: BASEPLATE_TYPE C/F (Custom) has no enumerated combo code
(allow-list fails open; C/F downstream is the standing pending item). D150 still
parked. See docs/evidence/D110/DEAN_D110_BASEPLATE_COMBINATIONS.md.

CHANGE (v1.31): Dean BASEPLATE + COUPLING always-applicable fix (D110; Dean-only
runtime change, Fybroc frozen; no DB/schema/loader change). Reported: the 9
Baseplate fields (BASEPLATE_TYPE, DRIP_PAN, ALIGNMENT_LUGS, LIFTING_LUGS,
LEVELLING_SCREWS, GROUNDING_LUG, GROUT_HOLE, ISOLATION_PADS, STILTS) were not
displayed/STD-seeded for the majority of Dean series. Root cause (runtime, data was
correct): PUMP_CONFIGURATION bundle gating dropped Baseplate/Coupling/Motor fields
when the bundle excluded them, but the STD bundle for most models is 'Pump Only' /
'Pump and Motor' -> all baseplate+coupling fields dropped, though the Pump
Constraints sheet marks them STANDARD (NONE/Not Required) on EVERY model. User
decision: option A (Pump Constraints authoritative -> always applicable + STD-seed)
extended to Coupling; Motor stays bundle-gated. FIX in src/api/v2_routes.py: added
DEAN_BUNDLE_GATED_COMPONENTS={"MOTOR"}; _dean_pump_config_excluded_fields and
_dean_excluded_components now gate ONLY Motor, so Baseplate (9) + Coupling
(COUPLING_TYPE, COUPLING_GUARD) are never excluded -> always display + STD-seed.
Refines the D145 macro bundle-gating (now Motor-only for these fields). New audit
scripts/audit_dean_baseplate_coupling.py 301/0 (7 series: each field displayed,
STD seed == sheet STD, allowable subset of sheet + STD present; FRAME_SIZE still
motor-gated). Regression: audit_dean_std_consistency 7/7, audit_dean_flush_plan
15/0, audit_dean_config 28/0, audit_dean_codependencies 13/0, run_all_fybroc_audits
ALL CORRECTIONS INTACT 9/9. Runtime-only (no DB write) -> FYBROC watermarks
unchanged (4487/28/3638, stg 300608); _dean_* gating is Dean-only. Disclosed:
DRIP_PAN still offered only on its 127 sheet-marked models (C/F placeholder
elsewhere) = correct; some per-field X options (COUPLING_GUARD C/F, BASEPLATE_TYPE
API/Formed) are narrowed by codependency/combination in the full STD context =
correct (field still displays, STD always valid). D150 still parked. See
docs/evidence/D110/DEAN_D110_BASEPLATE_COUPLING_DISPLAY.md.

CHANGE (v1.30): Dean FLUSH PLAN made fully configurable + 185-combination
enforcement (D110; Dean-only, Fybroc frozen). Implemented the Flush Plan
Numbering sheet's options (cols D-H) + 185 allowed combinations (rows 27-211) as
a configurable, constraint-enforced area. User scope: option A (all 5 flush fields
selectable) + choice (i) (Flush Plan keeps per-model Pump Constraints options) +
Custom->C/F as a configurable customer-request choice. Changes: (1)
d110_load_dean_config_v01.py adds 4 canonical codes (FLUSH_PLAN_ROUTING,
FLUSH_CONNECTIONS, FLUSH_TEMPERATURE_RANGE, FLUSH_COOLING_MEDIA), loads them as
series-level option domains for all 37 series (Custom->C/F) + a per-series
FLUSH_PLAN 'C/F' option -> cfg.SeriesFieldOption DEAN 48063->48507 (+444). (2)
load_dean_identifier_to_sql.py FLUSH_PLAN segment field_map now maps all 5 flush
fields so each of the 185 combos carries all 5 in SelectionsJson (Custom->C/F,
0 left); numbering batch 9. (3) dean_identifier.py SEGMENT_FIELD_ORDER gains
FLUSH_PLAN (5 fields); resolve_flush is exact-combination-aware when all sub-fields
chosen (else plan-STD fallback, never invents a code). (4) v2_routes.py adds
FLUSH_PLAN to the combo_allowlists enforcement loop (constrains the 5 flush fields
to reachable combos, fails open per-field, Dean-only) + the 4 sub-fields to the
Dean UI 'Flush / Barrier / Cooling Plan' group. New audit
scripts/audit_dean_flush_plan.py 15/0 (options DB==sheet all 37 series; 185 combos
with all 5 fields, codes match; live: sub-fields subset of reachable under P1200,
off-combo media pruned, on-sheet combo resolves no conflict). Regression:
audit_dean_std_consistency 7/7, audit_dean_config 28/0, audit_dean_codependencies
13/0, run_all_fybroc_audits ALL CORRECTIONS INTACT 9/9 (incl identifier parity +
BOM/quote). FYBROC watermarks unchanged (FeasibleConstraint 4487, ConstraintFieldMap
28, SeriesFieldOption 3638, stg 300608). Disclosed: the 7 extra Seal Guard plans in
the Numbering options but not Pump Constraints are NOT added to Flush Plan (choice
(i)); C/F downstream quote/numbering handling is the standing pending-engineering
item. D150 still parked (further config work precedes it). See
docs/evidence/D110/DEAN_D110_FLUSH_PLAN.md.

CHANGE (v1.29): Dean STD-CONSISTENCY fix (D110; Dean-only runtime constraint
fix, Fybroc frozen; no DB/schema/loader change). Reported: CNV206/1X1.5X6 showed
Cooling Plan STD as incompatible with the standard selection though the sheet
marks it STD-compatible. Root cause (runtime, NOT a parse bug): the Dean
Codependencies sheet stacks several sub-blocks in the same two columns; the
'Casing Mounting' sub-block is source-vocabulary-inconsistent (its COOLING_PLAN=
NONE row allows cooling-plan piping accessories, not casing-mounting values, and
has no (NONE,NONE) row), so _apply_constraints' allow-list pruned CASING_MOUNTING=
NONE (the sheet STD) -> false 'CASING_MOUNTING conflicts_with COOLING_PLAN'. New
audit scripts/audit_dean_std_consistency.py showed the problem was WIDESPREAD
(0/7 sample pre-fix) across CASING_MOUNTING<->COOLING_PLAN, BEARING_LUBRICATION<->
OILER_OPTIONS, BEARING_LUBRICATION<->BEARING_SEAL, plus a numbering-combination gap
(RM5140 Yoke Foot). FIX: a field's authoritative Pump-Constraints STD value is
never pruned by a constraint (STD is by definition a valid shippable config);
added std_defaults protection to _apply_constraints' feasible allow/deny block AND
the Dean numbering-combination block, threaded from /evaluate + resolve-state.
SCOPED DEAN-ONLY after the first (universal) version regressed Fybroc
(audit_feasible_constraints 43/1: CT20 MotorControl x ShaftGrounding) — Fybroc
field defaults CAN be legitimately pruned, so Fybroc passes std_defaults=None
(byte-for-byte unchanged). Non-STD enforcement intact (Dean fail-closed still
prunes 3 CASING_GASKET). Verified: audit_dean_std_consistency --all 206/206;
CNV206/1x1.5x6 conflicts=[]; RM5140 Yoke Foot kept; audit_dean_config 28/0;
audit_dean_codependencies 13/0; run_all_fybroc_audits ALL CORRECTIONS INTACT 9/9;
FYBROC watermarks unchanged (4487/28/3638). Pending: full source reconciliation of
the vocab-mismatch Codependencies sub-blocks (same class as deferred seal A1). D150
not started. See docs/evidence/D110/DEAN_D110_STD_CONSISTENCY_FIX.md.

CHANGE (v1.28): Dean CONFIG FIELD-ACCURACY AUDIT (all fields) + Custom->C/F
relabel (D110; Dean-only data change, Fybroc frozen). Proved the DB
cfg.SeriesFieldOption (DEAN) is a BYTE-EXACT image of the authoritative
PumpConfiguration_Logic_0.1.xlsm "Pump Constraints" sheet across EVERY
(series,size,field): new scripts/audit_dean_config_accuracy.py independently
re-parses the sheet as oracle (shares only the norm_label/_norm_value
canonicalization contract) and diffs cell-for-cell -> 8/0, 0 MISSING, 0 EXTRA,
0 STD/marker mismatch, 0 field-presence diffs (206 models, 37 series, 68 mapped
fields, 48,157 raw STD/X cells -> 48,063 distinct rows, STD 11,786==11,786; 94
duplicate value-header columns collapse). Per user clarification, sheet value
"Custom" (customer-request option outside the standard offering) is relabeled to
C/F (Contact Factory) in loader _norm_value() -> applies to BOTH per-model option
rows AND codependency legs: 2,329 'Custom' SFO rows across 20 fields (all X, never
STD) became 'C/F', and 4 non-seal codep legs (CASING_TAPS/CASING_GASKET/
IMPELLER_TRIM) became 'C/F'; totals unchanged (SFO 48,063; FeasibleConstraint 256).
DB==sheet audit still 8/0 after relabel. New scripts/audit_dean_config_accuracy_live.py
proves the API projects the data (6/6 models incl. row-167+ RM5140; 286 STD-exact
+ 326 no-leak checks, 0 fail). Regression: audit_dean_config 28/0,
audit_dean_codependencies 13/0, run_all_fybroc_audits ALL CORRECTIONS INTACT 9/9;
FYBROC watermarks unchanged (FeasibleConstraint 4487, ConstraintFieldMap 28,
SeriesFieldOption 3638). Pending-engineering (disclosed): C/F downstream
quote/numbering logic not yet built; BARRIER_PLAN has no per-model STD/X by design
(governed by deferred seal quad A1); 519 seal codep tuples still deferred. D150 not
started. See docs/evidence/D110/DEAN_D110_FIELD_ACCURACY_AUDIT.md.

CHANGE (v1.27): Dean CONFIGURATION RE-EXTRACT CERTIFICATION (D110, verify-only; no
schema/loader/data/runtime change). On user request ("re-extract Dean's
configuration ... STD and allowable ... datasheet: Pump Constraints" + explicit
67-group column map; row range "the full load: 4–209: full sheet"), re-ran the
authoritative loader scripts/d110_load_dean_config_v01.py against
PumpConfiguration_Logic_0.1.xlsm "Pump Constraints". Confirmed the loader already
implements the user's exact column map (A/B/C identity; 68 row-2 groups, 0 skipped
— e.g. Pump Config E–L, Pump Material N–V, Casing Material X–AF, Impeller Trim
CN–GH=99, Seal Type JX–LC=32, Frame Size RC–UH=84, Crating WA–WE) over the full
sheet (data rows 4–209 = 206 models). Dry-run 206 models / 37 series / 68 fields /
11,786 STD cells / 0 unmapped. Real Dean-only reload reproduced the published
baseline EXACTLY (cfg.SeriesFieldOption DEAN 48,063; FeasibleConstraint DEAN 256 =
251 2-leg + 5 3-leg; 519 seal tuples still DEFERRED pending A1 crosswalk) —
git status clean, ZERO file/DB diff. Live resolve-state verified for RA3146,
PH2110, DL200, R5140, and the row-167+ models RM5140 + Deanline (all valid, SIZE
present, STD seeded, no empty-option dead ends). audit_dean_config 28/0;
audit_dean_codependencies 13/0 (FYBROC FeasibleConstraint unchanged 4487);
run_all_fybroc_audits ALL CORRECTIONS INTACT 9/9; FYBROC row counts unchanged
(Feasible 4487, SFO 3638, CFM 28). Casing Heat Jacket + Shipping Gasket remain
offered options that do NOT drive the wet-end PN (unchanged, separate). D150 still
not started. See docs/evidence/D110/DEAN_D110_CONFIG_REEXTRACT_CERTIFICATION.md.

CHANGE (v1.26): Dean Codependencies CERTIFICATION (D155, verify-only; no
schema/loader/data/runtime change). Certified that the authoritative PCL v0.1
`Codependencies` sheet (PumpConfiguration_Logic_0.1.xlsm, B1:BA171, 775 allow-
tuples) is correctly enforced as Dean cross-constraint dependencies: 256 non-seal
tuples (251 two-leg + 5 three-leg) live in cfg.FeasibleConstraint and match the
workbook EXACTLY (count + leg distribution derived by re-parsing the sheet, not
hardcoded). The 519 seal-related tuples remain DEFERRED (held out of enforcement)
pending the A1 seal-vocabulary crosswalk — the Codependencies sheet uses long
descriptive seal names while Pump Constraints uses short canonical names (e.g.
`Type N`), so enforcing them would prune seal options to a dead end; seal stays
omitted-not-discarded. NO enforced row touches a seal field; the only 4-leg quad
(Seal Option × Gland Type × Flush Plan × Barrier Plan) is correctly not enforced.
New re-runnable audit scripts/audit_dean_codependencies.py (13/0): DB==workbook
non-seal enforced (256), leg dist {2:251,3:5}, 0 seal-field rows, 519 held-out
accounted, all legs mapped in ConstraintFieldMap, FYBROC FeasibleConstraint 4487
unchanged, live fail-closed (CASING_MATERIAL=none -> CASING_GASKET prunes 3/13),
no dead ends. audit_dean_config 28/0; run_all_fybroc_audits ALL CORRECTIONS INTACT
9/9. Dean phase advances D145 -> D155; D150 still not started. See
docs/evidence/D155/DEAN_D155_CODEPENDENCIES_EXIT.md.

CHANGE (v1.25): Dean configurator UI SELECTION-HIERARCHY REARRANGEMENT
(D145, presentation-only; no schema/loader/data change). Aligned the Dean UI field
ORDER + GROUPING to the authoritative Dean Data Sheet Rev 2 (Smart Number B3:AL26 +
Data Sheet B12:I71 + Dean Pump Specification Sheet): added a Dean-specific field
hierarchy + the authoritative 10 groups (Pump Information, Impeller, Power Frame,
Coupling, Pump Seal, Flush/Barrier/Cooling Plan, Motor, Baseplate, Testing &
Documentation, Additional Options), delivered as an ADDITIVE `field_groups`
response field on /configurations/evaluate + /configurations/resolve-state
(default [] -> back-compatible; empty for non-Dean). Ordering is family-aware
(_order_fields/_hierarchy_rank take family; Fybroc byte-unchanged). Empty/unbuilt
authoritative fields render as C/F placeholders (Motor beyond FRAME_SIZE, Testing &
Documentation, Barrier Plan); fields a PUMP_CONFIGURATION bundle excludes are
OMITTED (not C/F); identity fields (SERIES/SIZE/ALT_SIZE) are owned by the
Series/Size selectors, not the grid. UI (ui/configurator.html) renders group
headers + disabled C/F rows for Dean, flat (unchanged) for Fybroc. PN assembly /
parity / certified PCL v0.1 numbering UNCHANGED (presentation only). Verified:
milestone audit scripts/audit_dean_ui_rearrange.py 40/40 (PH2110/DL200/RA3146/
R5140); run_all_fybroc_audits ALL CORRECTIONS INTACT 9/9; Dean baselines unchanged
(SFO 48063 / Feasible 256 / 206 models / 37 series); imports OK; temp scripts
cleaned. Dean phase advances D140 -> D145; D150 still not started. See
docs/evidence/D145/DEAN_D145_UI_REARRANGE_EXIT.md.

CHANGE (v1.24): Dean PCL v0.1 numbering-authority CERTIFICATION (verify-only; no
data/schema/code change). Certified that PumpConfiguration_Logic_0.1.xlsm (its
Module1/Module2 numbering macros) is the authoritative, LOADED source for the Dean
configuration build-up — adoption was already implemented under the D140 re-base
(scripts/load_dean_identifier_to_sql.py loads the 6 numbering sheets via header-search
Module1/2 semantics; src/api/dean_identifier.py resolves segments with python==SQL
parity). DB-verified: stg.SegmentCombinationImport DEAN batch id=5 (hash
cc1fab74...706e, 106,892 rows) — WET_END 49987, POWER_FRAME 55452, BASEPLATE 1153,
FLUSH_PLAN 185, IMPELLER 24, MOTOR_FRAME 91; cfg.PumpModelReference DEAN 206 models /
37 series (A#->D#). Bounded live parity probe 12/12 PASS (base_identifier correct 12/12;
parity_ok 0 fails; segment codes from the loaded tables; only wet_end/power_frame '?'
= disclosed A2 Standard-Confs external-DB gap). Isolation: run_all_fybroc_audits ALL
CORRECTIONS INTACT 9/9; baselines unchanged (Dean SFO 48063 / Feasible 256; pricing
FYBROC 56355 / DEAN 9874). Documented engineering gaps (NOT dev defects): Cooling Plan
Numbering empty (F1), Barrier Plan 0 rows (F2), Motor main code inert 000 (F3), Standard
Confs (A2) + Seal code (A1) external Access DBs not provided. Full-stride
audit_dean_identifier is the D150 exhaustive step (run out-of-band; ~17s/model). Dean
phase status UNCHANGED (D140 current; D150 not started). See
docs/evidence/D100/DEAN_PCL_V01_NUMBERING_CERTIFICATION.md.

CHANGE (v1.23): Architecture review + UAT-readiness hardening backlog recorded
(docs only; no code/data/schema change). Confirmed the stack: FastAPI + Uvicorn +
Pydantic v2 API; SQL Server via raw pyodbc in the runtime hot path and SQLAlchemy
CORE (text()) in the repository layer — NO ORM (no mapped entities); logic lives in
SQL DDL + stored procs. SQL-injection posture verified: parameterized queries
everywhere (? / named binds), no string-interpolated SQL in v2_routes, param-bound
stored procs, Pydantic boundary validation. Evaluated and REJECTED a Tortoise-ORM
switch (Tortoise has no SQL Server support -> would force a Postgres migration +
rewrite of the stored-proc/set-based core the audits depend on; if an ORM is ever
wanted, SQLAlchemy ORM is the lower-risk path since it is already a dependency and
keeps MSSQL). Added Phase-T milestone T105 (UAT-Readiness Hardening) with 6 tracked
items: T105.1 fail-closed dev auth-bypass guard; T105.2 schema migration tooling
(sqlpackage/DACPAC or Alembic); T105.3 run run_all_fybroc_audits in CI as a required
pre-UAT gate (CI today = uv sync + pytest + non-empty-SQL check + import check only);
T105.4 secrets to Key Vault; T105.5 DEV->UAT promotion + rollback runbook; T105.6
decide price-adjustment auto-reapply-after-republish policy. Status table + T100 note
updated. No milestone objective redefined. Dean phase status UNCHANGED (D140 current;
D150 not started).

CHANGE (v1.22): Targeted price-adjustment procedure (both families). Added
sql/19_Create_Price_Adjustment.sql: price.usp_ApplyPriceAdjustment applies a PERCENT
change to price.PriceRule.Amount for the CURRENT (IsCurrent) price book version,
scoped @ScopeType=ALL_FAMILIES|FAMILY|SERIES (+ optional @ComponentCode child; NULL=all).
Model: a pump SERIES (Fybroc 1500, Dean PH2110, ...) is the parent, its priced
COMPONENTS are the children — a FAMILY/SERIES scope with no component cascades to all
child rows. @DryRun=1 (default) previews + writes nothing; @DryRun=0 updates in a txn and
audits every change in price.PriceAdjustment (header) + price.PriceAdjustmentRow (per-rule
old/new), so changes are traceable + reversible. FAMILY/SERIES are family-isolated;
ALL_FAMILIES is the only cross-family scope. Validation THROW 52001-52007 (incl pct<=-100
guard, empty-target guard). SeriesCode match handles '1530 (ANSI)'. Thin CLI
scripts/apply_price_adjustment.py (defaults to dry-run). VERIFIED: scope counts (ALL 66229
= FYBROC 56355 + DEAN 9874; FYBROC/1500 all=5193, +SHAFT=38), real +10% round-trip reverted
to byte-identical, DEAN untouched under FAMILY scope, CLI preview + validation. Gate ALL
CORRECTIONS INTACT 9/9; pricing UNCHANGED (mechanism only, 0 live adjustments; FYBROC 56355
/ DEAN 9874 at baseline). price.PriceRule is the table to update; this proc is the supported
entrypoint. Dean phase status UNCHANGED (D140 current; D150 not started). See
docs/evidence/PRICING/PRICE_ADJUSTMENT_PROCEDURE.md.

CHANGE (v1.21): FYBROC 1500 Pricing series-attribution correction (Vibration/Sound
Testing). The Rev0.4 '1500 Pricing' sheet is authoritative for the 1500 series (every
block stamps Series='1500'); the 5500 Pricing sheet legitimately has its own testing
blocks. The previously published pricing (FYBROC-REV04-MERGE-20260914-V1) was STALE:
VIBRATION_TESTING and SOUND_LEVEL_TESTING existed only under 5500, with the 1500 rows
MISSING (so 1500 vibration/sound resolved to C/F). Root cause: data staleness, not a
code bug — re-running the current compiler produces both 1500:57 + 5500:57 for each
(+114 candidates). FIX: recompile (compile_fybroc_rev04_pricing --all --found-only) +
re-merge (merge_rev04_over_price_estimator) + re-publish a NEW family-safe FYBROC version
FYBROC-REV04-MERGE-20260826-V2 (PriceBookVersionId 9, 56355 rules, supersede-not-delete;
old version retained IsCurrent=0). Verified: VIBRATION_TESTING & SOUND_LEVEL_TESTING now
[1500:57, 5500:57]; live 1500/1x1.5x6 witnessed vibration=\$3045 / sound=\$3045 (were
C/F), matching the sheet (DH-DK, DM-DP: 0/1395/3045); audit_fybroc_pricing extended +12
sheet-derived testing asserts (47/0, sheet read widened to col 126); gate ALL CORRECTIONS
INTACT 9/9; DEAN pricing 9874 UNCHANGED (publisher superseded only FYBROC); imports OK.
Dean phase status UNCHANGED (D140 current; D150 not started). See
docs/evidence/REV04_PRICING/REV04_1500_TESTING_SERIES_FIX_EXIT.md.

CHANGE (v1.20): FYBROC Suction Discharge Taps pricing bridge (V6 'Pump Options -
Horizontal' E3:E4 field -> Rev0.4 '1500 Pricing' CS-CV adder). The selected option
now resolves to the sheet price; unpriced series show C/F. ROOT CAUSE: the runtime
pricing lookup matched the SELECTABLE value ('no suction discharge taps' /
'suction discharge taps') against the PRICING value ('Not_Supplied_by_Fybroc' /
'Supplied_by_Fybroc') with only case/space/underscore normalization -> no match ->
silent C/F, even though the 38 priced rows ($0 / $1041 per 1500 size) existed and
were correct. FIX (src/api/v2_routes.py, runtime-only, no data reload): the pricing
lookup now consults config/runtime_profiles/fybroc_value_equivalences.json (the same
reconciliation the config engine uses) via a module-level _value_equivalence_map +
_EQUIV_FIELD_ALIAS (SUCTION_DISCHARGE_TAPS->SUCTION_DISCHARGE) + prefix-alias handling
for '*'-marked STD values; _price_component tries the raw selection value plus all
equivalence-group members. BONUS: Casing Drains now also resolves via the same bridge
(was silently C/F). Verified: 1500 not-supplied->$0 / supplied->$1041 across sizes;
2530 (no pricing) -> C/F placeholder; audit_fybroc_pricing extended with 8 sheet-derived
suction/discharge asserts (35/0, was 27/0); gate ALL CORRECTIONS INTACT 9/9; FYBROC
56241 / DEAN 9874 pricing rules unchanged (runtime-only, no republish); imports OK.
KNOWN GAP (disclosed): Cyclone Separator stays C/F (its priced label isn't in its
equivalence group - a data reconciliation item). Dean phase status UNCHANGED (D140
current; D150 not started). See
docs/evidence/REV04_PRICING/REV04_SUCTION_DISCHARGE_PRICING_EXIT.md.

CHANGE (v1.19): FYBROC Rev0.4 "1500 Motors" — CPQ Conversion2 motor display
descriptor implemented (motor pricing authority already published; no reload). A
read-only probe of the '1500 Motors' sheet (header row 2, data 3-144002 = 144000
rows, cols B-N incl L=CPQ Conversion2, M=HpRPM, N=Price; only 151 priced, rest C/F)
verified CPQ Conversion2 == "{Motor Enclosure}---{Motor Efficiency}---{Motor
Voltage}---{Motor Hertz}" for ALL 144000 rows (0 mismatches; 18 distinct values) -
a pure function of 4 fields, NOT Hp/RPM/etc. So it is DERIVED at runtime (no 144k
reload). Implemented in src/api/v2_routes.py resolve flow: _CPQ_DISPLAY sheet-cased
token map (enclosure tefc->TEFC/tefc sd->TEFC SD/ieee 841->IEEE 841; efficiency
pe->PE; voltage/hertz passthrough) + _cpq_conversion2(); surfaced as (a) pricing[]
Motor 'cpq_conversion', (b) component_pricing[] Motor 'selection' (so the existing
UI renderPricing shows it), (c) top-level resolve key 'motor_cpq_conversion'
(present even when the motor is C/F). Persisted in quote-line pricing lineage.
DEAN-safe (helper returns None absent the 4 Fybroc motor fields; no DB write, no
publication). New re-runnable guard scripts/audit_fybroc_motor_cpq.py (sheet-derived
expectations across all 18 combos incl TEFC SD/IEEE 841 casing) = 37/0, wired into
run_all_fybroc_audits.py as audit #9. Verified: gate ALL CORRECTIONS INTACT 9/9;
FYBROC pricing 56241 / DEAN 9874 unchanged (runtime-only); imports OK. KNOWN GAP
(disclosed): only 151/144000 motor combos are priced (rest C/F by source); CPQ is
derived not stored (guarded by the sheet-derived audit). Dean phase status UNCHANGED
(D140 current; D150 not started). See
docs/evidence/REV04_PRICING/REV04_1500_MOTORS_CPQ_EXIT.md.

CHANGE (v1.18): FYBROC Rev0.4 "1500 Pricing" authority VERIFIED + base-pump
pricing correction. The Rev0.4 1500 Pricing datasheet is confirmed authoritative
and correctly published: a read-only probe detected all 24 pricing blocks (base
price + VR-1 helper + 22 material/option adder/seal/coupling/baseplate tables)
via the compiler's own row-3-description block detector, reconciled against the
request spec (which had column transcription errors: Baseplate Hardware=BE-BH not
AY-BC; the only Flange Type block=BY-CB; Flush at CI-CL mislabeled). The G-I
"VR-1 Base Price" helper is byte-redundant with the main table's VR-1 (Standard)
rows and correctly not double-published. Data already lived in the current
publication FYBROC-REV04-MERGE-20260914-V1 (56241 rules); NO republish. CORRECTION
(runtime): src/api/v2_routes.py base-pump material matching aliased a plain 'vr-1'
selection onto the pricier VR-1A row (broad '%vr-1%' pattern tried first),
over-pricing every VR-1 pump (e.g. 1x1.5x6 returned 8666 instead of 4987). Fixed
with exact per-material anchored patterns (vr-1->'vr-1 (standard)', vr-1a->'vr-1a',
vr-1v->'vr-1v', ey-2, *bpo/dma exact; plain vr-1 fallback '%vr-1 (%' never bare
'%vr-1%'). Published DB rows were already correct; DEAN unaffected (own family
branch). New re-runnable guard scripts/audit_fybroc_pricing.py (expectations
derived from the sheet, not hardcoded) = 27/0 across 4 sizes x 6 materials + adders,
wired into run_all_fybroc_audits.py as audit #8. Verified: gate ALL CORRECTIONS
INTACT 8/8 (quote audit now shows 1500 unit=4987, was 8666 pre-fix); FYBROC pricing
rules 56241 and DEAN 9874 unchanged (runtime-only fix, no republish); imports OK.
KNOWN GAP (disclosed): adders don't gate pricing status (found/partial keyed on
base+seal only); SEAL often C/F for horizontal; only base+Shaft/Gland/Flange
adders cross-checked vs sheet so far. Dean phase status UNCHANGED (D140 current;
D150 not started). See docs/evidence/REV04_PRICING/REV04_1500_PRICING_EXIT.md.

CHANGE (v1.17): FYBROC Rev0.4 Motor Constraints authority + enforcement VERIFIED
(no code/data change needed). The Rev0.4 `Motor Constraints` datasheet is
confirmed authoritative and correctly enforced: the extractor
(compile_fybroc_motor_constraint_model.py) reproduces the real sheet layout
exactly — 19 blocks, per-series start columns from the row-2 banners
(1500/1600=B, 1530/1630=T, 2530=AH, 3000=AV, 5500=BJ, 5530=BX), each mini-table
3 cols (Dim1, Dim2, Allowed?) with dynamic row extents — totalling 3278 rows,
byte-identical to what is already in cfg.MotorConstraint (FYBROC=3278, DEAN=0,
active pub). Value semantics are pure ALLOW-LIST (each Allowed? column is a single
token — 'Allowed' or 'X' — with no deny rows; present row = allowed), and the
runtime index-builder + _apply_constraints enforce it as such. Two transcription
errors in the request spec were reconciled AGAINST the sheet (code was already
correct): 3000 is at AV not AH (AH–AR is 2530), and 1500/1600 Alt×HpRpm has an
Allowed? column at H (F–H, 3 cols). Verified: extractor re-run = byte-identical
model; audit_motor_constraints 91/0; 5530 targeted probe 0 leaks + walk complete;
run_all_fybroc_audits ALL CORRECTIONS INTACT 7/7; Dean isolated (Feasible 256, SFO
48063, MotorConstraint 0 unchanged); Fybroc MotorConstraint 3278 / FeasibleConstraint
4487 unchanged; imports OK. KNOWN GAP (disclosed, pending engineering): the
F_MotorHpRpm×F_Motor Type block (1500/1600, 170 rows) is loaded but INERT — the
configurator has no single MOTOR_TYPE field (motor type is decomposed), so that
allow-list is stored but not enforced. Standing audit does not yet sweep 5530
(verified this slice by targeted probe; recommend adding to SERIES list). Dean
phase status UNCHANGED (D140 current; D150 not started). This CHANGE also carries
the previously-unpushed effort-mode steering commit (e117b1d) to both remotes.
See docs/evidence/REV04_CONSTRAINTS/REV04_MOTOR_CONSTRAINTS_EXIT.md.

CHANGE (v1.16): FYBROC Rev0.4 29-ConstraintTable conformance verified + one
correction. Confirmed against the authoritative spec that all 29 ConstraintTables
in the Rev0.4 Feasible Constraints sheet are extracted, loaded into
cfg.FeasibleConstraint (family-scoped), and ENFORCED per their fields + allow-vs-
not-allowed semantics (deny tables prune; allow-list tables restrict target to
the listed set within the governed domain; 3-leg CT21 Alt Size×Pump Material×
Length; blank Allowed? = allowed for the real CT21/25/26 escape-hatch combos;
ConstraintFieldMap covers all 28 field labels). ONE gap found + fixed: CT24
(Tailpipe Option × Tailpipe Length) left TAILPIPE_LENGTH fully selectable when
TAILPIPE_OPTION='not supplied by fybroc' (no allowed length rows for that
context). Fix: TAILPIPE_LENGTH is now conditionally NOT-APPLICABLE unless
TAILPIPE_OPTION='supplied by fybroc' (src/api/v2_routes.py _applicable_fields,
mirroring the WETTED_HARDWARE_SELECTION gate; Fybroc-only, Dean has no
TAILPIPE_OPTION). audit_feasible_constraints.py extended to 44/44 with per-table
coverage + CT24 applicability + CT21 3-leg asserts (no prior assert weakened).
Verified: run_all_fybroc_audits ALL CORRECTIONS INTACT 7/7; Fybroc/Dean row
counts unchanged (enforcement-code-only change, no data reload); Dean isolated.
Dean phase status UNCHANGED (D140 current; D150 not started). See
docs/evidence/REV04_CONSTRAINTS/REV04_29_TABLES_CONFORMANCE.md.

CHANGE (v1.15): FYBROC constraint/config authority moved to
`Fybroc Configuration Rev0.4.xlsx` (supersedes Rev0.3). A full workbook-wide
cell-level diff proved the enforced constraint/config content is BYTE-IDENTICAL
between Rev0.3 and Rev0.4 (Constraints combination matrix, all 29 Feasible
ConstraintTables incl. CT24 Tailpipe Option×Length, Constraint Index, Motor
Constraints, Hierarchy, and the Selections X/STD grid rows 2-678). Rev0.4's real
differences are pricing (already adopted via price publication
FYBROC-REV04-MERGE-20260914-V1), notes, added pricing/motor/UI sheets, and a
Combine-Variables column reshuffle + a MotorType header rename - all handled so
the loaded data is unchanged. The constraint/selections/motor compilers were
repointed to Rev0.4 (compile_fybroc_motor_constraint_model.py made revision-robust
via header-name resolution for the MotorHpRpm mapping + a canonical MotorType
domain name); the regression guard (audit_selections_vs_db.py,
audit_feasible_constraints.py) now cites Rev0.4 with NO asserts weakened. Two
loaders were HARDENED family-safe (load_constraints_to_sql.py and load_all_series.py
previously had un-scoped DELETEs that would have wiped Dean's shared-table rows);
both now delete/insert scoped to PumpFamilyId=FYBROC with isolation assertions.
Publication: cfg.MetadataPublication is shared+not-family-scoped and the content
is identical, so NO new config publication was minted (would disrupt Dean for zero
change); the active publication's Description was annotated with the Rev0.4
authority (scripts/annotate_rev04_config_authority.py). Verified: run_all_fybroc_audits
ALL CORRECTIONS INTACT 7/7; Fybroc row counts unchanged (FeasibleConstraint 4487,
SFO 3638, CombineVariable 112, MotorConstraint 3278); Dean fully isolated
(Feasible 256, SFO 48063 unchanged). Also fixed (separate, same session): the
configuration-dictionary API endpoint leaked the other family's series (missing
PumpFamilyId filter). Dean phase status UNCHANGED (D140 remains the current
milestone; D150 not started). See docs/evidence/REV04_CONSTRAINTS/REV04_CONSTRAINT_SUPERSESSION.md.

CHANGE (v1.14): D140 (Dean Excel Oracle) complete, AND the Dean identifier
numbering + config were RE-BASED onto the new authoritative workbook
PumpConfiguration_Logic_0.1.xlsm (engineering delivered mid-D140; it supersedes
ALL prior Dean constraint/config/numbering sources except seal). The identifier
loader (scripts/load_dean_identifier_to_sql.py) now reads each PN segment's own
numbering sheet by header-search (Permutation..Alphanumeric Code) with literal
zero-padded codes; A#->D# identity from Pump Constraints A/B/C (206 model refs);
one DEAN batch of 106,892 segment rows (WET_END 49,987, POWER_FRAME 55,452,
BASEPLATE 1,153, FLUSH_PLAN 185 [now table-backed], IMPELLER 24, MOTOR_FRAME 91);
the old 428,742-row DEAN batch was removed. The resolver (src/api/dean_identifier.py)
was re-based to the v0.1 field orders, made flush + motor-frame table-backed,
removed the (now-absent) N/A collapse, and emits fixed placeholders for
retained-but-unbuilt segments (Barrier/Cooling/Testing/Documentation/Additional/
Motor-main) so the PN never errors. The SQL @FamilyCode='DEAN' CONCAT branch is
unchanged (width-agnostic). D140 oracle = an Excel COM numbering-table reader
(scripts/dean_excel_oracle.py DeanNumberingOracle) that reads segment codes LIVE
from the workbook and proves SQL/API == workbook (scripts/dean_oracle_compare.py:
15/15 comparable segments matched, 0 failed). Verified: audit_dean_identifier 8/8,
audit_dean_config 28/28, audit_dean_pricing 22/22, run_all_fybroc_audits ALL
CORRECTIONS INTACT 7/7, Fybroc/shared row counts unchanged (isolation). Disclosed
gaps: A1 seal (omitted-not-discarded; 519 seal codependencies skipped pending a
Codependencies<->Pump-Constraints seal-vocab crosswalk), A2 external Standard Confs
(wet_end/power_frame '?' on the STD-gap models only), F1 Cooling empty, F2 Barrier
un-built, F3 Motor main code inert. See docs/evidence/D140/DEAN_D140_EXIT.md.

CHANGE (v1.13): D130 (SQL Dean Identifier Authority) complete. SQL now generates
the Dean Part Number via an ADDITIVE @FamilyCode='DEAN' branch in
cfg.usp_AssembleConfiguredProduct (Fybroc branch byte-for-byte unchanged). Dean
A#->D# identity (204 rows in cfg.PumpModelReference) and the engineering segment
String->code maps (428,742 rows in stg.SegmentCombinationImport, DEAN batch) were
loaded family-scoped by reusing the existing Fybroc identifier infra (NO new
table, NO schema migration); the API resolves each segment code and SQL assembles
the authoritative PN + PN-derived SKU. Verified: audit_dean_identifier 8/8 (SQL==
python parity, SKU 1:1, A#->D#, determinism, segment discipline), audit_dean_pricing
22/22, audit_dean_config 29/29, run_all_fybroc_audits ALL CORRECTIONS INTACT 7/7,
Fybroc row counts unchanged (isolation). Dean PN excludes the seal segment (seal
code authored only in the external Seal Numbering.accdb, unavailable). Disclosed
gaps: some models' D110 STD carries option values the numbering table never
enumerated (authoritative STD "Standard Confs" lives in an external Access DB we
don't have), so those resolve every segment except a wet-end/power field; motor
frame gated 00 and motor options inert. See docs/evidence/D130/DEAN_D130_EXIT.md.

CHANGE (v1.12): D120 (Dean Pricing & Adders) complete. The authoritative Dean
Pricing Matrix is published to SQL for the DEAN family (DEAN_STANDARD version
DEAN-MATRIX-20260826-V1, 9874 rules: base pump, option adders, couplings,
baseplates, shaft config) reusing the existing pricing pipeline (no schema
migration; PriceBook.PumpFamilyId already family-scopes). A configured Dean pump
resolves to base + Σ|option adder| + coupling + baseplate + shaft, with baseplate
keyed by Type(Economy=Formed)+Drip Pan (lugs descriptive), quote math
List×(1−Discount)×Qty, and motor/seal honest C/F (not in the Matrix). The Dean
Data Sheet Rev 2 macros+formulas were adopted as authoritative over all Dean
configuration (docs/evidence/D100/DEAN_DATASHEET_VBA_LOGIC.md); this added a
Pump-Configuration applicability gate (Baseplate/Coupling/Motor presence) to the
config model — Dean-only, Fybroc unaffected. Verified: scripts/audit_dean_pricing.py
22/22, scripts/audit_dean_config.py 29/29, Fybroc gate ALL CORRECTIONS INTACT 7/7,
Fybroc pricing + config rows unchanged. Only gaps: motor/seal C/F + one flagged
Matrix source anomaly (RTA3146 326TS). See docs/evidence/D120/DEAN_D120_EXIT.md.

CHANGE (v1.11): D110 option applicability corrected to be size-aware and
STD/X-driven. Engineering flagged that most Dean configurations carry STD
(standard) / X (available) markers, which the first D110 load ignored (it offered
every option to every series with no standard default). The markers live on the
PumpConfiguration_Logic 'Pump Options' sheet (per model = series+size), and
applicability varies by size in 27/37 series. Fix: added a nullable SizeCode to
cfg.SeriesFieldOption (Fybroc rows NULL, unaffected), rebuilt the loader from
'Pump Options' (48,910 rows, 11,767 STD defaults), scoped the API option reads by
size, and rewrote the Dean audit (29/29: STD seed, per-size applicability, size
differentiation, fail-closed, quad, no dead ends). Also fixed SEAL_TYPE value
vocabulary (short 'Type N' to match the constraints) and loaded the real 10-value
BARRIER_PLAN domain. Fybroc gate ALL CORRECTIONS INTACT 7/7, Fybroc rows
unchanged. See docs/evidence/D110/DEAN_D110_EXIT.md §0.

CHANGE (v1.10): D100 and D110 marked complete against their exit gates.
- D100 (Dean source reconciliation): 5 workbooks classified;
  PumpConfiguration_Logic confirmed as codependency/option-domain authority
  (docs/evidence/D100/DEAN_D100_EXIT.md).
- D110 (Dean configuration completion): the authoritative model is published to
  SQL for the DEAN family (family 1) by reusing the Fybroc constraint tables made
  family-aware (PumpFamilyId on FeasibleConstraint + ConstraintFieldMap; composite
  ConstraintFieldMap PK; Option4 columns for the 4-leg Seal Option × Gland Type ×
  Flush Plan × Barrier Plan quad). Loaded: 46 field-map, 19,425 SeriesFieldOption
  (incl. a synthesized BARRIER_PLAN domain), 721 feasible-constraint rows.
  Verified: scripts/audit_dean_config.py 45/45 (options project, valid pass,
  invalid fail-closed, quad wired, no dead ends) and the Fybroc regression gate
  ALL CORRECTIONS INTACT 7/7 with Fybroc row counts unchanged (no regression).
  Only gap: 5 pending-engineering value tuples (Throttle Bushing "Required";
  Bearing Frame Cooling "NONE"), excluded and logged. See
  docs/evidence/D110/DEAN_D110_EXIT.md.

CHANGE (v1.9): F150-F170 verified against their own exit gates and marked
complete (they were "needs re-verification" under v1.8). Evidence:
- F150 SQL identifier authority: resolve is SQL-authoritative for PN/SKU/
  signature/reuse; Python parity oracle agrees (audit_identifier_parity 44/44).
- F160 Excel oracle: scripts/fybroc_oracle_compare.py 6/6 (Excel == API).
- F170 exhaustive regression: docs/evidence/F170/FYBROC_EXHAUSTIVE_REGRESSION.md
  — correction gate ALL CORRECTIONS INTACT (selections clean, feasible 14/14,
  motor 91/91, identifier 44/44, BOM 38/38, quote 22/22, free-config 32/32),
  oracle 6/6, and a 10-series free-edit batch with 0 errors (1,466 resolve-state
  + 1,466 resolve/pricing calls). Stale F170 0/10 Excel-COM artifacts removed.
The prior stale F180 signoff (2026-08-24) was regenerated with current
publication facts.

Current Objective (F180):
Freeze a production-grade Fybroc engineering publication: approved metadata
publication (id=2 F140-corrections-v1), approved pricing publication (id=7
FYBROC-REV04-MERGE-20260914-V1), regression package, source lineage, known
limitations, and engineering signoff.

Current Exit Gate (F180):
Fybroc declared configuration-complete with engineering signature on
docs/evidence/F180/FYBROC_SIGNOFF.md.

Next Permitted Milestone:
D150 — Exhaustive Dean Regression (D100–D140 complete; D140 re-based onto
PumpConfiguration_Logic_0.1.xlsm, see §12 CHANGE v1.14). Dean work proceeds in
parallel with awaiting the F180 signature, since Dean is net-new work that does
not modify frozen Fybroc data. Do NOT start D150 without explicit go-ahead.

Deployment note (parallel to roadmap, NOT milestone T110):
A PREVIEW test environment is live for engineering feedback — static UI on Vercel,
FastAPI backend on Render (Docker + ODBC 18), reaching the local SQL Server via an
ngrok TCP tunnel. This is a feedback surface for the current work, not the roadmap's
central Azure TEST environment (T110). See external_testing/ and
docs/evidence/DEPLOYMENT_MILESTONE.md. The environment-aware UI (ui/config.js) lets
the same build serve local testing (localhost) and engineering (Vercel/Render)
simultaneously.

F140 completion (2026-08-28) — what was actually fixed:
- Feasible Constraints were LOADED but NEVER ENFORCED (missing cfg.ConstraintFieldMap).
  Created + seeded the map (28); rewrote enforcement to handle NOT-ALLOWED,
  ALLOW-LIST, and MIXED tables (bidirectional, triples, series scope, exact match).
- Motor Constraints: only Alt_Size->Frame_Size was enforced; wired in Alt_Size->HP,
  Alt_Size+HP->RPM, and Frame<->HpRpm (bulk audit 91/91 across 7 series).
- Fixed testing part-number segment, V6 Motor Assy extraction, Combine Variables
  fabricated pairs, ConstraintTable21 triple loader, ALT_SIZE/IMPELLER_TRIM ordering.
- DB reflects all: cfg.ConstraintFieldMap=28, cfg.FeasibleConstraint=4487 (29 tables),
  cfg.MotorConstraint=3278. Re-runnable audits: scripts/audit_selections_vs_db.py,
  scripts/audit_motor_constraints.py.

Active work:
- Awaiting engineering UAT feedback on the deployed preview environment.
- F140 deferred items (see F140 exit record): allow-list "unmentioned context"
  semantics for conditional tables; MotorHpRpm->MotorType (assembly-stage, not a
  dropdown filter); series 6000/7530 (no config data); 7500/8500 (no pricing).

Key Technical State:
- FastAPI V2: 4 endpoints (dictionary, evaluate, validate, resolve)
- In-memory cache: 5-min TTL, keyed on (family, publication_id)
- Constraint enforcement: 4,440 FeasibleConstraint rules
- Pricing: Price Estimator-Fybroc.xlsm is AUTHORITATIVE
- SKU format: F<Series>-<8char><VersionLetter> (same for Dean with D prefix)
- Part Number: Unified segment sequence for both families
- Progressive UI: Fields locked until preceding hierarchy fields are selected

F130 Key Findings (preserved):
- 1500 base prices: 109 MATCH, 0 MISMATCH between Rev0.3 and Price Estimator
- Price Estimator has 19 additional prices (VR-1V, VR-1V BPO/DMA materials)
- Rev0.3 pricing is a faithful subset of Price Estimator - no conflicts
- Price Estimator is AUTHORITATIVE for all 33 production pricing rules
- Adders: 14 sections, 98 lines covering hardware, flush, bearings, elastomers, misc
- Components: Coupling (13 groups x 37 frames), Baseplate (85 rows x frames), Motor (13 blocks)

Known limitations carried forward:
- Vertical motor_assy: some SFO values don't match MOTOR_ASSEMBLY combo table (data gap, not architecture)
- Seal_assy: some horizontal combinations don't match SEAL_ASSEMBLY combo table (data gap)
- Series 6000 + 7530: require engineering to define configuration options
- Series 8500: config works but no pricing rules exist


13. Roadmap Change Control

This roadmap may change only when a genuine project requirement requires it.

When changed:

increment roadmap version
document the reason
preserve completed milestone history
identify impact on current milestone
identify reordered/new/deprecated milestones
commit the roadmap change separately when practical

Do not silently redefine milestone objectives while implementing them.



# 14. Completion Definition

The project is complete only when:

Fybroc configuration passes
Dean configuration passes
all authoritative workbook constraints are reconciled
SQL Part Number generation is authoritative
SQL SKU generation is authoritative
pricing/adders are reconciled
Excel regression parity passes
React parity passes
reusable BOM passes
quote persistence/output passes
Entra security passes
Telford UAT passes
Indianapolis UAT passes
production deployment is live
monitoring is operational
recovery is proven
documentation is complete
final regression suite is green
final production release is tagged

End of Pump Configurator Master Roadmap v1.0






CHANGE (v1.33): DEAN SEAL CONFIGURATION. Master -> seal options (Dean-only); sql/38 cfg.DeanSealSpec + loader; seal code in Dean PN (sql/23 back-compatible); seal price/C-F in Dean pricing. audit_dean_seal 37/37, Fybroc gate ALL CORRECTIONS INTACT, non-DEAN watermarks unchanged. Gaps: DEAN_SEAL_EXIT.md.
