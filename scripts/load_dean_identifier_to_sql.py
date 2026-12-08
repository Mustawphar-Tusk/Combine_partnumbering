"""Purpose: D140 (re-base) - load the Dean identifier authority into SQL from the authoritative Dean
workbook: the A#/D# model identity and the segment String->Code numbering maps.
Source / inputs: workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm (WORKBOOK_PATH): 'Pump Constraints'
columns A/B/C (data rows 4..209) and the numbering sheets, each located by header search.
Outputs / side effects: with --dry-run, read-only (prints counts). Otherwise WRITES TO THE DATABASE:
replaces the DEAN rows of cfg.PumpModelReference and the DEAN batches in
stg.SegmentCombinationImportBatch / stg.SegmentCombinationImport; non-DEAN row counts are checked
before and after.
Run: uv run python scripts/load_dean_identifier_to_sql.py [--dry-run]
Exit code: 0 on success; SystemExit with a message if the workbook or the identity columns are not found.

This SUPERSEDES the prior version of this loader (which read the old
`Dean Data Sheet Rev 2.xlsm` numbering sheets and the m023 reconciliation JSON).
Now the offered options (D110), the numbering (this loader), and the identifier
resolver all derive from ONE workbook.

Loads TWO things, both family-scoped to DEAN and additive (never touches Fybroc):

  1. A#/D# model identity  ->  cfg.PumpModelReference
     From `Pump Constraints` cols A(`A Number`)/B(`Series`)/C(`Size`), data rows
     4..209 (206 models). D# (BaseIdentifier) = 'D' + numeric part of the A#
     (e.g. A461 -> D461), matching the D130 convention already in the DB.

  2. Segment String->Code maps  ->  stg.SegmentCombinationImport (DEAN batch),
     the SAME runtime store Fybroc uses. Each numbering sheet is located by
     HEADER SEARCH (Module1/Module2 semantics): find the row containing
     `Permutation` (col C) and `Alphanumeric Code` (last table col); the OPTION
     columns are strictly between them (left->right); the ComboString is the
     '*'-join of those option values (per row) with trailing '*' trimmed; the
     Alphanumeric Code is the literal zero-padded sequential code.

     SelectionsJson is keyed by the CANONICAL DEAN field code (so the resolver's
     _build_combo produces a matching CombinationKey). CombinationKey = the same
     '*'-joined string, so the resolver's exact-hash lookup succeeds.

Segments present as numbering sheets in v0.1 (LOADED here):
  WET_END_OPTIONS, IMPELLER_OPTIONS, POWER_FRAME_OPTIONS, BASEPLATE_OPTIONS,
  FLUSH_PLAN, MOTOR_FRAME (Motor Frame-Size sub-table S/T/U ΓÇö the live motor code;
  the main Motor code col O is inert '000' and is NOT loaded).

Segments with NO numbering table in v0.1 (retained-but-unbuilt gaps ΓÇö see
docs/evidence/DEAN_ENGINEERING_QUESTIONS.md ┬ºF and D140 evidence):
  BARRIER_PLAN (header-only, 0 rows ΓÇö F2), COOLING_PLAN (sheet empty ΓÇö F1),
  TESTING / DOCUMENTATION / ADDITIONAL_OPTIONS (no sheet in v0.1).
The resolver emits gated/placeholder codes for those so the PN never errors.

Idempotent: re-running replaces the DEAN model-reference rows and the DEAN
segment-combination batch for the same source-file hash. Asserts Fybroc row
counts are unchanged.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import pyodbc
from openpyxl import load_workbook

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
    "Encrypt=yes;TrustServerCertificate=yes;"
)

WORKBOOK_PATH = Path("workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm")
FAMILY = "DEAN"

# ---------------------------------------------------------------------------
# Segment definitions. Each numbering sheet is found by HEADER SEARCH; we only
# hard-code (a) the sheet name, (b) the segment code/name, (c) the expected code
# width, and (d) the mapping from each OPTION-column header label -> canonical
# DEAN field code (None = position has no direct Dean SFO field). The option
# column ORDER is taken from the sheet itself (header row), so the loader tracks
# the workbook rather than a hand-transcribed order.
#
# `header_scan_max` bounds the header search (Flush's header is at row 26).
# `subtable` marks the Motor Frame-Size sub-table (its own Permutation/Frame
# Size/Alphanumeric Code trio in cols S/T/U).
# ---------------------------------------------------------------------------
SEGMENTS = [
    {
        "sheet": "Wet End Numbering",
        "segment_code": "WET_END_OPTIONS",
        "segment_name": "Wet End Options",
        "width": 4,
        "field_map": {
            "Pump Material": "PUMP_MATERIAL",
            "Casing Material": "CASING_MATERIAL",
            "Casing Drain": "CASING_DRAIN",
            "Casing Taps": "CASING_TAPS",
            "Casing Gasket": "CASING_GASKET",
            "Flange Configuration": "FLANGE_CONFIGURATION",
            "Spot Facing": "SPOT_FACING",
            "Casing Wear Ring": "CASING_WEAR_RING",
            "Casing Mounting": "CASING_MOUNTING",
            "Seal Chamber Config": "SEAL_CHAMBER_CONFIG",
        },
    },
    {
        "sheet": "Impeller Numbering",
        "segment_code": "IMPELLER_OPTIONS",
        "segment_name": "Impeller Options",
        "width": 2,
        "field_map": {
            "Impeller Balance": "IMPELLER_BALANCE",
            "Impeller Material": "IMPELLER_MATERIAL",
            "Impeller Wear Ring Material": "IMPELLER_WEAR_RING_MATERIAL",
        },
    },
    {
        "sheet": "Power Frame Numbering",
        "segment_code": "POWER_FRAME_OPTIONS",
        "segment_name": "Power Frame Options",
        "width": 4,
        "field_map": {
            "Shaft Configuration": "SHAFT_CONFIGURATION",
            "Shaft Material": "SHAFT_MATERIAL",
            "Bearing Lubrication": "BEARING_LUBRICATION",
            "Bearing Seal": "BEARING_SEAL",
            "Oiler Options": "OILER_OPTIONS",
            "Sight Glass": "SIGHT_GLASS",
            "Bearing Frame Cooling": "BEARING_FRAME_COOLING",
            "Magnetic Drain": "MAGNETIC_DRAIN",
            "Expansion Chamber": "EXPANSION_CHAMBER",
            "Coupling Type": "COUPLING_TYPE",
            "Coupling Guard": "COUPLING_GUARD",
        },
    },
    {
        "sheet": "Flush Plan Numbering",
        "segment_code": "FLUSH_PLAN",
        "segment_name": "Flush Plan",
        "width": 2,
        "header_scan_max": 40,   # header is at row 26
        "field_map": {
            # All five flush fields are configurable (D110 Flush Plan option A):
            # mapping the sub-fields to canonical codes makes them part of the
            # per-combination SelectionsJson, so the flush combination allow-list
            # can constrain every flush field (not just Flush Plan).
            "Flush Plan": "FLUSH_PLAN",
            "Flush Plan Routing": "FLUSH_PLAN_ROUTING",
            "Flush Connections": "FLUSH_CONNECTIONS",
            "Flush Temperature Range": "FLUSH_TEMPERATURE_RANGE",
            "Flush Cooling Media": "FLUSH_COOLING_MEDIA",
        },
    },
    {
        "sheet": "Baseplate Numbering",
        "segment_code": "BASEPLATE_OPTIONS",
        "segment_name": "Baseplate Options",
        "width": 2,
        "field_map": {
            "Baseplate Type": "BASEPLATE_TYPE",
            "Drip Pan": "DRIP_PAN",
            "Alignment Lugs": "ALIGNMENT_LUGS",
            "Lifting Lugs": "LIFTING_LUGS",
            "Levelling Screws": "LEVELLING_SCREWS",
            "Grounding Lug": "GROUNDING_LUG",
            "Grout Hole": "GROUT_HOLE",
            "Isolation Pads": "ISOLATION_PADS",
            "Stilts": "STILTS",
        },
    },
    {
        # Motor: the MAIN code column (O) is inert ('000'). The live motor code is
        # the Frame-Size sub-table in cols S(Permutation)/T(Frame Size)/U(code).
        "sheet": "Motor Numbering",
        "segment_code": "MOTOR_FRAME",
        "segment_name": "Motor Frame Size",
        "width": 2,
        "subtable": {"perm_col": 18, "value_col": 19, "code_col": 20,  # S/T/U 0-based
                     "header_row": 16, "value_field": "FRAME_SIZE"},
    },
]

# Segments with NO numbering table in v0.1 (documented, retained-unbuilt).
UNBUILT_SEGMENTS = {
    "BARRIER_PLAN": "header-only skeleton, 0 data rows (engineering gap F2)",
    "COOLING_PLAN": "sheet empty in v0.1 (engineering gap F1)",
    "TESTING": "no numbering sheet in v0.1",
    "DOCUMENTATION": "no numbering sheet in v0.1",
    "ADDITIONAL_OPTIONS": "no numbering sheet in v0.1",
}


def sha256_file(path: Path) -> str:
    # (`d_number` is the hash object here; the name is shared with the D# variable below.)
    d_number = hashlib.sha256()
    with path.open("rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(1 << 20), b""):
            d_number.update(chunk)
    return d_number.hexdigest()


def format_column_letter(zero_based_index: int) -> str:
    series_code = ""
    column_number = zero_based_index + 1
    while column_number > 0:
        column_number, row_values = divmod(column_number - 1, 26)
        series_code = chr(65 + row_values) + series_code
    return series_code


# ---------------------------------------------------------------------------
# 1. A#/D# identity  (from Pump Constraints A/B/C)
# ---------------------------------------------------------------------------
def derive_d_number(a_number: str) -> str:
    """D# = 'D' + the numeric part of the A# (A461 -> D461)."""
    match = re.search(r"(\d+)", a_number or "")
    return ("D" + match.group(1)) if match else ""


