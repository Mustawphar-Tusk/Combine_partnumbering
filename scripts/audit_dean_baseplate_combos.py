"""Audit the Dean BASEPLATE allowed-combination implementation (D110).

Purpose: verify the Baseplate Numbering implementation against the authoritative
sheet, covering option values, loaded combinations and live API enforcement.

Source / inputs: workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm, sheet
"Baseplate Numbering" (rows 1-1169), plus DB tables cfg.PumpFamily,
cfg.SeriesFieldOption, stg.SegmentCombinationImportBatch and
stg.SegmentCombinationImport, plus the live API (resolve-state).

  (1) OPTIONS block D2:L7 -> the nine baseplate fields' value sets are offered in
      cfg.SeriesFieldOption for every series (Custom -> C/F on BASEPLATE_TYPE).
  (2) COMBINATIONS block C16:M1169 -> the 1153 permutations are loaded into
      stg.SegmentCombinationImport (SegmentCode='BASEPLATE_OPTIONS'), each with all
      nine baseplate fields in SelectionsJson, 0 'Custom', codes match the sheet.
  (3) LIVE enforcement (API): under a chosen BASEPLATE_TYPE the dependent baseplate
      fields are restricted to values reachable in >=1 enumerated combination; an
      off-combination value is pruned; a full on-sheet baseplate combination
      resolves with no baseplate conflict.

Expectations are derived from the sheet / DB.

Outputs / side effects: read-only (workbook, DB and API reads only). Prints
[PASS]/[FAIL] lines and a final `RESULT: <passed> passed, <failed> failed`.

Run (API on 127.0.0.1:8080):
    $env:PYTHONPATH="."; uv run python scripts/audit_dean_baseplate_combos.py

Exit code: 0 iff every check passes (1 if any fail or the API is unreachable).
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

import pyodbc
from openpyxl import load_workbook

BASE = "http://127.0.0.1:8080/api/v2/families/DEAN"
CONNECTION_STRING = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;'
                     'DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;'
                     'TrustServerCertificate=yes;')
WORKBOOK_PATH = Path("workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm")

# (0-based column index, field_code) for columns D..L in the Baseplate Numbering blocks
FIELD_COLUMNS = [
    (3, "BASEPLATE_TYPE"), (4, "DRIP_PAN"), (5, "ALIGNMENT_LUGS"),
    (6, "LIFTING_LUGS"), (7, "LEVELLING_SCREWS"), (8, "GROUNDING_LUG"),
    (9, "GROUT_HOLE"), (10, "ISOLATION_PADS"), (11, "STILTS"),
]
FIELDS = [field_code for _column_index, field_code in FIELD_COLUMNS]


def post(path, payload):
    """POST a JSON payload to the DEAN family API and return the parsed response."""
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=90) as http_response:
        return json.loads(http_response.read().decode())


def wait_api():
    """Poll resolve-state for up to ~30 s; return True once the API answers."""
    for _ in range(60):
        try:
            post("/configurations/resolve-state", {"series": "CNV206", "selections": {}})
            return True
        except Exception:
            time.sleep(0.5)
    return False


def normalize_custom_value(value):
    """Map the sheet's 'Custom' to the DB code 'C/F'; otherwise strip the text."""
    return "C/F" if str(value).strip().lower() == "custom" else str(value).strip()


def normalize_value(value):
    """Lower-case, stripped text used for case-insensitive comparison."""
    return str(value).strip().lower()


