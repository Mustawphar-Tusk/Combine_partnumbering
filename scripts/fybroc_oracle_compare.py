"""Purpose: F160 - compare the Fybroc Excel oracle (real workbook via Excel COM) with the API/SQL resolve
endpoint over the same representative matrix, on the leading identity (Part-Number segment and
identity segment codes).
Source / inputs: the oracle's DEFAULT_MATRIX run through Excel (workbooks/Fybroc/Nomenclature_V6.xlsm
via scripts/fybroc_excel_oracle.py; needs Windows, Microsoft Excel and pywin32) and the live v2 API
(/configurations/evaluate, /configured-products/resolve).
Outputs / side effects: writes docs/evidence/F160/FYBROC_ORACLE_COMPARE.{json,txt}; the resolve
endpoint may persist configured products (idempotent reuse).
Run: (API on 127.0.0.1:8080) uv run python scripts/fybroc_oracle_compare.py
Exit code: 0 iff every case computed in Excel AND matched the API leading identity; 1 otherwise
(including API unreachable).

Roadmap anchor: docs/PROJECT_MASTER_ROADMAP.md, Milestone F160.

Runs the Excel oracle (scripts/fybroc_excel_oracle.py) AND the API/SQL resolve
endpoint over the SAME representative matrix, then compares the leading IDENTITY:
  - leading Part-Number segment  (F + series + size + material + trim)
  - identity segment codes         (series_code, size_code, material_code, trim_code)

This is decision (b): PN + segment codes. The leading identity is what BOTH
systems derive independently from the same core selection (series/flange/size/
material/trim), so it is a genuine cross-check between the approved workbook and
our SQL-authoritative identity (F150). Downstream option/seal/motor segments
depend on option selections that differ between workbook defaults and the API's
STD walk; exhaustive lock-step comparison of those is F170.

SAFETY: the Excel side only ever touches a disposable copy (see the oracle
module). This script does not modify any workbook or database state beyond the
normal resolve-endpoint persistence (idempotent reuse).
"""
from __future__ import annotations
import json, sys, time, urllib.request, urllib.error
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fybroc_excel_oracle as oracle  # noqa: E402

API_BASE_URL = "http://127.0.0.1:8080/api/v2/families/FYBROC"
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Map the oracle field names to the API segment_debug field names.
IDENTITY_KEYS = [
    ("series", "series_code"),
    ("size", "size_code"),
    ("material", "material_code"),
    ("trim", "trim_code"),
]


