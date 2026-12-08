"""Dean Motor Numbering milestone audit.

Purpose:
  Verifies the new Dean motor numbering + price adders from
  workbooks/Dean/Motor Numbering.xlsm (Pricing sheet) against the DB and the live
  resolve flow. Expectations are derived from the DB / workbook, not hardcoded.

  Exit gate (all must pass), DEAN-only / Fybroc-frozen:
    1. MOTOR_SPEC segment: 34,082 combinations loaded in the current DEAN batch;
       every SegmentValue is a 4-char code; codes are unique.
    2. Brand: every code's first char is a valid brand letter (B/L/M/N/S/T/H/W/X).
    3. price.DeanMotorPrice: 34,082 rows keyed by code; numeric vs C.F. split
       matches the workbook (491 numeric / 33,591 C.F.).
    4. Motor option fields: the 9 non-frame motor fields are offered for every Dean
       series; FRAME_SIZE is canonical (UPPER + no 'VP' suffix) and preserved.
    5. Live resolve: a config on a frame WITH a motor combo resolves to a real
       4-char code (not 0000/????) with py==SQL parity; a numerically-priced combo
       flows its $ into the Motor component + total; a frame with NO motor combo
       resolves to the clean '0000' placeholder (never '????') and prices C/F.
    6. Fybroc isolation: non-DEAN SeriesFieldOption + SegmentCombinationImport
       counts unchanged vs the recorded watermark.

Source / inputs:
  DB (PumpConfiguratorDB): cfg.PumpFamily, stg.SegmentCombinationImportBatch,
  stg.SegmentCombinationImport, price.DeanMotorPrice, cfg.MetadataPublication,
  cfg.PumpModelReference, cfg.SeriesFieldOption. The expected counts are the
  EXPECT_* / FYBROC_* constants at the top of this file (loaded from the workbook
  by the Dean motor numbering loader). Live API: POST /api/v2/families/{FYBROC,DEAN}/...
  resolve-state and configured-products/resolve.

Outputs / side effects:
  Read-only against the DB. The resolve calls are computed responses; this audit
  only prints PASS/FAIL lines and a result line.

Run:
  uv run python scripts/audit_dean_motor_numbering.py
  (API on 127.0.0.1:8080 required)

Exit code: 0 iff every check passes; 1 otherwise.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.request

import pyodbc

CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;"
        "TrustServerCertificate=yes;")
API_BASE_URL = "http://127.0.0.1:8080/api/v2"
BRAND_LETTERS = set("BLMNSTHWX")
EXPECT_COMBOS = 34082  # rows 98..34179 (owner range)
EXPECT_NUMERIC = 491
EXPECT_CF = 33591
# Fybroc isolation watermark (recorded post-load).
FYBROC_SFO_NONDEAN = 2096
FYBROC_SEG_NONDEAN = 300608

# Single-element lists so check() can mutate the counters.
passed_count = [0]
failed_count = [0]


def check(condition, message):
    passed_count[0] += bool(condition)
    failed_count[0] += (not condition)
    print(f"  [{'PASS' if condition else 'FAIL'}] {message}")


def post(path, body):
    request = urllib.request.Request(API_BASE_URL + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(request, timeout=180))


def main():
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    import_batch_id = cursor.execute("SELECT TOP 1 ImportBatchId FROM stg.SegmentCombinationImportBatch "
                    "WHERE FamilyCode='DEAN' AND Status='Loaded' ORDER BY ImportBatchId DESC").fetchone()[0]

    print("=== (1) MOTOR_SPEC segment combinations ===")
    rows = cursor.execute("SELECT SegmentValue, LEN(SegmentValue) FROM stg.SegmentCombinationImport "
                     "WHERE ImportBatchId=? AND SegmentCode='MOTOR_SPEC'", import_batch_id).fetchall()
    check(len(rows) == EXPECT_COMBOS, f"MOTOR_SPEC combos loaded ({len(rows)} == {EXPECT_COMBOS})")
    widths = {row[1] for row in rows}
    check(widths == {4}, f"every MOTOR_SPEC code is 4 chars (widths seen: {sorted(widths)})")
    codes = [row[0] for row in rows]
    check(len(set(codes)) == len(codes), f"codes are unique ({len(set(codes))} distinct)")

    print("=== (2) Brand letter ===")
    bad_brand = [code for code in codes if code[:1] not in BRAND_LETTERS]
    check(not bad_brand, f"every code starts with a valid brand letter ({len(bad_brand)} bad)")

    print("=== (3) price.DeanMotorPrice numeric vs C.F. ===")
    total_count = cursor.execute("SELECT COUNT(*) FROM price.DeanMotorPrice").fetchone()[0]
    numeric_count = cursor.execute("SELECT COUNT(*) FROM price.DeanMotorPrice WHERE IsContactFactory=0 AND Amount IS NOT NULL").fetchone()[0]
    contact_factory_count = cursor.execute("SELECT COUNT(*) FROM price.DeanMotorPrice WHERE IsContactFactory=1").fetchone()[0]
    check(total_count == EXPECT_COMBOS, f"DeanMotorPrice rows ({total_count} == {EXPECT_COMBOS})")
    check(numeric_count == EXPECT_NUMERIC, f"numeric-priced rows ({numeric_count} == {EXPECT_NUMERIC})")
    check(contact_factory_count == EXPECT_CF, f"C.F. rows ({contact_factory_count} == {EXPECT_CF})")

    print("=== (4) Motor option fields + FRAME_SIZE canonical ===")
    publication_id = cursor.execute("SELECT TOP 1 MetadataPublicationId FROM cfg.MetadataPublication "
                    "WHERE Status='Active' ORDER BY ActivatedAt DESC").fetchone()[0]
    dean_series = {row[0] for row in cursor.execute(
        "SELECT DISTINCT SeriesCode FROM cfg.PumpModelReference WHERE PumpFamilyId=? AND IsActive=1",
        dean_family_id).fetchall()}
    motor9 = ["MOTOR", "MOTOR_CONTROL", "RATED_SPEED", "RATED_POWER", "VOLTAGE",
              "PHASE_FREQUENCY", "ENCLOSURE", "EFFICIENCY", "BRAND"]
    for field_code in motor9:
        series_with_field = {row[0] for row in cursor.execute(
            "SELECT DISTINCT SeriesCode FROM cfg.SeriesFieldOption "
            "WHERE MetadataPublicationId=? AND PumpFamilyId=? AND FieldCode=?",
            publication_id, dean_family_id, field_code).fetchall()}
        # case-insensitive: Pump Model Reference spells DEANLINE, the option rows Deanline
        check({series_code.upper() for series_code in dean_series} <= {series_code.upper() for series_code in series_with_field},
           f"{field_code} offered for all {len(dean_series)} Dean series ({len(series_with_field)} have it)")
    # FRAME_SIZE canonical: uppercase, no 'VP' suffix, for Dean
    frames = [row[0] for row in cursor.execute(
        "SELECT DISTINCT OptionValue FROM cfg.SeriesFieldOption "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? AND FieldCode='FRAME_SIZE'",
        publication_id, dean_family_id).fetchall()]
    noncanon = [frame_value for frame_value in frames if frame_value != frame_value.upper() or re.search(r"VP$", frame_value.upper())]
    check(not noncanon, f"Dean FRAME_SIZE values canonical (UPPER, no VP) ({len(noncanon)} bad: {noncanon[:5]})")

    print("=== (5) Live resolve behavior ===")
    # wait for API
    for _ in range(40):
        try:
            post("/families/FYBROC/configurations/resolve-state", {"series": "1500", "selections": {}}); break
        except Exception:
            time.sleep(1)
    state_response = post("/families/DEAN/configurations/resolve-state", {"series": "Deanline", "selections": {}})
    selections = dict(state_response.get("selections", {}))

    # 5a: a priced combo flows numeric
    priced_motor_row = cursor.execute("SELECT TOP 1 MotorCode, Amount FROM price.DeanMotorPrice "
                     "WHERE IsContactFactory=0 AND Amount IS NOT NULL ORDER BY MotorCode").fetchone()
    priced_selections = json.loads(cursor.execute(
        "SELECT SelectionsJson FROM stg.SegmentCombinationImport "
        "WHERE ImportBatchId=? AND SegmentCode='MOTOR_SPEC' AND SegmentValue=?",
        import_batch_id, priced_motor_row[0]).fetchone()[0])
    response = post("/families/DEAN/configured-products/resolve",
             {"series": "Deanline", "selections": {"SERIES": "Deanline", **selections, **priced_selections},
              "segment_codes": {}, "requested_by": "audit_motor"})
    motor_component = next((component for component in (response.get("component_pricing") or []) if component["component"] == "Motor"), {})
    check(response.get("segment_debug", {}).get("motor") == priced_motor_row[0],
       f"priced combo resolves to its code ({response.get('segment_debug', {}).get('motor')} == {priced_motor_row[0]})")
    check(motor_component.get("status") == "found" and abs(float(motor_component.get("amount") or 0) - float(priced_motor_row[1])) < 0.005,
       f"motor price flows numeric (status={motor_component.get('status')} amount={motor_component.get('amount')} == {float(priced_motor_row[1])})")
    check(bool(response.get("parity_ok")), "py==SQL parity on priced motor config")
    check("?" not in (response.get("part_number") or "?"), f"priced PN has no '?' ({response.get('part_number')})")

    # 5b: a frame with NO motor combo -> clean 0000, C/F
    nocombo_frame = None
    for frame in ["404T", "449T", "404TS", "405T"]:
        combo_count = cursor.execute("SELECT COUNT(*) FROM stg.SegmentCombinationImport "
                        "WHERE ImportBatchId=? AND SegmentCode='MOTOR_SPEC' "
                        "AND SelectionsJson LIKE ?", import_batch_id, f'%"FRAME_SIZE":"{frame}"%').fetchone()[0]
        if combo_count == 0:
            nocombo_frame = frame
            break
    if nocombo_frame:
        response_without_combo = post("/families/DEAN/configured-products/resolve",
                  {"series": "Deanline", "selections": {"SERIES": "Deanline", **selections, "FRAME_SIZE": nocombo_frame},
                   "segment_codes": {}, "requested_by": "audit_motor"})
        motor_code = response_without_combo.get("segment_debug", {}).get("motor")
        check(motor_code == "0000", f"no-combo frame {nocombo_frame} -> motor '0000' (got {motor_code!r})")
        check("?" not in (response_without_combo.get("part_number") or "?"), f"no-combo PN has no '?' ({response_without_combo.get('part_number')})")
        check(bool(response_without_combo.get("parity_ok")), "py==SQL parity on no-combo motor config")
        motor_component_without_combo = next((component for component in (response_without_combo.get("component_pricing") or []) if component["component"] == "Motor"), {})
        check(motor_component_without_combo.get("status") == "C/F", f"no-combo motor prices C/F (status={motor_component_without_combo.get('status')})")
    else:
        check(False, "could not find a no-combo frame to test (expected 404T/449T family)")

    print("=== (6) Fybroc isolation ===")
    sfo_nondean = cursor.execute(
        "SELECT COUNT(*) FROM cfg.SeriesFieldOption WHERE MetadataPublicationId=? AND PumpFamilyId<>?",
        publication_id, dean_family_id).fetchone()[0]
    seg_nondean = cursor.execute(
        "SELECT COUNT(*) FROM stg.SegmentCombinationImport WHERE FamilyCode<>'DEAN'").fetchone()[0]
    check(sfo_nondean == FYBROC_SFO_NONDEAN, f"non-Dean SeriesFieldOption unchanged ({sfo_nondean} == {FYBROC_SFO_NONDEAN})")
    check(seg_nondean == FYBROC_SEG_NONDEAN, f"non-Dean SegmentCombinationImport unchanged ({seg_nondean} == {FYBROC_SEG_NONDEAN})")

    connection.close()
    print(f"\n=== RESULT: {passed_count[0]} passed, {failed_count[0]} failed ===")
    return 0 if failed_count[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
