"""Dean pricing audit (engineering pricing guidance for the Dean Pricing Matrix).

Purpose: prove that Dean pricing follows the guidance end to end: (A) the published
price rules equal the Matrix cell for cell, (B) the API prices every selected
option the way the guidance says (number = list + price, X = STD $0, C/F = engineer,
priced 'None' = credit, custom = C/F, lugs Required = C/F).
Source / inputs: workbooks/Dean/Dean Pricing Matrix.xlsx (via the compiler's readers
and independent sheet scans), config/pricing_profiles/dean_std_options.json,
price.PriceRule / price.PriceCondition of the current DEAN_STANDARD version,
cfg.SeriesFieldOption (model STD), and the live API
(/api/v2/families/DEAN/configurations/resolve-state and /configured-products/resolve).
Outputs / side effects: read-only for the database; the resolve endpoint is called
with requested_by "audit_dean_pricing". Prints [PASS]/[FAIL] lines and a
"=== RESULT: n passed, n failed ===" line.
Run (API on 127.0.0.1:8080):
  $env:PYTHONPATH="."; uv run python scripts/audit_dean_pricing.py
Exit code: 0 iff every check passes (1 on any failure or if the API is not reachable).
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

import openpyxl
import pyodbc

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compile_dean_pricing as compiler  # noqa: E402  (same readers the publisher input uses)

BASE = "http://127.0.0.1:8080/api/v2/families/DEAN"
CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
                     "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
                     "Encrypt=yes;TrustServerCertificate=yes;")
FULL_BUNDLE = "Pump, Baseplate, Coupling and Motor"
# (series, size, pump material) models with a Matrix list price.
MODELS = [("DL200", "1x1.5x6", "(22) Ductile Iron"),
          ("CNV206", "1.5x3x6", "(22) Ductile Iron")]
# Base Plates lug columns I:Y: Not Required = X (STD) / blank, Required = C/F.
LUG_COLUMNS = (9, 10, 12, 13, 15, 16, 18, 19, 21, 22, 24, 25)


def post(path, payload):
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read())


def wait_for_api():
    for _ in range(40):
        try:
            post("/configurations/resolve-state", {"series": "DL200", "selections": {}})
            return True
        except Exception:
            time.sleep(1)
    return False


def normalize_value(value):
    return str(value).strip().lower().replace("_", " ")


def read_current_rules(cursor):
    """{(component, series, ((field, value), ...)): (status, amount)} for the current Dean version."""
    version_id = cursor.execute(
        "SELECT v.PriceBookVersionId FROM price.PriceBook pb "
        "JOIN price.PriceBookVersion v ON v.PriceBookId=pb.PriceBookId "
        "WHERE pb.PriceBookCode='DEAN_STANDARD' AND v.IsCurrent=1").fetchone()[0]
    conditions_by_rule = {}
    for rule_id, field_code, value in cursor.execute(
            "SELECT c.PriceRuleId, c.FieldCode, c.ComparisonValue FROM price.PriceCondition c "
            "JOIN price.PriceRule r ON r.PriceRuleId=c.PriceRuleId WHERE r.PriceBookVersionId=?", version_id):
        conditions_by_rule.setdefault(rule_id, []).append((field_code.upper(), normalize_value(value)))
    rules = {}
    for rule_id, component, series, status, amount, active in cursor.execute(
            "SELECT PriceRuleId, ComponentCode, SeriesCode, PricingStatus, Amount, IsActive "
            "FROM price.PriceRule WHERE PriceBookVersionId=?", version_id):
        key = (component, series.upper(), tuple(sorted(conditions_by_rule.get(rule_id, []))))
        rules[key] = (status, None if amount is None else float(amount), bool(active))
    return version_id, rules


def candidate_key(candidate):
    return (candidate["component_code"], candidate["series_code"].upper(),
            tuple(sorted((c["field_code"].upper(), normalize_value(c["comparison_value"]))
                         for c in candidate["conditions"])))


def build_expected_candidates(profile):
    workbook = openpyxl.load_workbook(compiler.WORKBOOK_PATH, data_only=True, read_only=True)
    stats = Counter()
    candidates = (compiler.compile_std_options(compiler.read_sheet(workbook, "Std Options"), profile, stats)
                  + compiler.compile_couplings(compiler.read_sheet(workbook, "COUPLINGS"), stats)
                  + compiler.compile_baseplates(compiler.read_sheet(workbook, "Base Plates"), stats)
                  + compiler.compile_shaft_configuration(compiler.read_sheet(workbook, "Shaft Configuration"), profile, stats))
    lug_cells = [row[column - 1] for row in compiler.read_sheet(workbook, "Base Plates")[3:]
                 for column in LUG_COLUMNS if column <= len(row)]
    workbook.close()
    unique, _ = compiler.deduplicate(candidates)
    return unique, lug_cells


def check_published_rules(cursor, profile, check):
    print("\n=== A. published rules vs the Matrix ===")
    version_id, rules = read_current_rules(cursor)
    expected, lug_cells = build_expected_candidates(profile)
    expected_by_key = {candidate_key(candidate): candidate for candidate in expected}
    print(f"  DEAN_STANDARD current version id={version_id}: {len(rules)} rules; Matrix gives {len(expected_by_key)}")
    check(len(rules) == len(expected_by_key), f"rule count == Matrix cell count ({len(rules)} == {len(expected_by_key)})")
    missing = [key for key in expected_by_key if key not in rules]
    extra = [key for key in rules if key not in expected_by_key]
    check(not missing, f"every Matrix price cell is published ({len(missing)} missing)")
    check(not extra, f"no published rule lacks a Matrix cell ({len(extra)} extra)")
    wrong = []
    for key, candidate in expected_by_key.items():
        published = rules.get(key)
        if published is None:
            continue
        status, amount, is_active = published
        if status != candidate["pricing_status"] or not is_active:
            wrong.append((key, status, candidate["pricing_status"]))
        elif status == "found" and abs((amount or 0) - candidate["amount"]) > 0.005:
            wrong.append((key, amount, candidate["amount"]))
    check(not wrong, f"status and amount equal the Matrix cell for every rule ({len(wrong)} differ)")
    check(all(amount is None or amount >= 0 for _, amount, _ in rules.values()),
          "no negative amounts (a priced 'None' is an OPTION_CREDIT, subtracted at runtime)")
    check(all(status != "found" or amount is not None for status, amount, _ in rules.values()),
          "every 'found' rule has an amount")
    components = Counter(key[0] for key in rules)
    check(components["OPTION_CREDIT"] > 0 and components["OPTION_ADDER"] > 0,
          f"component mix {dict(components)}")
    numeric_lug_cells = [cell for cell in lug_cells if isinstance(cell, (int, float))]
    check(not numeric_lug_cells, "Base Plates lug columns carry no prices (X = STD, Required = C/F)")
    custom_values = {"overbore", "gfl", "custom", "socket weld nipple", "socket weld valve",
                     "socket weld valve and flange", "gusseted socket weld"}
    published_values = {value for key in rules if key[0] == "OPTION_ADDER"
                        for field_code, value in key[2] if field_code not in ("PUMP_MATERIAL", "SIZE")}
    check(not (custom_values & published_values),
          "custom options (Overbore, Socket Weld, GFL, Custom) are not published")
    return rules


def standard_values(cursor, series, size):
    return {(field_code, normalize_value(value)) for field_code, value in cursor.execute(
        "SELECT FieldCode, OptionValue FROM cfg.SeriesFieldOption "
        "WHERE SeriesCode=? AND IsStandard=1 AND (SizeCode IS NULL OR SizeCode=?)", series, size)}


def expected_option_line(rules, profile, standard, series, size, material, field_code, value):
    """(amount or None for C/F) for one selected Std Options value, per the guidance."""
    normalized = normalize_value(value)
    custom = {normalize_value(v) for v in profile["custom_values"]["*"] + profile["custom_values"].get(field_code, [])}
    if normalized in custom:
        return None
    base = tuple(sorted([("SIZE", normalize_value(size)), ("PUMP_MATERIAL", normalize_value(material)),
                         (field_code, normalized)]))
    adder = rules.get(("OPTION_ADDER", series.upper(), base))
    if adder is not None:
        return adder[1] if adder[0] == "found" else None
    credit = rules.get(("OPTION_CREDIT", series.upper(), base))
    if credit is not None:
        return -credit[1]
    priceless = {normalize_value(v) for v in profile["priceless_values"].get(field_code, [])}
    if normalized in priceless or (field_code, normalized) in standard:
        return 0.0
    return None


def resolve_lines(series, selections):
    response = post("/configured-products/resolve",
                    {"series": series, "selections": {"SERIES": series, **selections},
                     "segment_codes": {}, "requested_by": "audit_dean_pricing"})
    lines = {line["component"]: line for line in response.get("component_pricing", [])}
    return response, lines


def build_full_configuration(series, size, material):
    selections = {"ALT_SIZE": size, "PUMP_MATERIAL": material, "PUMP_CONFIGURATION": FULL_BUNDLE}
    state = post("/configurations/resolve-state", {"series": series, "selections": selections})
    selections = dict(state.get("selections", {}))
    selections.update({"ALT_SIZE": size, "PUMP_MATERIAL": material, "PUMP_CONFIGURATION": FULL_BUNDLE})
    for _ in range(6):
        allowable = state.get("allowable_options", {})
        progressed = False
        for field_code in state.get("ordered_fields", []):
            if field_code not in selections and allowable.get(field_code):
                selections[field_code] = allowable[field_code][0]
                progressed = True
        if not progressed:
            break
        state = post("/configurations/resolve-state", {"series": series, "selections": selections})
    return selections, state


def find_model_with_coupling_and_shaft(rules):
    """(series, size, material) of a priced pump whose series also has a priced coupling
    and shaft-configuration rule for that pump material, so those sheets are exercised."""
    for key in sorted(rules):
        component, series, conditions = key
        if component != "BASE_PUMP" or rules[key][0] != "found":
            continue
        pairs = dict(conditions)
        has_coupling = any(k[0] == "COUPLING" and k[1] == series and r[0] == "found" and r[1] > 0
                           for k, r in rules.items())
        has_shaft = any(k[0] == "SHAFT_CONFIG" and k[1] == series and r[0] == "found"
                        and ("PUMP_MATERIAL", pairs["PUMP_MATERIAL"]) in k[2] for k, r in rules.items())
        if has_coupling and has_shaft and pairs["PUMP_MATERIAL"] == "(22) ductile iron":
            return series, pairs["SIZE"], "(22) Ductile Iron"
    return None


def check_model_pricing(cursor, rules, profile, series, size, material, check):
    print(f"\n=== B. API pricing: {series} | {size} | {material} ===")
    selections, state = build_full_configuration(series, size, material)
    standard = standard_values(cursor, series, size)
    group_by_field = {code: label for label, code in profile["std_options_fields"].items()}
    allowable = state.get("allowable_options", {})
    base_rule = rules.get(("BASE_PUMP", series.upper(),
                           tuple(sorted([("SIZE", normalize_value(size)), ("PUMP_MATERIAL", normalize_value(material))]))))

    response, lines = resolve_lines(series, selections)
    total = float(response.get("total_price") or 0)
    check(lines.get("Base Pump", {}).get("amount") == base_rule[1],
          f"Base Pump == Matrix list price ({lines.get('Base Pump', {}).get('amount')} == {base_rule[1]})")
    priced_sum = sum(line["amount"] for line in lines.values() if line["amount"] is not None)
    check(abs(total - priced_sum) < 0.005, f"total == sum of priced lines ({total} == {priced_sum:.2f})")

    # Every option of every Std Options field. Each field is priced independently,
    # so round k sets every field to its k-th allowable option in one request.
    mismatches, tested, seen_kinds = [], 0, Counter()
    rounds = max((len(allowable.get(field_code, [])) for field_code in group_by_field), default=0)
    for round_index in range(rounds):
        trial = dict(selections)
        chosen = {field_code: allowable[field_code][round_index]
                  for field_code in group_by_field if round_index < len(allowable.get(field_code, []))}
        trial.update(chosen)
        _, trial_lines = resolve_lines(series, trial)
        for field_code, value in chosen.items():
            line = trial_lines.get(group_by_field[field_code])
            expected = expected_option_line(rules, profile, standard, series, size, material, field_code, value)
            actual = None if line is None else line["amount"]
            tested += 1
            seen_kinds["C/F" if expected is None else "credit" if expected < 0 else "STD" if expected == 0 else "adder"] += 1
            if line is None or (expected is None) != (actual is None) or (
                    expected is not None and abs(actual - expected) > 0.005):
                mismatches.append((field_code, value, expected, actual))
    for mismatch in mismatches[:15]:
        print(f"      mismatch {mismatch}")
    check(not mismatches, f"{tested} option values priced per the guidance {dict(seen_kinds)} ({len(mismatches)} differ)")

    # Lugs: Required = C/F, Not Required = $0.
    for lug_label, lug_field in profile["baseplate_lug_fields"].items():
        if "Required" not in allowable.get(lug_field, []):
            continue
        _, lug_lines = resolve_lines(series, {**selections, lug_field: "Required"})
        check(lug_lines.get(lug_label, {}).get("status") == "C/F", f"{lug_label} Required is C/F")

    # Coupling, Baseplate and Shaft Configuration prices come from their own sheets.
    for component_code, label in (("COUPLING", "Coupling"), ("BASEPLATE", "Baseplate"),
                                  ("SHAFT_CONFIG", "Shaft Configuration")):
        for status, wanted in (("found", "priced"), ("call_for_price", "C/F")):
            candidates = [(key, rule) for key, rule in rules.items()
                          if key[0] == component_code and key[1] == series.upper() and rule[0] == status
                          and (status == "call_for_price" or rule[1] > 0)
                          and (component_code != "SHAFT_CONFIG"
                               or ("PUMP_MATERIAL", normalize_value(material)) in key[2])]
            if not candidates:
                print(f"      (no {wanted} {label} rule for {series} / {material}: not exercised)")
                continue
            key, rule = candidates[0]
            _, component_lines = resolve_lines(series, {**selections, **{field: value for field, value in key[2]}})
            line = component_lines.get(label, {})
            matches = (line.get("status") == "C/F") if status == "call_for_price" else (
                line.get("amount") is not None and abs(line["amount"] - rule[1]) < 0.005)
            check(matches, f"{label} {wanted} from the sheet: {dict(key[2])} -> {line.get('amount')} / {line.get('status')}")

    repeat, _ = resolve_lines(series, selections)
    check(abs(float(repeat.get("total_price") or 0) - total) < 0.005, f"deterministic total ({total})")
    motor = lines.get("Motor")
    check(motor is not None and motor.get("status") == "C/F", "Motor stays C/F (priced from the motor workbook)")


def main():
    if not wait_for_api():
        print("FAIL: API not reachable on 127.0.0.1:8080")
        return 1
    profile = json.loads(compiler.PROFILE_PATH.read_text(encoding="utf-8"))
    connection = pyodbc.connect(CONNECTION_STRING)
    cursor = connection.cursor()
    counts = {"passed": 0, "failed": 0}

    def check(condition, message):
        counts["passed" if condition else "failed"] += 1
        print(f"  [{'PASS' if condition else 'FAIL'}] {message}")

    print("=" * 92)
    print("DEAN PRICING AUDIT (pricing guidance)")
    print("=" * 92)
    rules = check_published_rules(cursor, profile, check)
    models = list(MODELS)
    coupled_model = find_model_with_coupling_and_shaft(rules)
    check(coupled_model is not None, f"a model with priced coupling and shaft rules exists ({coupled_model})")
    if coupled_model:
        models.append(coupled_model)
    for series, size, material in models:
        check_model_pricing(cursor, rules, profile, series, size, material, check)
    connection.close()
    print(f"\n=== RESULT: {counts['passed']} passed, {counts['failed']} failed ===")
    return 0 if counts["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
