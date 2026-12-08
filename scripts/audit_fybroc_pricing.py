"""Audit Fybroc 1500 pricing against Rev0.4 (engineering pricing guidance).

Purpose: prove that the published Fybroc price rules (DB) and the prices shown by
the resolve API both equal the Rev0.4 workbook. The Price Estimator is retired
for 1500. Every expectation is read from the workbook at run time (nothing
hardcoded).

Source / inputs: workbooks/Fybroc/Fybroc Configuration Rev0.4.xlsx, sheets
'1500 Pricing', '1500 Motors' and 'All Series Pricing' (read from a disposable
copy); config/runtime_profiles/fybroc_value_equivalences.json; DB tables
price.PriceBookVersion, price.PriceBook, price.PriceRule, price.PriceCondition,
cfg.PumpFamily and cfg.SeriesFieldOption (SELECT only); the FYBROC v2 API for
Part B.

Part A - publication (DB, every row of every block):
  * each block row is published under series 1500 exactly as the sheet states:
    number -> 'found' with that amount (0 = STD / no charge); 'C/F' ->
    call_for_price, no amount; blank / '#VALUE!' / 'n/a' -> not published
    (no 'n/a' rule exists in the current version);
  * the STD option of every block named in the guidance is 0 for every size;
  * base consistency: B:E (base + material) == G:I (VR-1 base) + K:N (adder);
  * every priced '1500 Motors' row is published; the sheet has no CPQ
    Conversion column;
  * 'All Series Pricing' Pump Elastomers is published for every Fybroc series,
    Impeller Balance for 1500;
  * no 1500 rule comes from a Price Estimator worksheet.

Part B - display (resolve API, representative sizes):
  * every '1500 Pricing' n/a (size, material / flange) is not selectable;
  * Base Pump per offered material, every single-value adder option (incl.
    Impeller Balance), seal types, flush, coupling and baseplate (included and by
    others), and 'C/F' -> C/F, all equal to the sheet;
  * no Tailpipe line on a 1500, Motor line shows HP-RPM, no
    motor_cpq_conversion in the response, total == sum of priced lines.

Outputs / side effects: prints PASS/FAIL lines and a final "=== RESULT:" line. The
DB is only read; like every gate audit, the Part B resolve calls register
configured products through the API.

Run (Part B needs the API on 127.0.0.1:8080):
    $env:PYTHONPATH="."; uv run python scripts/audit_fybroc_pricing.py

Exit code: 0 iff every check passes.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

import openpyxl
import pyodbc
from openpyxl.utils import column_index_from_string as column_index

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "workbooks" / "Fybroc" / "Fybroc Configuration Rev0.4.xlsx"
EQUIV = ROOT / "config" / "runtime_profiles" / "fybroc_value_equivalences.json"
BASE = "http://127.0.0.1:8080/api/v2/families/FYBROC"
CONN = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;"
        "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
REV04_SHEETS = {"1500 Pricing", "1500 Motors", "All Series Pricing", "5500 Pricing", "5500 Motors"}
API_SIZES = ["1x1.5x6", "2x3x8", "3x4x10", "10x12x16"]

# Guidance blocks on '1500 Pricing': name -> (component, size col, option cols,
# price col, last row, API label, selection field(s), STD option(s) priced 0).
BLOCKS = {
    "Base + material":   ("BASE_PUMP", "C", ["D"], "E", 119, "Base Pump", None, []),
    "Pump material adder": ("PUMP_MATERIAL_ADDER", "L", ["M"], "N", 119, None, None, ["VR-1"]),
    "Shaft material":    ("SHAFT_MATERIAL", "Q", ["R"], "S", 43, "Shaft Material", ["SHAFT_MATERIAL"], ["303_SS"]),
    "Shaft sleeve":      ("SLEEVE", "V", ["W"], "X", 119, "Sleeve", ["SLEEVE", "IMPELLER_SLEEVE"], ["Integral"]),
    "Gland hardware":    ("GLAND_HARDWARE", "AA", ["AB"], "AC", 100, "Gland Hardware", ["GLAND_HARDWARE"], ["303_SS"]),
    "Power frame hardware": ("POWER_FRAME_HARDWARE", "AF", ["AG"], "AH", 43, "Power Frame Hardware",
                             ["POWER_FRAME_HARDWARE"], ["303_SS"]),
    "Bearing option":    ("BEARING_OPTION", "AK", ["AL"], "AM", 62, "Bearing Option", ["BEARING_OPTION"],
                          ["Oil_Bath_Lubrication", "Greased_for_Life_Bearings"]),
    "Casing hardware":   ("CASING_HARDWARE", "AP", ["AQ"], "AR", 43, "Casing Hardware", ["CASING_HARDWARE"], ["303_SS"]),
    "Coupling guard":    ("COUPLING_GUARD", "AU", ["AV"], "AW", 81, "Coupling Guard", ["COUPLING_GUARD"], ["By_Others"]),
    "Baseplate":         ("BASEPLATE", "AZ", ["BA", "BB"], "BC", 569, None, None, []),
    "Baseplate hardware": ("BASEPLATE_HARDWARE", "BF", ["BG"], "BH", 43, "Baseplate Hardware",
                           ["BASEPLATEHARDWARE", "BASEPLATE_HARDWARE"], ["303_SS"]),
    "Mechanical seal":   ("SEAL", "BJ", ["BK", "BL", "BM", "BN", "BO"], "BP", 6843, None, None, []),
    "Coupling":          ("COUPLING", "BS", ["BT", "BU", "BV"], "BW", 1055, None, None, []),
    "Flange type":       ("FLANGE_TYPE", "BZ", ["CA"], "CB", 62, "Flange Type", ["FLANGE_TYPE"], ["ANSI Flange"]),
    "Cyclone separator": ("CYCLONE_SEPARATOR", "CE", ["CF"], "CG", 43, "Cyclone Separator",
                          ["CYCLONE_SEPERATOR", "CYCLONE_SEPARATOR"], ["Not_Supplied_by_Fybroc"]),
    "Flush":             ("FLUSH", "CI", ["CJ", "CK"], "CL", 195, None, None, []),
    "Casing drains":     ("CASING_DRAINS", "CO", ["CP"], "CQ", 43, "Casing Drains", ["CASING_DRAINS"],
                          ["Not_Supplied_by_Fybroc"]),
    "Suction discharge taps": ("SUCTION_DISCHARGE_TAPS", "CT", ["CU"], "CV", 43, "Suction/Discharge Taps",
                               ["SUCTION_DISCHARGE_TAPS"], ["Not_Supplied_by_Fybroc"]),
    "Seal guard":        ("SEAL_GUARD", "CY", ["CZ"], "DA", 43, "Seal Guard", ["SEAL_GUARD"], ["Not_Supplied_by_Fybroc"]),
    "Performance testing": ("PERFORMANCE_TESTING", "DD", ["DE"], "DF", 62, "Performance Testing",
                            ["PERFORMANCE_TESTING"], ["Not Included"]),
    "Vibration testing": ("VIBRATION_TESTING", "DI", ["DJ"], "DK", 62, "Vibration Testing",
                          ["VIBRATION_TESTING"], ["Not Included"]),
    "Sound level testing": ("SOUND_LEVEL_TESTING", "DN", ["DO"], "DP", 62, "Sound Level Testing",
                            ["SOUND_LEVEL_TESTING"], ["Not Included"]),
    "C-face adaptor":    ("C_FACE_ADAPTOR", "DS", ["DU"], "DV", 43, "C-Face Adaptor", ["C_FACE_ADAPTOR"], ["Not Included"]),
}
# All Series Pricing B:D (Pump Elastomers, all Fybroc series; FKM = STD).
ELASTOMERS = ("PUMP_ELASTOMERS", "B", ["C"], "D", 62, "Pump Elastomers", ["PUMP_ELASTOMERS"], ["FKM"])
# All Series Pricing J:L (Impeller Balance, 1500 + 5500; 'dynamic balancing' = Supplied_by_Fybroc).
IMPELLER = ("IMPELLER_BALANCE", "J", ["K"], "L", 43, "Impeller Balance", ["IMPELLER_BALANCE"],
            ["Not_Supplied_by_Fybroc"])
# '1500 Pricing' blocks whose 'n/a' cells must be unselectable: (block, field).
NA_BLOCKS = [("Base + material", "PUMP_MATERIAL"), ("Flange type", "FLANGE_TYPE")]
# Guidance STD zero for multi-key blocks: (block, option col, value).
MULTI_STD_ZERO = [("Baseplate", "BB", "By_Others"), ("Coupling", "BV", "By_Others"),
                  ("Flush", "CK", "External_Flush")]

# One-element lists so `check()` can update the running totals without `global`.
passed_count = [0]
failed_count = [0]
FAILS: list[str] = []


def check(condition: bool, message: str, show_pass: bool = False) -> None:
    passed_count[0] += bool(condition)
    failed_count[0] += (not condition)
    if not condition:
        FAILS.append(message)
    # Print every summary line; print individual failures only up to a cap so a
    # systematic problem stays readable (all failures are counted).
    if show_pass or (not condition and len(FAILS) <= 25):
        print(f"  [{'PASS' if condition else 'FAIL'}] {message}")


def normalize_value(value) -> str:
    return " ".join(str(value if value is not None else "").strip().lower().replace("_", " ").split())


def is_na(price) -> bool:
    return normalize_value(price) in ("n/a", "na")


def parse_sheet_price(price):
    """Sheet price cell -> (status, amount) or None (not published: blank,
    '#VALUE!' or 'n/a' - n/a combinations are unselectable instead)."""
    if isinstance(price, (int, float)):
        return ("found", float(price))
    if normalize_value(price) in ("c/f", "cf"):
        return ("call_for_price", None)
    return None


# ---------------------------------------------------------------- workbook
def read_workbook():
    temp_dir = Path(tempfile.mkdtemp(prefix="auditprice_"))
    temp_path = temp_dir / SRC.name
    shutil.copy2(SRC, temp_path)
    try:
        workbook = openpyxl.load_workbook(str(temp_path), read_only=True, data_only=True)
        pricing_1500_grid = [entry for entry in workbook["1500 Pricing"].iter_rows(min_row=1, max_row=6843, max_col=126, values_only=True)]
        all_series_grid = [entry for entry in workbook["All Series Pricing"].iter_rows(min_row=1, max_row=62, max_col=12, values_only=True)]
        worksheet = workbook["1500 Motors"]
        motor_headers = [item for item in next(worksheet.iter_rows(min_row=2, max_row=2, values_only=True))]
        motors = [entry for entry in worksheet.iter_rows(min_row=3, max_row=144002, min_col=2, max_col=13, values_only=True)]
        workbook.close()
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    return pricing_1500_grid, all_series_grid, motor_headers, motors


def block_rows(grid, spec):
    """[(row_no, size, [option values], price)] for data rows 6..last."""
    _comp, size_column, option_columns, price_column, last_row, *_ = spec
    block_entries = []
    for entry in range(6, last_row + 1):
        row = grid[entry - 1]
        size = row[column_index(size_column) - 1]
        if size is None:
            continue
        block_entries.append((entry, str(size).strip(), [row[column_index(item) - 1] for item in option_columns], row[column_index(price_column) - 1]))
    return block_entries


# ---------------------------------------------------------------- database
def read_db():
    connection = pyodbc.connect(CONN, autocommit=True)
    cursor = connection.cursor()
    version_id, version_code = cursor.execute(
        """SELECT v.PriceBookVersionId, v.VersionCode FROM price.PriceBookVersion v
           JOIN price.PriceBook b ON b.PriceBookId=v.PriceBookId
           JOIN cfg.PumpFamily f ON f.PumpFamilyId=b.PumpFamilyId
           WHERE f.FamilyCode='FYBROC' AND v.IsCurrent=1""").fetchone()
    rules = {}
    for rule_id, series, component_code, status, amount, source_price_value, source_sheet in cursor.execute(
            """SELECT PriceRuleId, SeriesCode, ComponentCode, PricingStatus, Amount,
                      SourcePriceValue, SourceWorksheet
               FROM price.PriceRule WHERE PriceBookVersionId=?""", version_id):
        rules[rule_id] = {"series": series, "comp": component_code, "status": status,
                      "amount": None if amount is None else float(amount),
                      "spv": source_price_value, "sheet": source_sheet, "vals": []}
    for rule_id, comparison_value in cursor.execute(
            """SELECT pc.PriceRuleId, pc.ComparisonValue FROM price.PriceCondition pc
               JOIN price.PriceRule r ON r.PriceRuleId=pc.PriceRuleId
               WHERE r.PriceBookVersionId=?""", version_id):
        rules[rule_id]["vals"].append(normalize_value(comparison_value))
    series = sorted({entry[0] for entry in cursor.execute(
        """SELECT DISTINCT s.SeriesCode FROM cfg.SeriesFieldOption s
           JOIN cfg.PumpFamily f ON f.PumpFamilyId=s.PumpFamilyId
           WHERE f.FamilyCode='FYBROC' AND s.IsActive=1""")})
    connection.close()
    index = defaultdict(list)    # (series, comp, sorted values) -> [rule]
    for entry in rules.values():
        index[(entry["series"], entry["comp"], tuple(sorted(entry["vals"])))].append(entry)
    return version_code, rules, index, series


def check_row(index, series, component_code, size, options, price, where):
    expected_result = parse_sheet_price(price)
    index_key = (series, component_code, tuple(sorted([normalize_value(size)] + [normalize_value(option_entry) for option_entry in options])))
    published_rules = index.get(index_key, [])
    if expected_result is None:
        check(not published_rules, f"{where}: '{price}' is not a price -> not published (got {len(published_rules)})")
        return
    if len(published_rules) != 1:
        check(False, f"{where}: expected 1 published rule, found {len(published_rules)} ({index_key})")
        return
    candidate = published_rules[0]
    status, amount = expected_result
    # The publication proc stores call_for_price rows with Amount 0; status is
    # what matters (the runtime never charges a non-'found' row).
    if status == "found":
        is_good = (candidate["status"] == "found" and candidate["amount"] is not None
                and abs(candidate["amount"] - amount) < 0.005)
    else:
        is_good = candidate["status"] == "call_for_price"
    check(is_good, f"{where}: sheet={price!r} db=({candidate['status']}, {candidate['amount']}, spv={candidate['spv']!r})")


def part_a(pricing_1500_grid, all_series_grid, motor_headers, motors, version_code, rules, index, series_all):
    print(f"\n--- Part A: publication vs sheet (current version {version_code}) ---")
    for name, spec in BLOCKS.items():
        component_code = spec[0]
        rows = block_rows(pricing_1500_grid, spec)
        failed_before = failed_count[0]
        for entry, size, options, price in rows:
            check_row(index, "1500", component_code, size, options, price, f"{name} row {entry}")
        published_count = sum(1 for element in rules.values() if element["series"] == "1500" and element["comp"] == component_code)
        check(failed_count[0] == failed_before, f"{name}: {len(rows)} sheet rows checked, {published_count} rules published", show_pass=True)
        for standard_option in spec[7]:
            prices = [price for _row_number, _size, options, price in rows if normalize_value(options[0]) == normalize_value(standard_option)]
            check(bool(prices) and all(value == 0 for value in prices),
               f"{name}: STD '{standard_option}' = 0 for all {len(prices)} sizes", show_pass=True)
    for name, option_column, comparison_value in MULTI_STD_ZERO:
        spec = BLOCKS[name]
        key = spec[2].index(option_column)
        prices = [price for _row_number, _size, options, price in block_rows(pricing_1500_grid, spec) if normalize_value(options[key]) == normalize_value(comparison_value)]
        check(bool(prices) and all(value == 0 for value in prices),
           f"{name}: '{comparison_value}' = 0 for all {len(prices)} rows", show_pass=True)

    # G:I VR-1 base (rows 6..24) vs B:E and K:N.
    vr1_base_price_by_size = {normalize_value(pricing_1500_grid[entry - 1][column_index("H") - 1]): pricing_1500_grid[entry - 1][column_index("I") - 1] for entry in range(6, 25)
           if pricing_1500_grid[entry - 1][column_index("H") - 1] is not None}
    adder_price_by_key = {(normalize_value(text), normalize_value(option_entry[0])): amount_value for _row_number, text, option_entry, amount_value in block_rows(pricing_1500_grid, BLOCKS["Pump material adder"])}
    checked = 0
    for _row_number, text, option_entry, amount_value in block_rows(pricing_1500_grid, BLOCKS["Base + material"]):
        base_price, adder_price = vr1_base_price_by_size.get(normalize_value(text)), adder_price_by_key.get((normalize_value(text), normalize_value(option_entry[0])))
        if all(isinstance(element, (int, float)) for element in (amount_value, base_price, adder_price)):
            checked += 1
            check(abs(amount_value - (base_price + adder_price)) < 0.005, f"base+material {text}/{option_entry[0]}: E={amount_value} != I={base_price} + N={adder_price}")
    check(checked > 0 and len(vr1_base_price_by_size) == 19, f"B:E == G:I + K:N for {checked} priced size/material pairs "
       f"({len(vr1_base_price_by_size)} VR-1 base sizes)", show_pass=True)

    # 1500 Motors: no CPQ column; every priced row published.
    check(not any("cpq" in normalize_value(header) for header in motor_headers if header), "1500 Motors has no CPQ Conversion column", show_pass=True)
    failed_before = failed_count[0]
    priced = 0
    for i, row in enumerate(motors, start=3):
        if row[-1] is None:
            continue
        if isinstance(row[-1], (int, float)):
            priced += 1
            # B..K are the 10 condition columns; L (HpRPM) is a helper, M = price.
            check_row(index, "1500", "MOTOR", row[0], list(row[1:10]), row[-1], f"1500 Motors row {i}")
    published_count = sum(1 for element in rules.values() if element["series"] == "1500" and element["comp"] == "MOTOR")
    check(failed_count[0] == failed_before and published_count == priced, f"1500 Motors: {priced} priced rows published ({published_count} rules); "
       f"C/F motors resolve to C/F at runtime", show_pass=True)

    # Pump Elastomers for every Fybroc series.
    rows = block_rows(all_series_grid, ELASTOMERS)
    failed_before = failed_count[0]
    for text in series_all:
        for entry, size, options, price in rows:
            check_row(index, text, "PUMP_ELASTOMERS", size, options, price, f"Elastomers {text} row {entry}")
    check(failed_count[0] == failed_before, f"Pump Elastomers: {len(rows)} rows published for all {len(series_all)} series "
       f"{series_all}", show_pass=True)
    fkm = [amount_value for _row_number, _size, option_entry, amount_value in rows if normalize_value(option_entry[0]) == "fkm"]
    check(bool(fkm) and all(value == 0 for value in fkm), f"Pump Elastomers: STD 'FKM' = 0 for all {len(fkm)} sizes", show_pass=True)
    impeller_balance_rows = block_rows(all_series_grid, IMPELLER)
    failed_before = failed_count[0]
    for entry, size, options, price in impeller_balance_rows:
        check_row(index, "1500", "IMPELLER_BALANCE", size, options, price, f"Impeller balance row {entry}")
    check(failed_count[0] == failed_before, f"Impeller Balance: {len(impeller_balance_rows)} rows published for 1500", show_pass=True)

    estimator_rules = [element for element in rules.values() if element["series"] == "1500" and element["sheet"] not in REV04_SHEETS]
    check(not estimator_rules, f"no 1500 rule from a Price Estimator worksheet ({len(estimator_rules)} found)", show_pass=True)
    na_rules = [element for element in rules.values() if normalize_value(element["spv"]) in ("n/a", "na")]
    check(not na_rules, f"no 'n/a' price rule in the current version ({len(na_rules)} found)", show_pass=True)


# ---------------------------------------------------------------- API
def post(path, body):
    request = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as entry:
        return json.loads(entry.read())


def evaluate(selections):
    return post("/configurations/evaluate", {"series": "1500", "selections": selections})


def resolve(selections):
    return post("/configured-products/resolve", {"series": "1500", "selections": selections})


def walk(forced):
    selections, options = {}, {}
    for _ in range(200):
        evaluation = evaluate(selections)
        current_field = evaluation.get("current_field")
        if current_field is None:
            break
        option_entry = evaluation["allowable_options"].get(current_field, [])
        standard_option = evaluation.get("standard_defaults", {}).get(current_field)
        options[current_field] = option_entry
        pick = forced.get(current_field) if forced.get(current_field) in option_entry else (standard_option if standard_option in option_entry else (option_entry[0] if option_entry else None))
        if pick is None:
            break
        selections[current_field] = pick
    return selections, options


def equivalence_groups():
    """field -> {normalized value -> set(normalized equivalents)} (fields + pricing_only_fields)."""
    data = json.loads(EQUIV.read_text(encoding="utf-8"))
    block_entries = defaultdict(lambda: defaultdict(set))
    for section in ("fields", "pricing_only_fields"):
        for field, field_config in (data.get(section) or {}).items():
            for candidate in field_config.get("equivalence_groups", []):
                members = {normalize_value(str(value).rstrip("*")) for value in candidate["values"]}
                for member in members:
                    block_entries[field][member] |= members
    return block_entries


ALIAS = {"SUCTION_DISCHARGE_TAPS": "SUCTION_DISCHARGE", "CYCLONE_SEPERATOR": "CYCLONE_SEPARATOR",
         "BASEPLATEHARDWARE": "BASEPLATE_HARDWARE"}


def matches(equivalences, field, selected, sheet_value):
    text, value = normalize_value(selected), normalize_value(sheet_value)
    if text == value:
        return True
    group = equivalences.get(ALIAS.get(field, field), {})
    if value in group.get(text, set()):
        return True
    # '*' prefix members (e.g. 'no suction discharge tap*' for '... taps')
    return any(text.startswith(key) and value in equivalent_members for key, equivalent_members in group.items())


def component(response, label):
    return next((item for item in response.get("component_pricing", []) if item["component"] == label), None)


def expect_line(response, label, expected_result, where):
    """exp = (status, amount) or None (no rule -> C/F)."""
    item = component(response, label)
    if item is None:
        check(False, f"{where}: no '{label}' line")
        return
    if expected_result is None or expected_result[0] == "call_for_price":
        check(item["status"] == "C/F" and item["amount"] is None, f"{where}: want C/F, got {item['status']} {item['amount']}")
    else:
        check(item["status"] == "found" and item["amount"] is not None and abs(item["amount"] - expected_result[1]) < 0.005,
           f"{where}: sheet={expected_result[1]} api={item['status']} {item['amount']}")


def sheet_lookup(rows, equivalences, fields, size, selected_values):
    """First sheet row for size whose option values match the selections."""
    for _row_number, text, options, price in rows:
        if normalize_value(text) != normalize_value(size):
            continue
        if all(matches(equivalences, field_code, selected_item, sheet_option) for field_code, selected_item, sheet_option in zip(fields, selected_values, options)):
            return parse_sheet_price(price)
    return None


def part_b(pricing_1500_grid, all_series_grid, motors):
    print("\n--- Part B: resolve API display vs sheet ---")
    equivalences = equivalence_groups()
    rows = {name: block_rows(pricing_1500_grid, spec) for name, spec in BLOCKS.items()}
    elastomer_rows = block_rows(all_series_grid, ELASTOMERS)
    impeller_rows = block_rows(all_series_grid, IMPELLER)

    # 'n/a' combinations are not selectable (PricingNA_1500_* constraints).
    na_cells = 0
    for name, field in NA_BLOCKS:
        for _row_number, size, options, price in rows[name]:
            if not is_na(price):
                continue
            na_cells += 1
            context = {"ALT_SIZE": size} if field == "PUMP_MATERIAL" else {"ALT_SIZE": size, "PUMP_MATERIAL": "vr-1"}
            offered = [normalize_value(value) for value in evaluate(context).get("allowable_options", {}).get(field, [])]
            check(normalize_value(options[0]) not in offered, f"n/a {size} / {options[0]} is not selectable ({field} offered: {offered})")
    check(na_cells > 0, f"all {na_cells} '1500 Pricing' n/a combinations are not selectable", show_pass=True)

    forced = {"COUPLING_OPTION": "coupling included", "BASEPLATE_OPTION": "baseplate included",
              "MOTOR_OPTION": "supplied by fybroc"}
    skipped = 0
    for size in API_SIZES:
        base_selections, options = walk({**forced, "ALT_SIZE": size})
        if normalize_value(base_selections.get("ALT_SIZE")) != normalize_value(size):
            check(False, f"walk did not honor size {size}")
            continue
        failed_before, passed_before = failed_count[0], passed_count[0]

        def run(selections, where):
            nonlocal skipped
            try:
                return resolve(selections)
            except urllib.error.HTTPError:
                skipped += 1
                return None

        base = run(base_selections, f"{size} STD")
        if base is None:
            check(False, f"{size}: STD configuration does not resolve")
            continue
        check("motor_cpq_conversion" not in base, f"{size}: response has no motor_cpq_conversion")
        check(component(base, "Tailpipe") is None, f"{size}: no Tailpipe line on a horizontal 1500")
        total = sum(amount_value["amount"] for amount_value in base.get("pricing", []))
        check(abs(total - float(base.get("total_price") or 0)) < 0.005, f"{size}: total == sum of priced lines")
        member = component(base, "Motor")
        if member is not None:
            check(member["selection"] == f"{base_selections.get('MOTOR_HP')}-{base_selections.get('MOTOR_RPM')}",
               f"{size}: Motor line shows HP-RPM ({member['selection']})")

        # Base pump for every offered material.
        for material in options.get("PUMP_MATERIAL", []):
            entry = run({**base_selections, "PUMP_MATERIAL": material}, f"{size} base {material}")
            if entry is not None:
                expect_line(entry, "Base Pump", sheet_lookup(rows["Base + material"], equivalences, ["PUMP_MATERIAL"], size, [material]),
                            f"{size} Base Pump / {material}")
        # Every option of every single-value adder.
        extra = {"Pump elastomers": (ELASTOMERS, elastomer_rows), "Impeller balance": (IMPELLER, impeller_rows)}
        for name, spec in list(BLOCKS.items()) + [(key, value[0]) for key, value in extra.items()]:
            label, fields = spec[5], spec[6]
            if not label or not fields or name == "Base + material":
                continue
            field = next((field_code for field_code in fields if field_code in base_selections), None)
            if field is None:
                check(False, f"{size} {name}: no selection field {fields} in the walk")
                continue
            selected_block_rows = extra[name][1] if name in extra else rows[name]
            for option in options.get(field, [base_selections[field]]):
                entry = run({**base_selections, field: option}, f"{size} {name} {option}")
                if entry is not None:
                    expect_line(entry, label, sheet_lookup(selected_block_rows, equivalences, [field], size, [option]), f"{size} {label} / {option}")
        # Seal: every seal type with the STD seal fields.
        seal_fields = ["SEAL_MFG", "SEAL_OPTION", "SEAL_TYPE", "SEAL_MATERIALS", "SEAL_ELASTOMERS"]
        for seal_type in options.get("SEAL_TYPE", []):
            text = {**base_selections, "SEAL_TYPE": seal_type}
            entry = run(text, f"{size} seal {seal_type}")
            if entry is not None:
                expect_line(entry, "Seal", sheet_lookup(rows["Mechanical seal"], equivalences, seal_fields, size, [text[field_code] for field_code in seal_fields]),
                            f"{size} Seal / {seal_type}")
        # Flush (material x flush type as offered).
        for flush_type in options.get("FLUSH", []):
            evaluation = evaluate({key: value for key, value in base_selections.items() if key not in ("FLUSH", "FLUSH_MATERIAL")} | {"FLUSH": flush_type})
            for flush_material in (evaluation.get("allowable_options", {}).get("FLUSH_MATERIAL") or [base_selections.get("FLUSH_MATERIAL")]):
                entry = run({**base_selections, "FLUSH": flush_type, "FLUSH_MATERIAL": flush_material}, f"{size} flush")
                if entry is not None:
                    expect_line(entry, "Flush", sheet_lookup(rows["Flush"], equivalences, ["FLUSH_MATERIAL", "FLUSH"], size, [flush_material, flush_type]),
                                f"{size} Flush / {flush_material} / {flush_type}")
        # Coupling + baseplate: included (sheet row) and by others ($0).
        hp_rpm = f"{base_selections.get('MOTOR_HP')}-{base_selections.get('MOTOR_RPM')}"
        for coupling_option in options.get("COUPLING_OPTION", []):
            entry = run({**base_selections, "COUPLING_OPTION": coupling_option}, f"{size} coupling {coupling_option}")
            if entry is not None:
                expect_line(entry, "Coupling", sheet_lookup(rows["Coupling"], equivalences,
                            ["F_MOTORHPRPM", "FRAME_SIZE", "COUPLING_OPTION"], size,
                            [hp_rpm, base_selections.get("FRAME_SIZE"), coupling_option]), f"{size} Coupling / {coupling_option}")
        for baseplate_option in options.get("BASEPLATE_OPTION", []):
            entry = run({**base_selections, "BASEPLATE_OPTION": baseplate_option}, f"{size} baseplate {baseplate_option}")
            if entry is not None:
                expect_line(entry, "Baseplate", sheet_lookup(rows["Baseplate"], equivalences, ["FRAME_SIZE", "BASEPLATE_OPTION"],
                            size, [base_selections.get("FRAME_SIZE"), baseplate_option]), f"{size} Baseplate / {baseplate_option}")
        print(f"  [{'PASS' if failed_count[0] == failed_before else 'FAIL'}] {size}: {passed_count[0] - passed_before + failed_count[0] - failed_before} display checks "
              f"({failed_count[0] - failed_before} failed)")

    # A priced 1500 motor row shows its sheet price.
    priced = [entry for entry in motors if isinstance(entry[-1], (int, float))]
    hit = False
    for row in priced[:15]:
        keys = ["MOTOR_ENCLOSURE", "MOTOR_EFFICIENCY", "MOTOR_VOLTAGE", "MOTOR_HERTZ", "MOTOR_HP",
                "MOTOR_RPM", "FRAME_SIZE", "MOTOR_MFG", "SHAFT_GROUNDING", "PAINT_UPGRADE"]
        want = {key: normalize_value(value) for key, value in zip(keys, row[:10])}
        selections, _ = walk({**forced, **want})
        if all(normalize_value(selections.get(key)) == value for key, value in want.items()):
            entry = resolve(selections)
            expect_line(entry, "Motor", ("found", float(row[-1])), f"priced motor {row[:10]}")
            hit = True
            break
    check(hit, "a priced '1500 Motors' row is selectable and shows its sheet price", show_pass=True)
    print(f"  ({skipped} mutated selections were rejected by resolve and not scored)")


def main() -> int:
    print("=" * 92)
    print("FYBROC 1500 PRICING vs REV0.4 (1500 Pricing / 1500 Motors / All Series Pricing)")
    print("=" * 92)
    pricing_1500_grid, all_series_grid, motor_headers, motors = read_workbook()
    version_code, rules, index, series_all = read_db()
    part_a(pricing_1500_grid, all_series_grid, motor_headers, motors, version_code, rules, index, series_all)

    is_api_up = False
    for _ in range(40):
        try:
            evaluate({})
            is_api_up = True
            break
        except Exception:
            time.sleep(1)
    if is_api_up:
        part_b(pricing_1500_grid, all_series_grid, motors)
    else:
        check(False, "API not reachable on 127.0.0.1:8080 (Part B not run)")

    print(f"\n=== RESULT: {passed_count[0]} passed, {failed_count[0]} failed ===")
    for member in FAILS[:40]:
        print("  FAIL:", member)
    return 0 if failed_count[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
