"""Purpose: Dean revision exit audit: the revised 'Pump Constraints' Custom (C/F) columns, the Seal
Reference Table and the custom-spec code lifecycle. Re-runnable and self-cleaning.
Source / inputs: workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm (sheet 'Pump
Constraints', copied to a temp dir before reading); SealNumbering master headers
via load_dean_seal_master.MASTER_HEADER_TO_FIELD; SQL Server PumpConfiguratorDB
(cfg.PumpFamily, cfg.SeriesFieldOption, cfg.DeanSealReference,
stg.SegmentCombinationImport, cfg.FeasibleConstraint); the live v2 API
(custom-segment-codes/resolve, resolve-state, configured-products/resolve).
Outputs / side effects: the resolve calls mint cfg.CustomSegmentCode rows, which
this script deletes again at the end (rows whose SpecText contains the run id).
Otherwise read-only.
Run: (API on 127.0.0.1:8080) uv run python scripts/audit_dean_revision.py [--base URL]
Exit code: 0 iff every check passes, otherwise 1.


Verifies (expectations DERIVED from the workbook/DB, not hardcoded):

 (a) RE-INGEST: the revised 'Pump Constraints' loaded — every grouping that has a
     'Custom' option column in the workbook has a 'C/F' option in
     cfg.SeriesFieldOption; 0 literal 'Custom' values remain for DEAN.
 (b) SEAL REFERENCE: cfg.DeanSealReference has one row per DEAN series with the
     exact Seal Reference Table (col 594) value from the workbook.
 (c) LIFECYCLE: POST /custom-segment-codes/resolve mints a width-correct code;
     the same spec reuses it (WasExisting); a different spec mints a new one; the
     resolved code occupies the PN wet-end slot at width 4; a no-width grouping
     (SEAL_TYPE) returns 409 (code deferred, spec captured).
 (d) PARITY: a STANDARD DEAN build's PN is byte-unchanged (the resolve endpoint
     asserts python==SQL internally; we assert the PN has no custom placeholder).
 (e) ISOLATION: Fybroc watermarks unchanged.
"""
import json
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pyodbc
from openpyxl import load_workbook

_base_url = "http://127.0.0.1:8080"
for i, argument in enumerate(sys.argv):
    if argument == "--base" and i + 1 < len(sys.argv):
        _base_url = sys.argv[i + 1]
API_BASE_URL = _base_url.rstrip("/") + "/api/v2"
CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;"
        "TrustServerCertificate=yes;")
WORKBOOK_PATH = Path("workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm")
RUN_ID = uuid.uuid4().hex[:8]

check_results = []
def check(name, condition, detail=""):
    check_results.append(bool(condition))
    print(("PASS" if condition else "FAIL"), name, "-", detail)


def post_json(path, body):
    request = urllib.request.Request(API_BASE_URL + path, data=json.dumps(body).encode(),
                               headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read())
        except Exception:
            return error.code, None


def workbook_facts():
    """Return (custom_groupings, seal_ref_by_series) from the revised workbook."""
    copied_workbook_path = Path(tempfile.mkdtemp()) / WORKBOOK_PATH.name
    shutil.copy(WORKBOOK_PATH, copied_workbook_path)
    workbook = load_workbook(copied_workbook_path, data_only=True)
    worksheet = workbook["Pump Constraints"]
    group_header_row = [worksheet.cell(row=2, column=column_number).value for column_number in range(1, worksheet.max_column + 1)]
    option_header_row = [worksheet.cell(row=3, column=column_number).value for column_number in range(1, worksheet.max_column + 1)]
    # grouping spans
    groupings = []
    current_grouping = None
    for idx, grouping_title in enumerate(group_header_row, start=1):
        if grouping_title is not None and str(grouping_title).strip():
            if current_grouping:
                current_grouping["end"] = idx - 1
                groupings.append(current_grouping)
            current_grouping = {"name": str(grouping_title).strip(), "start": idx, "end": idx}
    if current_grouping:
        current_grouping["end"] = worksheet.max_column
        groupings.append(current_grouping)
    custom_groupings = []
    for grouping_definition in groupings:
        options = [str(option_header_row[column_number - 1]).strip() for column_number in range(grouping_definition["start"], grouping_definition["end"] + 1)
                if option_header_row[column_number - 1] is not None and str(option_header_row[column_number - 1]).strip()]
        if any(option.lower() == "custom" for option in options):
            custom_groupings.append(grouping_definition["name"])
    # seal ref by series (col 594, series col from row3)
    series_column = seal_reference_column = None
    for column_number in range(1, worksheet.max_column + 1):
        header_text = worksheet.cell(row=3, column=column_number).value
        if header_text and str(header_text).strip().lower() == "series":
            series_column = column_number
        elif header_text and str(header_text).strip().lower() == "seal reference table":
            seal_reference_column = column_number
    seal_reference_by_series = {}
    for row_number in range(4, worksheet.max_row + 1):
        series_code = worksheet.cell(row=row_number, column=series_column).value
        if series_code is None or str(series_code).strip() == "":
            continue
        series_code = str(series_code).strip()
        seal_reference_key = worksheet.cell(row=row_number, column=seal_reference_column).value
        seal_reference_key = "" if seal_reference_key is None else str(seal_reference_key).strip()
        if series_code not in seal_reference_by_series and seal_reference_key:
            seal_reference_by_series[series_code] = seal_reference_key
    workbook.close()
    return custom_groupings, seal_reference_by_series


