"""Purpose: copy PumpConfiguratorDB to another SQL Server (or to a test database): build the
empty schema from sql/, or move the whole database (schema + data) with a backup file.
Source / inputs: sql/00_Deploy_All.sql, sql/05_Seed_Development_Data.sql (the two
families, price books and quote templates), or a .bak file.
Outputs / side effects: 'schema' DROPS and recreates --database (only with --replace if it
exists) and leaves the tables empty except that seed. 'backup' writes a .bak of
--source-database. 'restore' restores a .bak as --database (needs --replace if it exists).
'compare' is read-only.
Why there is no data loader step: the data cannot be rebuilt from the workbooks alone
(several loaders hard-code publication ids and depend on one-off Fybroc fix-ups), so
use backup + restore to copy the data.
Run (examples):
  uv run python scripts/install_database.py backup  --file C:/backup/pump.bak
  uv run python scripts/install_database.py restore --file C:/backup/pump.bak --database PumpConfiguratorDB_Test
  uv run python scripts/install_database.py schema  --database PumpConfiguratorDB_Test --replace
  uv run python scripts/install_database.py compare --database PumpConfiguratorDB_Test
Exit code: 0 on success; 'compare' returns 0 iff schema and row counts equal --reference.
"""
from __future__ import annotations

import argparse
import datetime
import subprocess
import tempfile
from pathlib import Path

import pyodbc

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SQL_FOLDER = PROJECT_ROOT / "sql"
LIVE_DATABASE_NAME = "PumpConfiguratorDB"
DEFAULT_SERVER = "localhost"

# Tables whose row counts must match the reference database in 'compare'.
SCHEMAS_TO_COMPARE = ("cfg", "price", "stg", "quote", "acct", "bom")

def build_connection_string(server: str, database: str) -> str:
    return (f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={server};DATABASE={database};"
            "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")


def database_exists(server: str, database: str) -> bool:
    with pyodbc.connect(build_connection_string(server, "master"), autocommit=True) as connection:
        return connection.cursor().execute("SELECT DB_ID(?)", database).fetchone()[0] is not None


def require_safe_target(arguments, allow_existing: bool) -> None:
    """Never replace a database unless the caller said so with --replace."""
    if database_exists(arguments.server, arguments.database) and not allow_existing:
        raise SystemExit(f"Database {arguments.database} already exists on {arguments.server}. "
                         "Use a different --database, or pass --replace to drop and recreate it.")


def run_sqlcmd_deploy(arguments) -> int:
    """Copy sql/ to a temp folder with the database name replaced, then run 00_Deploy_All.sql."""
    require_safe_target(arguments, arguments.replace)
    with tempfile.TemporaryDirectory() as temporary_folder:
        for sql_file in SQL_FOLDER.glob("*.sql"):
            text = sql_file.read_text(encoding="utf-8-sig")
            (Path(temporary_folder) / sql_file.name).write_text(
                text.replace(LIVE_DATABASE_NAME, arguments.database), encoding="utf-8-sig")
        # 05 inserts the two families, price books and quote templates every loader expects.
        for sql_name in ("00_Deploy_All.sql", "05_Seed_Development_Data.sql"):
            command = ["sqlcmd", "-S", arguments.server, "-E", "-C", "-b", "-i", sql_name]
            result = subprocess.run(command, cwd=temporary_folder, capture_output=True, text=True)
            print(result.stdout[-1500:])
            if result.returncode != 0:
                print(result.stderr[-3000:])
                return result.returncode
    return 0


def default_backup_path(database: str) -> Path:
    """~/SQLBackups/<database>_<date>.bak. The folder needs write access for the SQL Server
    service account: icacls "%USERPROFILE%\\SQLBackups" /grant "NT Service\\MSSQLSERVER:(OI)(CI)M"."""
    return Path.home() / "SQLBackups" / f"{database}_{datetime.date.today():%Y%m%d}.bak"


def run_backup(arguments) -> int:
    target = Path(arguments.file).resolve() if arguments.file else default_backup_path(arguments.source_database)
    target.parent.mkdir(parents=True, exist_ok=True)
    with pyodbc.connect(build_connection_string(arguments.server, "master"), autocommit=True) as connection:
        cursor = connection.cursor()
        cursor.execute(
            f"BACKUP DATABASE [{arguments.source_database}] TO DISK = ? WITH INIT, COMPRESSION, CHECKSUM",
            str(target))
        while cursor.nextset():  # drain messages so the backup finishes before we disconnect
            pass
    print(f"Backup written: {target}")
    return 0


