Tables and stored procedures are created by numbered SQL files in sql/. The API endpoints live in src/api/, and the configurator calls them from 
client.ts
.

Database tables and stored procedures: sql/
Each file is a migration that creates tables, procedures or views. They are written to be re-runnable (IF OBJECT_ID … IS NULL, CREATE OR ALTER PROCEDURE).

File	What it creates

00_Deploy_All.sql
Runs the full deployment in order

01_Create_Database.sql
The PumpConfiguratorDB database

02_Create_Core_Tables.sql
Core cfg tables (PumpFamily, ConfigurationVersion, ConfiguredProduct, BOM, …)

03_Create_Procedures.sql
, 04_Create_Views.sql	Base procedures and views

11_Create_Segment_Combination_Import_Staging.sql
stg.SegmentCombinationImport, the table that holds the wet-end, power-frame, flush, baseplate, motor-frame and motor specs
sql/12–15	Publication, attribute values, cfg.SeriesFieldOption (UI options), field dependencies
sql/17, 18, 19, 20	Pricing (price.*), motor constraints, combine variables, price adjustment

21_Create_Constraint_Field_Map.sql
cfg.ConstraintFieldMap

22_Create_Identifier_Generation.sql
PN/SKU generation procs

23_Create_Assemble_Configured_Product.sql
cfg.usp_AssembleConfiguredProduct, which builds the PN

23_Create_BOM_Engine.sql
, 24_Create_Quote_Engine.sql, 26, 29–32	BOM, quotes, quote lines, customizations, order confirmation

27_Create_Account_Identity.sql
, 28_Create_Engineering_Review.sql	acct.* accounts and review cases

33_Create_Custom_Segment_Codes.sql
, 36, 37	Custom codes and custom-spec resolution

34_Create_Quote_Customer_Party.sql
quote.QuoteParty

35_Create_Dean_Seal_Reference.sql
cfg.DeanSealReference

39_Create_Dean_Seal_Sheet_Tables.sql
Per-sheet seal tables cfg.DeanSealSpec_*, cfg.DeanSealSheet, cfg.DeanSealSpecDiscarded
Three objects are not created by a sql/ file:

The loaders in scripts/ create and fill some tables themselves. For example, 
load_dean_motor_numbering.py
 creates price.DeanMotorPrice.

load_dean_seal_spec.py
 applies sql/39.

apply_sql23_assemble.py
 re-applies sql/23.
The full catalogue of tables and procedures, with their relationships, is in 
database_architecture.md
.

API endpoints for the UI configuration selections
The server is FastAPI, set up in 
app.py
. It mounts three routers, all under /api/v2:


v2_routes.py
: configuration, pricing, quotes and custom codes.

acct_routes.py
: accounts and engineering review.

routes.py
: the older v1 routes.
The configuration endpoints, all in 
v2_routes.py
:

Endpoint	Purpose
GET /api/v2/families/{family}/configuration-dictionary	Fields and options for a family/series
POST /api/v2/families/{family}/configurations/resolve-state	Main UI endpoint: returns the current selections, the allowed options per field, the STD values, conflicts, and fields that were reset or dropped
POST /api/v2/families/{family}/configurations/evaluate	Step-by-step field walk
POST /api/v2/families/{family}/configurations/validate	Validates a full configuration
POST /api/v2/families/{family}/configured-products/resolve	Builds the PN, SKU, price and C/F lines
GET /api/v2/configured-products/by-sku/{sku}	Looks up a pump by SKU
Quote endpoints (/families/{family}/quotes…) and custom-code endpoints (/families/{family}/custom-segment-codes…) are in the same file.

The Dean-specific rules sit in two other files:


dean_identifier.py
: building the PN segments.

dean_seal.py
: the seal cascade and the seal code.
The STD seeding, option filtering and auto-selection logic is inside resolve_state in v2_routes.py, together with _apply_constraints.

On the UI side, 
client.ts
 makes the calls. 
ConfiguratorPage.tsx
 uses resolve-state and configured-products/resolve.

While the API is running, http://127.0.0.1:8080/docs lists every endpoint with its request and response schemas and lets you try them live.

Est. Credits Used: 3.82
Elapsed time: 38s








