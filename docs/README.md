# Documentation

Entry point for the Pump Configurator documentation. Setup and run commands are in
the root [README.md](../README.md).

## Core rules

- Excel workbooks are the engineering source; SQL Server is the runtime source of truth.
- No family-specific engineering rules belong in the core engine.
- Invalid selections are prevented before identifier generation.
- Every generated result is traceable to a metadata publication.
- Fybroc (`PumpFamilyId = 2`) is frozen: Dean work is additive and must leave Fybroc rows unchanged.

## Where to start

| Document | What it is |
|---|---|
| [PROJECT_MASTER_ROADMAP.md](PROJECT_MASTER_ROADMAP.md) | Plan, milestone exit gates and current milestone (top "Current Milestone" line) |
| [progress/MilestoneRegister.md](progress/MilestoneRegister.md) | One entry per completed milestone with its audit results |
| [RESUME_POINT.md](RESUME_POINT.md) | Last recorded resume point |
| [database_architecture.md](database_architecture.md) | Every schema and table, relationships, spec tables, procedures |
| [SQL_SERVER_SETUP.md](SQL_SERVER_SETUP.md) | Local SQL Server setup |
| [RETIRED_SCRIPTS.md](RETIRED_SCRIPTS.md) | Scripts removed in the share-ready cleanup and how to restore them |

## Folder map

| Folder | Contents |
|---|---|
| `adr/` | Architecture decision records ([index](adr/README.md)) |
| `api/` | API contracts: `V2-API-Contract.md` (current), `M019-Closed-API-Contract.md` (v1 token API) |
| `architecture/` | [ARCHITECTURE_NOTES.md](architecture/ARCHITECTURE_NOTES.md): system, runtime, pipeline and module notes |
| `design/` | Design notes, briefs and handoffs (CPQ SPA U1-U4, UI roadmaps, Dean revision, UAT brief) |
| `evidence/<milestone>/` | Exit evidence per milestone: what was verified, audit numbers, known gaps |
| `history/` | [BUILD_NOTES.md](history/BUILD_NOTES.md) and [ENGINEERING_JOURNAL.md](history/ENGINEERING_JOURNAL.md) from the early milestones |
| `milestones/` | Milestone definitions (M001-M008 in one file, M009 onward one file each) |
| `progress/` | Milestone register |
| `reference/cpq_demo/` | The reference CPQ demo the SPA UX was aligned to: `cpq-logic.js`, `cpq-ui.js`, `cpq-style.css`, `base36_encode.py` |
| `templates/` | Templates for new ADRs, milestones and module notes |

## Where things live in the code

### Database schema: `sql/`

Numbered, re-runnable migrations (`IF OBJECT_ID ... IS NULL`, `CREATE OR ALTER`).
`sql/00_Deploy_All.sql` runs them all in a verified order to build a new database.
**`01_Create_Database.sql` drops and recreates `PumpConfiguratorDB`.**
`sql/40_Schema_Baseline_Reconcile.sql` carries the tables, columns and objects
that were historically created by scripts outside `sql/`, so a database built from
`sql/` matches the running one. Data is not in `sql/`: the loaders in `scripts/`
fill it from the workbooks (see [scripts/README.md](../scripts/README.md)).
The full table catalogue is [database_architecture.md](database_architecture.md).

### API: `src/api/`

FastAPI app in `src/api/app.py` (`uvicorn src.api.app:app`). It mounts three routers:

| Router file | Prefix | Purpose |
|---|---|---|
| `v2_routes.py` | `/api/v2` | Configuration, part number, pricing, quotes, custom codes (24 endpoints) |
| `acct_routes.py` | `/api/v2` | Accounts, distributor applications, engineering review, orders, notifications (23 endpoints) |
| `http_routes.py` | none | Health (`/health/live`, `/health/ready`) and the older v1 token-based configuration session |

Main configuration endpoints (`v2_routes.py`):

| Endpoint | Purpose |
|---|---|
| `GET /api/v2/families/{family}/configuration-dictionary` | Fields and options for a family/series |
| `POST /api/v2/families/{family}/configurations/resolve-state` | **Main UI endpoint**: current selections, allowed options per field, STD values, conflicts, reset and dropped fields |
| `POST /api/v2/families/{family}/configurations/evaluate` | Step-by-step field walk |
| `POST /api/v2/families/{family}/configurations/validate` | Validate a full configuration |
| `POST /api/v2/families/{family}/configured-products/resolve` | Part number, SKU, price and C/F lines |
| `GET /api/v2/configured-products/by-sku/{sku}` | Look up a pump by SKU |

Quote (`/families/{family}/quotes...`) and custom-code (`/families/{family}/custom-segment-codes...`)
endpoints are in the same file. Dean-specific rules: `src/api/dean_identifier.py`
(part-number segments) and `src/api/dean_seal.py` (seal option cascade and seal code).
STD seeding, option filtering and auto-selection are in `resolve_state` and
`_apply_constraints` in `v2_routes.py`.

While the API runs, `http://127.0.0.1:8080/docs` lists every endpoint with live request forms.

### UI

- `spa/`: React + TypeScript SPA served at `/app`. API calls are in `spa/src/api/client.ts`;
  the configurator page is `spa/src/pages/ConfiguratorPage.tsx`.
- `ui/`: the older single-file configurator served at `/ui` ([ui/README.md](../ui/README.md)).
- `vba/FybrocApiClient.bas`: Excel client for the Fybroc price estimator.