def run_restore(arguments) -> int:
    require_safe_target(arguments, arguments.replace)
    with pyodbc.connect(build_connection_string(arguments.server, "master"), autocommit=True) as connection:
        cursor = connection.cursor()
        files = cursor.execute("RESTORE FILELISTONLY FROM DISK = ?", str(Path(arguments.file).resolve())).fetchall()
        data_folder = cursor.execute(
            "SELECT CAST(SERVERPROPERTY('InstanceDefaultDataPath') AS nvarchar(400))").fetchone()[0]
        moves = ", ".join(
            f"MOVE '{row.LogicalName}' TO '{data_folder}{arguments.database}_{row.LogicalName}"
            f"{'.ldf' if row.Type == 'L' else '.mdf'}'" for row in files)
        cursor.execute(f"RESTORE DATABASE [{arguments.database}] FROM DISK = ? WITH REPLACE, {moves}",
                       str(Path(arguments.file).resolve()))
        while cursor.nextset():
            pass
    print(f"Restored into {arguments.database}")
    return 0


def read_schema_and_counts(server: str, database: str):
    """({table: sorted columns}, {table: row count}, {object names}) for the compared schemas."""
    placeholders = ",".join("?" * len(SCHEMAS_TO_COMPARE))
    with pyodbc.connect(build_connection_string(server, database), autocommit=True) as connection:
        cursor = connection.cursor()
        columns: dict[str, list] = {}
        for schema_name, table_name, column_name, type_name, is_nullable in cursor.execute(
                "SELECT s.name, t.name, c.name, ty.name, c.is_nullable FROM sys.columns c "
                "JOIN sys.tables t ON t.object_id=c.object_id JOIN sys.schemas s ON s.schema_id=t.schema_id "
                "JOIN sys.types ty ON ty.user_type_id=c.user_type_id "
                f"WHERE s.name IN ({placeholders})", *SCHEMAS_TO_COMPARE):
            columns.setdefault(f"{schema_name}.{table_name}", []).append((column_name, type_name, is_nullable))
        counts = {}
        for table_name in columns:
            counts[table_name] = cursor.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
        objects = {f"{row[0]}.{row[1]}:{row[2]}" for row in cursor.execute(
            "SELECT s.name, o.name, o.type FROM sys.objects o JOIN sys.schemas s ON s.schema_id=o.schema_id "
            f"WHERE o.type IN ('P','V','FN','IF','TF','TR') AND s.name IN ({placeholders})", *SCHEMAS_TO_COMPARE)}
    return {name: sorted(cols) for name, cols in columns.items()}, counts, objects


def run_compare(arguments) -> int:
    reference_columns, reference_counts, reference_objects = read_schema_and_counts(
        arguments.server, arguments.reference)
    test_columns, test_counts, test_objects = read_schema_and_counts(arguments.server, arguments.database)
    print(f"Compare {arguments.database} against {arguments.reference}")
    missing_tables = sorted(set(reference_columns) - set(test_columns))
    extra_tables = sorted(set(test_columns) - set(reference_columns))
    changed_tables = sorted(t for t in set(reference_columns) & set(test_columns)
                            if reference_columns[t] != test_columns[t])
    print(f"  tables: reference {len(reference_columns)}, test {len(test_columns)}; "
          f"missing {len(missing_tables)}, extra {len(extra_tables)}, column differences {len(changed_tables)}")
    print(f"  procedures/views/functions: reference {len(reference_objects)}, test {len(test_objects)}; "
          f"missing {len(reference_objects - test_objects)}, extra {len(test_objects - reference_objects)}")
    for name in missing_tables + extra_tables + changed_tables:
        print(f"    table differs: {name}")
    for name in sorted(reference_objects - test_objects)[:20]:
        print(f"    missing object: {name}")
    row_differences = [(t, reference_counts[t], test_counts.get(t)) for t in sorted(reference_counts)
                       if reference_counts[t] != test_counts.get(t)]
    print(f"  tables with different row counts: {len(row_differences)} of {len(reference_counts)}")
    for table_name, reference_count, test_count in row_differences[:60]:
        print(f"    {table_name}: reference {reference_count}, test {test_count}")
    schema_ok = not (missing_tables or extra_tables or changed_tables
                     or reference_objects != test_objects)
    print(f"  SCHEMA {'MATCHES' if schema_ok else 'DIFFERS'}; DATA {'MATCHES' if not row_differences else 'DIFFERS'}")
    return 0 if schema_ok and not row_differences else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("command", choices=["schema", "backup", "restore", "compare"])
    parser.add_argument("--server", default=DEFAULT_SERVER)
    parser.add_argument("--database", default=LIVE_DATABASE_NAME, help="database to build or restore into")
    parser.add_argument("--reference", default=LIVE_DATABASE_NAME, help="database 'compare' checks against")
    parser.add_argument("--source-database", default=LIVE_DATABASE_NAME, help="database 'backup' reads")
    parser.add_argument("--file", help=".bak path (backup default: ~/SQLBackups/<database>_<date>.bak)")
    parser.add_argument("--replace", action="store_true", help="allow dropping an existing target database")
    arguments = parser.parse_args()

    if arguments.command == "schema":
        return run_sqlcmd_deploy(arguments)
    if arguments.command == "backup":
        return run_backup(arguments)
    if arguments.command == "restore":
        return run_restore(arguments)
    if arguments.command == "compare":
        return run_compare(arguments)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
