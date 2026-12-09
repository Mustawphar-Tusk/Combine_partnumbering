# Pump Configurator

Metadata-driven Dean and Fybroc pump configuration, part numbering, pricing, BOM and
quoting platform (FastAPI + SQL Server, React SPA).

- Documentation hub, rules and "where things live": [docs/README.md](docs/README.md)
- Current status and milestones: [docs/PROJECT_MASTER_ROADMAP.md](docs/PROJECT_MASTER_ROADMAP.md) (top "Current Milestone" line) and [docs/progress/MilestoneRegister.md](docs/progress/MilestoneRegister.md)
- Database tables and relationships: [docs/database_architecture.md](docs/database_architecture.md)
- Scripts (loaders, audits, gate): [scripts/README.md](scripts/README.md)

## Prerequisites

- Python managed by [uv](https://docs.astral.sh/uv/) (`pyproject.toml` + `uv.lock` are the source of truth; `requirements.txt` is kept only for the Dockerfile).
- SQL Server reachable as `localhost` with Windows authentication and ODBC Driver 18 ([docs/SQL_SERVER_SETUP.md](docs/SQL_SERVER_SETUP.md)).
- Node.js + npm for the SPA.
- The Excel source workbooks in `workbooks/Dean/` and `workbooks/Fybroc/`. They are gitignored, so they must be copied in separately.

## Setup

```powershell
uv sync
copy config\api.env.example .env      # edit values; .env is gitignored
cd spa; npm install; npm run build; cd ..
```

Other env template: `config/app.env.example` (SQL_* settings used by `src/config`).

## Run

```powershell
$env:PYTHONPATH = "."
$env:CONFIGURATION_TOKEN_SECRET = "local-dev-configuration-token-secret-0123456789"
uv run python -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080
```

- SPA: <http://127.0.0.1:8080/app>
- Older single-file UI: <http://127.0.0.1:8080/ui>
- API docs (live request forms): <http://127.0.0.1:8080/docs>

## Test and verify

```powershell
uv run pytest                                         # unit tests
uv run python scripts/run_all_fybroc_audits.py        # Fybroc correction gate (~8 min)
uv run python scripts/audit_dean_config.py            # Dean audits need the API running
```

Every Dean, CPQ and Fybroc audit is listed in [scripts/README.md](scripts/README.md).

## Database

The data is **not** in the repository. There are two ways to get a working database:

Use `scripts/install_database.py` (tested on a scratch database on 2026-08-27):

1. **Copy everything (schema + data), recommended.** On the source machine:
   `uv run python scripts/install_database.py backup`
   (writes `%USERPROFILE%\SQLBackups\PumpConfiguratorDB_<date>.bak`; one-time setup so SQL Server can write there: `icacls "%USERPROFILE%\SQLBackups" /grant "NT Service\MSSQLSERVER:(OI)(CI)M"`). Copy the `.bak`
   to the new server, then:
   `uv run python scripts/install_database.py restore --file <path>.bak --database PumpConfiguratorDB`
   Check with `compare` (see the script header). A restore to a test database matched the
   live database on all 93 tables, all 64 procedures/views/functions and every row count.
2. **Empty schema only:** `uv run python scripts/install_database.py schema --database <name>`
   builds the schema from `sql/` and seeds the two families, price books and quote templates
   (`sql/05`). A scratch build matched the live schema exactly. It **drops** an existing
   database of that name only with `--replace`.

The data cannot be rebuilt from `workbooks/` alone: the Dean config loader needs an active
`cfg.MetadataPublication` that the Fybroc loaders and one-off fix-ups create. The loaders in
[scripts/README.md](scripts/README.md) are for reloading data into an existing database.

## Layout

| Folder | Purpose |
|---|---|
| `src/` | Application code: API (`src/api`), compilers, configuration/identifier/pricing engines, repositories |
| `spa/` | React + TypeScript + Vite single-page app, served at `/app` |
| `ui/` | Older single-file configurator UI, served at `/ui` |
| `sql/` | Numbered schema migrations; `00_Deploy_All.sql` runs them in order |
| `scripts/` | Loaders, audits, regression gate, maintenance ([index](scripts/README.md)) |
| `tests/` | pytest suite |
| `config/` | JSON profiles for compilers and runtime, plus env templates |
| `vba/` | Excel API client module for the Fybroc price estimator |
| `docs/` | Documentation hub, roadmap, design notes, ADRs, milestones, evidence, history ([hub](docs/README.md)) |
| `external_testing/` | Vercel, Render and ngrok test deployment notes |
| `.kiro/steering/` | Project working rules (package manager, effort mode, milestone exit audit) |
| `exports/` | Generated compiler output. Gitignored except the two JSON files the tests read |
| `workbooks/` | Excel source workbooks. Gitignored |
| `artifacts/` | Delivered Excel artifacts (for example the M020 Fybroc API workbook). Gitignored |
| `output/` | Local trace and extract output from scripts. Gitignored, safe to delete |

## Sharing the project as a zip

Include the hidden `.git` folder so history and the restore commands in
[docs/RETIRED_SCRIPTS.md](docs/RETIRED_SCRIPTS.md) work. Include `workbooks/`.
Leave out `.venv/`, `spa/node_modules/`, `spa/dist/`, `output/` and `.env`; the setup
steps above recreate them.