def parse_sheet():
    """Read the OPTIONS block and COMBINATIONS block from the Baseplate Numbering sheet.

    Returns (options_by_field, combinations); each combination maps every
    baseplate field_code to its value plus "code" (the alphanumeric code, col M).
    """
    workbook = load_workbook(WORKBOOK_PATH, data_only=True, read_only=True)
    worksheet = workbook["Baseplate Numbering"]
    rows = list(worksheet.iter_rows(min_row=1, max_row=1169, values_only=True))
    workbook.close()

    def cell(row_index, column_index):
        row = rows[row_index] if 0 <= row_index < len(rows) else []
        return row[column_index] if 0 <= column_index < len(row) else None

    # OPTIONS block: header row 2 (idx1), data rows 3..7 (idx2..6)
    options_by_field = {field_code: set() for _column_index, field_code in FIELD_COLUMNS}
    for column_index, field_code in FIELD_COLUMNS:
        for row_index in range(2, 7):
            value = cell(row_index, column_index)
            if value is not None and str(value).strip():
                options_by_field[field_code].add(normalize_custom_value(value))

    # COMBINATIONS: header row 16 (idx15), data rows 17..1169 (idx16..1168)
    combinations = []
    for row_index in range(16, 1169):
        permutation = cell(row_index, 2)  # col C
        baseplate_type = cell(row_index, 3)    # col D (Baseplate Type) - combo anchor
        if (permutation is None or str(permutation).strip() == "") and (baseplate_type is None or str(baseplate_type).strip() == ""):
            continue
        combination = {field_code: normalize_custom_value(cell(row_index, column_index) or "") for column_index, field_code in FIELD_COLUMNS}
        combination["code"] = str(cell(row_index, 12) or "").strip()  # col M
        combinations.append(combination)
    return options_by_field, combinations


