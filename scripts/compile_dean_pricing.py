"""Purpose: compile Dean pricing from the Dean Pricing Matrix into a candidates
JSON for the pricing publisher, following the engineering pricing guidance
(config/pricing_profiles/dean_std_options.json).
Source / inputs: workbooks/Dean/Dean Pricing Matrix.xlsx sheets 'Std Options'
  (rows 5-495: G series, H size, I pump material, J list price, K:FG option groups),
  'COUPLINGS' (C:F), 'Base Plates' (B:G), 'Shaft Configuration' (A:I);
  config/pricing_profiles/dean_std_options.json.
Outputs / side effects: writes exports/dean_pricing_matrix.json
  {"issue_count": 0, "candidates": [...]}; prints counts per component and any
  conflicting duplicate keys. No database access.
Run: uv run python scripts/compile_dean_pricing.py
  then: uv run python scripts/publish_dean_pricing.py --version-code DEAN-MATRIX-<date>-V<n> --effective-from YYYY-MM-DD
Exit code: 0 on completion.

Pricing model (guidance):
  total = list price (BASE_PUMP)
        + every selected option's price (OPTION_ADDER; STD 'X' = $0; C/F = engineer)
        - a priced 'None' option (OPTION_CREDIT: removes the item, list - None)
        + coupling + baseplate + shaft configuration (+ motor, seal: other workbooks)
Published cell meanings: number -> found; 'X'/'x'/'STD' -> found $0 (STD, included
in the list price); 'C/F' -> call_for_price; blank -> not applicable (not published).
Custom options (profile) are not published: the configurator's custom value is C/F.
"""
from __future__ import annotations

import json
from pathlib import Path

import openpyxl
from openpyxl.utils import get_column_letter

WORKBOOK_PATH = Path("workbooks/Dean/Dean Pricing Matrix.xlsx")
WORKBOOK_FILE_NAME = "Dean Pricing Matrix.xlsx"
PROFILE_PATH = Path("config/pricing_profiles/dean_std_options.json")
OUTPUT_PATH = Path("exports/dean_pricing_matrix.json")
CURRENCY = "USD"
FAMILY = "DEAN"

STD_OPTIONS_GROUP_ROW = 3          # field group label (first column of the group)
STD_OPTIONS_OPTION_ROW = 4         # option header per column
STD_OPTIONS_FIRST_ROW = 5
STD_OPTIONS_LAST_ROW = 495
STD_OPTIONS_FIRST_OPTION_COLUMN = 11   # K
SERIES_COLUMN, SIZE_COLUMN, MATERIAL_COLUMN, LIST_PRICE_COLUMN = 7, 8, 9, 10   # G H I J

STD_MARKERS = {"x", "xx", "std"}
CALL_FOR_PRICE_MARKERS = {"c/f", "cf"}

# Baseplate type: Matrix -> configurator BASEPLATE_TYPE (engineering: Economy == Formed).
BASEPLATE_TYPE_NORMALIZE = {"economy": "Formed", "formed": "Formed", "ansi": "ANSI", "api": "API",
                            "support base": "Support Base"}

# Matrix pump-material abbreviations -> configurator PUMP_MATERIAL values.
MATERIAL_NORMALIZE = {
    "(20) c.i.": "(20) Cast Iron",
    "(22) d,i.": "(22) Ductile Iron",
    "(22) d.i.": "(22) Ductile Iron",
    "(40) c.s.": "(40) Cast Steel",
    "(41) 11-13 (cr)": "(41) Cast Steel (420 SS Trim)",
    "(41) c.s. (420 ss trim)": "(41) Cast Steel (420 SS Trim)",
    "(50) 316 s.s.": "(50) 316 S/S",
    "(50) 316 s/s": "(50) 316 S/S",
    "(55) cd4mcu": "(55) CD4MCu",
    "(60) alloy 20": "(60) Alloy 20",
    "(63) hastelloy c": "(63) Hastelloy C",
    "custom": "Custom",
}


def clean_text(value) -> str:
    return "" if value is None else str(value).strip()


def normalize_material(raw_value) -> str:
    return MATERIAL_NORMALIZE.get(clean_text(raw_value).lower(), clean_text(raw_value))


def normalize_size(raw_value) -> str:
    """'0.75 x 0.75' -> '0.75x0.75' (configurator size form)."""
    return clean_text(raw_value).replace(" ", "")


def classify_cell(raw_value):
    """Matrix cell -> (status, amount) or None when not applicable / not a price."""
    if isinstance(raw_value, (int, float)):
        return "found", float(raw_value)
    text = clean_text(raw_value).lower()
    if text in STD_MARKERS:
        return "found", 0.0
    if text in CALL_FOR_PRICE_MARKERS:
        return "call_for_price", None
    try:
        return "found", float(text.replace(",", "").replace("$", ""))
    except ValueError:
        return None


def build_condition(sequence_number, field_code, value):
    return {"sequence_no": sequence_number, "field_code": field_code.upper(),
            "comparison_operator": "EQ", "comparison_value": str(value)}


