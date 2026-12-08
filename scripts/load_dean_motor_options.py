"""Dean motor SELECTABLE OPTIONS from Motor Numbering.xlsm, sheet 'Pricing'.

Purpose: load the Dean motor option fields into cfg.SeriesFieldOption and
canonicalize FRAME_SIZE values. Library functions (read_block, combo_values,
apply_motor_options, canon_frame and the constants) are imported by
audit_dean_motor.py, load_dean_motor_numbering.py and d110_load_dean_config_v01.py.

Source / inputs: workbooks/Dean/Motor Numbering.xlsm (copied to a temp dir, then
read), and the DB tables stg.SegmentCombinationImport (DEAN MOTOR_SPEC rows),
cfg.PumpFamily, cfg.MetadataPublication and cfg.SeriesFieldOption.

Authority: Pricing rows 1..72, columns A..AC (the options block; field headers in
row 1, values below). The 'Constraints' and 'Base Codes' sheets are NOT read.
The 34,082 motor combinations (rows 98..34179, R..AD) (spec code + price / C.F.) further down the same
sheet are loaded separately by load_dean_motor_numbering.py.

Outputs / side effects: WRITES to the database (PumpConfiguratorDB). Dean only,
idempotent; with `--dry-run` only reads and prints the block-vs-combination
comparison. A temp copy of the workbook is created. Writes:
  * The 9 motor option fields (Motor, Motor Control, Rated Speed, Rated Power,
    Voltage, Phase/Frequency, Enclosure, Efficiency, Brand) as series-level rows
    in cfg.SeriesFieldOption for every Dean series. STD: Motor = 'Included' (a
    pump configuration that includes a motor always has the motor included);
    the other motor fields have no STD.
  * FRAME_SIZE is NOT replaced: each series' applicable frame sizes come from
    Pump Constraints (some series have none). Values are only canonicalized in
    place (UPPER + VP->HP) to match the motor combinations.

Run: called at the end of d110_load_dean_config_v01.py (which rebuilds all Dean
SFO rows), and runnable alone:
  uv run python scripts/load_dean_motor_options.py [--dry-run]

Exit code: 0 on success (and for --dry-run); the run fails with an assertion if
non-Dean cfg.SeriesFieldOption row counts change, or exits with a message if the
Pricing block is missing headers.
"""
from __future__ import annotations

import argparse
import re
import shutil
import tempfile
from pathlib import Path

import pyodbc
from openpyxl import load_workbook

CS = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;'
      'Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;')
WB_PATH = Path("workbooks/Dean/Motor Numbering.xlsm")
BLOCK_ROWS = (1, 72)          # header row 1, values 2..72
BLOCK_MAX_COL = 29            # A..AC
HEADER_TO_FIELD = {
    "Motor": "MOTOR", "Motor Control": "MOTOR_CONTROL", "Frame Size": "FRAME_SIZE",
    "Rated Speed": "RATED_SPEED", "Rated Power": "RATED_POWER", "Voltage": "VOLTAGE",
    "Phase/Frequency": "PHASE_FREQUENCY", "Enclosure": "ENCLOSURE",
    "Efficiency": "EFFICIENCY", "Brand": "BRAND",
}
OPTION_FIELDS = ["MOTOR", "MOTOR_CONTROL", "RATED_SPEED", "RATED_POWER", "VOLTAGE",
                 "PHASE_FREQUENCY", "ENCLOSURE", "EFFICIENCY", "BRAND"]
STD_VALUES = {"MOTOR": "Included"}


def canon_frame(value):
    return re.sub(r"VP$", "HP", str(value).strip().upper())


def read_block(workbook_path=WB_PATH):
    """{field_code: [values in sheet order]} from Pricing A1:AC72."""
    temp_path = Path(tempfile.mkdtemp()) / workbook_path.name
    shutil.copy(workbook_path, temp_path)
    workbook = load_workbook(temp_path, data_only=True, read_only=True)
    rows = list(workbook["Pricing"].iter_rows(min_row=BLOCK_ROWS[0], max_row=BLOCK_ROWS[1],
                                        max_col=BLOCK_MAX_COL, values_only=True))
    workbook.close()
    values_by_field = {}
    for column_index, header in enumerate(rows[0]):
        field_code = HEADER_TO_FIELD.get(str(header).strip()) if header is not None else None
        if not field_code:
            continue
        values = []
        for row in rows[1:]:
            value = row[column_index] if column_index < len(row) else None
            if value not in (None, ""):
                values.append(canon_frame(value) if field_code == "FRAME_SIZE" else str(value).strip())
        values_by_field[field_code] = list(dict.fromkeys(values))
    missing = set(HEADER_TO_FIELD.values()) - set(values_by_field)
    if missing:
        raise SystemExit(f"Pricing options block is missing headers for {sorted(missing)}")
    return values_by_field