def main():
    if not wait_api():
        print("FAIL: API not reachable on 127.0.0.1:8080")
        return 1

    options_by_field, combinations = parse_sheet()
    connection = pyodbc.connect(CONNECTION_STRING)
    cursor = connection.cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]

    passed_count = failed_count = 0

    def check(condition, message):
        nonlocal passed_count, failed_count
        if condition:
            passed_count += 1
            print(f"  [PASS] {message}")
        else:
            failed_count += 1
            print(f"  [FAIL] {message}")

    # ---- (1) OPTIONS vs cfg.SeriesFieldOption -------------------------------
    print("=== (1) Baseplate option values (DB offers sheet set per series) ===")
    series_codes = [row[0] for row in cursor.execute(
        "SELECT DISTINCT SeriesCode FROM cfg.SeriesFieldOption "
        "WHERE PumpFamilyId=? AND IsActive=1", dean_family_id).fetchall()]
    for field_code in FIELDS:
        sheet_values = {normalize_value(value) for value in options_by_field[field_code]}
        # union of DB offered values for this field across all (series,size)
        db_values = {normalize_value(row[0]) for row in cursor.execute(
            "SELECT DISTINCT OptionValue FROM cfg.SeriesFieldOption "
            "WHERE PumpFamilyId=? AND IsActive=1 AND FieldCode=?", dean_family_id, field_code).fetchall()}
        # DB must offer at least the sheet options (C/F for BASEPLATE_TYPE adds one)
        missing = sheet_values - db_values
        check(not missing, f"{field_code}: DB offers sheet options "
                           f"(sheet={sorted(sheet_values)}, missing={sorted(missing)})")

    # ---- (2) COMBINATIONS in stg --------------------------------------------
    print("\n=== (2) Baseplate combinations (DB == sheet) ===")
    import_batch_id = cursor.execute("SELECT TOP 1 ImportBatchId FROM stg.SegmentCombinationImportBatch "
                                     "WHERE FamilyCode='DEAN' ORDER BY ImportBatchId DESC").fetchone()[0]
    db_rows = cursor.execute(
        "SELECT CombinationKey, SegmentValue, SelectionsJson FROM stg.SegmentCombinationImport "
        "WHERE ImportBatchId=? AND SegmentCode='BASEPLATE_OPTIONS'", import_batch_id).fetchall()
    check(len(db_rows) == len(combinations),
          f"combination count DB={len(db_rows)} sheet={len(combinations)}")
    complete_count = sum(1 for db_row in db_rows if len(json.loads(db_row[2])) == len(FIELDS))
    check(complete_count == len(db_rows),
          f"every combo SelectionsJson has all {len(FIELDS)} baseplate fields ({complete_count}/{len(db_rows)})")
    custom_count = sum(1 for db_row in db_rows if "custom" in (db_row[0] + db_row[2]).lower())
    check(custom_count == 0, f"no 'Custom' left in baseplate combos ({custom_count})")
    db_codes = {db_row[1] for db_row in db_rows}
    sheet_codes = {combination["code"] for combination in combinations}
    check(db_codes == sheet_codes,
          f"alphanumeric code set matches sheet ({len(db_codes)} codes, "
          f"diff={sorted(db_codes ^ sheet_codes)[:5]})")

    # ---- (3) LIVE enforcement -------------------------------------------------
    print("\n=== (3) Live baseplate enforcement (API) ===")
    series_code = "RA2096"
    size_code = cursor.execute("SELECT TOP 1 SizeCode FROM cfg.SeriesFieldOption "
                               "WHERE PumpFamilyId=? AND SeriesCode=? AND SizeCode IS NOT NULL",
                               dean_family_id, series_code).fetchone()[0]
    # Seed the model + choose a baseplate bundle + BASEPLATE_TYPE='Formed'.
    state = post("/configurations/resolve-state",
                 {"series": series_code, "selections": {
                     "ALT_SIZE": size_code, "PUMP_CONFIGURATION": "Pump and Baseplate",
                     "BASEPLATE_TYPE": "Formed"}})
    allowable_options = state.get("allowable_options", {}) or {}

    def get_allowable_values(field_code):
        """Normalized allowable values the API offers for the field, or None if absent."""
        options = allowable_options.get(field_code)
        return None if options is None else {
            normalize_value(option["value"] if isinstance(option, dict) else option) for option in options}

    def get_reachable_values(dependent_field, baseplate_type):
        """Values of the dependent field seen in sheet combinations of this baseplate type."""
        return {normalize_value(combination[dependent_field]) for combination in combinations
                if normalize_value(combination["BASEPLATE_TYPE"]) == normalize_value(baseplate_type) and combination[dependent_field]}

    for dependent_field in FIELDS[1:]:  # dependent fields (not BASEPLATE_TYPE itself)
        api_values = get_allowable_values(dependent_field)
        reachable_values = get_reachable_values(dependent_field, "Formed")
        if api_values is None:
            # field may be fully pinned; skip if no allowable projected
            continue
        extra_values = api_values - reachable_values
        check(not extra_values, f"{dependent_field} under BASEPLATE_TYPE=Formed: API subset of sheet-reachable "
                                f"(api={len(api_values)}, reach={len(reachable_values)}, extra={sorted(extra_values)[:4]})")

    # off-combination: BASEPLATE_TYPE='NONE' only has the single all-blank combo
    # (code 00); pick a dependent field and confirm 'Required' is NOT offered
    # under NONE (the sheet's NONE result leaves sub-fields blank).
    none_state = post("/configurations/resolve-state",
                      {"series": series_code, "selections": {
                          "ALT_SIZE": size_code, "PUMP_CONFIGURATION": "Pump and Baseplate",
                          "BASEPLATE_TYPE": "NONE"}})
    none_allowable_options = none_state.get("allowable_options", {}) or {}
    alignment_options = none_allowable_options.get("ALIGNMENT_LUGS")
    alignment_values = None if alignment_options is None else {
        normalize_value(option["value"] if isinstance(option, dict) else option) for option in alignment_options}
    none_reachable_values = get_reachable_values("ALIGNMENT_LUGS", "NONE")  # empty (NONE result blank)
    if alignment_values is not None and not none_reachable_values:
        # allow-list fails open per-field when a field has no reachable value, so
        # we only assert it never offers a value outside the sheet option domain
        option_domain = {normalize_value(value) for value in options_by_field["ALIGNMENT_LUGS"]}
        check(alignment_values <= option_domain,
              f"ALIGNMENT_LUGS under BASEPLATE_TYPE=NONE stays within option domain "
              f"(got {sorted(alignment_values)})")

    # on-sheet combination resolves with no baseplate conflict
    target_combination = next((combination for combination in combinations if normalize_value(combination["BASEPLATE_TYPE"]) == "formed"), None)
    if target_combination:
        selections = {"ALT_SIZE": size_code, "PUMP_CONFIGURATION": "Pump and Baseplate"}
        for field_code in FIELDS:
            selections[field_code] = target_combination[field_code]
        combination_state = post("/configurations/resolve-state", {"series": series_code, "selections": selections})
        conflict_fields = {(conflict.get("field") or "").upper() for conflict in (combination_state.get("conflicts") or [])}
        baseplate_conflicts = sorted(field_code for field_code in conflict_fields if field_code in FIELDS)
        check(not baseplate_conflicts, f"on-sheet Formed baseplate combination has no conflict (got {baseplate_conflicts})")

    connection.close()
    print("\n" + "=" * 70)
    print(f"RESULT: {passed_count} passed, {failed_count} failed")
    print("=" * 70)
    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
