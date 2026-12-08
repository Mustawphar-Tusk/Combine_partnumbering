"""DEAN D-R1 - load the per-series Seal Reference Table (capture-only).

Purpose:
  Reads the new "Seal Reference Table" column (header on row 3) from the revised
  'Pump Constraints' sheet of PumpConfiguration_Logic_0.1.xlsm and loads one row per
  series into cfg.DeanSealReference (series -> seal-ref key). Idempotent (clears +
  reloads the table). NOT wired into the PN; Fybroc untouched (Dean-only table).

Source / inputs:
  workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm, sheet 'Pump Constraints':
  header row 3 (Series, Seal Reference Table columns), data rows 4 to max row.
  sql/35_Create_Dean_Seal_Reference.sql (applied only if the table is missing).

Outputs / side effects:
  WRITES to PumpConfiguratorDB: creates cfg.DeanSealReference if missing, then
  deletes and reloads all its rows (SeriesCode, SealRefKey, SourceRow).
  With --dry-run nothing is written; parsed rows are printed.

Run:
  uv run python scripts/load_dean_seal_reference.py [--dry-run]

Exit code: 0 on success; non-zero if the required columns are not found.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pyodbc
from openpyxl import load_workbook

CONNECTION_STRING = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;'
      'DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;'
      'TrustServerCertificate=yes;')
WORKBOOK_PATH = Path("workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm")
SQL_PATH = Path("sql/35_Create_Dean_Seal_Reference.sql")


def _apply_migration(connection) -> None:
    """Ensure cfg.DeanSealReference exists (apply sql/35 if missing)."""
    cursor = connection.cursor()
    exists = cursor.execute("SELECT OBJECT_ID('cfg.DeanSealReference','U')").fetchone()[0]
    if exists is not None:
        return
    sql_text = SQL_PATH.read_text(encoding="utf-8-sig")
    for batch in re.split(r"(?im)^\s*GO\s*$", sql_text):
        statement = batch.strip()
        if statement:
            cursor.execute(statement)
            while cursor.nextset():
                pass
    print("Applied sql/35 (cfg.DeanSealReference created).")


def read_seal_reference(workbook) -> list[tuple[str, str, int]]:
    """Yield (series, seal_ref_key, source_row). Identity cols (A Number/Series/
    Size) on row 3; the Seal Reference Table header is also on row 3. Data rows 4+.
    One (series -> key) is taken from the first data row of each series."""
    worksheet = workbook["Pump Constraints"]
    # locate the Series column and the Seal Reference Table column from row 3
    series_column = seal_reference_column = None
    for column_number in range(1, worksheet.max_column + 1):
        header_value = worksheet.cell(row=3, column=column_number).value
        if header_value is None:
            continue
        header = str(header_value).strip().lower()
        if header == "series":
            series_column = column_number
        elif header == "seal reference table":
            seal_reference_column = column_number
    if series_column is None or seal_reference_column is None:
        raise SystemExit(f"Could not find Series ({series_column}) / "
                         f"Seal Reference Table ({seal_reference_column}) columns on row 3.")

    seal_references: list[tuple[str, str, int]] = []
    key_by_series: dict[str, str] = {}
    for row_number in range(4, worksheet.max_row + 1):
        series = worksheet.cell(row=row_number, column=series_column).value
        if series is None or str(series).strip() == "":
            continue
        series = str(series).strip()
        key = worksheet.cell(row=row_number, column=seal_reference_column).value
        key = "" if key is None else str(key).strip()
        if series in key_by_series:
            # Flag a genuine conflict (same series, different non-empty key).
            if key and key_by_series[series] and key != key_by_series[series]:
                print(f"  WARN series {series}: conflicting seal-ref '{key_by_series[series]}' vs '{key}' "
                      f"(row {row_number}); keeping first.")
            continue
        if key == "":
            # don't register a series on an empty cell; wait for a populated row
            continue
        key_by_series[series] = key
        seal_references.append((series, key, row_number))
    return seal_references


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    arguments = parser.parse_args()

    workbook = load_workbook(WORKBOOK_PATH, data_only=True, read_only=True)
    rows = read_seal_reference(workbook)
    workbook.close()
    print(f"Seal Reference Table: {len(rows)} series-> seal-ref keys parsed.")
    distinct_keys = sorted({seal_ref_key for _, seal_ref_key, _ in rows})
    print(f"  distinct keys: {distinct_keys}")
    if arguments.dry_run:
        for series_code, seal_ref_key, row_number in rows:
            print(f"   {series_code} -> {seal_ref_key!r} (row {row_number})")
        return 0

    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    _apply_migration(connection)
    cursor = connection.cursor()
    cursor.execute("DELETE FROM cfg.DeanSealReference")
    cursor.fast_executemany = True
    cursor.executemany(
        "INSERT INTO cfg.DeanSealReference (SeriesCode, SealRefKey, SourceRow) VALUES (?, ?, ?)",
        rows,
    )
    loaded_count = cursor.execute("SELECT COUNT(*) FROM cfg.DeanSealReference").fetchone()[0]
    print(f"Loaded {loaded_count} rows into cfg.DeanSealReference.")
    connection.close()
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
