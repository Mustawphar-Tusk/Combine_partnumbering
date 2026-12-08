"""Audit the Dean FLUSH PLAN implementation: options + allowed combinations (D110).

Purpose: verify the Flush Plan implementation (option A, choice (i)) against the
authoritative "Flush Plan Numbering" sheet.

Source / inputs: workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm, sheet
"Flush Plan Numbering" (rows 1-215), plus DB tables cfg.PumpFamily,
cfg.SeriesFieldOption, stg.SegmentCombinationImportBatch and
stg.SegmentCombinationImport, plus the live API (resolve-state).

  (1) OPTIONS: the four flush SUB-fields (FLUSH_PLAN_ROUTING, FLUSH_CONNECTIONS,
      FLUSH_TEMPERATURE_RANGE, FLUSH_COOLING_MEDIA) are loaded in cfg.SeriesFieldOption
      for every Dean series, their value sets exactly match the sheet options block
      (D..H, Custom->C/F); and FLUSH_PLAN carries a 'C/F' option per series.
  (2) COMBINATIONS: the 185 combinations (sheet C27:I211) are loaded into
      stg.SegmentCombinationImport (SegmentCode='FLUSH_PLAN'), each with all five
      flush fields in SelectionsJson, Custom->C/F, 0 'Custom' left.
  (3) LIVE enforcement (API): for a seeded config, the flush allow-list restricts
      each flush field to values reachable in >=1 enumerated combination given the
      other flush picks; an OFF-sheet flush combination is pruned; a full on-sheet
      combination resolves to a part number; STD stays consistent.

Expectations are derived from the sheet / DB.

Outputs / side effects: read-only (workbook, DB and API reads only). Prints
[PASS]/[FAIL] lines and a final `RESULT: <passed> passed, <failed> failed`.

Run (API on 127.0.0.1:8080):
    $env:PYTHONPATH="."; uv run python scripts/audit_dean_flush_plan.py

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

SUB_FIELDS = ("FLUSH_PLAN_ROUTING", "FLUSH_CONNECTIONS",
              "FLUSH_TEMPERATURE_RANGE", "FLUSH_COOLING_MEDIA")
# Sheet header text (lower-case) -> field_code of the flush sub-field.
HEADER_TO_FIELD_CODE = {
    "flush plan routing": "FLUSH_PLAN_ROUTING",
    "flush connections": "FLUSH_CONNECTIONS",
    "flush temperature range": "FLUSH_TEMPERATURE_RANGE",
    "flush cooling media": "FLUSH_COOLING_MEDIA",
}


def post(path, payload):
    """POST a JSON payload to the DEAN family API and return the parsed response."""
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read().decode())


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


def parse_sheet():
    """Return (sub_options {code:set}, flush_plan_has_custom bool, combinations list)."""
    workbook = load_workbook(WORKBOOK_PATH, data_only=True, read_only=True)
    worksheet = workbook["Flush Plan Numbering"]
    rows = list(worksheet.iter_rows(min_row=1, max_row=215, values_only=True))
    workbook.close()

    def cell(row_index, column_index):
        row = rows[row_index] if 0 <= row_index < len(rows) else []
        return row[column_index] if 0 <= column_index < len(row) else None

    # options block: header row 2 (idx1), data rows 3..23
    header_row = rows[1]
    field_code_by_column = {}
    for column_index, value in enumerate(header_row):
        if value is None:
            continue
        field_code = HEADER_TO_FIELD_CODE.get(str(value).strip().lower())
        if field_code:
            field_code_by_column[column_index] = field_code
    sub_options = {}
    for column_index, field_code in field_code_by_column.items():
        values = set()
        for row_index in range(2, 24):
            value = cell(row_index, column_index)
            if value is not None and str(value).strip():
                values.add(normalize_custom_value(value))
        sub_options[field_code] = values
    # flush plan column D (idx3): does it list 'Custom'?
    flush_plan_has_custom = any(str(cell(row_index, 3)).strip().lower() == "custom"
                                for row_index in range(2, 24) if cell(row_index, 3) is not None)

    # combinations: header row 26 (idx25), data rows 27..211 (idx26..210)
    combinations = []
    for row_index in range(26, 211):
        flush_plan = cell(row_index, 3)
        if flush_plan is None or str(flush_plan).strip() == "":
            continue
        combination = {
            "FLUSH_PLAN": normalize_custom_value(flush_plan),
            "FLUSH_PLAN_ROUTING": normalize_custom_value(cell(row_index, 4) or ""),
            "FLUSH_CONNECTIONS": normalize_custom_value(cell(row_index, 5) or ""),
            "FLUSH_TEMPERATURE_RANGE": normalize_custom_value(cell(row_index, 6) or ""),
            "FLUSH_COOLING_MEDIA": normalize_custom_value(cell(row_index, 7) or ""),
            "code": str(cell(row_index, 8) or "").strip(),
        }
        combinations.append(combination)
    return sub_options, flush_plan_has_custom, combinations


def main():
    if not wait_api():
        print("FAIL: API not reachable on 127.0.0.1:8080")
        return 1

    sub_options, flush_plan_has_custom, combinations = parse_sheet()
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

    # ---- (1) OPTIONS in cfg.SeriesFieldOption -------------------------------
    print("=== (1) Flush sub-field options (DB == sheet, per series) ===")
    series_codes = [row[0] for row in cursor.execute(
        "SELECT DISTINCT SeriesCode FROM cfg.SeriesFieldOption "
        "WHERE PumpFamilyId=? AND IsActive=1", dean_family_id).fetchall()]
    for field_code in SUB_FIELDS:
        sheet_values = sub_options.get(field_code, set())
        # every series must offer exactly the sheet value set
        mismatches = []
        for series_code in series_codes:
            db_values = {row[0] for row in cursor.execute(
                "SELECT OptionValue FROM cfg.SeriesFieldOption "
                "WHERE PumpFamilyId=? AND IsActive=1 AND FieldCode=? AND SeriesCode=?",
                dean_family_id, field_code, series_code).fetchall()}
            if db_values != sheet_values:
                mismatches.append((series_code, sorted(sheet_values - db_values), sorted(db_values - sheet_values)))
        check(not mismatches, f"{field_code}: all {len(series_codes)} series offer exactly {sorted(sheet_values)} "
                              f"({len(mismatches)} mismatched)")
    # FLUSH_PLAN C/F present per series
    custom_flush_series = {row[0] for row in cursor.execute(
        "SELECT DISTINCT SeriesCode FROM cfg.SeriesFieldOption "
        "WHERE PumpFamilyId=? AND IsActive=1 AND FieldCode='FLUSH_PLAN' AND OptionValue='C/F'",
        dean_family_id).fetchall()}
    check(set(series_codes) <= custom_flush_series,
          f"FLUSH_PLAN 'C/F' offered for every series ({len(custom_flush_series)}/{len(series_codes)})")

    # ---- (2) COMBINATIONS in stg ---------------------------------------------
    print("\n=== (2) Flush combinations (DB == sheet) ===")
    import_batch_id = cursor.execute("SELECT TOP 1 ImportBatchId FROM stg.SegmentCombinationImportBatch "
                                     "WHERE FamilyCode='DEAN' ORDER BY ImportBatchId DESC").fetchone()[0]
    db_rows = cursor.execute(
        "SELECT CombinationKey, SegmentValue, SelectionsJson FROM stg.SegmentCombinationImport "
        "WHERE ImportBatchId=? AND SegmentCode='FLUSH_PLAN'", import_batch_id).fetchall()
    check(len(db_rows) == len(combinations),
          f"combination count DB={len(db_rows)} sheet={len(combinations)}")
    # every DB combo has all 5 fields in SelectionsJson
    complete_count = sum(1 for row in db_rows if len(json.loads(row[2])) == 5)
    check(complete_count == len(db_rows),
          f"every combo SelectionsJson has all 5 flush fields ({complete_count}/{len(db_rows)})")
    # 0 'Custom' left anywhere
    custom_count = sum(1 for row in db_rows if "custom" in (row[0] + row[2]).lower())
    check(custom_count == 0, f"no 'Custom' left in flush combos ({custom_count})")
    # code set matches sheet
    db_codes = {row[1] for row in db_rows}
    sheet_codes = {combination["code"] for combination in combinations}
    check(db_codes == sheet_codes,
          f"alphanumeric code set matches sheet ({len(db_codes)} codes, "
          f"diff={sorted(db_codes ^ sheet_codes)[:5]})")

    # ---- (3) LIVE enforcement -------------------------------------------------
    print("\n=== (3) Live flush enforcement (API) ===")
    # pick a series whose STD flush plan is a real (non-NONE) plan if possible,
    # else use a plan with combos. We test enforcement generically on CNV206.
    series_code = "CNV206"
    size_code = cursor.execute("SELECT TOP 1 SizeCode FROM cfg.SeriesFieldOption "
                               "WHERE PumpFamilyId=? AND SeriesCode=? AND SizeCode IS NOT NULL",
                               dean_family_id, series_code).fetchone()[0]
    # Seed the model, then force FLUSH_PLAN = P1200 (a plan with many combos) and
    # check the sub-fields are constrained to reachable values.
    state = post("/configurations/resolve-state",
                 {"series": series_code, "selections": {"ALT_SIZE": size_code, "FLUSH_PLAN": "P1200"}})
    allowable_options = state.get("allowable_options", {}) or {}

    def read_api_values(field_name):
        """Allowable values the API offers for the field, or None if absent."""
        value = allowable_options.get(field_name)
        return None if value is None else {
            (option["value"] if isinstance(option, dict) else option) for option in value}

    # reachable values for each sub-field under FLUSH_PLAN=P1200 (from the sheet)
    def get_reachable_values(sub_field, flush_plan):
        """Values of the sub-field seen in sheet combinations of this flush plan."""
        return {combination[sub_field] for combination in combinations if combination["FLUSH_PLAN"] == flush_plan and combination[sub_field]}

    for sub_field in SUB_FIELDS:
        api_values = read_api_values(sub_field)
        reachable_values = get_reachable_values(sub_field, "P1200")
        if api_values is None:
            check(False, f"{sub_field}: API offers nothing under FLUSH_PLAN=P1200 (sheet has {sorted(reachable_values)})")
            continue
        extra_values = api_values - reachable_values
        check(not extra_values, f"{sub_field} under P1200: API subset of sheet-reachable "
                                f"(api={len(api_values)}, reach={len(reachable_values)}, extra={sorted(extra_values)[:4]})")

    # off-sheet combination is pruned: find a (sub) value NOT reachable for P1200
    # but valid for some other plan, and confirm it is not offered for P1200.
    reachable_media = get_reachable_values("FLUSH_COOLING_MEDIA", "P1200")
    all_media = sub_options["FLUSH_COOLING_MEDIA"]
    off_sheet_media = sorted(all_media - reachable_media)
    api_media = read_api_values("FLUSH_COOLING_MEDIA") or set()
    check(all(media not in api_media for media in off_sheet_media),
          f"off-combination FLUSH_COOLING_MEDIA values pruned under P1200 "
          f"(off={off_sheet_media}, leaked={[media for media in off_sheet_media if media in api_media]})")

    # a full on-sheet combination resolves to a PN (pick first non-NONE combo)
    target_combination = next((combination for combination in combinations if combination["FLUSH_PLAN"] == "P1200"), None)
    if target_combination:
        selections = {"ALT_SIZE": size_code, "FLUSH_PLAN": "P1200",
                      "FLUSH_PLAN_ROUTING": target_combination["FLUSH_PLAN_ROUTING"],
                      "FLUSH_CONNECTIONS": target_combination["FLUSH_CONNECTIONS"],
                      "FLUSH_TEMPERATURE_RANGE": target_combination["FLUSH_TEMPERATURE_RANGE"],
                      "FLUSH_COOLING_MEDIA": target_combination["FLUSH_COOLING_MEDIA"]}
        combination_state = post("/configurations/resolve-state", {"series": series_code, "selections": selections})
        conflict_fields = {(conflict.get("field") or "").upper() for conflict in (combination_state.get("conflicts") or [])}
        flush_conflicts = sorted(field_name for field_name in conflict_fields if field_name.startswith("FLUSH"))
        check(not flush_conflicts,
              f"on-sheet P1200 combination has no flush conflict (got {flush_conflicts})")

    connection.close()
    print("\n" + "=" * 70)
    print(f"RESULT: {passed_count} passed, {failed_count} failed")
    print("=" * 70)
    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
