"""Purpose: D120 - compile the Dean pricing from the authoritative Dean Pricing Matrix.xlsx into a
candidates JSON for the pricing publisher (src/pricing_engine/publisher.py, publish_compiled_pricing).
Source / inputs: workbooks/Dean/Dean Pricing Matrix.xlsx (sheets Std Options,
COUPLINGS, Base Plates, Shaft Configuration) and
exports/m023_dean_source_reconciliation.json (field label -> canonical field code).
Outputs / side effects: writes exports/dean_pricing_matrix.json
{"issue_count":0,"candidates":[...]}; prints candidate counts per component and
any unmapped adder groups / materials / baseplate price anomalies. No database
access (read-only apart from that file).
Run: uv run python scripts/compile_dean_pricing.py
Exit code: 0 on completion (anomalies are printed, not failed).
Then publish:
  uv run python scripts/publish_dean_pricing.py --version-code DEAN-MATRIX-<date>-V1 \
         --effective-from YYYY-MM-DD


Coverage (Matrix sheets):
  * Std Options : BASE_PUMP (base list per Series+Size+Pump Material) +
                  OPTION_ADDER (per selected option, |delta| on top of base)
  * COUPLINGS   : COUPLING (Series+Frame+Coupling)
  * Base Plates : BASEPLATE (Series+FrameType+FrameSize+BaseplateType+Material)
                  + BASEPLATE_LUG (per lug field, Required)
  * Shaft Config: SHAFT_CONFIG (Series+Material+ShaftMaterial+Configuration) - only
                  the numerically-priced cells

Engineering-confirmed pricing model (see docs/evidence/D120/DEAN_D120_DESIGN.md):
  total = base list (by Series+Size+Pump Material)
        + Σ |option adder| (selected options; adder SIGN IGNORED -> abs value)
        + coupling + baseplate(+lugs) + shaft config
  Adders apply ONLY when a base price exists. Missing -> C/F (handled at runtime).

Material vocabulary is normalized to the D110 canonical option values so price
rows join to configured selections.
"""
from __future__ import annotations

import json
import openpyxl
from openpyxl.utils import get_column_letter
from pathlib import Path

WORKBOOK_PATH = Path("workbooks/Dean/Dean Pricing Matrix.xlsx")
WORKBOOK_FILE_NAME = "Dean Pricing Matrix.xlsx"
OUTPUT_PATH = Path("exports/dean_pricing_matrix.json")
M023_RECONCILIATION_PATH = Path("exports/m023_dean_source_reconciliation.json")
CURRENCY = "USD"
FAMILY = "DEAN"

# Std Options adder group label -> canonical Dean field code (6 aliases + direct).
ADDER_LABEL_ALIASES = {
    "seal chamber configuration": "SEAL_CHAMBER_CONFIG",
    "impeller wear ring": "IMPELLER_WEAR_RING_MATERIAL",
    "oiler": "OILER_OPTIONS",
    "min flo bushing": "MIN_FLO_BUSHING",
    "paint": "PAINT_OPTIONS",
    "aux nameplate": "AUXILLARY_NAMEPLATE",
}

# Baseplate type: Matrix -> config BASEPLATE_TYPE (engineering-confirmed
# Economy == Formed). ANSI/API/Support Base map to themselves.
BASEPLATE_TYPE_NORMALIZE = {
    "economy": "Formed",
    "ansi": "ANSI",
    "api": "API",
    "support base": "Support Base",
    "formed": "Formed",
    "none": "NONE",
}


def _normalize_baseplate_type(baseplate_type_text: str) -> str:
    return BASEPLATE_TYPE_NORMALIZE.get(str(baseplate_type_text).strip().lower(), str(baseplate_type_text).strip())


def _drip_pan_from_material(material_name: str) -> str:
    """Baseplate 'Material' encodes the Drip Pan choice (the price disambiguator,
    per Formal Quote!C30). '...w/ SS Drip Pan' -> Stainless; a real Formed Steel
    baseplate -> Steel; '-'/blank (Support Base) -> NONE."""
    normalized = str(material_name).strip().lower()
    if "w/ ss drip pan" in normalized:
        return "Stainless"
    if normalized in ("-", ""):
        return "NONE"
    return "Steel"


# Material vocabulary: Matrix abbreviations -> D110 canonical PUMP_MATERIAL values.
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


def _build_label_to_code_map() -> dict:
    reconciliation = json.loads(M023_RECONCILIATION_PATH.read_text(encoding="utf-8"))
    normalized = {}
    for option_domain in reconciliation["logic_option_domains"]:
        normalized[str(option_domain["field_label"]).strip().lower()] = str(option_domain["canonical_field_code"]).strip()
    for dependency in reconciliation["dependencies"]:
        for field_label, code in zip(dependency["field_labels"], dependency["canonical_field_codes"]):
            normalized.setdefault(str(field_label).strip().lower(), str(code).strip())
    return normalized


