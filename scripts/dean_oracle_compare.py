"""D140 - Dean Excel Oracle vs API/SQL comparison (re-based onto v0.1 authority).

Purpose: prove that the Dean part-number segment codes the API/SQL resolver
returns equal the codes the approved Dean workbook itself would emit.

Roadmap anchor: docs/PROJECT_MASTER_ROADMAP.md, Milestone D140 (Dean Excel
Oracle). Exit gate: "SQL output matches approved Dean workbook output" via
"Dean workbook COM regression parity."

RE-BASE (2026-08-26): the authoritative workbook
`workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm` is a numbering/constraint
authority, not a Smart-Number configurator. So this compares, PER PN SEGMENT and
PER TEST CONFIG:

  * the segment ComboString the API/SQL resolver builds for the config
    (dean_identifier._build_combo, same code path the live API uses), and
  * the Alphanumeric Code the API/SQL resolver returns for that segment
    (segment_debug), AGAINST
  * the code read LIVE from the workbook's OWN numbering sheet via Excel COM
    (dean_excel_oracle.DeanNumberingOracle) for that SAME ComboString.

If the workbook's numbering sheet contains the ComboString, the workbook code and
the API code MUST be identical (a difference is a real FAILURE). If the workbook
sheet does NOT contain the ComboString (the config lands on a combo the workbook
never enumerated - the disclosed STD-vs-numbering / external-Standard-Confs gap,
item A2), that is a workbook-authority gap: recorded, NOT a failure. Table-backed
segments only: wet_end, impeller_options, power_frame_options, baseplate_options,
flush_plan, motor_frame. The unbuilt/gated/special segments (barrier, cooling,
testing, documentation, additional_options, motor, motor_options, trim, seal) are
not enumerated in v0.1 numbering sheets and are covered by audit_dean_identifier.

Source / inputs: workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm opened through
Excel COM (scripts/dean_excel_oracle.py), and the DEAN v2 API at
http://127.0.0.1:8080/api/v2/families/DEAN (`/configurations/resolve-state`,
`/configured-products/resolve`) for the DEFAULT_MATRIX test configurations.
Requires real Microsoft Excel + pywin32 (Windows only).

Outputs / side effects: writes docs/evidence/D140/DEAN_ORACLE_COMPARE.json and
DEAN_ORACLE_COMPARE.txt. The resolve calls may create or reuse configured-product
rows through the API; the script itself does not write to the database.

Run: API on 127.0.0.1:8080, then `uv run python scripts/dean_oracle_compare.py`.

Exit code: 0 iff every segment/combo the WORKBOOK enumerated matched the API
(no failed segments and no failed cases); 1 otherwise, including when the API is
not reachable or the Excel harness fails to open.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dean_excel_oracle as oracle  # noqa: E402

# resolver: build the exact ComboString the live API uses, per segment.
SRC_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC_DIR.parent))
from src.api import dean_identifier as dean_identifier  # noqa: E402

API_BASE_URL = "http://127.0.0.1:8080/api/v2/families/DEAN"
ROOT = Path(__file__).resolve().parents[1]

# Table-backed segments (workbook numbering sheet <-> API segment_debug key).
# (segment_code_for_combo, oracle_segment, api_debug_key, human)
TABLE_SEGMENTS = [
    ("WET_END_OPTIONS", "WET_END_OPTIONS", "wet_end", "wet end"),
    ("IMPELLER_OPTIONS", "IMPELLER_OPTIONS", "impeller_options", "impeller options"),
    ("POWER_FRAME_OPTIONS", "POWER_FRAME_OPTIONS", "power_frame_options", "power frame"),
    ("BASEPLATE_OPTIONS", "BASEPLATE_OPTIONS", "baseplate_options", "baseplate"),
]

# Representative matrix (small - D140 proves harness fidelity + parity, not
# exhaustive coverage, which is D150). Includes models D130/D140 showed fully
# resolving plus a couple exercising the disclosed STD-vs-numbering gap.
# Models audit_dean_identifier.py showed FULLY resolve (wet_end + power_frame land
# on enumerated numbering rows), so the workbook oracle MUST contain those combos
# and MUST match. Plus one disclosed-gap model (records ENG_GAP, not a failure).
DEFAULT_MATRIX = [
    {"series": "R5140", "size": "1.5X3X8.5", "label": "D651 fully-resolving"},
    {"series": "R5140", "size": "3X4X8.5", "label": "D653 fully-resolving"},
    {"series": "R5170", "size": "2X3X13.5", "label": "D675 fully-resolving"},
    {"series": "DL200", "size": "1.5X3X6", "label": "D363 (disclosed gap ok)"},
]


def post_json(path, payload, max_retries=8):
    data = json.dumps(payload).encode()
    last_error = None
    for attempt in range(max_retries):
        request = urllib.request.Request(API_BASE_URL + path, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code == 503:
                last_error = error
                time.sleep(min(1.0 * (attempt + 1), 4.0))
                continue
            raise
    raise last_error


def wait_for_api():
    for _ in range(40):
        try:
            post_json("/configurations/resolve-state", {"series": "DL200", "selections": {}})
            return True
        except Exception:
            time.sleep(1)
    return False


def resolve_api_full_config(case):
    """Resolve the API's STD-default config (same basis as audit_dean_identifier:
    seed size + Pump Configuration, take standard_defaults) + segment_debug + PN.

    Returns (full_selections_used, segment_debug, part_number). full_selections
    is the EXACT set fed to /resolve, so di._build_combo over it reproduces the
    same ComboString the live API used for each segment."""
    series, size = case["series"], case["size"]
    seed = {"ALT_SIZE": size, "SIZE": size,
            "PUMP_CONFIGURATION": "Pump, Baseplate, Coupling and Motor"}
    seed.update(case.get("selections", {}))
    state_response = post_json("/configurations/resolve-state", {"series": series, "selections": seed})
    standard_defaults = dict(state_response.get("standard_defaults", {}))
    standard_defaults.update({"ALT_SIZE": size, "SIZE": size})
    full = {"SERIES": series, **standard_defaults}
    payload = {"series": series, "selections": full,
               "segment_codes": {}, "requested_by": "dean_oracle_compare"}
    response = post_json("/configured-products/resolve", payload)
    return full, (response.get("segment_debug", {}) or {}), (response.get("part_number", "") or "")


def main():
    if not wait_for_api():
        print("FAIL: API server not reachable on 127.0.0.1:8080")
        return 1

    # 1) Resolve each case via the API to obtain the COMPLETE selection set +
    #    segment codes.
    print("Resolving API full configs...", flush=True)
    cases = []
    for case in DEFAULT_MATRIX:
        try:
            full_selections, api_segments, api_part_number = resolve_api_full_config(case)
            cases.append((case, full_selections, api_segments, api_part_number, None))
        except Exception as error:
            cases.append((case, {}, {}, "", f"api_error:{error}"))

    # 2) Open the workbook via COM ONCE and read the LIVE code for each segment's
    #    ComboString (built with the resolver's own _build_combo).
    print("Opening workbook via Excel COM (numbering-table oracle)...", flush=True)
    numbering_oracle = oracle.DeanNumberingOracle(ROOT)
    harness_error = None
    try:
        numbering_oracle.open()
    except Exception as error:
        harness_error = f"{type(error).__name__}: {error}"

    evidence_dir = ROOT / "docs" / "evidence" / "D140"
    evidence_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    matched_segment_count = failed_segment_count = gap_segment_count = 0
    passed_case_count = failed_case_count = 0

    if harness_error:
        print(f"FAIL: Excel oracle harness error: {harness_error}")
        return 1

    print("\n=== D140 Dean Excel-oracle (v0.1 numbering) vs API/SQL ===")
    try:
        for case, full_selections, api_segments, api_part_number, api_error in cases:
            label = case.get("label", "")
            if api_error:
                failed_case_count += 1
                print(f"  [FAIL] {case['series']} {case['size']} ({label}): {api_error}")
                rows.append({"case": case, "error": api_error})
                continue

            # selections keyed by canonical code (SERIES/SIZE upper already present)
            selections = {field_code.upper(): selection_value for field_code, selection_value in full_selections.items()}
            segment_reports = []
            this_case_failed_count = 0
            for combo_segment_code, oracle_segment, api_debug_key, segment_label in TABLE_SEGMENTS:
                combo = dean_identifier._build_combo(selections, combo_segment_code)
                # Baseplate NONE gate: resolver emits '00' without a table hit and
                # the workbook's NONE row combo is just 'NONE' -> handle via oracle.
                workbook_code = numbering_oracle.code_for(oracle_segment, combo)
                api_value = str(api_segments.get(api_debug_key, "")).strip()
                api_unresolved = "?" in api_value

                if workbook_code is None:
                    status = "ENG_GAP"   # workbook did not enumerate this combo
                    gap_segment_count += 1
                elif api_unresolved:
                    status = "FAIL"; failed_segment_count += 1; this_case_failed_count += 1
                elif str(workbook_code).strip() == api_value:
                    status = "MATCH"; matched_segment_count += 1
                else:
                    status = "FAIL"; failed_segment_count += 1; this_case_failed_count += 1
                segment_reports.append({"segment": segment_label, "combo": combo,
                                   "excel": (workbook_code if workbook_code is not None else ""),
                                   "api": api_value, "status": status})

            # Flush + motor-frame: single-leg lookups (compare directly).
            flush_plan = str(selections.get("FLUSH_PLAN", "")).strip() or "NONE"
            flush_workbook_code = numbering_oracle.code_for("FLUSH_PLAN", flush_plan if flush_plan.upper() != "NONE" else "NONE")
            flush_api_value = str(api_segments.get("flush_plan", "")).strip()
            # Only compare flush when the workbook has an EXACT combo == plan row
            # (named plans have multi-part combos we don't reconstruct here); the
            # NONE row is the exact-match case we can assert.
            if flush_workbook_code is not None:
                if "?" in flush_api_value:
                    flush_status = "FAIL"; failed_segment_count += 1; this_case_failed_count += 1
                elif str(flush_workbook_code).strip() == flush_api_value:
                    flush_status = "MATCH"; matched_segment_count += 1
                else:
                    flush_status = "FAIL"; failed_segment_count += 1; this_case_failed_count += 1
                segment_reports.append({"segment": "flush plan", "combo": flush_plan,
                                   "excel": flush_workbook_code, "api": flush_api_value, "status": flush_status})
            else:
                segment_reports.append({"segment": "flush plan", "combo": flush_plan,
                                   "excel": "", "api": flush_api_value, "status": "ENG_GAP"})
                gap_segment_count += 1

            frame = str(selections.get("FRAME_SIZE", "")).strip()
            if frame and frame.upper() not in ("NONE", "N/A"):
                frame_workbook_code = numbering_oracle.code_for("MOTOR_FRAME", frame)
                frame_api_value = str(api_segments.get("frame_size", "")).strip()
                if frame_workbook_code is not None:
                    if str(frame_workbook_code).strip() == frame_api_value:
                        matched_segment_count += 1
                        segment_reports.append({"segment": "motor frame", "combo": frame,
                                           "excel": frame_workbook_code, "api": frame_api_value, "status": "MATCH"})
                    else:
                        failed_segment_count += 1; this_case_failed_count += 1
                        segment_reports.append({"segment": "motor frame", "combo": frame,
                                           "excel": frame_workbook_code, "api": frame_api_value, "status": "FAIL"})

            is_case_passed = this_case_failed_count == 0
            passed_case_count += is_case_passed; failed_case_count += (not is_case_passed)
            mark = "PASS" if is_case_passed else "FAIL"
            print(f"  [{mark}] {case['series']} {case['size']} ({label})  api PN: {api_part_number}")
            for segment_report in segment_reports:
                if segment_report["status"] != "MATCH":
                    print(f"        {segment_report['status']:8} {segment_report['segment']}: "
                          f"excel={segment_report['excel']!r} api={segment_report['api']!r} combo={segment_report['combo']!r}")
            rows.append({"case": case, "api_pn": api_part_number,
                         "segments": segment_reports, "case_pass": is_case_passed})
    finally:
        numbering_oracle.close()

    result = {
        "artifact": "DEAN_ORACLE_COMPARE",
        "milestone": "D140",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "authority": "PumpConfiguration_Logic_0.1.xlsm numbering sheets, read LIVE via Excel COM",
        "compares": "per-segment ComboString code: API/SQL resolver vs workbook numbering sheet (COM). "
                    "Workbook-unenumerated combos = disclosed STD-vs-numbering gap (recorded, not failed).",
        "case_count": len(DEFAULT_MATRIX),
        "cases_passed": passed_case_count, "cases_failed": failed_case_count,
        "segments_matched": matched_segment_count,
        "segments_failed": failed_segment_count,
        "segments_engineering_gap": gap_segment_count,
        "engineering_questions_ref": "docs/evidence/DEAN_ENGINEERING_QUESTIONS.md",
        "results": rows,
    }
    (evidence_dir / "DEAN_ORACLE_COMPARE.json").write_text(
        json.dumps(result, indent=2, default=str), encoding="utf-8")

    report_lines = ["=" * 100 + "\r\n",
           "D140 - DEAN EXCEL ORACLE (v0.1 numbering, COM) vs API/SQL\r\n",
           "=" * 100 + "\r\n\r\n"]
    report_lines.append(f"Authority : {result['authority']}\r\n")
    report_lines.append(f"Compares  : {result['compares']}\r\n")
    report_lines.append(f"Cases     : {result['case_count']}  Passed: {passed_case_count}  Failed: {failed_case_count}\r\n")
    report_lines.append(f"Segments  : matched={matched_segment_count}  failed={failed_segment_count}  "
               f"engineering_gap={gap_segment_count}\r\n\r\n")
    for response in rows:
        matrix_case = response["case"]
        if "error" in response:
            report_lines.append(f"  [ERROR] {matrix_case['series']} {matrix_case['size']}: {response['error']}\r\n\r\n"); continue
        mark = "PASS" if response["case_pass"] else "FAIL"
        report_lines.append(f"  [{mark}] {matrix_case['series']} {matrix_case['size']} ({matrix_case.get('label','')})\r\n")
        report_lines.append(f"     api PN : {response['api_pn']}\r\n")
        for segment_report in response["segments"]:
            report_lines.append(f"        [{segment_report['status']:8}] {segment_report['segment']}: "
                       f"excel={segment_report['excel']!r} api={segment_report['api']!r}\r\n")
        report_lines.append("\r\n")
    (evidence_dir / "DEAN_ORACLE_COMPARE.txt").write_text("".join(report_lines), encoding="utf-8")

    print(f"\n=== RESULT: {passed_case_count} cases passed, {failed_case_count} failed; "
          f"segments matched={matched_segment_count} failed={failed_segment_count} eng_gap={gap_segment_count} ===")
    print(f"Evidence: {evidence_dir / 'DEAN_ORACLE_COMPARE.txt'}")
    return 0 if failed_segment_count == 0 and failed_case_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
