# Setup guide: recreate the database and the whole project

For a new team member with their **own** SQL Server. You do not need access to anyone
else's database. The database is copied from a backup file (`.bak`) into your own instance.

## What you receive (none of this is in git)

| Item | From | Notes |
|---|---|---|
| The repository | git, or a zip that **includes the hidden `.git` folder** | |
| `workbooks/` folder (`Dean/` and `Fybroc/`, about 170 MB) | the project owner | Copy it into the project root. |
| `PumpConfiguratorDB_<date>.bak` (about 800 MB) | the project owner | The only source of the data. |

## Prerequisites checklist

- [ ] Windows 10/11 or Windows Server.
- [ ] **SQL Server 2025 or later** (the backup was taken on SQL Server 2025, version 17.0). A backup cannot be restored on an older version. The free Developer edition is fine.
- [ ] SQL Server installed as the **default instance**, so it answers to `localhost`. Many scripts hard-code `SERVER=localhost`. A named instance such as `localhost\SQLEXPRESS` needs script edits.
- [ ] Your Windows login can create databases on that instance (server role `dbcreator` or `sysadmin`).
- [ ] [ODBC Driver 18 for SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server).
- [ ] `sqlcmd` (installed with the SQL Server command-line tools).
- [ ] [Node.js](https://nodejs.org) 20 or later (includes npm).
- [ ] [Git](https://git-scm.com).
- [ ] [uv](https://docs.astral.sh/uv/): `winget install --id=astral-sh.uv -e`. Reopen PowerShell afterwards.

Check them:

```powershell
uv --version; node -v; git --version
sqlcmd -S localhost -E -C -Q "select @@version"     # must connect
```

## Steps

Run every command from the project root folder.

### 1. Get the code and the workbooks

```powershell
git clone https://github.com/Mustawphar-Tusk/Combine_partnumbering_Claude.git Combine_partnumbering
cd Combine_partnumbering
git checkout main
```

Copy the `workbooks/` folder you received into the project root, so that
`workbooks/Dean/` and `workbooks/Fybroc/` exist.

### 2. Recreate the Python environment

```powershell
uv sync --locked
```

This downloads Python 3.14.5 if needed, creates `.venv` and installs the exact packages in
`uv.lock`. Never use `pip install`. Add packages with `uv add <package>`.

Check: `uv run python -c "import pyodbc; print(pyodbc.drivers())"` must list
`ODBC Driver 18 for SQL Server`.

### 3. Let SQL Server read the backup file

SQL Server reads the `.bak` under its own service account, not under your login. Put the file
in a folder inside your user profile and give the service account access to it (one time):

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\SQLBackups"
icacls "$env:USERPROFILE\SQLBackups" /grant "NT Service\MSSQLSERVER:(OI)(CI)M"
```

Copy `PumpConfiguratorDB_<date>.bak` into `%USERPROFILE%\SQLBackups`.
If your service is not named `MSSQLSERVER`, find its account in `services.msc` and use that name.

### 4. Restore the database

```powershell
uv run python scripts/install_database.py restore `
    --file "$env:USERPROFILE\SQLBackups\PumpConfiguratorDB_<date>.bak" `
    --database PumpConfiguratorDB
```

This creates `PumpConfiguratorDB` with 93 tables, 64 procedures/views/functions and all data.
The command stops if a database with that name already exists. Add `--replace` only if you
want to overwrite it.

Check the data arrived:

```powershell
sqlcmd -S localhost -E -C -d PumpConfiguratorDB -Q "select (select count(*) from cfg.SeriesFieldOption) as SeriesFieldOption, (select count(*) from price.PriceRule) as PriceRule, (select count(*) from price.DeanMotorPrice) as DeanMotorPrice"
```

Expected on the owner's machine: 55005, 303048, 34082. The numbers grow when a new price
version is published, so a small difference after later changes is not an error.

### 5. Configure

```powershell
copy config\api.env.example .env
notepad .env
```

Set `CONFIGURATION_TOKEN_SECRET` to a random value of at least 32 characters:

```powershell
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Leave `DB_SERVER=localhost` and `DB_DATABASE=PumpConfiguratorDB`. `.env` is gitignored. Do not
commit it.

### 6. Build the front end

```powershell
cd spa
npm install
npm run build
cd ..
```

### 7. Start the API

```powershell
$env:PYTHONPATH = "."
$env:CONFIGURATION_TOKEN_SECRET = "<the value from .env>"
uv run python -m uvicorn src.api.app:app --host 127.0.0.1 --port 8080
```

| Address | Opens |
|---|---|
| <http://127.0.0.1:8080/app> | The configurator and quotes app |
| <http://127.0.0.1:8080/ui> | Older single-file UI |
| <http://127.0.0.1:8080/docs> | Interactive API documentation |

Leave this window open. Stop the server with Ctrl+C.

### 8. Verify

```powershell
uv run pytest                                          # 108 passed
$env:PYTHONPATH = "."
uv run python scripts/audit_dean_pricing.py            # API running; "0 failed"
```

The full Fybroc regression gate takes about 25 minutes. Stop the API first (it needs
port 8080 free), then run `uv run python scripts/run_all_fybroc_audits.py`. It must end with
`ALL CORRECTIONS INTACT`. All audits are listed in [scripts/README.md](scripts/README.md).

## What is in the backup

The backup is a full copy of the owner's development database. Besides the pump data it holds
development test data: about 19 test users, 7 quotes and a few review cases. Delete or
ignore them for real use.

## Building an empty database instead

`uv run python scripts/install_database.py schema --database <name>` builds the schema from
`sql/` (93 tables, 64 procedures/views/functions) plus a small seed (the two pump families,
price books and quote templates). It gives **no data**. The data cannot be rebuilt from the
workbooks alone: the Dean configuration loader needs an active `cfg.MetadataPublication` that
the Fybroc loaders and one-off fix-ups create. Use the backup for a working system. The
loaders in [scripts/README.md](scripts/README.md) are for reloading data into a database that
already has it.

## For the owner: creating the backup

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\SQLBackups"
icacls "$env:USERPROFILE\SQLBackups" /grant "NT Service\MSSQLSERVER:(OI)(CI)M"
uv run python scripts/install_database.py backup
```

This writes `%USERPROFILE%\SQLBackups\PumpConfiguratorDB_<date>.bak`. Send that file, the
`workbooks/` folder and the repository. Take a fresh backup whenever the data changes.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Cannot open backup device`, error 3201 or 5 | SQL Server cannot read that folder. Run the `icacls` command in step 3 for that folder. |
| Restore fails with a version message | Your SQL Server is older than 2025. Install SQL Server 2025 or later. |
| `Database ... already exists` | Use another `--database` name, or add `--replace` to overwrite. |
| `Login failed` or certificate error | Use a Windows account with a SQL Server login. Test with `sqlcmd -S localhost -E -C`. |
| Driver not found | Install ODBC Driver 18, then re-run the check in step 2. |
| API starts but shows no options | `DB_DATABASE` in `.env` does not match the restored database name. |
| `/app` is blank or 404 | Run `npm install` and `npm run build` in `spa/`. |
| Port 8080 in use | Another uvicorn is running. Stop it. |
| `uv` not found | Reopen PowerShell, or add `%USERPROFILE%\.local\bin` to PATH. |
| Scripts fail to find workbooks | Copy `workbooks/Dean` and `workbooks/Fybroc` into `workbooks/`. |

More detail: [docs/Pump_Configurator_Project_Guide.pdf](docs/Pump_Configurator_Project_Guide.pdf),
[docs/SQL_SERVER_SETUP.md](docs/SQL_SERVER_SETUP.md), [scripts/README.md](scripts/README.md).