def read_models(workbook):
    """Yield (series, size, a_number, d_number, source_row) from Pump Constraints.
    Identity headers (A Number / Series / Size) are on row 3; data rows 4.."""
    worksheet = workbook["Pump Constraints"]
    rows = list(worksheet.iter_rows(min_row=1, max_row=worksheet.max_row,
                             max_col=min(worksheet.max_column, 8), values_only=True))
    row3 = rows[2] if len(rows) > 2 else ()
    a_number_column = series_column = size_column = None
    for column_index, value in enumerate(row3):
        header_text = ("" if value is None else str(value)).strip().lower()
        if header_text == "a number":
            a_number_column = column_index
        elif header_text == "series":
            series_column = column_index
        elif header_text == "size":
            size_column = column_index
    if a_number_column is None or series_column is None or size_column is None:
        raise SystemExit(f"Pump Constraints identity cols not found "
                         f"(A={a_number_column} Series={series_column} Size={size_column})")
    model_rows = []
    for row_index, row_values in enumerate(rows[3:], start=4):
        series_cell = row_values[series_column] if series_column < len(row_values) else None
        if series_cell is None or str(series_cell).strip() == "":
            continue
        a_identifier = str(row_values[a_number_column]).strip() if a_number_column < len(row_values) and row_values[a_number_column] is not None else ""
        size = str(row_values[size_column]).strip() if size_column < len(row_values) and row_values[size_column] is not None else ""
        d_number = derive_d_number(a_identifier)
        if not (a_identifier and d_number and size):
            continue
        model_rows.append((str(series_cell).strip(), size, a_identifier, d_number, row_index))
    return model_rows


