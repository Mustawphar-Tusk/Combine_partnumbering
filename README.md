# Pump Configurator

Metadata-driven Dean and Fybroc pump configuration, part numbering, pricing, BOM and quoting platform (FastAPI + SQL Server, React SPA). Architecture and rules: `docs/README.md`. Current status and milestones: `docs/PROJECT_MASTER_ROADMAP.md` (top "Current Milestone" line) and `docs/RESUME_POINT.md`.

## Setup

```powershell
uv sync
copy config\api.env.example .env      # edit values; .env is gitignored
uv run pytest
uv run python -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080
```

SPA (served at `/app`): `cd spa; npm install; npm run build`.
Other env template: `config/app.env.example` (SQL_* settings used by `src/config`). Database setup: `docs/SQL_SERVER_SETUP.md`. Table and procedure catalogue: `docs/database_architecture.md`.

## Layout

| Folder | Purpose |
|---|---|
| `src/` | Application code (API, compilers, engines, repositories) |
| `spa/` | React + TypeScript + Vite single-page app (`/app`) |
| `ui/` | Legacy single-file configurator UI (`/ui`) |
| `config/` | JSON profiles for compilers and runtime, plus env templates |
| `scripts/` | Compile, load, publish, audit and verify scripts |
| `scripts/archive/` | One-time patch scripts already applied. History only |
| `sql/` | Numbered SQL deployment scripts (`00_Deploy_All.sql` first) |
| `tests/` | pytest suite |
| `vba/` | Excel API client module |
| `docs/` | Architecture, design docs, ADRs, milestones, evidence |
| `docs/history/` | Per-milestone build notes and manifests (archived) |
| `external_testing/` | Vercel, Render and ngrok test deployment notes |
| `exports/` | Generated pipeline output. Gitignored except two files tests need |
| `workbooks/`, `artifacts/`, `output/` | Excel sources and generated files. Gitignored |

`requirements.txt` is kept only for the Dockerfile. `pyproject.toml` and `uv.lock` are the source of truth.

## Known test failures (before cleanup)

`tests/test_health_imports.py` (API title mismatch) and `tests/test_workbook_discovery.py`.
