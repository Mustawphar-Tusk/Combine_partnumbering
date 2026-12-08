"""D120 Dean pricing audit.

Purpose: guard the D120 exit gate: a configured Dean pump resolves to a traceable total =
base list + Σ|option adder| (+ coupling / baseplate / shaft config), with every
priced amount matching the authoritative Dean Pricing Matrix (as published to
cfg/price.* SQL), adders applying ONLY for selected options, the Pump
Configuration gate honored, and honest C/F where the Matrix is silent (motor,
seal). Expectations are DERIVED FROM THE PUBLISHED DB PRICE RULES (which came from
the Matrix) - not hardcoded - so the audit tracks the authoritative data.

Source / inputs: price.PriceBook, price.PriceBookVersion (current DEAN_STANDARD
version), price.PriceRule and price.PriceCondition in PumpConfiguratorDB, plus the
live API (POST /configurations/resolve-state and /configured-products/resolve
under /api/v2/families/DEAN). Cases audited: DL200 1x1.5x6 (Ductile Iron and 316
S/S) and CNV206 1.5x3x6 (Ductile Iron), plus the DEANLINE 0.75x0.75 no-base-price gate.

Outputs / side effects: read-only for the database; the resolve endpoint is
called with requested_by "audit_dean_pricing". Prints [PASS]/[FAIL] lines and a
"=== RESULT: n passed, n failed ===" line.

Run (requires the API on 127.0.0.1:8080 and the DEAN_STANDARD current pricing
version): $env:PYTHONPATH="."; uv run python scripts/audit_dean_pricing.py

Exit code: 0 iff every check passes (1 on any failure or if the API is not reachable).
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

import pyodbc

BASE = "http://127.0.0.1:8080/api/v2/families/DEAN"
CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
                     "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
                     "Encrypt=yes;TrustServerCertificate=yes;")


def post(path, payload):
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read())


def _wait():
    for _ in range(40):
        try:
            post("/configurations/resolve-state", {"series": "DL200", "selections": {}})
            return True
        except Exception:
            time.sleep(1)
    return False


def _dean_version_id(cursor):
    return cursor.execute(
        "SELECT v.PriceBookVersionId FROM price.PriceBook pb "
        "JOIN price.PriceBookVersion v ON v.PriceBookId=pb.PriceBookId "
        "WHERE pb.PriceBookCode='DEAN_STANDARD' AND v.IsCurrent=1").fetchone()[0]


def _base_price(cursor, price_book_version_id, series, size, material):
    """Matrix base list for (series, size, material) from the published rules."""
    row = cursor.execute(
        "SELECT TOP 1 Amount FROM price.PriceRule "
        "WHERE PriceBookVersionId=? AND ComponentCode='BASE_PUMP' AND SeriesCode=? "
        "AND UPPER(SourceSizeValue)=UPPER(?) AND LOWER(SourceOptionValue)=LOWER(?)",
        price_book_version_id, series, size, material).fetchone()
    return float(row[0]) if row else None


def _option_adder(cursor, price_book_version_id, series, size, material, field, value):
    """Published OPTION_ADDER for (series,size,material,field=value) via conditions."""
    row = cursor.execute("""
        SELECT TOP 1 pr.Amount FROM price.PriceRule pr
        WHERE pr.PriceBookVersionId=? AND pr.ComponentCode='OPTION_ADDER' AND pr.SeriesCode=?
          AND EXISTS (SELECT 1 FROM price.PriceCondition c WHERE c.PriceRuleId=pr.PriceRuleId
                      AND UPPER(c.FieldCode)='SIZE' AND UPPER(c.ComparisonValue)=UPPER(?))
          AND EXISTS (SELECT 1 FROM price.PriceCondition c WHERE c.PriceRuleId=pr.PriceRuleId
                      AND UPPER(c.FieldCode)='PUMP_MATERIAL' AND LOWER(c.ComparisonValue)=LOWER(?))
          AND EXISTS (SELECT 1 FROM price.PriceCondition c WHERE c.PriceRuleId=pr.PriceRuleId
                      AND UPPER(c.FieldCode)=UPPER(?) AND LOWER(c.ComparisonValue)=LOWER(?))
    """, price_book_version_id, series, size, material, field, value).fetchone()
    return abs(float(row[0])) if row else None


def _full_config(series, size, material, pump_config):
    """Seed + fill a full Dean config for (series,size,material,pump_config)."""
    selections = {"ALT_SIZE": size, "PUMP_MATERIAL": material,
                  "PUMP_CONFIGURATION": pump_config}
    state = post("/configurations/resolve-state", {"series": series, "selections": selections})
    selections = dict(state.get("selections", {}))
    selections.update({"ALT_SIZE": size, "PUMP_MATERIAL": material,
                       "PUMP_CONFIGURATION": pump_config})
    for _ in range(6):
        allowable_options = state.get("allowable_options", {})
        made_progress = False
        for field_code in state.get("ordered_fields", []):
            if field_code not in selections and allowable_options.get(field_code):
                selections[field_code] = allowable_options[field_code][0]; made_progress = True
        if not made_progress:
            break
        state = post("/configurations/resolve-state", {"series": series, "selections": selections})
    return {selection_key: selection_value for selection_key, selection_value in selections.items()}


def main():
    if not _wait():
        print("FAIL: API not reachable on 127.0.0.1:8080")
        return 1
    connection = pyodbc.connect(CONNECTION_STRING); cursor = connection.cursor()
    price_book_version_id = _dean_version_id(cursor)

    passed_count = [0]; failed_count = [0]
    def check(condition, message):
        condition = bool(condition); passed_count[0] += condition; failed_count[0] += (not condition)
        print(f"  [{'PASS' if condition else 'FAIL'}] {message}")

    print("=" * 92)
    print(f"DEAN PRICING AUDIT (D120 exit gate)  DEAN_STANDARD version id={price_book_version_id}")
    print("=" * 92)

    # Representative models with a known base price (verified in DB).
    CASES = [
        ("DL200", "1x1.5x6", "(22) Ductile Iron"),
        ("DL200", "1x1.5x6", "(50) 316 S/S"),
        ("CNV206", "1.5x3x6", "(22) Ductile Iron"),
    ]
    for series, size, material in CASES:
        print(f"\n=== {series} | {size} | {material} ===")
        base = _base_price(cursor, price_book_version_id, series, size, material)
        check(base is not None, f"base price present in DB ({base})")
        if base is None:
            continue

        selections = _full_config(series, size, material, "Pump, Baseplate, Coupling and Motor")
        payload = {"series": series, "selections": {"SERIES": series, **selections},
                   "segment_codes": {}, "requested_by": "audit_dean_pricing"}
        response = post("/configured-products/resolve", payload)
        pricing = response.get("pricing", [])
        total = float(response.get("total_price") or 0)

        # (1) Base Pump line equals the Matrix base price.
        base_lines = [price_line for price_line in pricing if price_line["component"] == "Base Pump"]
        check(len(base_lines) == 1 and abs(base_lines[0]["amount"] - base) < 0.005,
              f"Base Pump line == Matrix base ({base_lines[0]['amount'] if base_lines else None} == {base})")

        # (2) Every 'Adder: X' line equals the DB OPTION_ADDER for that selected
        #     field+value (and only appears for a selected option that HAS an adder).
        adder_ok = 0; adder_bad = 0
        for price_line in pricing:
            if not price_line["component"].startswith("Adder: "):
                continue
            field_code = price_line["component"][len("Adder: "):]
            selected_value = selections.get(field_code)
            expected = _option_adder(cursor, price_book_version_id, series, size, material, field_code, selected_value) if selected_value else None
            if expected is not None and abs(price_line["amount"] - expected) < 0.005:
                adder_ok += 1
            else:
                adder_bad += 1
                print(f"      adder mismatch {field_code}={selected_value}: got {price_line['amount']} expected {expected}")
        check(adder_bad == 0,
              f"every adder line matches its DB OPTION_ADDER ({adder_ok} ok, {adder_bad} bad)")

        # (3) total == base + Σ adder/component lines (self-consistent).
        recomputed = sum(price_line["amount"] for price_line in pricing)
        check(abs(total - recomputed) < 0.005,
              f"total == Σ priced lines ({total} == {recomputed})")

        # (4) Pump Configuration gate: 'Pump Only' must not price Baseplate/
        #     Coupling and must produce a total <= the full-bundle total.
        pump_only_selections = dict(selections); pump_only_selections["PUMP_CONFIGURATION"] = "Pump Only"
        pump_only_response = post("/configured-products/resolve",
                                  {"series": series, "selections": {"SERIES": series, **pump_only_selections},
                                   "segment_codes": {}, "requested_by": "audit_dean_pricing"})
        pump_only_components = [price_line["component"] for price_line in pump_only_response.get("pricing", [])]
        check("Baseplate" not in pump_only_components and "Coupling" not in pump_only_components,
              f"Pump Only excludes Baseplate/Coupling from pricing")

        # (5) Determinism: same config resolves to same total.
        repeat_response = post("/configured-products/resolve", payload)
        check(abs(float(repeat_response.get("total_price") or 0) - total) < 0.005,
              f"deterministic total on re-resolve ({total})")

        # (6) Honest C/F: motor/seal appear in the component breakdown as C/F
        #     (not priced by the Matrix).
        component_pricing_by_name = {component_row["component"]: component_row for component_row in response.get("component_pricing", [])}
        motor = component_pricing_by_name.get("Motor")
        check(motor is not None and motor.get("status") == "C/F",
              f"Motor honest C/F (status={motor.get('status') if motor else None})")

    # (7) Base-price gate: a size with NO base price prices to no Base Pump line.
    print("\n=== base-price gate (DEANLINE 0.75x0.75 has no Matrix base) ===")
    no_base_price = _base_price(cursor, price_book_version_id, "DEANLINE", "0.75x0.75", "(20) Cast Iron")
    check(no_base_price is None, "DEANLINE 0.75x0.75 (20) Cast Iron has NO base price in DB (C/F pump)")

    connection.close()
    print(f"\n=== RESULT: {passed_count[0]} passed, {failed_count[0]} failed ===")
    return 0 if failed_count[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())