def load_models(connection, workbook, dry_run: bool) -> int:
    rows = read_models(workbook)
    print(f"[models] {len(rows)} A#/D# identity rows parsed from Pump Constraints")
    if dry_run:
        for row_values in rows[:5]:
            print("   sample:", row_values)
        return len(rows)

    cursor = connection.cursor()
    family_id = cursor.execute(
        "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode=?", FAMILY
    ).fetchone()[0]
    configuration_version_id = cursor.execute(
        "SELECT ConfigurationVersionId FROM cfg.ConfigurationVersion "
        "WHERE PumpFamilyId=? AND IsCurrent=1", family_id
    ).fetchone()[0]

    cursor.execute(
        "DELETE FROM cfg.PumpModelReference WHERE PumpFamilyId=? AND ConfigurationVersionId=?",
        family_id, configuration_version_id,
    )
    insert_sql = (
        "INSERT INTO cfg.PumpModelReference "
        "(PumpFamilyId, ConfigurationVersionId, ModelIdentifier, SeriesCode, "
        " SizeCode, BaseIdentifier, IsActive, SourceWorksheet, SourceRow) "
        "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)"
    )
    # dedupe on (series,size) ΓÇö the UX index is (family,cv,series,size) WHERE IsActive=1
    model_by_key = {}
    for series, size, a_identifier, d_number, source_row in rows:
        model_by_key[(series.upper(), size.upper())] = (series.upper(), size.upper(), a_identifier, d_number, source_row)
    payload = [(family_id, configuration_version_id, a_identifier, series_code, size_code, d_number, "Pump Constraints", source_row)
               for (series_code, size_code, a_identifier, d_number, source_row) in model_by_key.values()]
    cursor.fast_executemany = True
    cursor.executemany(insert_sql, payload)
    connection.commit()
    print(f"[models] loaded {len(payload)} unique (series,size) rows into "
          f"cfg.PumpModelReference (family={family_id}, cv={configuration_version_id})")
    return len(payload)


