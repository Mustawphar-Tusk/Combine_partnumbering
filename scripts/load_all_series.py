"""Load ALL Fybroc series (including vertical series) into cfg.SeriesFieldOption.

Purpose: reloads the FYBROC option grid from the Selections sheet of the authoritative
Rev0.4 configuration workbook, enforcing the V6 rule that DIN/JIS flanges exist only
for series 1500, 1530, 1600 and 1630. Series codes are normalized to canonical TEXT
via norm_series() because the V6 Attributes table stores some series as text and
2530/3000/5500 as integers (see docs/design/DATA_TYPE_NORMALIZATION.md). No other
field types are altered here.

Source / inputs: workbooks/Fybroc/Fybroc Configuration Rev0.4.xlsx, sheet
"Selections": series codes in row 1 (columns 4-13), question in column 2, answer in
column 3, X/STD markers in the series columns, rows 2-678. Reads nothing from the DB.

Outputs / side effects: WRITES to PumpConfiguratorDB. Deletes the FYBROC rows of
cfg.SeriesFieldOption for MetadataPublicationId=2 and PumpFamilyId=2 (Dean rows are
left alone) and re-inserts them in batches of 500, committing after each phase.
Prints the series list, row counts, per-series counts and STD default count.

Run:
  uv run python scripts/load_all_series.py

Exit code: 0 on completion (loader, no pass/fail checks); an exception gives non-zero.
"""
import sys
from pathlib import Path

import openpyxl
import pyodbc

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.compiler.workbook_types import norm_series

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;"
    "Trusted_Connection=yes;"
    "Encrypt=yes;"
    "TrustServerCertificate=yes;"
)

def main():
    # Rev0.4 SUPERSEDES Rev0.3 (2026-08-26) as the authoritative Fybroc config
    # source. The Selections X/STD grid over rows 2-678 is byte-identical between
    # revisions (verified: docs/evidence/REV04_CONSTRAINTS/), so this reload is a
    # no-op on the loaded option set - the change is provenance (Rev0.4 authority).
    WORKBOOK = "Fybroc Configuration Rev0.4.xlsx"
    workbook = openpyxl.load_workbook(
        f"workbooks/Fybroc/{WORKBOOK}",
        read_only=True, data_only=True,
    )
    worksheet = workbook["Selections"]

    # Read series from header (row 1, cols 4-13). Normalize to canonical text
    # so a numeric-stored series (e.g. 5500) becomes "5500", not "5500.0".
    series_codes = []
    for column_number in range(4, 14):
        normalized_series = norm_series(worksheet.cell(row=1, column=column_number).value)
        if normalized_series:
            series_codes.append(normalized_series)
    print(f"Series in Selections: {series_codes}")

    # V6-AUTHORITATIVE flange rule (Nomenclature_V6.xlsm Attributes Series+Flange
    # code table, rows 23-42): DIN and JIS codes exist ONLY for these series.
    # All other series are ANSI-only. V6 governs over Rev0.3 Selections, which is
    # over-permissive (it marks DIN/JIS selectable for 2530 and 5500 too, but V6
    # has no code for those combinations, so we do not offer them).
    V6_DIN_JIS_SERIES = {"1500", "1530", "1600", "1630"}
    NON_ANSI_FLANGE_ANSWERS = {"din/iso flange", "jis flange"}

    # Read all rows
    rows = []
    flange_rows_dropped = 0
    for row_number in range(2, 679):
        question = worksheet.cell(row=row_number, column=2).value
        answer = worksheet.cell(row=row_number, column=3).value
        if not question or not answer:
            continue
        question = str(question).strip()
        answer = str(answer).strip()
        field_code = question.upper().replace(" ", "_").replace("-", "_")

        for i, series in enumerate(series_codes):
            marker = worksheet.cell(row=row_number, column=4 + i).value
            marker = str(marker).strip() if marker is not None else ""
            marker_upper = marker.upper()
            # Rev0.3 Selections three-state semantics:
            #   "STD"  -> selectable AND the standard/default for this series
            #   "X"    -> selectable (non-default)
            #   blank  -> not selectable (skip)
            if marker_upper in ("X", "STD"):
                # Enforce V6 authority on flange availability.
                if (
                    field_code == "FLANGE_TYPE"
                    and answer.lower() in NON_ANSI_FLANGE_ANSWERS
                    and series not in V6_DIN_JIS_SERIES
                ):
                    flange_rows_dropped += 1
                    continue
                is_standard = 1 if marker_upper == "STD" else 0
                rows.append((field_code, answer.lower(), series, marker_upper, is_standard))

    workbook.close()
    std_count = sum(1 for row in rows if row[4] == 1)
    print(f"Total rows: {len(rows)} (standard defaults: {std_count})")
    print(
        f"V6 flange authority: dropped {flange_rows_dropped} DIN/JIS rows for "
        f"non-{sorted(V6_DIN_JIS_SERIES)} series (over-permissive in Rev0.3)."
    )

    # Load into SQL
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=False)
    cursor = connection.cursor()

    publication_id = 2
    family_id = 2

    # Family-scoped clear + reload. cfg.SeriesFieldOption is SHARED across
    # families under the same publication (Dean rows were added under pub 2,
    # PumpFamilyId=1, in D110). A publication-only DELETE would WIPE Dean's
    # SFO rows - a cross-family regression. Scope the delete to FYBROC only.
    cursor.execute(
        "DELETE FROM cfg.SeriesFieldOption "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=?", publication_id, family_id)
    connection.commit()

    # Batch insert
    batch_size = 500
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        cursor.executemany(
            "INSERT INTO cfg.SeriesFieldOption "
            "(MetadataPublicationId, PumpFamilyId, SourceFieldCode, FieldCode, OptionValue, "
            " SeriesCode, WorkbookName, WorksheetName, SourceRow, SourceFieldCell, SourceValueCell, SourceSeriesCell, "
            " SelectionMarker, IsStandard) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(publication_id, family_id, "", row_field_code, option_value, series,
              WORKBOOK, "Selections", 0, "", "", "",
              marker, is_standard)
             for row_field_code, option_value, series, marker, is_standard in batch],
        )
    connection.commit()

    # Verify (FYBROC-scoped counts; Dean rows share this publication)
    total = cursor.execute(
        "SELECT COUNT(*) FROM cfg.SeriesFieldOption "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=?", publication_id, family_id
    ).fetchone()[0]
    print(f"\nPublished (FYBROC): {total} rows")

    for row_number in cursor.execute(
        "SELECT SeriesCode, COUNT(*) FROM cfg.SeriesFieldOption "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? "
        "GROUP BY SeriesCode ORDER BY SeriesCode", publication_id, family_id
    ).fetchall():
        print(f"  {row_number[0]}: {row_number[1]}")

    std_total = cursor.execute(
        "SELECT COUNT(*) FROM cfg.SeriesFieldOption "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? AND IsStandard=1",
        publication_id, family_id
    ).fetchone()[0]
    print(f"\nStandard (STD) defaults published (FYBROC): {std_total}")

    connection.close()


if __name__ == "__main__":
    main()