def combo_values(cursor):
    """{field: set(values)} present in the loaded MOTOR_SPEC combinations."""
    values_by_field = {field_code: set() for field_code in HEADER_TO_FIELD.values()}
    for (selections_json,) in cursor.execute("SELECT SelectionsJson FROM stg.SegmentCombinationImport "
                             "WHERE FamilyCode='DEAN' AND SegmentCode='MOTOR_SPEC'"):
        import json
        for field_code, value in json.loads(selections_json).items():
            if field_code in values_by_field:
                values_by_field[field_code].add(value)
    return values_by_field


def apply_motor_options(cursor, dean_family_id, publication_id, block=None):
    block = block or read_block()
    placeholders = ",".join("?" * len(OPTION_FIELDS))
    series = sorted({row[0] for row in cursor.execute(
        "SELECT DISTINCT SeriesCode FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? "
        "AND FieldCode='PUMP_CONFIGURATION'", dean_family_id)})
    # canonicalize FRAME_SIZE in place (keeps each series' Pump Constraints set)
    canonicalized_count = duplicate_count = 0
    option_id_by_key = {}
    for option_id, series_code, size, option_value in cursor.execute(
            "SELECT SeriesFieldOptionId, SeriesCode, SizeCode, OptionValue FROM cfg.SeriesFieldOption "
            "WHERE PumpFamilyId=? AND FieldCode='FRAME_SIZE' ORDER BY SeriesFieldOptionId", dean_family_id).fetchall():
        key = (series_code, size, canon_frame(option_value))
        if key in option_id_by_key:
            cursor.execute("DELETE FROM cfg.SeriesFieldOption WHERE SeriesFieldOptionId=?", option_id)
            duplicate_count += 1
            continue
        option_id_by_key[key] = option_id
        if canon_frame(option_value) != option_value:
            cursor.execute("UPDATE cfg.SeriesFieldOption SET OptionValue=? WHERE SeriesFieldOptionId=?",
                        canon_frame(option_value), option_id)
            canonicalized_count += 1
    cursor.execute(f"DELETE FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND FieldCode IN ({placeholders})",
                dean_family_id, *OPTION_FIELDS)
    batch = []
    for series_code in series:
        for field_code in OPTION_FIELDS:
            for value in block[field_code]:
                is_std = STD_VALUES.get(field_code) == value
                batch.append((publication_id, dean_family_id, field_code, field_code, value, series_code, WB_PATH.name, "Pricing",
                              "STD" if is_std else "X", 1 if is_std else 0))
    cursor.fast_executemany = True
    cursor.executemany(
        "INSERT INTO cfg.SeriesFieldOption (MetadataPublicationId, PumpFamilyId, SourceFieldCode, "
        "FieldCode, OptionValue, SeriesCode, SizeCode, WorkbookName, WorksheetName, SourceRow, "
        "SourceFieldCell, SourceValueCell, SourceSeriesCell, IsActive, CreatedAt, SelectionMarker, "
        "IsStandard) VALUES (?,?,?,?,?,?,NULL,?,?,0,'A1:AC72','','',1,SYSUTCDATETIME(),?,?)", batch)
    return {"series": len(series), "rows": len(batch), "frame_canonicalized": canonicalized_count,
            "frame_dupes_merged": duplicate_count}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    block = read_block()
    for field_code, value in block.items():
        print(f"  {field_code}: {len(value)} {value if len(value) <= 10 else value[:6] + ['...']}")
    connection = pyodbc.connect(CS, autocommit=True)
    cursor = connection.cursor()
    combo_values_by_field = combo_values(cursor)
    for field_code, values in block.items():
        block_only, combos_only = set(values) - combo_values_by_field[field_code], combo_values_by_field[field_code] - set(values)
        if block_only or combos_only:
            print(f"  [{field_code}] block-only (no combination): {sorted(block_only)}  combos-only: {sorted(combos_only)}")
    if args.dry_run:
        return 0
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    publication_id = cursor.execute("SELECT TOP 1 MetadataPublicationId FROM cfg.MetadataPublication "
                      "WHERE Status='Active' ORDER BY ActivatedAt DESC").fetchone()[0]
    non_dean_count_before = cursor.execute("SELECT COUNT(*) FROM cfg.SeriesFieldOption WHERE PumpFamilyId<>?", dean_family_id).fetchone()[0]
    print(apply_motor_options(cursor, dean_family_id, publication_id, block))
    non_dean_count_after = cursor.execute("SELECT COUNT(*) FROM cfg.SeriesFieldOption WHERE PumpFamilyId<>?", dean_family_id).fetchone()[0]
    assert non_dean_count_before == non_dean_count_after, "non-DEAN SFO changed!"
    print("non-DEAN SFO unchanged:", non_dean_count_after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