def build_candidate(component_code, series, conditions, status, amount, *, worksheet, cell_reference,
                    raw_value, size=None, option_field=None, option_value=None):
    return {
        "family_code": FAMILY, "currency_code": CURRENCY, "workbook_name": WORKBOOK_FILE_NAME,
        "worksheet_name": worksheet, "table_name": worksheet, "source_cell": cell_reference,
        "component_code": component_code, "series_code": series, "source_series_code": series,
        "size_value": size, "source_size_value": size,
        "option_field_code": option_field, "option_value": option_value, "source_option_value": option_value,
        "conditions": conditions, "amount": amount, "pricing_status": status,
        "source_price_value": clean_text(raw_value),
    }


def read_sheet(workbook, name):
    return [list(row) for row in workbook[name].iter_rows(values_only=True)]


def cell_at(grid, row_number, column_number):
    if not 0 < row_number <= len(grid):
        return None
    row = grid[row_number - 1]
    return row[column_number - 1] if 0 < column_number <= len(row) else None


def std_options_columns(grid, profile):
    """[(column, field_code, configurator value, is_credit)] for priced option columns."""
    code_by_group = profile["std_options_fields"]
    aliases = profile["value_aliases"]
    custom_options = profile["custom_options"]
    credit_options = set(profile["credit_options"])
    columns, current_group = [], None
    for column_number in range(STD_OPTIONS_FIRST_OPTION_COLUMN, len(grid[STD_OPTIONS_OPTION_ROW - 1]) + 1):
        group_label = clean_text(cell_at(grid, STD_OPTIONS_GROUP_ROW, column_number))
        if group_label:
            current_group = group_label
        option_header = clean_text(cell_at(grid, STD_OPTIONS_OPTION_ROW, column_number))
        if not current_group or not option_header or current_group in profile["excluded_groups"]:
            continue
        field_code = code_by_group.get(current_group)
        if field_code is None:
            raise SystemExit(f"Std Options group {current_group!r} has no field code in {PROFILE_PATH}")
        if option_header in custom_options["*"] or option_header in custom_options.get(field_code, []):
            continue
        value = aliases.get(field_code, {}).get(option_header, option_header)
        columns.append((column_number, field_code, value, option_header in credit_options))
    return columns


def compile_std_options(grid, profile, stats):
    candidates = []
    option_columns = std_options_columns(grid, profile)
    for row_number in range(STD_OPTIONS_FIRST_ROW, STD_OPTIONS_LAST_ROW + 1):
        series = clean_text(cell_at(grid, row_number, SERIES_COLUMN))
        size = normalize_size(cell_at(grid, row_number, SIZE_COLUMN))
        material = normalize_material(cell_at(grid, row_number, MATERIAL_COLUMN))
        if not series or not size or not material:
            continue
        list_price = cell_at(grid, row_number, LIST_PRICE_COLUMN)
        if isinstance(list_price, (int, float)):
            candidates.append(build_candidate(
                "BASE_PUMP", series,
                [build_condition(1, "SIZE", size), build_condition(2, "PUMP_MATERIAL", material)],
                "found", float(list_price), worksheet="Std Options", cell_reference=f"J{row_number}",
                raw_value=list_price, size=size, option_field="PUMP_MATERIAL", option_value=material))
            stats["BASE_PUMP"] += 1
        for column_number, field_code, value, is_credit in option_columns:
            raw_value = cell_at(grid, row_number, column_number)
            classified = classify_cell(raw_value)
            if classified is None:
                continue
            status, amount = classified
            component_code = "OPTION_CREDIT" if (is_credit and amount) else "OPTION_ADDER"
            candidates.append(build_candidate(
                component_code, series,
                [build_condition(1, "SIZE", size), build_condition(2, "PUMP_MATERIAL", material),
                 build_condition(3, field_code, value)],
                status, None if amount is None else abs(amount), worksheet="Std Options",
                cell_reference=f"{get_column_letter(column_number)}{row_number}", raw_value=raw_value,
                size=size, option_field=field_code, option_value=value))
            stats[component_code] += 1
    return candidates


def compile_couplings(grid, stats):
    candidates = []
    for row_number in range(5, len(grid) + 1):
        series = clean_text(cell_at(grid, row_number, 3))
        frame_size = clean_text(cell_at(grid, row_number, 4))
        coupling_type = clean_text(cell_at(grid, row_number, 5))
        raw_value = cell_at(grid, row_number, 6)
        classified = classify_cell(raw_value)
        if not series or classified is None:
            continue
        status, amount = classified
        candidates.append(build_candidate(
            "COUPLING", series,
            [build_condition(1, "FRAME_SIZE", frame_size), build_condition(2, "COUPLING_TYPE", coupling_type)],
            status, amount, worksheet="COUPLINGS", cell_reference=f"F{row_number}", raw_value=raw_value,
            option_field="COUPLING_TYPE", option_value=coupling_type))
        stats["COUPLING"] += 1
    return candidates


