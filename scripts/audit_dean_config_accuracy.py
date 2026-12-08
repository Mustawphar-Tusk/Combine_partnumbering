"""Purpose: D110 exhaustive accuracy audit: proves cfg.SeriesFieldOption (DEAN) equals the STD/X matrix
of the 'Pump Constraints' sheet for every (series, size, field), with the sheet as oracle.
Source / inputs: workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm, sheet
"Pump Constraints" (group headers on row 2, value headers + Series/Size/A number
on row 3, data from row 4); DB table cfg.SeriesFieldOption (DEAN, IsActive=1).
Motor-domain fields (MOTOR_DOMAIN_FIELDS) are excluded on both sides.
Outputs / side effects: read-only; prints FAIL lines with samples and a final
"RESULT: N passed, M failed" line.
Run: $env:PYTHONPATH="."; uv run python scripts/audit_dean_config_accuracy.py
Exit code: 0 iff the DB is an exact image of the sheet's STD/X matrix (no
MISSING, EXTRA, STD-mismatch or field-presence diffs, one STD per field at most);
1 on any failure.


Proves, for EVERY (series, size, field), that cfg.SeriesFieldOption (DEAN) matches
the authoritative "Pump Constraints" sheet of PumpConfiguration_Logic_0.1.xlsm
EXACTLY:
  * every STD/X cell in the sheet is present in the DB (no MISSING),
  * every DB row corresponds to an STD/X cell in the sheet (no EXTRA),
  * the STD flag / SelectionMarker matches the sheet cell (no STD-MISMATCH).

The sheet is re-parsed INDEPENDENTLY here (own column-group walk) so this is a
true oracle, not a replay of the loader's parse. Only the canonicalization
contract (norm_label field-code mapping + _norm_value value normalization) is
reused from the loader, because that IS the agreed contract between sheet labels
and DB codes.

Expectations are derived entirely from the sheet (nothing hardcoded).
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

import pyodbc
from openpyxl import load_workbook

# Reuse ONLY the canonicalization contract from the loader (not its parse).
from scripts.d110_load_dean_config_v01 import norm_label, _norm_value  # type: ignore

CONNECTION_STRING = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;'
      'DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;'
      'TrustServerCertificate=yes;')
WORKBOOK_PATH = Path("workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm")

# Motor-domain fields whose AUTHORITY is the new "Motor Numbering.xlsm", NOT the
# Pump Constraints sheet this audit oracles against. They are EXCLUDED here and
# covered by scripts/audit_dean_motor_numbering.py instead:
#  - the 9 pure-motor fields do not exist in Pump Constraints at all;
#  - FRAME_SIZE exists in Pump Constraints (applicability) but its VALUES are now
#    canonicalized (UPPER + VP->HP) to match the motor combos, so a raw-literal
#    equality against the sheet no longer applies. Its per-series applicability is
#    preserved by the loader (canonicalize-in-place, never add/remove frames).
MOTOR_DOMAIN_FIELDS = {
    "MOTOR", "MOTOR_CONTROL", "RATED_SPEED", "RATED_POWER", "VOLTAGE",
    "PHASE_FREQUENCY", "ENCLOSURE", "EFFICIENCY", "BRAND", "FRAME_SIZE",
}


def _get_column_letter(zero_based_index: int) -> str:
    column_letters, column_number = "", zero_based_index + 1
    while column_number > 0:
        column_number, grid_row = divmod(column_number - 1, 26)
        column_letters = chr(65 + grid_row) + column_letters
    return column_letters


def parse_sheet_oracle():
    """Independent re-parse of 'Pump Constraints'.

    Returns:
      expected: {(series, size): {field_code: {norm_value: 'STD'|'X'}}}
      meta: dict with counts + the raw (series,size) order and any anomalies.
    """
    workbook = load_workbook(WORKBOOK_PATH, data_only=True, read_only=True)
    worksheet = workbook["Pump Constraints"]
    grid = [list(grid_row) for grid_row in worksheet.iter_rows(min_row=1, max_row=worksheet.max_row,
                                          values_only=True)]
    workbook.close()

    def read_cell(target_row_index, target_column_index):
        row = grid[target_row_index] if 0 <= target_row_index < len(grid) else []
        return row[target_column_index] if 0 <= target_column_index < len(row) else None

    column_count = max((len(grid_row) for grid_row in grid), default=0)
    group_header_row_index = 1  # 0-based -> sheet row 2 = group headers
    value_header_row_index = 2  # sheet row 3 = value headers + identity

    # group header positions on row 2 (independent contiguous-left assignment)
    group_at = {}
    for column_index in range(column_count):
        cell_value = read_cell(group_header_row_index, column_index)
        if cell_value is not None and str(cell_value).strip():
            group_at[column_index] = str(cell_value).strip()
    group_cols = sorted(group_at)

    def group_for(column_index):
        chosen = None
        for group_column in group_cols:
            if group_column <= column_index:
                chosen = group_at[group_column]
            else:
                break
        return chosen

    # identity columns on row 3
    identity_columns = {}
    for column_index in range(column_count):
        cell_value = read_cell(value_header_row_index, column_index)
        if cell_value is None:
            continue
        header_text = str(cell_value).strip().lower()
        if header_text == "a number":
            identity_columns["a"] = column_index
        elif header_text == "series":
            identity_columns["series"] = column_index
        elif header_text == "size":
            identity_columns["size"] = column_index
    assert {"series", "size"} <= set(identity_columns), f"identity cols missing: {identity_columns}"

    # value columns -> (field_code, raw_value_header)
    field_code_by_column = {}
    value_header_by_column = {}
    unmapped_groups = set()
    mapped_fields = set()
    for column_index in range(column_count):
        value_header = read_cell(value_header_row_index, column_index)
        if value_header is None or str(value_header).strip() == "":
            continue
        if column_index in identity_columns.values():
            continue
        group_name = group_for(column_index)
        if group_name is None:
            continue
        field_code = norm_label(group_name)
        if field_code is None:
            unmapped_groups.add(group_name)
            continue
        field_code_by_column[column_index] = field_code
        value_header_by_column[column_index] = str(value_header).strip()
        mapped_fields.add(field_code)

    # data rows 4.. (0-based 3..) while series present
    expected = {}
    order = []
    raw_cell_count = 0
    dup_value_headers = 0
    series_column, size_column = identity_columns["series"], identity_columns["size"]
    a_number_column = identity_columns.get("a")
    for row_index in range(3, len(grid)):
        series_code = read_cell(row_index, series_column)
        if series_code is None or str(series_code).strip() == "":
            continue
        series = str(series_code).strip()
        size = read_cell(row_index, size_column)
        size = str(size).strip() if size is not None else ""
        key = (series, size)
        fieldmap = expected.setdefault(key, {})
        order.append(key)
        for column_index, field_code in field_code_by_column.items():
            # Motor-domain fields are authored by Motor Numbering.xlsm, not this
            # sheet -> excluded from the Pump-Constraints oracle (see
            # MOTOR_DOMAIN_FIELDS; covered by audit_dean_motor_numbering.py).
            if field_code in MOTOR_DOMAIN_FIELDS:
                continue
            cell_marker = read_cell(row_index, column_index)
            cell_marker = str(cell_marker).strip().upper() if cell_marker is not None else ""
            if cell_marker not in ("STD", "X"):
                continue
            normalized_value = _norm_value(field_code, value_header_by_column[column_index])
            marker_by_value = fieldmap.setdefault(field_code, {})
            if normalized_value in marker_by_value:
                dup_value_headers += 1  # duplicate value header column collapses
            marker_by_value[normalized_value] = cell_marker
            raw_cell_count += 1

    # collapse means the stored count can be < raw cell count; recompute stored
    stored_cells = sum(len(marker_by_value) for field_markers in expected.values() for marker_by_value in field_markers.values())
    meta = {
        "models": len(expected),
        "series": len({series_code for series_code, _ in expected}),
        "fields": len(mapped_fields),
        "raw_cells": raw_cell_count,
        "stored_cells": stored_cells,
        "dup_value_headers": dup_value_headers,
        "unmapped_groups": sorted(unmapped_groups),
        "order": order,
    }
    return expected, meta


def read_db():
    """{(series, size): {field: {value: 'STD'|'X'}}} from DB DEAN active rows.
    Motor-domain fields (authored by Motor Numbering.xlsm) are excluded - they
    are audited by audit_dean_motor_numbering.py, not against Pump Constraints."""
    connection = pyodbc.connect(CONNECTION_STRING)
    cursor = connection.cursor()
    dean = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily "
                     "WHERE FamilyCode='DEAN'").fetchone()[0]
    rows = cursor.execute(
        "SELECT SeriesCode, SizeCode, FieldCode, OptionValue, SelectionMarker, IsStandard "
        "FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND IsActive=1", dean
    ).fetchall()
    connection.close()
    actual = {}
    duplicate_count = 0
    for series_code, size, field, value, marker, is_std in rows:
        if field in MOTOR_DOMAIN_FIELDS:
            continue
        key = (str(series_code).strip(), str(size).strip() if size is not None else "")
        cell_marker = (marker or "").strip().upper()
        if cell_marker not in ("STD", "X"):
            cell_marker = "STD" if is_std else "X"
        marker_by_value = actual.setdefault(key, {}).setdefault(field, {})
        if value in marker_by_value:
            duplicate_count += 1
        marker_by_value[value] = cell_marker
    return actual, duplicate_count, len(rows)


def main():
    print("=" * 92)
    print("DEAN CONFIG DATA-ACCURACY AUDIT (Pump Constraints sheet == DB, per field)")
    print("=" * 92)

    expected, meta = parse_sheet_oracle()
    actual, db_dup, db_rows = read_db()

    print(f"sheet oracle: {meta['models']} models, {meta['series']} series, "
          f"{meta['fields']} mapped fields, {meta['raw_cells']} raw STD/X cells "
          f"-> {meta['stored_cells']} distinct (model,field,value) "
          f"(dup value headers collapsed: {meta['dup_value_headers']})")
    print(f"DB:           {db_rows} DEAN active rows "
          f"(duplicate (model,field,value) in DB: {db_dup})")
    if meta["unmapped_groups"]:
        print(f"  NOTE unmapped (skipped) group headers: {meta['unmapped_groups']}")

    passed = failed = 0

    def check(condition, message):
        nonlocal passed, failed
        if condition:
            passed += 1
        else:
            failed += 1
            print(f"  [FAIL] {message}")

    # (0) structural: same set of (series,size) models, and no DB dup
    exp_models = set(expected)
    act_models = set(actual)
    check(db_dup == 0, f"DB has duplicate (model,field,value) rows: {db_dup}")
    check(exp_models == act_models,
       f"model set differs: only-sheet={sorted(exp_models - act_models)[:8]} "
       f"only-db={sorted(act_models - exp_models)[:8]}")

    # (1..3) per (model, field) exact equality
    missing = []      # sheet has, DB lacks
    extra = []        # DB has, sheet lacks
    std_mismatch = []  # value present both sides but marker differs
    field_missing = []  # whole field present one side only for a model

    all_models = sorted(exp_models | act_models)
    for key in all_models:
        expected_fields = expected.get(key, {})
        actual_fields = actual.get(key, {})
        for field in set(expected_fields) | set(actual_fields):
            expected_values = expected_fields.get(field)
            actual_values = actual_fields.get(field)
            if expected_values is None:
                field_missing.append((key, field, "DB-only-field"))
                for option_value in actual_values:
                    extra.append((key, field, option_value, actual_values[option_value]))
                continue
            if actual_values is None:
                field_missing.append((key, field, "sheet-only-field"))
                for option_value in expected_values:
                    missing.append((key, field, option_value, expected_values[option_value]))
                continue
            for option_value in set(expected_values) | set(actual_values):
                expected_marker = expected_values.get(option_value)
                actual_marker = actual_values.get(option_value)
                if expected_marker is not None and actual_marker is None:
                    missing.append((key, field, option_value, expected_marker))
                elif actual_marker is not None and expected_marker is None:
                    extra.append((key, field, option_value, actual_marker))
                elif expected_marker != actual_marker:
                    std_mismatch.append((key, field, option_value, f"sheet={expected_marker} db={actual_marker}"))

    print("\n=== per-(model,field) exact equality ===")
    check(len(missing) == 0, f"{len(missing)} MISSING (sheet has, DB lacks)")
    check(len(extra) == 0, f"{len(extra)} EXTRA (DB has, sheet lacks)")
    check(len(std_mismatch) == 0, f"{len(std_mismatch)} STD/marker mismatches")
    check(len(field_missing) == 0, f"{len(field_missing)} whole-field presence diffs")

    def sample(items, limit=12):
        for item in items[:limit]:
            print("     ", item)
        if len(items) > limit:
            print(f"      ... (+{len(items) - limit} more)")

    if missing:
        print("  -- MISSING sample --"); sample(missing)
    if extra:
        print("  -- EXTRA sample --"); sample(extra)
    if std_mismatch:
        print("  -- STD-MISMATCH sample --"); sample(std_mismatch)
    if field_missing:
        print("  -- FIELD-PRESENCE sample --"); sample(field_missing)

    # (4) STD-count parity (exactly one authoritative STD count from the sheet)
    exp_std = sum(1 for field_markers in expected.values() for marker_by_value in field_markers.values()
                  for cell_marker in marker_by_value.values() if cell_marker == "STD")
    act_std = sum(1 for field_markers in actual.values() for marker_by_value in field_markers.values()
                  for cell_marker in marker_by_value.values() if cell_marker == "STD")
    print("\n=== STD-flag parity ===")
    check(exp_std == act_std, f"STD count differs: sheet={exp_std} db={act_std}")
    print(f"  sheet STD cells={exp_std}  db STD rows={act_std}")

    # (5) each model that has any STD field: at most one STD per field
    multi_std = []
    for key, field_markers in actual.items():
        for field, marker_by_value in field_markers.items():
            stds = [cell_value for cell_value, cell_marker in marker_by_value.items() if cell_marker == "STD"]
            if len(stds) > 1:
                multi_std.append((key, field, stds))
    print("\n=== at most one STD per (model,field) ===")
    check(len(multi_std) == 0, f"{len(multi_std)} (model,field) with >1 STD")
    if multi_std:
        sample(multi_std)

    print("\n" + "=" * 92)
    print(f"RESULT: {passed} passed, {failed} failed")
    print("=" * 92)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
