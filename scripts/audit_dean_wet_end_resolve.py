"""D110 Dean segment-numbering RESOLVE audit (nearest-combination snap).

Purpose: verify that Dean models whose STD-seeded wet-end / power-frame /
baseplate combination is not enumerated by the numbering sheets still resolve to
a buildable part number.

Why it matters: the Pump Constraints STD seed for some models is a wet-end /
power-frame / baseplate combination the Wet End / Power Frame / Baseplate
Numbering sheets do not enumerate (two authoritative sheets disagree - e.g.
RA3146 STD CASING_MOUNTING='Yoke Foot' with Ductile Iron, which the Wet End sheet
only codes with Not Required / Required). Previously the segment resolved to
'????' and the whole PN was unbuildable.

Per option A the PART NUMBER snaps to the NEAREST enumerated combination's code
(the displayed configuration keeps its authoritative Pump-Constraints STD). This
audit asserts, for a broad sample of Dean (series, size):

  (1) the STD-seeded config resolves WET_END, POWER_FRAME and BASEPLATE to a code
      that is NON-'????', width-correct, and is a real enumerated combination's
      Alphanumeric Code for that segment (the snap never invents a code),
  (2) the full resolved Part Number contains no '?' at all,
  (3) python == SQL PN parity holds (parity_ok).

Source / inputs: stg.SegmentCombinationImport (latest DEAN import batch, via
stg.SegmentCombinationImportBatch), cfg.PumpFamily and cfg.SeriesFieldOption in
PumpConfiguratorDB, plus the live API (POST /configurations/resolve-state and
/configured-products/resolve under /api/v2/families/DEAN). Expectations derive
from the loaded numbering and the live resolver.

Outputs / side effects: no database writes. The resolve endpoint is called with
requested_by "wetend-audit". Prints per-failure lines, the count of fully
resolved models and a "RESULT: n passed, n failed" line.

Run (API on 127.0.0.1:8080):
  $env:PYTHONPATH="."; uv run python scripts/audit_dean_wet_end_resolve.py [--all]
  (default checks a sample of 8 series; --all checks every active series/size)

Exit code: 0 iff all checks pass (also 1 if the API is not reachable).
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

import pyodbc

BASE = "http://127.0.0.1:8080/api/v2/families/DEAN"
CONNECTION_STRING = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;'
                     'DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;'
                     'TrustServerCertificate=yes;')

# PN payload key -> (segment code, expected width)
SNAP_SEGMENTS = {
    "wet_end": ("WET_END_OPTIONS", 4),
    "power_frame_options": ("POWER_FRAME_OPTIONS", 4),
    "baseplate_options": ("BASEPLATE_OPTIONS", 2),
}


def post(path, payload):
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode())


def wait_api():
    for _ in range(60):
        try:
            post("/configurations/resolve-state", {"series": "CNV206", "selections": {}})
            return True
        except Exception:
            time.sleep(0.5)
    return False


def main():
    is_all_requested = "--all" in sys.argv
    if not wait_api():
        print("FAIL: API not reachable on 127.0.0.1:8080")
        return 1

    connection = pyodbc.connect(CONNECTION_STRING)
    cursor = connection.cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    import_batch_id = cursor.execute("SELECT TOP 1 ImportBatchId FROM stg.SegmentCombinationImportBatch "
                                     "WHERE FamilyCode='DEAN' ORDER BY ImportBatchId DESC").fetchone()[0]
    # valid code sets per segment (every enumerated Alphanumeric Code)
    code_sets = {}
    for _unused_key, (segment_code, _unused_width) in SNAP_SEGMENTS.items():
        code_sets[segment_code] = {row[0] for row in cursor.execute(
            "SELECT DISTINCT SegmentValue FROM stg.SegmentCombinationImport "
            "WHERE ImportBatchId=? AND SegmentCode=?", import_batch_id, segment_code).fetchall()}

    # sample models (series,size); default spread incl RA3146 (reported) + row-167+
    models = cursor.execute(
        "SELECT DISTINCT SeriesCode, SizeCode FROM cfg.SeriesFieldOption "
        "WHERE PumpFamilyId=? AND IsActive=1 AND SizeCode IS NOT NULL", dean_family_id).fetchall()
    sizes_by_series = {}
    for series, size in models:
        sizes_by_series.setdefault(series, []).append(size)
    if is_all_requested:
        sample = sorted((series_code, size_code) for series_code, size_codes in sizes_by_series.items() for size_code in size_codes)
    else:
        want = ["RA3146", "RA2096", "CNV206", "PH2140", "R5140", "DL200",
                "RM5140", "RWAV4096"]
        sample = [(series_code, sorted(sizes_by_series[series_code])[0]) for series_code in want if series_code in sizes_by_series]

    print("=" * 92)
    print(f"DEAN SEGMENT-RESOLVE audit (nearest-combo snap) — {len(sample)} models "
          f"({'ALL' if is_all_requested else 'sample'})")
    print("=" * 92)

    passed = failed = 0
    bad_models = []

    def check(condition, message):
        nonlocal passed, failed
        if condition:
            passed += 1
        else:
            failed += 1
            print(f"  [FAIL] {message}")

    for series, size in sample:
        state = post("/configurations/resolve-state",
                     {"series": series, "selections": {"ALT_SIZE": size}})
        selections = {selection_key: selection_value for selection_key, selection_value in (state.get("selections") or {}).items()}
        selections["SERIES"] = series
        response = post("/configured-products/resolve",
                               {"series": series, "selections": selections, "requested_by": "wetend-audit"})
        part_number = response.get("part_number") or ""
        segment_debug = response.get("segment_debug") or {}
        has_model_issue = False

        # (1) each snap segment resolves to a valid enumerated code, non-????
        for key, (segment_code, width) in SNAP_SEGMENTS.items():
            code = segment_debug.get(key)
            if code is None:
                continue
            # BASEPLATE gated to '00' when BASEPLATE_TYPE NONE/blank is legitimate
            if key == "baseplate_options" and code == "00":
                continue
            is_valid_code = ("?" not in str(code) and len(str(code)) == width
                             and str(code) in code_sets[segment_code])
            if not is_valid_code:
                check(False, f"{series}|{size}: {segment_code} code={code!r} not a valid enumerated "
                             f"{width}-char code")
                has_model_issue = True
            else:
                passed += 1

        # (2) full PN has no '?'
        if "?" in part_number:
            check(False, f"{series}|{size}: PN still contains '?': {part_number}")
            has_model_issue = True
        else:
            passed += 1

        # (3) python==sql parity
        if response.get("parity_ok") is not True:
            check(False, f"{series}|{size}: parity_ok={response.get('parity_ok')} "
                         f"(py={segment_debug.get('py_pn')} sql={part_number})")
            has_model_issue = True
        else:
            passed += 1

        if has_model_issue:
            bad_models.append((series, size))

    connection.close()
    print(f"\nmodels fully resolved: {len(sample) - len(bad_models)}/{len(sample)}")
    if bad_models:
        print(f"models with unresolved/parity issues: {bad_models[:12]}")
    print("\n" + "=" * 92)
    print(f"RESULT: {passed} passed, {failed} failed")
    print("=" * 92)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())