def post_json(path, payload, _retries=8):
    """POST with a bounded retry on transient 503 database_unavailable.

    The resolve endpoint opens a fresh pyodbc connection per call; the very
    first connection handshake of a run can transiently fail (ODBC refuses under
    contention, e.g. while Excel COM is starting), which the API maps to
    HTTP 503 'database_unavailable'. That is an environmental transient, not an
    identity mismatch, so we retry with backoff to keep the harness repeatable.
    A non-503 HTTP error (e.g. a real 4xx) is raised immediately."""
    payload_bytes = json.dumps(payload).encode()
    last_error = None
    for attempt in range(_retries):
        request = urllib.request.Request(API_BASE_URL + path, data=payload_bytes,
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


def _wait_for_api():
    for _ in range(40):
        try:
            post_json("/configurations/evaluate", {"series": "1500", "selections": {}}); return True
        except Exception:
            time.sleep(1)
    return False


def build_full_config(series, core):
    """Walk the hierarchy picking STD/first option, seeding the core identity
    selections (SIZE/PUMP_MATERIAL/IMPELLER_TRIM/FLANGE_TYPE) so the API resolves
    the SAME identity the Excel oracle was fed."""
    selections = dict(core)
    for _ in range(200):
        evaluation = post_json("/configurations/evaluate", {"series": series, "selections": selections})
        current_field = evaluation.get("current_field")
        if current_field is None:
            break
        if current_field in selections:  # already seeded (core identity) - keep it
            continue
        options = evaluation["allowable_options"].get(current_field, [])
        standard_default = evaluation.get("standard_defaults", {}).get(current_field)
        pick = standard_default if standard_default in options else (options[0] if options else None)
        if pick is None:
            break
        selections[current_field] = pick
    return selections


def api_identity(series, flange, size, material, trim):
    """Resolve via the API and return (leading, segment_codes_dict).

    NOTE: the API resolves size_code from ALT_SIZE (the real hierarchy field;
    SIZE is a legacy alias) - see src/api/v2_routes.py line ~925. We therefore
    seed ALT_SIZE with the same size value the Excel oracle was fed, so both
    systems resolve the SAME size. (SIZE is also kept for pricing lookups.)"""
    core = {"SERIES": series, "FLANGE_TYPE": flange, "SIZE": size, "ALT_SIZE": size,
            "PUMP_MATERIAL": material, "IMPELLER_TRIM": trim}
    selections = build_full_config(series, core)
    payload = {"series": series, "selections": {"SERIES": series, **selections},
               "segment_codes": {}, "requested_by": "fybroc_oracle_compare"}
    response = post_json("/configured-products/resolve", payload)
    segment_debug = response.get("segment_debug", {})
    part_number = response.get("part_number", "")
    leading = part_number.split("-", 1)[0] if part_number else ""
    codes = {
        "series_code": str(segment_debug.get("series_code", "")),
        "size_code": str(segment_debug.get("size_code", "")),
        "material_code": str(segment_debug.get("material_code", "")),
        "trim_code": str(segment_debug.get("trim_code", "")),
    }
    return leading, codes, part_number


def main():
    if not _wait_for_api():
        print("FAIL: API server not reachable on 127.0.0.1:8080")
        return 1

    # Warm up the resolve DB-connection path BEFORE the long Excel session, so
    # the first real resolve afterward doesn't hit a cold/stale connection.
    try:
        api_identity("1500", "ANSI", "1x1.5x6", "VR-1", "6.000")
    except Exception:
        pass

    print("Running Excel oracle over representative matrix...")
    excel_results = oracle.run_oracle(PROJECT_ROOT, oracle.DEFAULT_MATRIX)

    evidence_dir = PROJECT_ROOT / "docs" / "evidence" / "F160"
    evidence_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    passed = failed = 0
    print("\n=== F160 Excel-oracle vs API/SQL identity comparison ===")
    for i, (series, flange, size, material, trim) in enumerate(oracle.DEFAULT_MATRIX):
        excel_result = excel_results[i] if i < len(excel_results) and "error" not in excel_results[i] else None
        if excel_result is None or not excel_result.get("computed"):
            failed += 1
            print(f"  [FAIL] {series}/{flange}/{size}/{material}/{trim}: Excel oracle did not compute")
            rows.append({"series": series, "flange": flange, "size": size,
                         "material": material, "trim": trim,
                         "match": False, "reason": "excel_not_computed",
                         "excel": excel_result})
            continue

        ex_seg = excel_result["excel_segments"]
        ex_leading = excel_result["excel_leading"]
        try:
            api_leading, api_codes, api_pn = api_identity(series, flange, size, material, trim)
        except urllib.error.HTTPError as error:
            failed += 1
            print(f"  [FAIL] {series}/{flange}/{size}/{material}/{trim}: API HTTP {error.code}")
            rows.append({"series": series, "flange": flange, "size": size,
                         "material": material, "trim": trim,
                         "match": False, "reason": f"api_http_{error.code}"})
            continue

        # Compare identity segment codes field by field + leading prefix.
        seg_mismatch = {}
        for ex_key, api_key in IDENTITY_KEYS:
            excel_value = str(ex_seg.get(ex_key, ""))
            api_value = str(api_codes.get(api_key, ""))
            if excel_value != api_value:
                seg_mismatch[api_key] = {"excel": excel_value, "api": api_value}
        leading_match = ex_leading == api_leading
        match = leading_match and not seg_mismatch

        if match:
            passed += 1
            print(f"  [PASS] {series}/{flange}/{size}/{material}/{trim}: {ex_leading} (Excel) == {api_leading} (API)")
        else:
            failed += 1
            print(f"  [FAIL] {series}/{flange}/{size}/{material}/{trim}: "
                  f"Excel leading={ex_leading} API leading={api_leading} mismatch={seg_mismatch}")

        rows.append({
            "series": series, "flange": flange, "size": size,
            "material": material, "trim": trim,
            "orientation": excel_result["orientation"],
            "excel_leading": ex_leading, "api_leading": api_leading,
            "excel_compact_pn": excel_result["excel_compact_pn"], "api_part_number": api_pn,
            "excel_identity": {identity_key: ex_seg.get(identity_key) for identity_key, _ in IDENTITY_KEYS},
            "api_identity": api_codes,
            "leading_match": leading_match,
            "segment_mismatch": seg_mismatch,
            "match": match,
        })

    result = {
        "artifact": "FYBROC_ORACLE_COMPARE",
        "milestone": "F160",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "compares": "PN leading identity + identity segment codes (Excel oracle vs API/SQL)",
        "test_count": len(oracle.DEFAULT_MATRIX),
        "passed": passed, "failed": failed,
        "results": rows,
    }
    (evidence_dir / "FYBROC_ORACLE_COMPARE.json").write_text(
        json.dumps(result, indent=2, default=str), encoding="utf-8")

    output_lines = ["=" * 100 + "\r\n", "F160 - EXCEL ORACLE vs API/SQL IDENTITY COMPARISON\r\n", "=" * 100 + "\r\n\r\n"]
    output_lines.append(f"Compares : {result['compares']}\r\n")
    output_lines.append(f"Tests    : {result['test_count']}   Passed: {passed}   Failed: {failed}\r\n\r\n")
    for comparison_row in rows:
        status_text = "PASS" if comparison_row.get("match") else "FAIL"
        output_lines.append(f"  [{status_text}] {comparison_row['series']}/{comparison_row['flange']}/{comparison_row['size']}/{comparison_row['material']}/{comparison_row['trim']}\r\n")
        output_lines.append(f"     Excel leading: {comparison_row.get('excel_leading')}   API leading: {comparison_row.get('api_leading')}\r\n")
        output_lines.append(f"     Excel PN: {comparison_row.get('excel_compact_pn')}   API PN: {comparison_row.get('api_part_number')}\r\n")
        if comparison_row.get("segment_mismatch"):
            output_lines.append(f"     MISMATCH: {comparison_row['segment_mismatch']}\r\n")
        output_lines.append("\r\n")
    (evidence_dir / "FYBROC_ORACLE_COMPARE.txt").write_text("".join(output_lines), encoding="utf-8")

    print(f"\n=== RESULT: {passed} passed, {failed} failed ===")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
