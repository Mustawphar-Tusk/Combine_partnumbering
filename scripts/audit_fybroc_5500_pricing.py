"""Audit: Fybroc 5500 pricing vs Rev0.4 (engineering pricing guidance).

Purpose: prove that every 5500 price in the Rev0.4 workbook is published exactly
  as the sheet states and that the resolve API shows it for real configurations.
Source / inputs: workbooks/Fybroc/Fybroc Configuration Rev0.4.xlsx, sheets
  '5500 Pricing' (B:C sizes x settings, F:L base, N:Q sleeve, S:Z shaft x sleeve,
  AB:AG tailpipe, AI:AN coupling, AP:AS flush, AU:AX / AZ:BC / BE:BH testing,
  BJ:BM flange, BO:BR mounting plate, BT:BY wetted hardware), '5500 Motors' (B:M)
  and 'Setting Groups'; the current FYBROC price book version (price.PriceRule /
  price.PriceCondition); the resolve API.
Outputs / side effects: none in the database (SELECT only; the workbook is read
  from a disposable copy). Like every gate audit, resolve calls register
  configured products.
Run: (API on 127.0.0.1:8080) uv run python scripts/audit_fybroc_5500_pricing.py
Exit code: 0 iff every check passes, 1 otherwise.

Rules checked (from the guidance):
  * A number is published as that price (0 = STD / no charge); 'C/F' / 'c/f' is
    published as call-for-price; 'n/a' and '-' are not published (not applicable).
  * Base price = size + setting (standard setting) or size + length (custom
    length) + pump material. Setting groups ('1-4', '5-9', ...) come from the base
    block's 'Price conversion' column; the price is constant within a group.
  * Shaft x sleeve (S:Z): the published shaft adder is column X; the sleeve part
    (column Y) equals the Shaft Sleeve adder (N:Q), so Sleeve + Shaft == column Z.
  * STD options are 0: No Sleeve; 316 SS + No Sleeve; External_Flush / Not
    Applicable; Not Included testing; Standard Offering mounting plate; Match
    Shaft Material wetted hardware.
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

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKBOOK_PATH = PROJECT_ROOT / "workbooks" / "Fybroc" / "Fybroc Configuration Rev0.4.xlsx"
EQUIVALENCES_PATH = PROJECT_ROOT / "config" / "runtime_profiles" / "fybroc_value_equivalences.json"
API_BASE_URL = "http://127.0.0.1:8080/api/v2/families/FYBROC"
CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;"
                     "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
SERIES = "5500"
PRICING_LAST_ROW = 52445          # '5500 Pricing' tailpipe block ends here
API_SIZES = ["1x1.5x6", "3x4x10", "6x8x13"]

# Simple blocks: name -> (component, size column, {field_code: column}, price column, last row,
#                         API label, selection field, STD values priced 0)
SIMPLE_BLOCKS = {
    "Shaft sleeve": ("SLEEVE", "O", {"SLEEVE": "P"}, "Q", 100, "Sleeve", "SLEEVE", ["No Sleeve"]),
    "Performance testing": ("PERFORMANCE_TESTING", "AV", {"PERFORMANCE_TESTING": "AW"}, "AX", 62,
                            "Performance Testing", "PERFORMANCE_TESTING", ["Not Included"]),
    "Vibration testing": ("VIBRATION_TESTING", "BA", {"VIBRATION_TESTING": "BB"}, "BC", 62,
                          "Vibration Testing", "VIBRATION_TESTING", ["Not Included"]),
    "Sound level testing": ("SOUND_LEVEL_TESTING", "BF", {"VIBRATION_TESTING": "BG"}, "BH", 62,
                            "Sound Level Testing", "SOUND_LEVEL_TESTING", ["Not Included"]),
    "Flange type": ("FLANGE_TYPE", "BK", {"FLANGE_TYPE": "BL"}, "BM", 62, "Flange Type", "FLANGE_TYPE", []),
    "Mounting plate": ("MOUNTING_PLATE", "BP", {"MOUNTING_PLATE_OPTION": "BQ"}, "BR", 43,
                       "Mounting Plate", "MOUNTING_PLATE_OPTION", ["Standard Offering"]),
}
# Multi-key blocks: name -> (component, size column, {field_code: column}, price column, last row)
MULTI_BLOCKS = {
    "Shaft x sleeve": ("SHAFT_MATERIAL", "T", {"SETTING_GROUP": "U", "SHAFT_MATERIAL": "V", "SLEEVE": "W"}, "X", 917),
    "Tailpipe": ("TAILPIPE", "AC", {"PUMP_MATERIAL": "AD", "TAILPIPE_WETTED_MATERIAL": "AE",
                                    "TAILPIPE_LENGTH": "AF"}, "AG", 52445),
    "Coupling": ("COUPLING", "AJ", {"F_MOTORHPRPM": "AK", "F_FRAME_SIZE": "AL", "F_COUPLING_OPTION": "AM"}, "AN", 2493),
    "Flush": ("FLUSH", "AP", {"FLUSH_MATERIAL": "AQ", "FLUSH": "AR"}, "AS", 119),
    "Wetted hardware": ("WETTED_HARDWARE", "BU", {"WETTED_HARDWARE": "BV", "SHAFT_WETTED_HARDWARE": "BW",
                                                  "WETTED_HARDWARE_SELECTION": "BX"}, "BY", 461),
}
BASE_COLUMNS = {"size": "G", "length": "H", "setting": "I", "material": "J", "group": "K", "price": "L"}
BASE_LAST_ROW = 12431

passed_count = [0]
failed_count = [0]
failures: list[str] = []


def check(condition: bool, message: str, show: bool = False) -> None:
    passed_count[0] += bool(condition)
    failed_count[0] += (not condition)
    if not condition:
        failures.append(message)
    if show or (not condition and len(failures) <= 25):
        print(f"  [{'PASS' if condition else 'FAIL'}] {message}")


def normalize_value(value) -> str:
    return " ".join(str(value if value is not None else "").strip().lower().replace("_", " ").split())


def parse_sheet_price(price):
    """Sheet price cell -> ('found', amount) / ('call_for_price', None), or None
    when the cell is not a price ('n/a', '-', blank)."""
    if isinstance(price, (int, float)):
        return ("found", float(price))
    if normalize_value(price) in ("c/f", "cf"):
        return ("call_for_price", None)
    return None


# ---------------------------------------------------------------- workbook
def read_workbook():
    temp_dir = Path(tempfile.mkdtemp(prefix="audit5500_"))
    temp_path = temp_dir / WORKBOOK_PATH.name
    shutil.copy2(WORKBOOK_PATH, temp_path)
    try:
        workbook = openpyxl.load_workbook(str(temp_path), read_only=True, data_only=True)
        pricing_grid = [row for row in workbook["5500 Pricing"].iter_rows(
            min_row=1, max_row=PRICING_LAST_ROW, max_col=77, values_only=True)]
        motor_sheet = workbook["5500 Motors"]
        motor_headers = list(next(motor_sheet.iter_rows(min_row=2, max_row=2, values_only=True)))
        motor_rows = [row for row in motor_sheet.iter_rows(min_row=3, max_row=150626, min_col=2,
                                                           max_col=13, values_only=True)]
        group_note = workbook["Setting Groups"]["E2"].value
        workbook.close()
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    return pricing_grid, motor_headers, motor_rows, group_note


def cell(row, letter):
    return row[column_index(letter) - 1]


def base_rows(grid):
    """[(row number, size, length, setting or None, material, group, price)]."""
    rows = []
    for row_number in range(6, BASE_LAST_ROW + 1):
        row = grid[row_number - 1]
        size = cell(row, BASE_COLUMNS["size"])
        if size is None:
            continue
        setting = cell(row, BASE_COLUMNS["setting"])
        rows.append((row_number, str(size).strip(), str(cell(row, BASE_COLUMNS["length"])).strip(),
                     None if setting in (None, "") else str(setting).strip(),
                     str(cell(row, BASE_COLUMNS["material"])).strip(),
                     str(cell(row, BASE_COLUMNS["group"])).strip(), cell(row, BASE_COLUMNS["price"])))
    return rows


def block_rows(grid, size_column, field_columns, price_column, last_row):
    """[(row number, {field_code: value} incl. SIZE, price)] for data rows 6..last."""
    rows = []
    for row_number in range(6, last_row + 1):
        row = grid[row_number - 1]
        size = cell(row, size_column)
        if size is None:
            continue
        values = {"SIZE": str(size).strip()}
        values.update({field: cell(row, column) for field, column in field_columns.items()})
        rows.append((row_number, values, cell(row, price_column)))
    return rows


# ---------------------------------------------------------------- database
def read_price_rules():
    """5500 rules of the current FYBROC version, indexed by component + field/value set."""
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()
    version_id, version_code = cursor.execute(
        """SELECT v.PriceBookVersionId, v.VersionCode FROM price.PriceBookVersion v
           JOIN price.PriceBook b ON b.PriceBookId=v.PriceBookId
           JOIN cfg.PumpFamily f ON f.PumpFamilyId=b.PumpFamilyId
           WHERE f.FamilyCode='FYBROC' AND v.IsCurrent=1""").fetchone()
    rules = {}
    for rule_id, component_code, status, amount, option_value in cursor.execute(
            """SELECT PriceRuleId, ComponentCode, PricingStatus, Amount, SourceOptionValue
               FROM price.PriceRule WHERE PriceBookVersionId=? AND SeriesCode=?""", version_id, SERIES):
        rules[rule_id] = {"component": component_code, "status": status,
                          "amount": None if amount is None else float(amount),
                          "option_value": option_value, "conditions": []}
    for rule_id, field_code, value in cursor.execute(
            """SELECT pc.PriceRuleId, pc.FieldCode, pc.ComparisonValue FROM price.PriceCondition pc
               JOIN price.PriceRule r ON r.PriceRuleId=pc.PriceRuleId
               WHERE r.PriceBookVersionId=? AND r.SeriesCode=?""", version_id, SERIES):
        rules[rule_id]["conditions"].append((field_code.upper(), normalize_value(value)))
    connection.close()
    rules_by_key = defaultdict(list)
    for rule in rules.values():
        rules_by_key[(rule["component"], frozenset(rule["conditions"]))].append(rule)
    return version_code, rules, rules_by_key


def rule_key(component_code, values_by_field):
    return (component_code, frozenset((field, normalize_value(value)) for field, value in values_by_field.items()))


def check_published(rules_by_key, component_code, values_by_field, price, where):
    expected = parse_sheet_price(price)
    published = rules_by_key.get(rule_key(component_code, values_by_field), [])
    if expected is None:
        check(not published, f"{where}: '{price}' is not a price -> not published (got {len(published)})")
        return
    if len(published) != 1:
        check(False, f"{where}: expected 1 published rule, found {len(published)}")
        return
    rule = published[0]
    status, amount = expected
    if status == "found":
        check(rule["status"] == "found" and rule["amount"] is not None and abs(rule["amount"] - amount) < 0.005,
              f"{where}: sheet={price!r} db=({rule['status']}, {rule['amount']})")
    else:
        check(rule["status"] == "call_for_price", f"{where}: sheet={price!r} db={rule['status']}")


# ---------------------------------------------------------------- Part A
def audit_publication(grid, motor_headers, motor_rows, group_note, version_code, rules, rules_by_key):
    print(f"\n--- Part A: 5500 publication vs sheet (current version {version_code}) ---")
    check(bool(group_note) and "setting group" in str(group_note).lower(),
          f"'Setting Groups'!E2 states the price rule: {str(group_note)[:80]}...", show=True)

    base = base_rows(grid)
    failures_before = failed_count[0]
    group_by_setting, group_by_length = {}, {}
    for row_number, size, length, setting, material, group, price in base:
        check_published(rules_by_key, "BASE_PUMP", {"SIZE": size, "PUMP_MATERIAL": material, "LENGTH": length},
                        price, f"base row {row_number} (length {length})")
        if setting is not None:
            check_published(rules_by_key, "BASE_PUMP", {"SIZE": size, "PUMP_MATERIAL": material, "SETTING": setting},
                            price, f"base row {row_number} (setting {setting})")
            group_by_setting.setdefault((size, setting), set()).add(group)
        group_by_length.setdefault((size, length), set()).add(group)
    check(failed_count[0] == failures_before,
          f"Base price: {len(base)} rows checked by length, {sum(1 for r in base if r[3])} by setting", show=True)

    price_by_group = defaultdict(set)
    for _row, size, _length, _setting, material, group, price in base:
        if isinstance(price, (int, float)):
            price_by_group[(size, material, group)].add(price)
    check(all(len(prices) == 1 for prices in price_by_group.values()),
          f"Base price is constant within each setting group ({len(price_by_group)} size/material/groups)", show=True)

    failures_before = failed_count[0]
    for mapping, field in ((group_by_setting, "SETTING"), (group_by_length, "LENGTH")):
        for (size, key_value), groups in mapping.items():
            check(len(groups) == 1, f"setting group of {size} {field} {key_value} is unique ({groups})")
            published = rules_by_key.get(rule_key("SETTING_GROUP", {"SIZE": size, field: key_value}), [])
            check(len(published) == 1 and published[0]["option_value"] == next(iter(groups)),
                  f"SETTING_GROUP {size} {field} {key_value} -> {groups} (db {[r['option_value'] for r in published]})")
    check(failed_count[0] == failures_before,
          f"Setting groups: {len(group_by_setting)} size/settings + {len(group_by_length)} size/lengths published",
          show=True)

    sizes_and_settings = {(str(cell(row, "B")).strip(), str(cell(row, "C")).strip())
                          for row in grid[5:366] if cell(row, "B")}
    missing = sorted(key for key in sizes_and_settings if key not in group_by_setting)
    check(not missing, f"every size/setting in B:C ({len(sizes_and_settings)}) has a base price row"
          f"{'' if not missing else ' - missing ' + str(missing[:5])}", show=True)

    for name, (component_code, size_column, field_columns, price_column, last_row, *_rest) in SIMPLE_BLOCKS.items():
        rows = block_rows(grid, size_column, field_columns, price_column, last_row)
        failures_before = failed_count[0]
        for row_number, values, price in rows:
            check_published(rules_by_key, component_code, values, price, f"{name} row {row_number}")
        check(failed_count[0] == failures_before, f"{name}: {len(rows)} sheet rows checked", show=True)
        standard_values = SIMPLE_BLOCKS[name][7]
        option_field = next(iter(field_columns))
        for standard in standard_values:
            prices = [price for _r, values, price in rows if normalize_value(values[option_field]) == normalize_value(standard)]
            check(bool(prices) and all(p == 0 for p in prices), f"{name}: STD '{standard}' = 0 for all {len(prices)} sizes",
                  show=True)

    for name, (component_code, size_column, field_columns, price_column, last_row) in MULTI_BLOCKS.items():
        rows = block_rows(grid, size_column, field_columns, price_column, last_row)
        failures_before = failed_count[0]
        for row_number, values, price in rows:
            check_published(rules_by_key, component_code, values, price, f"{name} row {row_number}")
        check(failed_count[0] == failures_before, f"{name}: {len(rows)} sheet rows checked", show=True)

    shaft_rows = block_rows(grid, "T", {"SHAFT_MATERIAL": "V", "SLEEVE": "W", "SETTING_GROUP": "U"}, "X", 917)
    sleeve_price = {(values["SIZE"], normalize_value(values["SLEEVE"])): price
                    for _r, values, price in block_rows(grid, "O", {"SLEEVE": "P"}, "Q", 100)}
    consistent = 0
    for row_number, values, _price in shaft_rows:
        row = grid[row_number - 1]
        shaft, sleeve, total = cell(row, "X"), cell(row, "Y"), cell(row, "Z")
        if all(isinstance(v, (int, float)) for v in (shaft, sleeve, total)):
            consistent += 1
            check(abs(total - (shaft + sleeve)) < 0.005, f"shaft x sleeve row {row_number}: Z == X + Y")
            check(abs(sleeve_price.get((values["SIZE"], normalize_value(values["SLEEVE"])), -1) - sleeve) < 0.005,
                  f"shaft x sleeve row {row_number}: sleeve part Y equals the Shaft Sleeve adder (N:Q)")
    check(consistent > 0, f"Shaft x sleeve: Sleeve (N:Q) + Shaft (X) == Z for {consistent} priced rows", show=True)
    std_shaft = [values for _r, values, price in shaft_rows
                 if normalize_value(values["SHAFT_MATERIAL"]) == "316 ss" and normalize_value(values["SLEEVE"]) == "no sleeve"]
    check(bool(std_shaft) and all(cell(grid[r - 1], "Z") == 0 for r, values, _p in shaft_rows
                                  if values in std_shaft),
          f"Shaft x sleeve: STD 316 SS + No Sleeve = 0 for all {len(std_shaft)} size/groups", show=True)
    for name, field, standard in (("Flush", "FLUSH", "External_Flush"), ("Wetted hardware", "WETTED_HARDWARE",
                                                                         "Match Shaft Material")):
        component_code, size_column, field_columns, price_column, last_row = MULTI_BLOCKS[name]
        prices = [price for _r, values, price in block_rows(grid, size_column, field_columns, price_column, last_row)
                  if normalize_value(values[field]) == normalize_value(standard)]
        check(bool(prices) and all(p == 0 for p in prices), f"{name}: STD '{standard}' = 0 for all {len(prices)} rows",
              show=True)

    check(not any("cpq" in normalize_value(header) for header in motor_headers if header),
          "5500 Motors has no CPQ Conversion column", show=True)
    motor_fields = ["MOTOR_ENCLOSURE", "MOTOR_EFFICIENCY", "MOTOR_VOLTAGE", "MOTOR_HERTZ", "MOTOR_HP",
                    "MOTOR_RPM", "FRAME_SIZE", "MOTOR_MFG", "SHAFT_GROUNDING", "PAINT_UPGRADE"]
    failures_before = failed_count[0]
    priced_motors = 0
    for row_number, row in enumerate(motor_rows, start=3):
        if isinstance(row[-1], (int, float)):
            priced_motors += 1
            check_published(rules_by_key, "MOTOR", dict(zip(motor_fields, row[:10])), row[-1], f"5500 Motors row {row_number}")
    published_motors = sum(1 for rule in rules.values() if rule["component"] == "MOTOR")
    check(failed_count[0] == failures_before and published_motors == priced_motors,
          f"5500 Motors: {priced_motors} priced rows published ({published_motors} rules); "
          f"C/F motors resolve to C/F at runtime", show=True)
    return base


# ---------------------------------------------------------------- Part B
def post_json(path, body):
    request = urllib.request.Request(API_BASE_URL + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read())


def evaluate(selections):
    return post_json("/configurations/evaluate", {"series": SERIES, "selections": selections})


def resolve(selections):
    return post_json("/configured-products/resolve", {"series": SERIES, "selections": selections})


def walk(forced):
    selections, options_by_field = {}, {}
    for _ in range(200):
        evaluation = evaluate(selections)
        current_field = evaluation.get("current_field")
        if current_field is None:
            break
        offered = evaluation["allowable_options"].get(current_field, [])
        standard = evaluation.get("standard_defaults", {}).get(current_field)
        options_by_field[current_field] = offered
        pick = (forced.get(current_field) if forced.get(current_field) in offered
                else (standard if standard in offered else (offered[0] if offered else None)))
        if pick is None:
            break
        selections[current_field] = pick
    return selections, options_by_field


def read_equivalences():
    data = json.loads(EQUIVALENCES_PATH.read_text(encoding="utf-8"))
    members_by_field = defaultdict(lambda: defaultdict(set))
    for section in ("fields", "pricing_only_fields"):
        for field, config in (data.get(section) or {}).items():
            for group in config.get("equivalence_groups", []):
                members = {normalize_value(str(v).rstrip("*")) for v in group["values"]}
                for member in members:
                    members_by_field[field][member] |= members
    return members_by_field


def component_line(response, label):
    return next((line for line in response.get("component_pricing", []) if line["component"] == label), None)


def expect_line(response, label, expected, where):
    line = component_line(response, label)
    if line is None:
        check(False, f"{where}: no '{label}' line")
        return
    if expected is None or expected[0] == "call_for_price":
        check(line["status"] == "C/F" and line["amount"] is None, f"{where}: want C/F, got {line['status']} {line['amount']}")
    else:
        check(line["status"] == "found" and line["amount"] is not None and abs(line["amount"] - expected[1]) < 0.005,
              f"{where}: sheet={expected[1]} api={line['status']} {line['amount']}")


def sheet_price(rows, equivalences, wanted):
    """First sheet row whose values match `wanted` {field: selected value}."""
    for _r, values, price in rows:
        if all(matches(equivalences, field, selected, values.get(field)) for field, selected in wanted.items()):
            return parse_sheet_price(price)
    return None


def matches(equivalences, field, selected, sheet_value):
    selected_text, sheet_text = normalize_value(selected), normalize_value(sheet_value)
    alias = {"F_COUPLING_OPTION": "COUPLING_OPTION"}.get(field, field)
    return selected_text == sheet_text or sheet_text in equivalences[alias].get(selected_text, set())


def audit_display(grid, base):
    print("\n--- Part B: resolve API display vs sheet (5500) ---")
    equivalences = read_equivalences()
    group_by_setting = {(size, setting): group for _r, size, _l, setting, _m, group, _p in base if setting}
    base_price = {}
    for _r, size, length, setting, material, _g, price in base:
        base_price[(size, normalize_value(material), "LENGTH", length)] = parse_sheet_price(price)
        if setting:
            base_price[(size, normalize_value(material), "SETTING", setting)] = parse_sheet_price(price)
    blocks = {name: block_rows(grid, spec[1], spec[2], spec[3], spec[4]) for name, spec in MULTI_BLOCKS.items()}
    simple = {name: block_rows(grid, spec[1], spec[2], spec[3], spec[4]) for name, spec in SIMPLE_BLOCKS.items()}
    forced = {"COUPLING_OPTION": "coupling included", "MOTOR_OPTION": "supplied by fybroc",
              "TAILPIPE_OPTION": "supplied by fybroc"}
    for size in API_SIZES:
        selections, options = walk({**forced, "ALT_SIZE": size})
        if normalize_value(selections.get("ALT_SIZE")) != normalize_value(size):
            check(False, f"walk did not honor size {size}")
            continue
        failures_before, passes_before = failed_count[0], passed_count[0]
        standard = resolve(selections)
        check(abs(sum(p["amount"] for p in standard.get("pricing", [])) - float(standard.get("total_price") or 0)) < 0.005,
              f"{size}: total == sum of priced lines")
        material = normalize_value(selections["PUMP_MATERIAL"])
        for setting in options.get("SETTING", []):
            response = resolve({**selections, "SETTING": setting, "SETTING/LENGTH": "standard setting"})
            expect_line(response, "Base Pump", base_price.get((size, material, "SETTING", setting)),
                        f"{size} base setting {setting}")
            group = group_by_setting.get((size, setting))
            for shaft in ("316 ss", "carp-20", "hastelloy c", "titanium"):
                for sleeve in ("no sleeve", "316ss"):
                    if setting not in ("1", "6", "12", "17"):
                        continue
                    response = resolve({**selections, "SETTING": setting, "SETTING/LENGTH": "standard setting",
                                        "SHAFT_MATERIAL": shaft, "SLEEVE": sleeve})
                    expected = sheet_price(blocks["Shaft x sleeve"], equivalences,
                                           {"SIZE": size, "SETTING_GROUP": group, "SHAFT_MATERIAL": shaft, "SLEEVE": sleeve})
                    expect_line(response, "Shaft Material", expected, f"{size} setting {setting} shaft {shaft}/{sleeve}")
                    expect_line(response, "Sleeve", sheet_price(simple["Shaft sleeve"], equivalences,
                                                                {"SIZE": size, "SLEEVE": sleeve}),
                                f"{size} sleeve {sleeve}")
        custom = {k: v for k, v in selections.items() if k != "SETTING"}
        for length in options.get("LENGTH", [])[::7]:
            response = resolve({**custom, "SETTING/LENGTH": "custom length", "LENGTH": length})
            expect_line(response, "Base Pump", base_price.get((size, material, "LENGTH", length)),
                        f"{size} base custom length {length}")
        for tailpipe_length in options.get("TAILPIPE_LENGTH", [])[::5]:
            response = resolve({**selections, "TAILPIPE_LENGTH": tailpipe_length})
            expected = sheet_price(blocks["Tailpipe"], equivalences,
                                   {"SIZE": size, "PUMP_MATERIAL": selections["PUMP_MATERIAL"],
                                    "TAILPIPE_WETTED_MATERIAL": selections["SHAFT_MATERIAL"],
                                    "TAILPIPE_LENGTH": tailpipe_length})
            expect_line(response, "Tailpipe", expected, f"{size} tailpipe {tailpipe_length}")
        hp_rpm = f"{selections.get('MOTOR_HP')}-{selections.get('MOTOR_RPM')}"
        for coupling in options.get("COUPLING_OPTION", []):
            response = resolve({**selections, "COUPLING_OPTION": coupling})
            expected = (("found", 0.0) if normalize_value(coupling) == "no coupling" else
                        sheet_price(blocks["Coupling"], equivalences,
                                    {"SIZE": size, "F_MOTORHPRPM": hp_rpm, "F_FRAME_SIZE": selections.get("FRAME_SIZE"),
                                     "F_COUPLING_OPTION": coupling}))
            expect_line(response, "Coupling", expected, f"{size} coupling {coupling}")
        for flush in options.get("FLUSH", []):
            context = {k: v for k, v in selections.items() if k not in ("FLUSH", "FLUSH_MATERIAL")} | {"FLUSH": flush}
            for flush_material in (evaluate(context).get("allowable_options", {}).get("FLUSH_MATERIAL")
                                   or [selections.get("FLUSH_MATERIAL")]):
                response = resolve({**selections, "FLUSH": flush, "FLUSH_MATERIAL": flush_material})
                expect_line(response, "Flush", sheet_price(blocks["Flush"], equivalences,
                                                           {"SIZE": size, "FLUSH_MATERIAL": flush_material, "FLUSH": flush}),
                            f"{size} flush {flush_material}/{flush}")
        for name, spec in SIMPLE_BLOCKS.items():
            label, field = spec[5], spec[6]
            if name == "Shaft sleeve" or field not in selections:
                continue
            sheet_field = next(iter(spec[2]))
            for option in options.get(field, [selections[field]]):
                response = resolve({**selections, field: option})
                expect_line(response, label, sheet_price(simple[name], equivalences, {"SIZE": size, sheet_field: option}),
                            f"{size} {label} {option}")
        response = resolve(selections)
        expect_line(response, "Wetted Hardware",
                    sheet_price(blocks["Wetted hardware"], equivalences,
                                {"SIZE": size, "WETTED_HARDWARE": selections["WETTED_HARDWARE"],
                                 "SHAFT_WETTED_HARDWARE": selections["SHAFT_MATERIAL"],
                                 "WETTED_HARDWARE_SELECTION": selections.get("WETTED_HARDWARE_SELECTION",
                                                                             selections["SHAFT_MATERIAL"])}),
                    f"{size} wetted hardware {selections['WETTED_HARDWARE']}")
        print(f"  [{'PASS' if failed_count[0] == failures_before else 'FAIL'}] {size}: "
              f"{passed_count[0] - passes_before + failed_count[0] - failures_before} display checks "
              f"({failed_count[0] - failures_before} failed)")


def main() -> int:
    print("=" * 92)
    print("FYBROC 5500 PRICING vs REV0.4 (5500 Pricing / 5500 Motors / Setting Groups)")
    print("=" * 92)
    grid, motor_headers, motor_rows, group_note = read_workbook()
    version_code, rules, rules_by_key = read_price_rules()
    base = audit_publication(grid, motor_headers, motor_rows, group_note, version_code, rules, rules_by_key)
    is_api_up = False
    for _ in range(40):
        try:
            evaluate({})
            is_api_up = True
            break
        except Exception:
            time.sleep(1)
    if is_api_up:
        audit_display(grid, base)
    else:
        check(False, "API not reachable on 127.0.0.1:8080 (Part B not run)")
    print(f"\n=== RESULT: {passed_count[0]} passed, {failed_count[0]} failed ===")
    for message in failures[:40]:
        print("  FAIL:", message)
    return 0 if failed_count[0] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