def drip_pan_from_material(material_name: str) -> str:
    """Baseplate material '... w/ SS Drip Pan' -> Stainless, otherwise NONE (the
    configurator's DRIP_PAN values)."""
    return "Stainless" if "w/ ss drip pan" in clean_text(material_name).lower() else "NONE"


def compile_baseplates(grid, stats):
    candidates = []
    for row_number in range(4, len(grid) + 1):
        series = clean_text(cell_at(grid, row_number, 2))
        frame_size = clean_text(cell_at(grid, row_number, 4))
        baseplate_type_raw = clean_text(cell_at(grid, row_number, 5))
        material = clean_text(cell_at(grid, row_number, 6))
        raw_value = cell_at(grid, row_number, 7)
        classified = classify_cell(raw_value)
        if not series or classified is None:
            continue
        status, amount = classified
        baseplate_type = BASEPLATE_TYPE_NORMALIZE.get(baseplate_type_raw.lower(), baseplate_type_raw)
        candidates.append(build_candidate(
            "BASEPLATE", series,
            [build_condition(1, "BASEPLATE_TYPE", baseplate_type), build_condition(2, "FRAME_SIZE", frame_size or "-"),
             build_condition(3, "DRIP_PAN", drip_pan_from_material(material))],
            status, amount, worksheet="Base Plates", cell_reference=f"G{row_number}", raw_value=raw_value,
            option_field="BASEPLATE_TYPE", option_value=f"{baseplate_type} / {material}"))
        stats["BASEPLATE"] += 1
    return candidates


def compile_shaft_configuration(grid, profile, stats):
    candidates = []
    aliases = profile["value_aliases"].get("SHAFT_CONFIGURATION", {})
    custom = set(profile["custom_options"]["*"])
    configuration_by_column = {column: clean_text(cell_at(grid, 4, column)) for column in range(4, 10)}
    for row_number in range(5, len(grid) + 1):
        series = clean_text(cell_at(grid, row_number, 1))
        material = normalize_material(cell_at(grid, row_number, 2))
        shaft_material = clean_text(cell_at(grid, row_number, 3))
        if not series:
            continue
        for column_number, configuration in configuration_by_column.items():
            if configuration in custom:
                continue
            raw_value = cell_at(grid, row_number, column_number)
            classified = classify_cell(raw_value)
            if classified is None:
                continue
            status, amount = classified
            value = aliases.get(configuration, configuration)
            candidates.append(build_candidate(
                "SHAFT_CONFIG", series,
                [build_condition(1, "PUMP_MATERIAL", material), build_condition(2, "SHAFT_MATERIAL", shaft_material),
                 build_condition(3, "SHAFT_CONFIGURATION", value)],
                status, amount, worksheet="Shaft Configuration",
                cell_reference=f"{get_column_letter(column_number)}{row_number}", raw_value=raw_value,
                option_field="SHAFT_CONFIGURATION", option_value=value))
            stats["SHAFT_CONFIG"] += 1
    return candidates


def deduplicate(candidates):
    """Keep the first candidate per publisher key; report keys whose duplicates disagree."""
    first_by_key, conflicts = {}, []
    for candidate in candidates:
        key = (candidate["component_code"], candidate["series_code"],
               tuple((c["field_code"], str(c["comparison_value"]).lower()) for c in candidate["conditions"]))
        if key in first_by_key:
            kept = first_by_key[key]
            if (kept["pricing_status"], kept["amount"]) != (candidate["pricing_status"], candidate["amount"]):
                conflicts.append((key, kept["source_cell"], kept["amount"], candidate["source_cell"], candidate["amount"]))
            continue
        first_by_key[key] = candidate
    return list(first_by_key.values()), conflicts


def main() -> int:
    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    workbook = openpyxl.load_workbook(WORKBOOK_PATH, data_only=True, read_only=True)
    stats = {"BASE_PUMP": 0, "OPTION_ADDER": 0, "OPTION_CREDIT": 0, "COUPLING": 0, "BASEPLATE": 0, "SHAFT_CONFIG": 0}
    candidates = (compile_std_options(read_sheet(workbook, "Std Options"), profile, stats)
                  + compile_couplings(read_sheet(workbook, "COUPLINGS"), stats)
                  + compile_baseplates(read_sheet(workbook, "Base Plates"), stats)
                  + compile_shaft_configuration(read_sheet(workbook, "Shaft Configuration"), profile, stats))
    workbook.close()
    unique, conflicts = deduplicate(candidates)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps({"issue_count": 0, "source_workbook": WORKBOOK_FILE_NAME,
                                       "family_code": FAMILY, "candidates": unique}, indent=1), encoding="utf-8")
    print(f"Dean pricing candidates written: {OUTPUT_PATH}")
    print(f"  total candidates: {len(unique)}  (duplicates removed {len(candidates) - len(unique)})")
    for component_code, count in stats.items():
        print(f"    {component_code}: {count}")
    print(f"  conflicting duplicates (first kept): {len(conflicts)}")
    for conflict in conflicts[:20]:
        print("    ", conflict)
    print(f"  distinct Dean series in pricing: {len({c['series_code'] for c in unique})}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