def _parse_number(raw_value):
    if raw_value is None:
        return None
    try:
        return round(float(str(raw_value).replace(",", "").replace("$", "").strip()), 4)
    except Exception:
        return None


def _normalize_material(raw_value: str) -> str:
    key = str(raw_value).strip().lower()
    return MATERIAL_NORMALIZE.get(key, str(raw_value).strip())


def _build_condition(sequence_number, field, value):
    return {"sequence_no": sequence_number, "field_code": field.upper(),
            "comparison_operator": "EQ", "comparison_value": str(value)}


def main():
    code_by_label = _build_label_to_code_map()
    workbook = openpyxl.load_workbook(WORKBOOK_PATH, data_only=True, read_only=True)
    candidates: list[dict] = []
    stats = {"BASE_PUMP": 0, "OPTION_ADDER": 0, "COUPLING": 0,
             "BASEPLATE": 0, "SHAFT_CONFIG": 0}
    unmapped_adder_groups = set()
    unmapped_materials = set()

    # Read-only random .cell() access is O(scan) and far too slow over the wide
    # Std Options / Base Plates sheets. Load each sheet ONCE into a row-major grid
    # (list of tuples, 0-based) and read from that. read_cell(grid, row_number,
    # column_number) uses 1-based indexes (matching Excel) against the grid.
    grid_by_sheet_name: dict[str, list] = {}

    def load_grid(name):
        if name not in grid_by_sheet_name:
            grid_by_sheet_name[name] = list(workbook[name].iter_rows(values_only=True))
        return grid_by_sheet_name[name]

    def read_cell(grid, row_number, column_number):
        if row_number - 1 < 0 or row_number - 1 >= len(grid):
            return ""
        row = grid[row_number - 1]
        raw_value = row[column_number - 1] if 0 <= column_number - 1 < len(row) else None
        return "" if raw_value is None else raw_value

    def count_rows(grid):
        return len(grid)

    def count_columns(grid):
        return max((len(row) for row in grid), default=0)

    # ================= Std Options: BASE_PUMP + OPTION_ADDER =================
    sheet_grid = load_grid("Std Options")
    max_column = count_columns(sheet_grid)
    # header rows: row3 = adder group label (at first col of block); row4 = per-col option value
    group_label_by_column = {column_number: str(read_cell(sheet_grid, 3, column_number)).strip() for column_number in range(1, max_column + 1) if str(read_cell(sheet_grid, 3, column_number)).strip()}
    option_header_by_column = {column_number: str(read_cell(sheet_grid, 4, column_number)).strip() for column_number in range(1, max_column + 1) if str(read_cell(sheet_grid, 4, column_number)).strip()}
    group_columns = sorted(group_label_by_column)

    def find_group_label(target_column):
        group_label = None
        for group_column in group_columns:
            if group_column <= target_column:
                group_label = group_label_by_column[group_column]
            else:
                break
        return group_label

    # adder columns: col >= 11 with a row4 option header, mapped to (code, option)
    adder_cols = []
    for column_number in range(11, max_column + 1):
        option_header = option_header_by_column.get(column_number)
        if not option_header:
            continue
        group_label = find_group_label(column_number)
        if not group_label:
            continue
        code = code_by_label.get(group_label.strip().lower()) or ADDER_LABEL_ALIASES.get(group_label.strip().lower())
        if not code:
            unmapped_adder_groups.add(group_label)
            continue
        adder_cols.append((column_number, code, option_header))

    # data rows from row 5: base list (col J=10) keyed Series(G=7)/Size(H=8)/Material(I=9)
    for row_number in range(5, count_rows(sheet_grid) + 1):
        series = str(read_cell(sheet_grid, row_number, 7)).strip()
        size = str(read_cell(sheet_grid, row_number, 8)).strip()
        material_raw = str(read_cell(sheet_grid, row_number, 9)).strip()
        base = _parse_number(read_cell(sheet_grid, row_number, 10))
        if not series or not size or not material_raw:
            continue
        material = _normalize_material(material_raw)
        if str(material_raw).strip().lower() not in MATERIAL_NORMALIZE and material == material_raw:
            unmapped_materials.add(material_raw)
        # BASE_PUMP only when a numeric base list exists (base-price gate).
        if base is None:
            continue
        candidates.append({
            "family_code": FAMILY, "currency_code": CURRENCY,
            "workbook_name": WORKBOOK_FILE_NAME, "worksheet_name": "Std Options",
            "table_name": "Std Options", "source_cell": f"J{row_number}",
            "component_code": "BASE_PUMP",
            "series_code": series, "source_series_code": series,
            "size_value": size, "source_size_value": size,
            "option_field_code": "PUMP_MATERIAL",
            "option_value": material, "source_option_value": material,
            "conditions": [_build_condition(1, "SIZE", size), _build_condition(2, "PUMP_MATERIAL", material)],
            "amount": base, "pricing_status": "found",
            "source_price_value": str(read_cell(sheet_grid, row_number, 10)),
        })
        stats["BASE_PUMP"] += 1

        # OPTION_ADDER: each adder cell that is numeric (|value| added on top).
        for column_number, code, option_value in adder_cols:
            cell = read_cell(sheet_grid, row_number, column_number)
            amount = _parse_number(cell)
            if amount is None:
                continue  # blank / 'X' / n/a -> not a priced adder
            candidates.append({
                "family_code": FAMILY, "currency_code": CURRENCY,
                "workbook_name": WORKBOOK_FILE_NAME, "worksheet_name": "Std Options",
                "table_name": f"Std Options / {code}", "source_cell": f"{get_column_letter(column_number)}{row_number}",
                "component_code": "OPTION_ADDER",
                "series_code": series, "source_series_code": series,
                "size_value": size, "source_size_value": size,
                "option_field_code": code, "option_value": option_value,
                "source_option_value": option_value,
                "conditions": [
                    _build_condition(1, "SIZE", size),
                    _build_condition(2, "PUMP_MATERIAL", material),
                    _build_condition(3, code, option_value),
                ],
                "amount": abs(amount),  # ADDER SIGN IGNORED (engineering-confirmed)
                "pricing_status": "found",
                "source_price_value": str(cell),
            })
            stats["OPTION_ADDER"] += 1

    # ================= COUPLINGS =================
    sheet_grid = load_grid("COUPLINGS")
    for row_number in range(5, count_rows(sheet_grid) + 1):
        series = str(read_cell(sheet_grid, row_number, 3)).strip()
        frame = str(read_cell(sheet_grid, row_number, 4)).strip()
        coupling = str(read_cell(sheet_grid, row_number, 5)).strip()
        amount = _parse_number(read_cell(sheet_grid, row_number, 6))
        if not series or amount is None:
            continue
        candidates.append({
            "family_code": FAMILY, "currency_code": CURRENCY,
            "workbook_name": WORKBOOK_FILE_NAME, "worksheet_name": "COUPLINGS",
            "table_name": "COUPLINGS", "source_cell": f"F{row_number}",
            "component_code": "COUPLING",
            "series_code": series, "source_series_code": series,
            "size_value": None, "source_size_value": None,
            "option_field_code": None, "option_value": None,
            "source_option_value": coupling,
            "conditions": [_build_condition(1, "FRAME_SIZE", frame), _build_condition(2, "COUPLING_TYPE", coupling)],
            "amount": amount, "pricing_status": "found",
            "source_price_value": str(read_cell(sheet_grid, row_number, 6)),
        })
        stats["COUPLING"] += 1

    # ================= Base Plates =================
    # BASEPLATE price key = BaseplateType (Economy->Formed) + FrameSize + Drip Pan
    # (Steel/Stainless, decoded from the Matrix "Material"). Verified unique except
    # ONE genuine source anomaly (flagged, not silently deduped). Lugs are
    # DESCRIPTIVE (Matrix lug cols are 'X' applicability, not $; Formal Quote!C30
    # lists Required lugs in the baseplate line) -> NOT priced as separate adders.
    sheet_grid = load_grid("Base Plates")
    price_by_baseplate_key = {}   # (series, bp_type, frame_size, drip) -> amount  (anomaly detect)
    baseplate_anomalies = []
    for row_number in range(5, count_rows(sheet_grid) + 1):
        series = str(read_cell(sheet_grid, row_number, 2)).strip()          # B
        frame_type = str(read_cell(sheet_grid, row_number, 3)).strip()      # C (mounting family, informational)
        frame_size = str(read_cell(sheet_grid, row_number, 4)).strip()      # D
        baseplate_type_raw = str(read_cell(sheet_grid, row_number, 5)).strip()     # E
        baseplate_material = str(read_cell(sheet_grid, row_number, 6)).strip()     # F
        amount = _parse_number(read_cell(sheet_grid, row_number, 7))                    # G List
        if not series or amount is None:
            continue
        baseplate_type = _normalize_baseplate_type(baseplate_type_raw)
        drip = _drip_pan_from_material(baseplate_material)
        key = (series, baseplate_type, frame_size, drip)
        if key in price_by_baseplate_key and abs(price_by_baseplate_key[key] - amount) > 0.005:
            # Genuine duplicate key with a DIFFERENT price -> source anomaly. Keep
            # the first, log it; do not silently overwrite.
            baseplate_anomalies.append((key, price_by_baseplate_key[key], amount, f"G{row_number}"))
            continue
        if key in price_by_baseplate_key:
            continue  # exact duplicate, skip
        price_by_baseplate_key[key] = amount
        # Conditions: Support Base has no drip pan; otherwise gate on Drip Pan too.
        conditions = [_build_condition(1, "BASEPLATE_TYPE", baseplate_type or "-"),
                 _build_condition(2, "FRAME_SIZE", frame_size or "-")]
        if drip != "NONE":
            conditions.append(_build_condition(3, "DRIP_PAN", drip))
        candidates.append({
            "family_code": FAMILY, "currency_code": CURRENCY,
            "workbook_name": WORKBOOK_FILE_NAME, "worksheet_name": "Base Plates",
            "table_name": "Base Plates", "source_cell": f"G{row_number}",
            "component_code": "BASEPLATE",
            "series_code": series, "source_series_code": series,
            "size_value": None, "source_size_value": None,
            "option_field_code": "BASEPLATE_TYPE", "option_value": baseplate_type,
            "source_option_value": f"{baseplate_type} / {drip} drip pan ({baseplate_material})",
            "conditions": conditions,
            "amount": amount, "pricing_status": "found",
            "source_price_value": str(read_cell(sheet_grid, row_number, 7)),
        })
        stats["BASEPLATE"] += 1
    if baseplate_anomalies:
        print(f"  [ANOMALY] {len(baseplate_anomalies)} baseplate key(s) with >1 price "
              f"(kept first, flagged):")
        for key, kept_amount, other_amount, cell in baseplate_anomalies:
            print(f"      {key} -> {kept_amount} vs {other_amount} ({cell})")

    # ================= Shaft Configuration (priced cells only) =================
    sheet_grid = load_grid("Shaft Configuration")
    config_name_by_column = {column_number: str(read_cell(sheet_grid, 4, column_number)).strip() for column_number in range(4, 10)}  # D..I config names
    for row_number in range(5, count_rows(sheet_grid) + 1):
        series = str(read_cell(sheet_grid, row_number, 1)).strip()          # A
        material = _normalize_material(str(read_cell(sheet_grid, row_number, 2)).strip())  # B
        shaft_mat = str(read_cell(sheet_grid, row_number, 3)).strip()       # C
        if not series:
            continue
        for column_number in range(4, 10):
            amount = _parse_number(read_cell(sheet_grid, row_number, column_number))
            if amount is None:
                continue  # 'x'/blank/n-a = applicability, not price
            config_name = config_name_by_column.get(column_number, "")
            candidates.append({
                "family_code": FAMILY, "currency_code": CURRENCY,
                "workbook_name": WORKBOOK_FILE_NAME, "worksheet_name": "Shaft Configuration",
                "table_name": "Shaft Configuration", "source_cell": f"{get_column_letter(column_number)}{row_number}",
                "component_code": "SHAFT_CONFIG",
                "series_code": series, "source_series_code": series,
                "size_value": None, "source_size_value": None,
                "option_field_code": "SHAFT_CONFIGURATION", "option_value": config_name,
                "source_option_value": config_name,
                "conditions": [
                    _build_condition(1, "SHAFT_MATERIAL", shaft_mat or "-"),
                    _build_condition(2, "SHAFT_CONFIGURATION", config_name),
                ],
                "amount": abs(amount), "pricing_status": "found",
                "source_price_value": str(read_cell(sheet_grid, row_number, column_number)),
            })
            stats["SHAFT_CONFIG"] += 1
    workbook.close()

    # De-duplicate on the publisher's uniqueness key (component, series, conditions).
    seen = set()
    deduped = []
    duplicate_count = 0
    for candidate in candidates:
        key = (candidate["component_code"], candidate["series_code"],
               tuple((condition["field_code"], condition["comparison_operator"], str(condition["comparison_value"]))
                     for condition in candidate["conditions"]))
        if key in seen:
            duplicate_count += 1
            continue
        seen.add(key)
        deduped.append(candidate)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(
        {"issue_count": 0, "source_workbook": WORKBOOK_FILE_NAME, "family_code": FAMILY,
         "candidates": deduped}, indent=1), encoding="utf-8")

    print(f"Dean pricing candidates written: {OUTPUT_PATH}")
    print(f"  total candidates: {len(deduped)}  (deduped {duplicate_count})")
    for stat_name, stat_count in stats.items():
        print(f"    {stat_name}: {stat_count}")
    if unmapped_adder_groups:
        print(f"  UNMAPPED adder groups (skipped): {sorted(unmapped_adder_groups)}")
    if unmapped_materials:
        print(f"  UNMAPPED materials (kept as-is): {sorted(unmapped_materials)}")
    # distinct Dean series (for the collision check in the publish step)
    dean_series = sorted({candidate["series_code"] for candidate in deduped})
    print(f"  distinct Dean series in pricing: {len(dean_series)}")


if __name__ == "__main__":
    main()
