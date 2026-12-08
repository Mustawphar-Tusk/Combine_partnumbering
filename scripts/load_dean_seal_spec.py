"""Purpose: Load the Dean seal spec and price mapping from SealNumbering.xlsx, one table per sheet.
Source / inputs: workbooks/Dean/SealNumbering.xlsx (copied to a temp file, header
on row 3, data from row 4), sql/39_Create_Dean_Seal_Sheet_Tables.sql, and
src/api/dean_seal.py (sheet/table map, combo_key, combo_hash).
Outputs / side effects: with --dry-run, read-only (prints per-sheet counts).
Otherwise WRITES TO THE DATABASE: recreates/clears cfg.DeanSealSpec_<sheet>
tables, cfg.DeanSealSpecDiscarded and cfg.DeanSealSheet, reloads them, and drops
cfg.DeanSealSpecCollision and cfg.DeanSealSpec (superseded).
Run:  uv run python scripts/load_dean_seal_spec.py [--dry-run]
Exit code: 0 on success (library module: audit_dean_seal.py imports it, so its
module-level names are kept stable).


Sheets "1.000"/"1.375"/"1.750"/"2.125"/"2.250"/"3.000" Shafts" and "Misc." are each
a cfg.DeanSealReference.SealRefKey with its own table cfg.DeanSealSpec_<sheet>
(sql/39; PRIMARY KEY on the permutation hash). Collision rule (owner): when the
same permutation (same values across every column) appears more than once on a
sheet, the EARLIER row (and its code/price) is retained and the later rows are
discarded (logged in cfg.DeanSealSpecDiscarded). Permutation numbers are then
re-sequenced 1..N in sheet order (PermutationNo); the retained rows keep their codes. The Combined Table and per-Type sheets are NOT
read. Idempotent (clears + reloads). Dean-only, additive. Drops the superseded
combined cfg.DeanSealSpec (sql/38) after a successful load.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import pyodbc
from openpyxl import load_workbook

sys.path.insert(0, ".")
from src.api.dean_seal import (GASKET_SHEETS, SHEET_HEADER_TO_FIELD,  # noqa: E402
                               SHEET_TABLE, combo_hash, combo_key)

CS = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;'
      'DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;'
      'TrustServerCertificate=yes;')
SRC = Path("workbooks/Dean/SealNumbering.xlsx")
SQL_PATH = Path("sql/39_Create_Dean_Seal_Sheet_Tables.sql")
SHEETS = list(SHEET_TABLE)


def apply_migration(connection):
    cursor = connection.cursor()
    text = SQL_PATH.read_text(encoding="utf-8-sig")
    for batch in re.split(r"(?im)^\s*GO\s*$", text):
        if batch.strip():
            cursor.execute(batch)
            while cursor.nextset():
                pass


def classify_price(price_cell):
    """-> (raw, amount, status)"""
    if price_cell is None or str(price_cell).strip() == "":
        return None, None, "BLANK"
    if isinstance(price_cell, (int, float)):
        return str(price_cell), round(float(price_cell), 2), "PRICED"
    price_text = str(price_cell).strip()
    upper_text = price_text.upper().replace(".", "").replace(" ", "")
    if upper_text == "CF":
        return price_text, None, "CF"
    if upper_text == "TBD":
        return price_text, None, "TBD"
    try:
        return price_text, round(float(price_text.replace(",", "").replace("$", "")), 2), "PRICED"
    except ValueError:
        return price_text, None, "TBD"


def read_sheet(workbook, sheet_name):
    """-> rows (sheet, code, key, hash, price_raw, amount, status, source_row)"""
    row_iterator = workbook[sheet_name].iter_rows(min_row=3, values_only=True)
    header = next(row_iterator)
    column_index_by_header = {re.sub(r"\s+", " ", str(header_text).strip().lower()): i
           for i, header_text in enumerate(header) if header_text}
    column_index_by_field = {SHEET_HEADER_TO_FIELD[header_text]: i for header_text, i in column_index_by_header.items()
                 if header_text in SHEET_HEADER_TO_FIELD}
    code_column, price_column = column_index_by_header["alphanumeric code"], column_index_by_header.get("price")
    result_rows = []
    for source_row, row in enumerate(row_iterator, start=4):
        if row is None or code_column >= len(row) or row[code_column] is None or str(row[code_column]).strip() == "":
            continue
        values_by_field = {field_code: ("" if row[i] is None else str(row[i])) for field_code, i in column_index_by_field.items()}
        key = combo_key(values_by_field, sheet_name)
        price_raw, amount, price_status = classify_price(row[price_column] if price_column is not None and price_column < len(row) else None)
        result_rows.append((sheet_name, str(row[code_column]).strip(), key, combo_hash(key), price_raw, amount, price_status, source_row))
    return result_rows


def dedupe(rows):
    """-> (kept, discarded). Rows are in sheet order. For a repeated permutation the
    earlier row is kept and every later row is discarded. `kept` rows get a new
    sequential permutation number 1..N (position 8 appended: PermutationNo);
    `discarded` rows get the kept row appended (position 8: the retained row)."""
    first_row_by_hash = {}
    kept, discarded_rows = [], []
    for spec_row in rows:
        earlier_row = first_row_by_hash.get(spec_row[3])
        if earlier_row is None:
            first_row_by_hash[spec_row[3]] = spec_row
            kept.append(spec_row)
        else:
            discarded_rows.append(spec_row + (earlier_row,))
    kept = [spec_row + (i,) for i, spec_row in enumerate(kept, start=1)]
    return kept, discarded_rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    temp_workbook_path = Path(tempfile.mkdtemp()) / SRC.name
    shutil.copy(SRC, temp_workbook_path)
    workbook = load_workbook(temp_workbook_path, data_only=True, read_only=True)
    loaded = {}
    for sheet_name in SHEETS:
        rows = read_sheet(workbook, sheet_name)
        unique_rows, collision_rows = dedupe(rows)
        loaded[sheet_name] = (unique_rows, collision_rows)
        print(f"{sheet_name!r}: {len(rows)} coded rows -> {len(unique_rows)} unique permutations kept, "
              f"{len(collision_rows)} later duplicate rows discarded")
    workbook.close()
    if args.dry_run:
        return 0
    connection = pyodbc.connect(CS, autocommit=True)
    cursor = connection.cursor()
    cursor.fast_executemany = True
    # tables from the first (sql/39 v1) shape lack PermutationNo -> recreate
    cursor.execute("IF OBJECT_ID('cfg.DeanSealSpecCollision','U') IS NOT NULL DROP TABLE cfg.DeanSealSpecCollision")
    for sheet_key_for_drop in SHEETS:
        spec_table_name = f"cfg.DeanSealSpec_{SHEET_TABLE[sheet_key_for_drop]}"
        cursor.execute(f"IF OBJECT_ID('{spec_table_name}','U') IS NOT NULL AND COL_LENGTH('{spec_table_name}','PermutationNo') IS NULL DROP TABLE {spec_table_name}")
    apply_migration(connection)
    cursor.execute("DELETE FROM cfg.DeanSealSpecDiscarded")
    cursor.execute("DELETE FROM cfg.DeanSealSheet")
    for sheet_name, (unique_rows, collision_rows) in loaded.items():
        table_suffix = SHEET_TABLE[sheet_name]
        cursor.execute(f"DELETE FROM cfg.DeanSealSpec_{table_suffix}")
        cursor.executemany(
            f"INSERT INTO cfg.DeanSealSpec_{table_suffix} (PermutationNo, ComboHash, ComboKey, SealCode, "
            f"PriceRaw, PriceAmount, PriceStatus, SourceRow) VALUES (?,?,?,?,?,?,?,?)",
            [(spec_row[8], spec_row[3], spec_row[2], spec_row[1], spec_row[4], spec_row[5], spec_row[6], spec_row[7]) for spec_row in unique_rows])
        if collision_rows:
            cursor.executemany(
                "INSERT INTO cfg.DeanSealSpecDiscarded (SealRefKey, ComboHash, ComboKey, SealCode, "
                "KeptSealCode, PriceRaw, SourceRow) VALUES (?,?,?,?,?,?,?)",
                [(spec_row[0], spec_row[3], spec_row[2], spec_row[1], spec_row[8][1], spec_row[4], spec_row[7]) for spec_row in collision_rows])
        cursor.execute("INSERT INTO cfg.DeanSealSheet (SealRefKey, SpecTable, HasGasket) VALUES (?,?,?)",
                    sheet_name, f"DeanSealSpec_{table_suffix}", 1 if sheet_name in GASKET_SHEETS else 0)
        row_count = cursor.execute(f"SELECT COUNT(*) FROM cfg.DeanSealSpec_{table_suffix}").fetchone()[0]
        print(f"  cfg.DeanSealSpec_{table_suffix}: {row_count} rows")
    discarded_count = cursor.execute("SELECT COUNT(*) FROM cfg.DeanSealSpecDiscarded").fetchone()[0]
    print(f"  cfg.DeanSealSpecDiscarded: {discarded_count} rows")
    cursor.execute("IF OBJECT_ID('cfg.DeanSealSpec','U') IS NOT NULL DROP TABLE cfg.DeanSealSpec")
    print("Dropped superseded combined table cfg.DeanSealSpec (sql/38).")
    connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
