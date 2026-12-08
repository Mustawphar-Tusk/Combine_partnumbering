"""D110 (re-base) — publish the Dean configuration model to SQL from the NEW
authoritative workbook workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm.

Purpose:
  Rebuilds all DEAN rows of cfg.SeriesFieldOption, cfg.ConstraintFieldMap and
  cfg.FeasibleConstraint from the workbook. Also a library: other scripts import
  norm_label, _norm_value, WB_PATH, read_pump_constraints, read_codependencies
  (and the motor/seal loaders import from here), so top-level names must not change.

Outputs / side effects:
  WRITES to PumpConfiguratorDB (DEAN family only): deletes and reloads the three
  tables above, then calls load_dean_motor_options.apply_motor_options and
  load_dean_seal_master.apply_master_options. Asserts that the non-DEAN row counts
  of the three tables are unchanged ("FYBROC rows changed!" otherwise).
  With --dry-run the workbook is parsed and a summary printed; nothing is written.

Exit code: 0 on success; non-zero on an exception or a failed FYBROC-unchanged assertion.

This SUPERSEDES the retired d110_load_dean_config.py (which read the old
PumpConfiguration_Logic.xlsm 'Pump Options' + the m023 reconciliation JSON;
see docs/RETIRED_SCRIPTS.md).
Now BOTH the offered options AND the numbering derive from ONE workbook, closing
the config-vs-numbering divergence (engineering questions B1-B4, E2, E3).

SOURCES (all in PumpConfiguration_Logic_0.1.xlsm):
  * 'Config Options'  -> the field catalog (field header -> canonical code) +
    value domains. Header row 3; values rows 4..103; field header every 2 cols.
  * 'Pump Constraints' -> per-MODEL (A#/Series/Size) STD/X applicability matrix.
    Row 2 = group headers (option field), row 3 = individual option-value headers
    + identity A/B/C, data rows 4..209 (206 models). Cell = STD / X / blank.
  * 'Codependencies' -> driver->dependent allow whitelists + NONE-collapse notes.

Rules / safety (unchanged from the prior loader):
  * Family-scoped: writes ONLY PumpFamilyId=DEAN; NEVER touches FYBROC rows.
  * Idempotent: deletes existing DEAN rows in the three tables, then reloads.
  * SeriesFieldOption per model: SizeCode = model size; STD/X markers; blank not
    loaded. Ungated domain fields (no per-model markers) loaded per-series SizeCode
    NULL from Config Options domain.
  * Preserves the canonical FieldCode vocabulary the API/resolver already use.

Run (SQL Server on localhost; no API needed):
  $env:PYTHONPATH="."; uv run python scripts/d110_load_dean_config_v01.py [--dry-run]
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pyodbc
from openpyxl import load_workbook

CS = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;'
      'DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;'
      'TrustServerCertificate=yes;')
WB_PATH = Path("workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm")
WORKBOOK = "PumpConfiguration_Logic_0.1.xlsm"

# Canonical DEAN field codes currently in the DB (preserve this vocabulary).
CANONICAL_CODES = {
    "ALIGNMENT_LUGS","AUXILLARY_NAMEPLATE","BARRIER_PLAN","BASEPLATE_TYPE",
    "BEARING_FRAME_COOLING","BEARING_LUBRICATION","BEARING_SEAL","CASING_DRAIN",
    "CASING_GASKET","CASING_HEAT_JACKET","CASING_MATERIAL","CASING_MOUNTING",
    "CASING_TAPS","CASING_WEAR_RING","COATING","COOLING_PLAN","COOLING_PLAN_EXTRAS",
    "COOLING_PLAN_PIPING","COUPLING_GUARD","COUPLING_TYPE","CRATING","DRIP_PAN",
    "EXPANSION_CHAMBER","FLANGE_CONFIGURATION","FLUSH_PLAN",
    "FLUSH_PLAN_ROUTING","FLUSH_CONNECTIONS","FLUSH_TEMPERATURE_RANGE",
    "FLUSH_COOLING_MEDIA","FRAME_SIZE",
    "GLAND_GASKET","GLAND_TYPE","GROUNDING_LUG","GROUT_HOLE","HYDROPADS",
    "IMPELLER_BALANCE","IMPELLER_MATERIAL","IMPELLER_TRIM","IMPELLER_WEAR_RING_MATERIAL",
    "INBOARD_ELASTOMER","INBOARD_HARDWARE_MATERIAL","INBOARD_ROTATING_FACE_MATERIAL",
    "INBOARD_STATIONARY_FACE_MATERIAL","ISOLATION_PADS","LANTERN_RING",
    "LEVELLING_SCREWS","LIFTING_LUGS","MAGNETIC_DRAIN","MIN_FLO_BUSHING",
    "OILER_OPTIONS","OUTBOARD_ELASTOMERS","OUTBOARD_HARDWARE_MATERIAL",
    "OUTBOARD_ROTATING_FACE_MATERIAL","OUTBOARD_STATIONARY_FACE_MATERIAL",
    "PAINT_OPTIONS","PUMP_CONFIGURATION","PUMP_MATERIAL","PUMPING_RING",
    "SEAL_CHAMBER_CONFIG","SEAL_CONFIGURATION","SEAL_MANUFACTURER","SEAL_OPTION",
    "SEAL_TYPE","SHAFT_CONFIGURATION","SHAFT_MATERIAL","SHAFT_SLEEVE_MATERIAL",
    "SHIPPING_GASKET","SIGHT_GLASS","SPOT_FACING","STILTS","TACK_WELD_WEAR_RINGS",
    "THROTTLE_BUSHING",
}
# Header-label -> canonical code aliases where normalization alone won't match.
LABEL_ALIASES = {
    "impeller wear ring material": "IMPELLER_WEAR_RING_MATERIAL",
    "inboard elastomer": "INBOARD_ELASTOMER",
    "outboard elastomers": "OUTBOARD_ELASTOMERS",
    "inboard rotating face material": "INBOARD_ROTATING_FACE_MATERIAL",
    "inboard stationary face material": "INBOARD_STATIONARY_FACE_MATERIAL",
    "outboard rotating face material": "OUTBOARD_ROTATING_FACE_MATERIAL",
    "outboard stationary face material": "OUTBOARD_STATIONARY_FACE_MATERIAL",
    "inboard hardware material": "INBOARD_HARDWARE_MATERIAL",
    "outboard hardware material": "OUTBOARD_HARDWARE_MATERIAL",
    "auxillary nameplate": "AUXILLARY_NAMEPLATE",
    "min-flo bushing": "MIN_FLO_BUSHING",
    "tack weld wear rings": "TACK_WELD_WEAR_RINGS",
    "cooling plan routing": "COOLING_PLAN_PIPING",  # DB uses PIPING for routing
    "cooling plan extras": "COOLING_PLAN_EXTRAS",
    "old jc style": None,          # not a configurable field code
    "flush plan code": None,       # derived code column, not an option field
    "barrier plan code": None,
}
# Config Options fields we do NOT load as options (identity/derived/not-in-DB).
SKIP_LABELS = {"old jc style", "flush plan code", "barrier plan code",
               "level switches", "pressure switch", "cooling connections",
               "cooling plan temperature", "flush plan routing",
               "flush connections", "flush temperature range",
               "flush cooling media", "barrier plan routing",
               "barrier connections", "barrier temperature range",
               "barrier cooling media", "tank capacity",
               "drip cover", "conduit box"}


def norm_label(label: str) -> str | None:
    """Map a workbook header label -> canonical DB field code (or None to skip)."""
    key = str(label).strip().lower()
    if key in LABEL_ALIASES:
        return LABEL_ALIASES[key]
    if key in SKIP_LABELS:
        return None
    code = re.sub(r"[^A-Z0-9]+", "_", str(label).strip().upper()).strip("_")
    return code if code in CANONICAL_CODES else None


def col_letter(zero_based_index):
    column_letters = ""; column_number = zero_based_index + 1
    while column_number > 0:
        column_number, letter_offset = divmod(column_number - 1, 26); column_letters = chr(65 + letter_offset) + column_letters
    return column_letters


# The four Flush sub-fields come from the "Flush Plan Numbering" OPTIONS block
# (cols D..H, header row 2). Flush Plan itself stays per-model from Pump
# Constraints (option (i)); these four are series-level option domains governed
# only by the flush combination allow-list. Maps the options-block header label
# -> canonical code. (Flush Plan column is intentionally NOT remapped here; it is
# loaded per-model elsewhere.)
FLUSH_SUBFIELD_HEADERS = {
    "flush plan routing": "FLUSH_PLAN_ROUTING",
    "flush connections": "FLUSH_CONNECTIONS",
    "flush temperature range": "FLUSH_TEMPERATURE_RANGE",
    "flush cooling media": "FLUSH_COOLING_MEDIA",
}


def read_flush_subfield_options(workbook):
    """Read the Flush Plan Numbering OPTIONS block (header row 2, data rows 3..).

    Returns {canonical_code: [values...]} for the four flush SUB-fields only
    (routing / connections / temperature range / cooling media). 'Custom' is
    normalized to C/F (a configurable customer-request choice). Flush Plan
    itself is excluded here (per option (i) it stays per-model from Pump
    Constraints)."""
    worksheet = workbook["Flush Plan Numbering"]
    rows = list(worksheet.iter_rows(min_row=1, max_row=min(worksheet.max_row, 25),
                             values_only=True))

    def cell(zero_based_row, zero_based_column):
        row_cells = rows[zero_based_row] if 0 <= zero_based_row < len(rows) else []
        return row_cells[zero_based_column] if 0 <= zero_based_column < len(row_cells) else None

    # header row 2 (0-based idx 1); find each sub-field's column by its label
    label_row = rows[1] if len(rows) > 1 else ()
    code_by_header_column = {}
    for zero_based_column, cell_value in enumerate(label_row):
        if cell_value is None:
            continue
        code = FLUSH_SUBFIELD_HEADERS.get(str(cell_value).strip().lower())
        if code:
            code_by_header_column[zero_based_column] = code

    options_by_code = {}
    for zero_based_column, code in code_by_header_column.items():
        values = []
        for zero_based_row in range(2, len(rows)):          # data rows 3..
            cell_value = cell(zero_based_row, zero_based_column)
            if cell_value is None or str(cell_value).strip() == "":
                continue
            normalized_value = _norm_value(code, str(cell_value).strip())   # Custom -> C/F
            if normalized_value not in values:
                values.append(normalized_value)
        if values:
            options_by_code[code] = values
    return options_by_code


def _norm_value(field_code, value):
    cell_value = str(value).strip()
    if field_code in ("BARRIER_PLAN", "FLUSH_PLAN") and cell_value.upper().startswith("PLAN "):
        return "Plan " + cell_value[5:]
    # "Custom" on the Pump Constraints sheet means a customer-specific option
    # OUTSIDE the standard offering (configure-to-order). We surface it with the
    # project's Contact-Factory marker C/F so it is clearly an engage-factory
    # placeholder rather than a selectable standard value; the downstream logic
    # that quotes/numbers a C/F selection is a pending-engineering item. Applied
    # uniformly to BOTH the per-model option rows AND the codependency allow-tuple
    # legs (both flow through here), so enforcement stays consistent. Dean-only.
    if cell_value.lower() == "custom":
        return "C/F"
    return cell_value


# ---------------------------------------------------------------------------
# Read Pump Constraints (per-model STD/X applicability matrix).
# Row 2 = group headers (option field), row 3 = per-value headers + A/B/C identity,
# data rows 4..209. Assign each value column to the nearest group header at/left.
# ---------------------------------------------------------------------------
def read_pump_constraints(workbook):
    worksheet = workbook["Pump Constraints"]
    rows = list(worksheet.iter_rows(min_row=1, max_row=worksheet.max_row, values_only=True))

    def cell(row_cells, column_number):  # column_number is 1-based
        return row_cells[column_number - 1] if 0 <= column_number - 1 < len(row_cells) else None

    group_header_row, value_header_row = rows[1], rows[2]
    column_count = max(len(group_header_row), len(value_header_row))

    # group header positions (row2)
    group_by_column = {}
    for column_number in range(1, column_count + 1):
        cell_value = cell(group_header_row, column_number)
        if cell_value is not None and str(cell_value).strip():
            group_by_column[column_number] = str(cell_value).strip()
    group_columns = sorted(group_by_column)

    def find_group_for_column(column):
        matched_group = None
        for group_column in group_columns:
            if group_column <= column:
                matched_group = group_by_column[group_column]
            else:
                break
        return matched_group

    # identity columns (row3): A Number / Series / Size
    identity_columns = {}
    for column_number in range(1, column_count + 1):
        cell_value = cell(value_header_row, column_number)
        if cell_value is None:
            continue
        header_text = str(cell_value).strip().lower()
        if header_text == "a number":
            identity_columns["a"] = column_number
        elif header_text == "series":
            identity_columns["series"] = column_number
        elif header_text == "size":
            identity_columns["size"] = column_number

    # value columns: row3 has a value header AND the group maps to a canonical code
    code_by_column = {}
    value_by_column = {}
    field_domains = {}
    unmapped = set()
    for column_number in range(1, column_count + 1):
        value_header = cell(value_header_row, column_number)
        if value_header is None or str(value_header).strip() == "":
            continue
        if column_number in identity_columns.values():
            continue
        group = find_group_for_column(column_number)
        if group is None:
            continue
        code = norm_label(group)
        if code is None:
            unmapped.add(group)
            continue
        option_value = str(value_header).strip()
        code_by_column[column_number] = code
        value_by_column[column_number] = option_value
        field_domains.setdefault(code, []).append(option_value)

    # models: data rows 4.. while A Number present
    models = []
    a_number_column = identity_columns.get("a"); series_column = identity_columns.get("series"); size_column = identity_columns.get("size")
    for row in rows[3:]:
        a_number = cell(row, a_number_column) if a_number_column else None
        series = cell(row, series_column) if series_column else None
        size = cell(row, size_column) if size_column else None
        if series is None or str(series).strip() == "":
            continue
        cells = {}
        for column_number, code in code_by_column.items():
            item = cell(row, column_number)
            marker_text = str(item).strip().upper() if item is not None else ""
            if marker_text in ("STD", "X"):
                cells.setdefault(code, {})[value_by_column[column_number]] = marker_text
        models.append({"a": str(a_number).strip() if a_number else "",
                       "series": str(series).strip(),
                       "size": str(size).strip() if size is not None else "",
                       "cells": cells})
    return models, field_domains, sorted(unmapped)


# ---------------------------------------------------------------------------
# Read Codependencies -> ROW-ALIGNED multi-leg ALLOW tuples (FeasibleConstraint).
#
# Structure (confirmed against the sheet): row 6 = column-group headers (blank col
# separates groups). Under a group, EACH DATA ROW is ONE allowed tuple across that
# group's columns (2..4 legs). Sub-blocks RESTART at a row where the group's
# populated columns all hold field-label headers (a fresh header line). Cells that
# are notes (long sentences / 'If ...'/'No ...') invalidate that row. This matches
# the workbook exactly (e.g. Seal Configuration|Seal Type rows are 1 pair each;
# Seal Option|Gland Type|Flush Plan|Barrier Plan rows are 4-leg allow tuples).
# ---------------------------------------------------------------------------
_CODEP_HEADER_LABELS = {
    "series", "casing material", "impeller material", "shaft configuration",
    "bearing lubrication", "gland type", "seal configuration", "pumping ring",
    "cooling plan", "baseplate type", "casing taps", "casing gasket",
    "casing mounting", "seal type", "shaft sleeve material", "throttle bushing",
    "oiler options", "flush plan", "barrier plan", "inboard rotating face material",
    "inboard stationary face material", "inboard elastomer", "drip pan",
    "casing drain", "flange configuration", "impeller trim", "seal option",
    "shaft material", "bearing seal", "seal chamber config",
}


# Codependencies header row. The revised PumpConfiguration_Logic_0.1 moved the
# field-label header row from row 6 to ROW 8 (row 3 now holds descriptive group
# titles like "IF CASING MATERIAL IS NONE..."). Anchored as a constant so the
# parser tracks the workbook layout.
CODEP_HEADER_ROW = 8


def _codep_is_note(cell_value):
    text = str(cell_value).strip()
    if text == "?":                       # revised sheet: disallow/exception marker, not a leg value
        return True
    return len(text) > 40 or text.lower().startswith(
        ("if ", "no ", "when ", "look ", "reference ", "refer ", "cannot "))


def read_codependencies(workbook):
    """Return a list of allow tuples: each = [(code, value), ...] (2..4 legs).

    Revised layout (PumpConfiguration_Logic_0.1): field-label headers on ROW 8
    (CODEP_HEADER_ROW); column groups separated by blank columns; sub-blocks
    restart with a fresh header row inside a group. Data rows run from the header
    row downward. Seal-field tuples are filtered downstream (SEAL_CODEP_FIELDS,
    option A deferral) — this parser returns ALL tuples it finds."""
    worksheet = workbook["Codependencies"]
    rows = list(worksheet.iter_rows(min_row=1, max_row=worksheet.max_row, values_only=True))
    column_count = worksheet.max_column
    header_cells = rows[CODEP_HEADER_ROW - 1] if len(rows) >= CODEP_HEADER_ROW else ()

    def cell(row_number, column_index):
        row_cells = rows[row_number - 1] if row_number - 1 < len(rows) else None
        return row_cells[column_index] if row_cells and column_index < len(row_cells) else None

    # contiguous header groups on the header row
    groups = []
    scan_column = 0
    while scan_column < column_count:
        if scan_column < len(header_cells) and header_cells[scan_column] is not None and str(header_cells[scan_column]).strip():
            start = scan_column
            while scan_column < column_count and scan_column < len(header_cells) and header_cells[scan_column] is not None and str(header_cells[scan_column]).strip():
                scan_column += 1
            groups.append(list(range(start, scan_column)))
        else:
            scan_column += 1

    group_header_labels = {str(header_cells[header_column]).strip().lower()
                        for group_indices in groups for header_column in group_indices if header_column < len(header_cells) and header_cells[header_column]}
    valid_header_labels = _CODEP_HEADER_LABELS | group_header_labels

    tuples = []
    for columns_in_group in groups:
        codep_table_name = "Codep_" + col_letter(columns_in_group[0])

        def is_header_row(row_number):
            has_label = False
            for column_index in columns_in_group:
                cell_value = cell(row_number, column_index)
                if cell_value is None or str(cell_value).strip() == "":
                    continue
                has_label = True
                if norm_label(cell_value) is None and str(cell_value).strip().lower() != "series":
                    return False
                if str(cell_value).strip().lower() not in valid_header_labels:
                    return False
            return has_label

        current_codes = None  # {col_idx: code} from the most recent header row
        for row_number in range(CODEP_HEADER_ROW, len(rows) + 1):
            if is_header_row(row_number):
                current_codes = {}
                for column_index in columns_in_group:
                    cell_value = cell(row_number, column_index)
                    if cell_value is not None and str(cell_value).strip():
                        code = "SERIES" if str(cell_value).strip().lower() == "series" else norm_label(cell_value)
                        if code:
                            current_codes[column_index] = code
                continue
            if not current_codes:
                continue
            legs = []
            is_invalid_row = False
            for column_index, code in current_codes.items():
                cell_value = cell(row_number, column_index)
                if cell_value is None or str(cell_value).strip() == "":
                    continue
                if _codep_is_note(cell_value):
                    is_invalid_row = True
                    break
                legs.append((code, str(cell_value).strip()))
            if is_invalid_row or len(legs) < 2:
                continue
            tuples.append((codep_table_name, legs))
    return tuples


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    arguments = parser.parse_args()

    print(f"Loading {WB_PATH} ...", flush=True)
    workbook = load_workbook(WB_PATH, data_only=True, read_only=True)
    models, field_domains, unmapped = read_pump_constraints(workbook)
    codependency_tuples = read_codependencies(workbook)
    flush_options_by_code = read_flush_subfield_options(workbook)
    workbook.close()

    series_set = sorted({item["series"] for item in models})
    std_cell_count = sum(1 for item in models for marker_by_option_value in item["cells"].values()
                for cell_marker in marker_by_option_value.values() if cell_marker == "STD")
    print(f"Pump Constraints: {len(models)} models, {len(series_set)} series, "
          f"{len(field_domains)} mapped option fields, {std_cell_count} STD cells")
    if unmapped:
        print(f"  UNMAPPED group headers (skipped): {unmapped}")
    print(f"Codependencies: {len(codependency_tuples)} driver->dependent allow tuples")
    print(f"Flush sub-field options: "
          f"{ {flush_code: len(option_values) for flush_code, option_values in flush_options_by_code.items()} }")

    from collections import Counter
    leg_count_distribution = Counter(len(legs) for _, legs in codependency_tuples)
    print(f"  codep leg-count distribution: {dict(leg_count_distribution)}")
    if arguments.dry_run:
        print("\n[dry-run] sample models:")
        for item in models[:3]:
            print(f"  {item['a']} {item['series']} {item['size']}: "
                  f"{sum(len(marker_by_value) for marker_by_value in item['cells'].values())} option cells, "
                  f"fields={list(item['cells'])[:6]}...")
        print("[dry-run] sample codep tuples:")
        for entry in codependency_tuples[:4] + codependency_tuples[-2:]:
            print("  ", entry[0], entry[1])
        print("[dry-run] flush sub-field domains:")
        for flush_code, flush_option in flush_options_by_code.items():
            print("  ", flush_code, flush_option)
        return

    connection = pyodbc.connect(CS, autocommit=True); cursor = connection.cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    publication_id = cursor.execute("SELECT TOP 1 MetadataPublicationId FROM cfg.MetadataPublication "
                    "WHERE Status='Active' ORDER BY ActivatedAt DESC").fetchone()[0]
    print(f"DEAN family id={dean_family_id}  active publication id={publication_id}")

    non_dean_counts_before = {entry: cursor.execute(f"SELECT COUNT(*) FROM cfg.{entry} WHERE PumpFamilyId<>?", dean_family_id).fetchone()[0]
          for entry in ("FeasibleConstraint", "ConstraintFieldMap", "SeriesFieldOption")}
    print("pre non-DEAN:", non_dean_counts_before)

    cursor.execute("DELETE FROM cfg.FeasibleConstraint WHERE PumpFamilyId=?", dean_family_id)
    cursor.execute("DELETE FROM cfg.ConstraintFieldMap WHERE PumpFamilyId=?", dean_family_id)
    cursor.execute("DELETE FROM cfg.SeriesFieldOption WHERE PumpFamilyId=?", dean_family_id)

    # ConstraintFieldMap: canonical code -> code (identity map; the constraint
    # legs already use canonical codes now). Includes SERIES (a valid constraint
    # leg though not an option field). Built AFTER seal-vocab filtering below, so
    # it covers exactly the enforced codes — computed here from the full set is
    # fine (extra map rows are harmless), but we recompute post-filter for clarity.
    seen_codes = sorted({code for _, legs in codependency_tuples for code, _ in legs})
    for code in seen_codes:
        cursor.execute("INSERT INTO cfg.ConstraintFieldMap (ConstraintFieldName, SFOFieldCode, PumpFamilyId) "
                  "VALUES (?, ?, ?)", code, code, dean_family_id)
    print(f"ConstraintFieldMap: {len(seen_codes)} DEAN rows")

    def insert_series_field_option(code, value, series_code, size_code, is_std, marker):
        cursor.execute(
            "INSERT INTO cfg.SeriesFieldOption "
            "(MetadataPublicationId, PumpFamilyId, SourceFieldCode, FieldCode, OptionValue, "
            " SeriesCode, SizeCode, WorkbookName, WorksheetName, SourceRow, SourceFieldCell, "
            " SourceValueCell, SourceSeriesCell, IsActive, CreatedAt, SelectionMarker, IsStandard) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, SYSUTCDATETIME(), ?, ?)",
            publication_id, dean_family_id, code, code, value, series_code, size_code, WORKBOOK,
            "Pump Constraints", 0, "", "", "", marker, 1 if is_std else 0,
        )

    series_field_option_count = 0
    for item in models:
        for code, marker_by_value in item["cells"].items():
            for value, marker in marker_by_value.items():
                insert_series_field_option(code, _norm_value(code, value), item["series"], item["size"],
                           marker == "STD", marker)
                series_field_option_count += 1
    print(f"SeriesFieldOption: {series_field_option_count} per-model rows")

    # FLUSH PLAN NUMBERING (option A, choice (i)): make the flush area fully
    # configurable. The four flush SUB-fields (routing / connections / temperature
    # range / cooling media) are NOT in Pump Constraints, so they are loaded here
    # as SERIES-LEVEL option domains (SizeCode NULL -> projected for every size of
    # every series) from the Flush Plan Numbering options block. In addition, C/F
    # is appended as a series-level FLUSH_PLAN option for every series so a
    # customer-request flush plan is always a configurable choice (Flush Plan's
    # per-model STD/X options from Pump Constraints are left untouched - choice
    # (i)). These rows have SelectionMarker='X', IsStandard=0 (never a default).
    # The authoritative 185 flush combinations (loaded separately into
    # stg.SegmentCombinationImport by load_dean_identifier_to_sql.py) are what
    # constrain which (plan, routing, connections, temp, media) tuples are valid.
    series_list = sorted({item["series"] for item in models})
    flush_row_count = 0
    for series in series_list:
        for code, values in flush_options_by_code.items():
            for flush_option in values:
                insert_series_field_option(code, flush_option, series, None, False, "X")
                flush_row_count += 1
        # C/F as an always-available configurable Flush Plan choice
        insert_series_field_option("FLUSH_PLAN", "C/F", series, None, False, "X")
        flush_row_count += 1
    print(f"SeriesFieldOption: +{flush_row_count} series-level flush rows "
          f"(4 sub-fields + FLUSH_PLAN C/F x {len(series_list)} series)")

    # SEAL codependencies are NOT enforced yet: the seal-type vocabulary differs
    # between the Pump Constraints seal columns (short 'Type N' names offered per
    # model) and the Codependencies seal columns (long descriptive names), so a
    # seal allow-list would prune the offered seal options to a dead-end. Seal is
    # the OPEN engineering item (A1) — engineering is still reconciling the seal
    # configuration code/vocabulary. Per direction, seal stays omitted-not-
    # discarded; we do NOT fabricate a seal vocabulary mapping. We load only the
    # NON-seal codependencies for enforcement, and skip seal-leg tuples (recorded
    # in DEAN_ENGINEERING_QUESTIONS.md A1 / new item). This is Dean-only.
    SEAL_CODEP_FIELDS = {
        "SEAL_TYPE", "SEAL_CONFIGURATION", "SEAL_OPTION", "SEAL_MANUFACTURER",
        "GLAND_TYPE", "BARRIER_PLAN", "THROTTLE_BUSHING", "PUMPING_RING",
        "INBOARD_ROTATING_FACE_MATERIAL", "INBOARD_STATIONARY_FACE_MATERIAL",
        "INBOARD_ELASTOMER", "INBOARD_HARDWARE_MATERIAL",
        "OUTBOARD_ROTATING_FACE_MATERIAL", "OUTBOARD_STATIONARY_FACE_MATERIAL",
        "OUTBOARD_ELASTOMERS", "OUTBOARD_HARDWARE_MATERIAL", "SHAFT_SLEEVE_MATERIAL",
    }
    enforced_codependency_tuples = [(entry, legs) for (entry, legs) in codependency_tuples
                       if not any(code in SEAL_CODEP_FIELDS for code, _ in legs)]
    skipped_seal_count = len(codependency_tuples) - len(enforced_codependency_tuples)
    print(f"Codependencies: {len(enforced_codependency_tuples)} enforced, "
          f"{skipped_seal_count} seal-vocab tuples skipped (pending engineering A1)")
    codependency_tuples = enforced_codependency_tuples

    # FeasibleConstraint: ROW-ALIGNED multi-leg (2..4) Allowed tuples.
    feasible_constraint_count = 0
    for codep_table_name, legs in codependency_tuples:
        padded_legs = legs[:4] + [(None, None)] * (4 - len(legs))
        (leg1_field, leg1_value), (leg2_field, leg2_value), (leg3_field, leg3_value), (leg4_field, leg4_value) = padded_legs
        cursor.execute(
            "INSERT INTO cfg.FeasibleConstraint "
            "(TableName, Option1Field, Option1Value, Option2Field, Option2Value, "
            " Option3Field, Option3Value, Option4Field, Option4Value, "
            " Allowed, SeriesApplicability, Description, PumpFamilyId) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Allowed', 'ALL_SERIES', ?, ?)",
            codep_table_name,
            leg1_field, (_norm_value(leg1_field, leg1_value) if leg1_field else None),
            leg2_field, (_norm_value(leg2_field, leg2_value) if leg2_field else None),
            leg3_field, (_norm_value(leg3_field, leg3_value) if leg3_field else None),
            leg4_field, (_norm_value(leg4_field, leg4_value) if leg4_field else None),
            f"Dean codependency {codep_table_name}", dean_family_id,
        )
        feasible_constraint_count += 1
    enforced_leg_distribution = Counter(len(legs) for _, legs in codependency_tuples)
    print(f"FeasibleConstraint: {feasible_constraint_count} DEAN allow tuples (enforced legs: {dict(enforced_leg_distribution)})")

    # SEAL OPTIONS: SealNumbering.xlsx 'Master' is the authority for the seal
    # selection options and replaces the Pump Constraints seal options.
    # MOTOR OPTIONS: Motor Numbering.xlsm 'Pricing' A1:AC72 (the full DEAN SFO
    # rebuild above would otherwise leave the motor option fields empty).
    from load_dean_motor_options import apply_motor_options
    print("Motor options:", apply_motor_options(cursor, dean_family_id, publication_id))

    from load_dean_seal_master import apply_master_options
    print("Seal options (Master vocabulary, Pump Constraints offer/STD):",
          apply_master_options(cursor, dean_family_id, publication_id, models=models))

    non_dean_counts_after = {entry: cursor.execute(f"SELECT COUNT(*) FROM cfg.{entry} WHERE PumpFamilyId<>?", dean_family_id).fetchone()[0]
           for entry in ("FeasibleConstraint", "ConstraintFieldMap", "SeriesFieldOption")}
    print("post non-DEAN:", non_dean_counts_after)
    assert non_dean_counts_before == non_dean_counts_after, "FYBROC rows changed!"
    print("FYBROC unchanged. DONE.")
    connection.close()


if __name__ == "__main__":
    main()