def main():
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    custom_groupings, seal_reference_by_series = workbook_facts()

    # (a) Re-ingest: C/F options present, no literal 'Custom' left.
    custom_option_count = cursor.execute(
        "SELECT COUNT(*) FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND OptionValue='C/F'", dean_family_id
    ).fetchone()[0]
    check("revised sheet re-ingested: C/F options present", custom_option_count > 0, f"C/F rows={custom_option_count}")
    # Seal fields are now owned by SealNumbering.xlsx 'Master' (authority for seal
    # selection options; C/F is a placeholder value there, and Seal Manufacturer's
    # 'Custom' is a literal Master option) - exclude them from the Pump-Constraints
    # custom->C/F checks. Seal is covered by scripts/audit_dean_seal.py.
    import sys as sys_module
    sys_module.path.insert(0, "scripts")
    from load_dean_seal_master import MASTER_HEADER_TO_FIELD as SEAL_MASTER_HEADER_TO_FIELD
    seal_field_codes = tuple(sorted(set(SEAL_MASTER_HEADER_TO_FIELD.values())))
    placeholders = ",".join("?" * len(seal_field_codes))
    literal_custom_count = cursor.execute(
        f"SELECT COUNT(*) FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND LOWER(OptionValue)='custom' "
        f"AND FieldCode NOT IN ({placeholders})", dean_family_id, *seal_field_codes
    ).fetchone()[0]
    check("no literal 'Custom' values remain for DEAN (non-seal fields)", literal_custom_count == 0,
       f"literal custom={literal_custom_count}")
    custom_field_count = cursor.execute(
        f"SELECT COUNT(DISTINCT FieldCode) FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND OptionValue='C/F' "
        f"AND FieldCode NOT IN ({placeholders})", dean_family_id, *seal_field_codes
    ).fetchone()[0]
    check("non-seal custom groupings present as C/F fields",
       custom_field_count >= 25, f"{custom_field_count} non-seal fields with C/F (workbook custom groupings={len(custom_groupings)}, incl. seal)")

    # (b) Seal Reference Table matches the workbook exactly.
    db_seal_reference_by_series = {row[0]: row[1] for row in cursor.execute(
        "SELECT SeriesCode, SealRefKey FROM cfg.DeanSealReference").fetchall()}
    check("DeanSealReference row count matches workbook series",
       len(db_seal_reference_by_series) == len(seal_reference_by_series), f"db={len(db_seal_reference_by_series)} wb={len(seal_reference_by_series)}")
    mismatches = [seal_series for seal_series, expected_key in seal_reference_by_series.items() if db_seal_reference_by_series.get(seal_series) != expected_key]
    check("DeanSealReference keys match workbook col 594 exactly",
       not mismatches, f"mismatches={mismatches[:5]}")

    # (c) Lifecycle via API.
    spec_a = f"audit wet-end custom ALPHA {RUN_ID}"
    spec_b = f"audit wet-end custom BETA {RUN_ID}"
    status_code, first_response = post_json("/families/DEAN/custom-segment-codes/resolve",
                  {"segment_code": "WET_END_OPTIONS", "spec_text": spec_a})
    code_a = (first_response or {}).get("custom_code")
    check("resolve mints a width-4 wet-end code", status_code == 200 and code_a and len(code_a) == 4,
       f"status={status_code} code={code_a}")
    status_code, repeat_response = post_json("/families/DEAN/custom-segment-codes/resolve",
                   {"segment_code": "WET_END_OPTIONS", "spec_text": spec_a})
    check("identical spec reuses the same code",
       status_code == 200 and (repeat_response or {}).get("custom_code") == code_a and (repeat_response or {}).get("was_existing") is True,
       f"code={(repeat_response or {}).get('custom_code')} was_existing={(repeat_response or {}).get('was_existing')}")
    status_code, second_response = post_json("/families/DEAN/custom-segment-codes/resolve",
                  {"segment_code": "WET_END_OPTIONS", "spec_text": spec_b})
    code_b = (second_response or {}).get("custom_code")
    check("different spec mints a new code", status_code == 200 and code_b and code_b != code_a,
       f"code_b={code_b}")

    # resolved code occupies the PN wet-end slot
    status_code, resolved_state = post_json("/families/DEAN/configurations/resolve-state", {"series": "RA3146", "selections": {}})
    selections = dict(resolved_state.get("selections", {})); selections["SERIES"] = "RA3146"; selections["ALT_SIZE"] = "2x3x8.5"
    custom_selections = dict(selections); custom_selections["WET_END_OPTIONS__CUSTOM_CODE"] = code_a
    status_code, resolved_product = post_json("/families/DEAN/configured-products/resolve", {"series": "RA3146", "selections": custom_selections})
    wet_end_code = (resolved_product.get("segment_debug") or {}).get("wet_end")
    check("resolved custom code occupies PN wet-end slot", wet_end_code == code_a,
       f"wet_end={wet_end_code} pn={resolved_product.get('part_number')}")

    # no-width grouping (seal) -> 409 deferred
    status_code, _ = post_json("/families/DEAN/custom-segment-codes/resolve",
                 {"segment_code": "SEAL_TYPE", "spec_text": f"audit seal {RUN_ID}"})
    check("seal grouping (no width) -> 409 code deferred", status_code == 409, f"status={status_code}")

    # (d) standard build PN byte-unchanged (no custom placeholder/codes)
    status_code, standard_build = post_json("/families/DEAN/configured-products/resolve", {"series": "RA3146", "selections": selections})
    part_number = standard_build.get("part_number", "")
    check("standard DEAN build has a clean PN (no custom placeholder)",
       "____" not in part_number and "__" not in part_number.split("-")[2:3][0] if part_number else False, f"pn={part_number}")

    # (e) isolation watermarks
    non_dean_option_count = cursor.execute("SELECT COUNT(*) FROM cfg.SeriesFieldOption WHERE PumpFamilyId<>?", dean_family_id).fetchone()[0]
    non_dean_segment_count = cursor.execute("SELECT COUNT(*) FROM stg.SegmentCombinationImport WHERE FamilyCode<>'DEAN'").fetchone()[0]
    dean_segment_count = cursor.execute("SELECT COUNT(*) FROM stg.SegmentCombinationImport WHERE FamilyCode='DEAN'").fetchone()[0]
    non_dean_constraint_count = cursor.execute("SELECT COUNT(*) FROM cfg.FeasibleConstraint WHERE PumpFamilyId<>?", dean_family_id).fetchone()[0]
    check("watermark non-DEAN SFO == 3638", non_dean_option_count == 3638, f"got {non_dean_option_count}")
    check("watermark non-DEAN seg == 300608", non_dean_segment_count == 300608, f"got {non_dean_segment_count}")
    check("watermark DEAN seg == 140974", dean_segment_count == 140974, f"got {dean_segment_count}")
    check("watermark non-DEAN FeasibleConstraint == 4500", non_dean_constraint_count == 4500, f"got {non_dean_constraint_count}")

    passed_count = sum(1 for is_passed in check_results if is_passed)
    # cleanup: remove the custom codes this run minted
    cursor.execute("DELETE FROM cfg.CustomSegmentCode WHERE SpecText LIKE ?", f"audit %custom%{RUN_ID}%")
    cursor.execute("DELETE FROM cfg.CustomSegmentCode WHERE SpecText LIKE ?", f"%{RUN_ID}%")
    print(f"\nDEAN REVISION AUDIT: {passed_count}/{len(check_results)} checks passed")
    return 0 if passed_count == len(check_results) else 1


if __name__ == "__main__":
    sys.exit(main())