# ---------------------------------------------------------------------------
# 2. Segment String->Code maps  (header-search per sheet)
# ---------------------------------------------------------------------------
def find_table(worksheet, scan_max=40):
    """Return (header_row1, perm_col0, code_col0) via header search for
    'Permutation' + 'Alphanumeric Code' in the same row. 1-based row, 0-based cols.
    Returns (None, None, None) if not found; (row, perm, None) if code missing."""
    for row_number in range(1, scan_max + 1):
        values = [worksheet.cell(row=row_number, column=column_number).value for column_number in range(1, 30)]
        permutation_column = code_column = None
        for column_index, value in enumerate(values):
            stripped_value = ("" if value is None else str(value)).strip().lower()
            if stripped_value == "permutation":
                permutation_column = column_index
            elif stripped_value == "alphanumeric code":
                code_column = column_index
        if permutation_column is not None:
            return row_number, permutation_column, code_column
    return None, None, None


def extract_segment_rows(workbook, segment):
    """Yield (source_id, source_row, combo_string, code, selections_dict) for a
    segment. selections_dict is keyed by CANONICAL Dean field code (None-mapped
    option columns are omitted from the dict but STILL included in the ComboString
    by their literal value, matching the resolver's positional _build_combo).

    For the Motor Frame sub-table (subtable mode) there is a single option leg
    (Frame Size) and the code lives in its own U column.
    """
    worksheet = workbook[segment["sheet"]]

    if "subtable" in segment:
        subtable = segment["subtable"]
        value_col_index, code_col_index, width = subtable["value_col"], subtable["code_col"], segment["width"]
        value_field = subtable["value_field"]
        header_row = subtable["header_row"]
        source_id = 0
        for row_index, row in enumerate(
            worksheet.iter_rows(min_row=header_row + 1, max_col=code_col_index + 1, values_only=True),
            start=header_row + 1,
        ):
            code = row[code_col_index] if code_col_index < len(row) else None
            if code is None or str(code).strip() == "":
                continue
            code_text = str(code).strip()
            if len(code_text) != width:
                continue
            part_value = row[value_col_index] if value_col_index < len(row) else None
            value_text = "" if part_value is None else str(part_value).strip()
            if value_text == "" or value_text.lower() in ("frame size", "alphanumeric code"):
                continue
            source_id += 1
            yield source_id, row_index, value_text, code_text, {value_field: value_text}
        return

    scan_max = segment.get("header_scan_max", 20)
    header_row, permutation_column, code_col_index = find_table(worksheet, scan_max)
    if header_row is None or code_col_index is None:
        return  # empty / header-only -> no rows
    option_columns = list(range(permutation_column + 1, code_col_index))
    headers = [("" if worksheet.cell(row=header_row, column=column_number + 1).value is None
                else str(worksheet.cell(row=header_row, column=column_number + 1).value).strip())
               for column_number in option_columns]
    # per-position canonical code (None if the header has no Dean field code)
    field_map = segment["field_map"]
    canonical_code_by_position = [field_map.get(header_text) for header_text in headers]
    width = segment["width"]
    max_col = code_col_index + 1

    source_id = 0
    for row_index, row in enumerate(
        worksheet.iter_rows(min_row=header_row + 1, max_col=max_col, values_only=True),
        start=header_row + 1,
    ):
        code = row[code_col_index] if code_col_index < len(row) else None
        if code is None:
            continue
        code_text = str(code).strip()
        if code_text == "" or code_text.lower() in ("alphanumeric code", "code"):
            continue
        if len(code_text) != width:  # mirrors SQL CHECK(LEN=ExpectedWidth)
            continue
        parts = []
        for column_number in option_columns:
            value = row[column_number] if column_number < len(row) else None
            stripped_value = "" if value is None else str(value).strip()
            # "Custom" is a customer-request (configure-to-order) choice; surface it
            # as the project's Contact-Factory marker C/F. Applied to BOTH the
            # ComboString/CombinationKey and the per-field SelectionsJson so the
            # numbering key, the config allow-list, and the resolver all agree with
            # the C/F option the configurator offers.
            if stripped_value.lower() == "custom":
                stripped_value = "C/F"
            parts.append(stripped_value)
        combo_string = "*".join(parts)
        while combo_string.endswith("*"):        # Module1/Module2 trailing-* trim
            combo_string = combo_string[:-1]
        if combo_string == "":
            continue
        selections = {}
        for i, part_value in enumerate(parts):
            field_code = canonical_code_by_position[i] if i < len(canonical_code_by_position) else None
            if field_code:
                selections[field_code] = part_value
        source_id += 1
        yield source_id, row_index, combo_string, code_text, selections


def load_segments(connection, workbook, dry_run: bool) -> dict:
    source_hash = sha256_file(WORKBOOK_PATH)
    counts = {}
    if dry_run:
        for segment in SEGMENTS:
            row_count = 0
            sample = None
            for unused_source_id, source_row, combo_string, code_text, unused_selections in extract_segment_rows(workbook, segment):
                row_count += 1
                if sample is None:
                    sample = (combo_string, code_text)
            counts[segment["segment_code"]] = row_count
            print(f"[segment] {segment['segment_code']:<22} {segment['sheet']:<24} "
                  f"width={segment['width']}  rows={row_count:,}  sample={sample}")
        print(f"[segment] unbuilt (retained gaps): {sorted(UNBUILT_SEGMENTS)}")
        return counts

    cursor = connection.cursor()
    # Idempotent + supersede: delete ALL prior DEAN batches (this-hash re-runs AND
    # the old-workbook batch, which is no longer authoritative). This keeps the
    # runtime store to exactly one current DEAN batch and prevents the resolver's
    # "TOP 1 ... Status='Loaded' ORDER BY ImportBatchId DESC" from ever seeing a
    # stale one. Fybroc batches (FamilyCode<>DEAN) are never touched.
    prior_batch_ids = [int(batch_row[0]) for batch_row in cursor.execute(
        "SELECT ImportBatchId FROM stg.SegmentCombinationImportBatch WHERE FamilyCode=?",
        FAMILY).fetchall()]
    for prior_batch_id in prior_batch_ids:
        cursor.execute("DELETE FROM stg.SegmentCombinationImport WHERE ImportBatchId=?", prior_batch_id)
        cursor.execute("DELETE FROM stg.SegmentCombinationImportBatch WHERE ImportBatchId=?", prior_batch_id)
    connection.commit()
    if prior_batch_ids:
        print(f"[segment] removed {len(prior_batch_ids)} prior DEAN batch(es): {prior_batch_ids}")

    batch_id = int(cursor.execute(
        "INSERT INTO stg.SegmentCombinationImportBatch "
        "(FamilyCode, SourceFile, SourceFileHash, ExpectedRowCount, Status) "
        "OUTPUT INSERTED.ImportBatchId VALUES (?, ?, ?, 0, 'Loading')",
        FAMILY, str(WORKBOOK_PATH.resolve()), source_hash,
    ).fetchone()[0])
    connection.commit()

    insert_sql = (
        "INSERT INTO stg.SegmentCombinationImport "
        "(ImportBatchId, FamilyCode, WorkbookRole, WorkbookName, WorksheetName, "
        " SegmentCode, SegmentName, SourceRow, SourceId, SegmentValue, "
        " ExpectedWidth, CombinationKey, SelectionsJson, SourceCellsJson, SourceProfile) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    cursor.fast_executemany = True
    total = 0
    for segment in SEGMENTS:
        row_buffer = []
        segment_row_count = 0
        for source_id, source_row, combo_string, code_text, selections in extract_segment_rows(workbook, segment):
            selections_json = json.dumps(selections, separators=(",", ":"))
            source_description = {"sheet": segment["sheet"], "row": source_row,
                        "mode": "subtable" if "subtable" in segment else "header_search"}
            cells_json = json.dumps(source_description, separators=(",", ":"))
            row_buffer.append((
                batch_id, FAMILY, "configuration_and_quote",
                WORKBOOK_PATH.name, segment["sheet"], segment["segment_code"], segment["segment_name"],
                source_row, source_id, code_text, segment["width"], combo_string, selections_json,
                cells_json, "dean_numbering_v01",
            ))
            if len(row_buffer) >= 2000:
                cursor.executemany(insert_sql, row_buffer)
                connection.commit()
                total += len(row_buffer)
                segment_row_count += len(row_buffer)
                row_buffer = []
        if row_buffer:
            cursor.executemany(insert_sql, row_buffer)
            connection.commit()
            total += len(row_buffer)
            segment_row_count += len(row_buffer)
        counts[segment["segment_code"]] = segment_row_count
        print(f"[segment] {segment['segment_code']:<22} loaded {segment_row_count:,} rows")

    cursor.execute(
        "UPDATE stg.SegmentCombinationImportBatch "
        "SET LoadedRowCount=?, ExpectedRowCount=?, Status='Loaded', "
        "    CompletedAt=SYSUTCDATETIME() WHERE ImportBatchId=?",
        total, total, batch_id,
    )
    connection.commit()
    print(f"[segment] DEAN batch {batch_id}: {total:,} total segment rows loaded")
    print(f"[segment] unbuilt (retained gaps, NOT loaded): {sorted(UNBUILT_SEGMENTS)}")
    counts["_batch_id"] = batch_id
    counts["_total"] = total
    return counts


def read_non_dean_counts(cursor):
    return {
        "SegmentCombinationImport": cursor.execute(
            "SELECT COUNT(*) FROM stg.SegmentCombinationImport WHERE FamilyCode<>?",
            FAMILY).fetchone()[0],
        "PumpModelReference": cursor.execute(
            "SELECT COUNT(*) FROM cfg.PumpModelReference WHERE PumpFamilyId<>"
            "(SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode=?)",
            FAMILY).fetchone()[0],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true",
                    help="parse + count only; no DB writes")
    args = parser.parse_args()

    if not WORKBOOK_PATH.exists():
        raise SystemExit(f"Workbook not found: {WORKBOOK_PATH}")

    print(f"Loading workbook {WORKBOOK_PATH} (read_only) ...", flush=True)
    workbook = load_workbook(WORKBOOK_PATH, read_only=True, data_only=True, keep_vba=False)

    connection = None if args.dry_run else pyodbc.connect(CONNECTION_STRING, autocommit=False)
    counts_before = None
    try:
        if connection is not None:
            counts_before = read_non_dean_counts(connection.cursor())
            print("pre non-DEAN:", counts_before)
        model_count = load_models(connection, workbook, args.dry_run)
        counts_by_segment = load_segments(connection, workbook, args.dry_run)
        if connection is not None:
            counts_after = read_non_dean_counts(connection.cursor())
            print("post non-DEAN:", counts_after)
            assert counts_before == counts_after, f"FYBROC rows changed! pre={counts_before} post={counts_after}"
            print("FYBROC unchanged.")
    finally:
        workbook.close()
        if connection is not None:
            connection.close()

    print("\n=== SUMMARY ===")
    print(f"models (A#/D#): {model_count}")
    for key, value in counts_by_segment.items():
        if not key.startswith("_"):
            print(f"  {key}: {value:,}")
    if "_total" in counts_by_segment:
        print(f"  TOTAL segment rows: {counts_by_segment['_total']:,} "
              f"(batch {counts_by_segment['_batch_id']})")
    print("DONE")


if __name__ == "__main__":
    main()
