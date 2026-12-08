"""Purpose: Load the Dean Motor Numbering workbook: the MOTOR_SPEC combinations, the motor option fields
and the motor prices, all DEAN-only and additive to the frozen Fybroc data.
Source / inputs: workbooks/Dean/Motor Numbering.xlsm, sheet 'Pricing' (options block and combinations,
ranges below).
Outputs / side effects: with --dry-run, read-only (prints counts). Otherwise WRITES TO THE DATABASE:
appends MOTOR_SPEC rows to the current Loaded DEAN batch in stg.SegmentCombinationImport (and updates
the batch LoadedRowCount), canonicalizes DEAN FRAME_SIZE and loads the motor fields in
cfg.SeriesFieldOption (via load_dean_motor_options.apply_motor_options), and reloads price.DeanMotorPrice.
Run: uv run python scripts/load_dean_motor_numbering.py [--dry-run]   (needs a Loaded DEAN batch from
load_dean_identifier_to_sql.py)
Exit code: 0 on success; SystemExit if the workbook or the DEAN batch is missing; the run asserts that
Fybroc watermarks are unchanged.

This REPLACES the old frame-only Dean motor with the authoritative multi-field
motor spec from engineering's new workbook. Three loads, all DEAN-only and
additive to the frozen Fybroc data:

  1. MOTOR_SPEC segment -> stg.SegmentCombinationImport (APPENDED to the CURRENT
     Loaded DEAN batch; the main identifier loader owns the batch and we do not
     supersede it). Each of the 34,082 enumerated motor combinations becomes one
     row: SegmentValue = the 4-char Combined Alphanumeric Code (brand letter +
     3-char base), CombinationKey = '*'-joined spec values in MOTOR_SPEC field
     order, SelectionsJson = {field_code: value}. This is the motor allow-list +
     numbering source the resolver reads.

  2. Motor option fields -> cfg.SeriesFieldOption (DEAN, series-level for every
     Dean series). The allowed values are DERIVED FROM THE COMBINATIONS (the
     enumerated reality), not the thin options header - e.g. Voltage really has
     6 values in the combos, not the 1 the header shows. STD = first value seen.

  3. Motor price -> price.DeanMotorPrice (new additive table), keyed by the
     unique 4-char code: numeric Amount where the workbook has a number,
     IsContactFactory=1 where the workbook says 'C.F.' (491 numeric / 33,591 C.F.).

Source ranges (sheet 'Pricing'):
  - Options block : Q1:AC72    (field headers; values come from the combos)
  - Combinations  : R98:AD34179 (header labels on row 95; R=Permutation,
                    S..AB spec, AC code, AD price or C.F.)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pyodbc
from openpyxl import load_workbook

CONN = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
    "Encrypt=yes;TrustServerCertificate=yes;"
)
WB_PATH = Path("workbooks/Dean/Motor Numbering.xlsm")
FAMILY = "DEAN"
SEGMENT_CODE = "MOTOR_SPEC"
SEGMENT_NAME = "Motor Spec"
CODE_WIDTH = 4

# Combos block (sheet 'Pricing', 1-based columns R..AD). Header row 95 (labels
# verified); selectable combinations are rows 98..34179 (owner, 2026-08-27).
# Rows 96-97 are NOT combinations to load.
COMBO_HEADER_ROW = 95
COMBO_FIRST_DATA_ROW = 98
COMBO_LAST_DATA_ROW = 34179
# Spec columns S..AB (19..28) in combos column order == MOTOR_SPEC field order.
SPEC_COLS = list(range(19, 29))            # S..AB
COL_PERMUTATION = 18                       # R   workbook Permutation (not unique; info only)
COL_COMBINED = 29                          # AC  Combined Alphanumeric Code
COL_PRICE = 30                             # AD  Price

# combos spec header label -> canonical Dean motor field code (MOTOR_SPEC order).
HEADER_TO_FIELD = {
    "Motor": "MOTOR",
    "Motor Control": "MOTOR_CONTROL",
    "Frame Size": "FRAME_SIZE",
    "Rated Speed": "RATED_SPEED",
    "Rated Power": "RATED_POWER",
    "Voltage": "VOLTAGE",
    "Phase/Frequency": "PHASE_FREQUENCY",
    "Enclosure": "ENCLOSURE",
    "Efficiency": "EFFICIENCY",
    "Brand": "BRAND",
}
# Canonical field order for the MOTOR_SPEC CombinationKey (== SPEC_COLS order).
MOTOR_FIELD_ORDER = [
    "MOTOR", "MOTOR_CONTROL", "FRAME_SIZE", "RATED_SPEED", "RATED_POWER",
    "VOLTAGE", "PHASE_FREQUENCY", "ENCLOSURE", "EFFICIENCY", "BRAND",
]

# Motor option fields loaded fresh into cfg.SeriesFieldOption. FRAME_SIZE is
# EXCLUDED: it already exists per-series (from Pump Constraints applicability) and
# is only CANONICALIZED in place (UPPER + VP->HP) so its values match the motor
# combos - its per-series applicable set is preserved, never replaced.
MOTOR_OPTION_FIELDS = [f for f in MOTOR_FIELD_ORDER if f != "FRAME_SIZE"]


def canon_frame(value):
    """Canonical FRAME_SIZE form (engineering rule): UPPERCASE + VP->HP suffix,
    so 143t / 143VP both become 143HP's sibling 143T-family codes. Applied to the
    motor combos AND the existing DB FRAME_SIZE values so they match."""
    import re
    upper_value = str(value).strip().upper()
    return re.sub(r"VP$", "HP", upper_value)


def _s(value):
    return "" if value is None else str(value).strip()


wb_perm: dict = {}   # source_row -> workbook Permutation (R), for traceability only


def read_combos(workbook):
    """Yield (source_id, source_row, combo_key, code, selections, price_raw) for
    every enumerated motor combination. price_raw is the raw AD cell (number or
    the text 'C.F.')."""
    worksheet = workbook["Pricing"]
    # verify header order matches HEADER_TO_FIELD expectation
    header_by_column = {}
    for row in worksheet.iter_rows(min_row=COMBO_HEADER_ROW, max_row=COMBO_HEADER_ROW,
                            min_col=1, max_col=COL_PRICE, values_only=True):
        for column_number, value in enumerate(row, 1):
            header_by_column[column_number] = _s(value)
    fields = []
    for column in SPEC_COLS:
        label = header_by_column.get(column, "")
        field_code = HEADER_TO_FIELD.get(label)
        if field_code is None:
            raise SystemExit(f"Unexpected combos header at col {column}: {label!r}")
        fields.append(field_code)
    if fields != MOTOR_FIELD_ORDER:
        raise SystemExit(f"Combo field order mismatch: {fields} != {MOTOR_FIELD_ORDER}")

    source_id = 0
    for source_row, row in enumerate(
        worksheet.iter_rows(min_row=COMBO_FIRST_DATA_ROW, max_row=COMBO_LAST_DATA_ROW,
                     min_col=1, max_col=COL_PRICE, values_only=True),
        start=COMBO_FIRST_DATA_ROW,
    ):
        code = _s(row[COL_COMBINED - 1])
        if code == "":
            continue
        if len(code) != CODE_WIDTH:
            raise SystemExit(f"row {source_row}: code {code!r} width != {CODE_WIDTH}")
        parts = []
        selections = {}
        for field_index, column in enumerate(SPEC_COLS):
            cell_value = _s(row[column - 1])
            field_code = MOTOR_FIELD_ORDER[field_index]
            # Canonicalize the frame to match the DB FRAME_SIZE values (UPPER+VP->HP).
            # The motor combos already use the canonical form, but normalize anyway
            # so the CombinationKey and SelectionsJson are consistent with the
            # resolver's canonicalized selection value.
            if field_code == "FRAME_SIZE":
                cell_value = canon_frame(cell_value)
            parts.append(cell_value)
            selections[field_code] = cell_value
        combo_key = "*".join(parts)
        price_raw = row[COL_PRICE - 1]
        wb_perm[source_row] = row[COL_PERMUTATION - 1]
        source_id += 1
        yield source_id, source_row, combo_key, code, selections, price_raw


def regenerate_permutations(rows):
    """The workbook Permutation column (R) is NOT a unique key (one value per
    spec, repeated for every brand). Regenerate our own permutation number:
    walk the rows in sheet order, keep the EARLIER row when the same spec (all
    10 values) or the same code repeats, discard later ones, and number the kept
    rows 1..N increasing. Returns (rows_with_new_ids, n_dup_spec, n_dup_code);
    each row keeps the shape (perm_no, source_row, combo_key, code, selections, price)."""
    seen_key, seen_code, kept_rows = set(), set(), []
    n_dup_spec = n_dup_code = 0
    for _old_id, source_row, combo_key, code, selections, price_raw in rows:
        if combo_key in seen_key:
            n_dup_spec += 1
            continue
        if code in seen_code:
            n_dup_code += 1
            continue
        seen_key.add(combo_key)
        seen_code.add(code)
        kept_rows.append((len(kept_rows) + 1, source_row, combo_key, code, selections, price_raw))
    return kept_rows, n_dup_spec, n_dup_code


def _price_num(price_raw):
    """(amount, is_cf): numeric amount or None, and whether it's Contact Factory."""
    if isinstance(price_raw, (int, float)):
        return float(price_raw), False
    price_text = _s(price_raw).upper().replace(".", "").replace(" ", "")
    # 'C.F.' / 'CF' => contact factory
    if price_text in ("CF", ""):
        return None, True
    # any other text: try to parse a number, else treat as C.F.
    try:
        return float(str(price_raw).replace(",", "").replace("$", "").strip()), False
    except ValueError:
        return None, True


def current_dean_batch(cursor):
    row = cursor.execute(
        "SELECT TOP 1 ImportBatchId FROM stg.SegmentCombinationImportBatch "
        "WHERE FamilyCode=? AND Status='Loaded' ORDER BY ImportBatchId DESC", FAMILY
    ).fetchone()
    return int(row[0]) if row else None


def active_pub(cursor):
    return int(cursor.execute(
        "SELECT TOP 1 MetadataPublicationId FROM cfg.MetadataPublication "
        "WHERE Status='Active' ORDER BY ActivatedAt DESC").fetchone()[0])


def dean_series(cursor):
    """Dean series codes (authoritative from cfg.PumpModelReference, family-scoped).
    Used to attach the motor option fields at series level and to scope the
    Fybroc-isolation watermark (non-Dean series)."""
    family_id = cursor.execute(
        "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode=?", FAMILY
    ).fetchone()[0]
    rows = cursor.execute(
        "SELECT DISTINCT SeriesCode FROM cfg.PumpModelReference "
        "WHERE PumpFamilyId=? AND IsActive=1", family_id
    ).fetchall()
    return family_id, sorted({row[0] for row in rows})


def fybroc_watermarks(cursor, publication_id, dean_series_set):
    """Isolation watermark: Fybroc rows that MUST be unchanged. Family is the
    authoritative discriminator: Fybroc = PumpFamilyId <> DEAN's id (NOT a series
    heuristic). This is what every Dean-only write must leave untouched."""
    dean_family_id = cursor.execute(
        "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode=?", FAMILY).fetchone()[0]
    return {
        "FeasibleConstraint": cursor.execute(
            "SELECT COUNT(*) FROM cfg.FeasibleConstraint").fetchone()[0],
        "SeriesFieldOption_nonDEAN": cursor.execute(
            "SELECT COUNT(*) FROM cfg.SeriesFieldOption "
            "WHERE MetadataPublicationId=? AND PumpFamilyId<>?", publication_id, dean_family_id).fetchone()[0],
        "SegmentCombinationImport_nonDEAN": cursor.execute(
            "SELECT COUNT(*) FROM stg.SegmentCombinationImport WHERE FamilyCode<>?",
            FAMILY).fetchone()[0],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not WB_PATH.exists():
        raise SystemExit(f"Workbook not found: {WB_PATH}")

    print(f"Loading {WB_PATH} (read_only) ...", flush=True)
    workbook = load_workbook(WB_PATH, read_only=True, data_only=True, keep_vba=False)

    combos, n_dup_spec, n_dup_code = regenerate_permutations(list(read_combos(workbook)))
    print(f"[motor] permutations regenerated 1..{len(combos)} in sheet order "
          f"(workbook column R is not unique); duplicate spec rows discarded: {n_dup_spec}, "
          f"duplicate codes discarded: {n_dup_code}")
    workbook.close()
    combo_count = len(combos)
    numeric = sum(1 for *_, price_raw in combos if _price_num(price_raw)[1] is False)
    contact_factory_count = combo_count - numeric
    # derive per-field allowed values (in first-seen order) from the combos
    field_values: dict[str, list[str]] = {field_code: [] for field_code in MOTOR_FIELD_ORDER}
    seen: dict[str, set] = {field_code: set() for field_code in MOTOR_FIELD_ORDER}
    for _source_id, _source_row, _combo_key, _code, combo_selections, _price_raw in combos:
        for field_code in MOTOR_FIELD_ORDER:
            value = combo_selections[field_code]
            if value and value not in seen[field_code]:
                seen[field_code].add(value)
                field_values[field_code].append(value)

    print(f"[motor] combos parsed: {combo_count:,}  numeric price: {numeric}  C.F.: {contact_factory_count}")
    for field_code in MOTOR_FIELD_ORDER:
        print(f"[motor] field {field_code:<16} values={len(field_values[field_code])}")

    if args.dry_run:
        print("[dry-run] no DB writes.")
        print("sample combo:", combos[0][2], "->", combos[0][3],
              "price", combos[0][5])
        return

    connection = pyodbc.connect(CONN, autocommit=False)
    cursor = connection.cursor()
    publication_id = active_pub(cursor)
    family_id, series_list = dean_series(cursor)
    dean_series_set = set(series_list)
    watermarks_before = fybroc_watermarks(cursor, publication_id, dean_series_set)
    print("pre Fybroc watermarks:", watermarks_before)

    batch_id = current_dean_batch(cursor)
    if batch_id is None:
        raise SystemExit("No Loaded DEAN segment batch found - run "
                         "load_dean_identifier_to_sql.py first.")
    print(f"[motor] appending MOTOR_SPEC into current DEAN batch {batch_id}")

    # --- idempotency: remove any prior MOTOR_SPEC rows in this batch ---
    cursor.execute("DELETE FROM stg.SegmentCombinationImport "
                "WHERE ImportBatchId=? AND SegmentCode=?", batch_id, SEGMENT_CODE)
    connection.commit()

    insert_combo_sql = (
        "INSERT INTO stg.SegmentCombinationImport "
        "(ImportBatchId, FamilyCode, WorkbookRole, WorkbookName, WorksheetName, "
        " SegmentCode, SegmentName, SourceRow, SourceId, SegmentValue, "
        " ExpectedWidth, CombinationKey, SelectionsJson, SourceCellsJson, SourceProfile) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    )
    cursor.fast_executemany = True
    insert_rows = []
    loaded = 0
    for source_id, source_row, combo_key, code, selections, _price_raw in combos:
        selections_json = json.dumps(selections, separators=(",", ":"))
        cells_json = json.dumps({"sheet": "Pricing", "row": source_row, "mode": "motor_combos",
                                 "permutation_no": source_id,
                                 "workbook_permutation": wb_perm.get(source_row)},
                                separators=(",", ":"))
        insert_rows.append((batch_id, FAMILY, "configuration_and_quote", WB_PATH.name,
                    "Pricing", SEGMENT_CODE, SEGMENT_NAME, source_row, source_id, code,
                    CODE_WIDTH, combo_key, selections_json, cells_json, "dean_motor_numbering"))
        if len(insert_rows) >= 2000:
            cursor.executemany(insert_combo_sql, insert_rows); connection.commit(); loaded += len(insert_rows); insert_rows = []
    if insert_rows:
        cursor.executemany(insert_combo_sql, insert_rows); connection.commit(); loaded += len(insert_rows)
    # Set the batch LoadedRowCount to the ACTUAL current row count for this batch
    # (idempotent: safe to re-run without double-counting).
    cursor.execute("UPDATE b SET b.LoadedRowCount = x.cnt "
                "FROM stg.SegmentCombinationImportBatch b "
                "CROSS APPLY (SELECT COUNT(*) cnt FROM stg.SegmentCombinationImport "
                "             WHERE ImportBatchId=?) x WHERE b.ImportBatchId=?",
                batch_id, batch_id)
    connection.commit()
    print(f"[motor] MOTOR_SPEC rows loaded: {loaded:,}")

    # --- 2a) CANONICALIZE existing FRAME_SIZE in place (UPPER + VP->HP).
    # Preserves each series' applicable frame SET; only renames values so they
    # match the motor combos. De-duplicates if a canonical form now collides
    # (e.g. '143t' and '143T' -> one '143T'); keeps IsStandard if any source row
    # was standard. DEAN series only; Fybroc FRAME_SIZE (other series) untouched.
    frame_rows = cursor.execute(
        "SELECT SeriesFieldOptionId, SeriesCode, SizeCode, OptionValue, IsStandard "
        "FROM cfg.SeriesFieldOption "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? AND FieldCode='FRAME_SIZE'",
        publication_id, family_id).fetchall()
    # group by (series, size, canonical value). The query is already DEAN-family
    # scoped; the dean_series_set guard is a belt-and-suspenders second filter.
    canon_map: dict = {}
    for sfo_id, series_code, size_code, val, is_standard in frame_rows:
        if series_code not in dean_series_set:
            continue  # never touch non-Dean FRAME_SIZE
        key = (series_code, size_code, canon_frame(val))
        frame_group = canon_map.setdefault(key, {"ids": [], "std": 0})
        frame_group["ids"].append(sfo_id)
        frame_group["std"] = frame_group["std"] or (1 if is_standard else 0)
    frame_canon_updated = 0
    frame_canon_deleted = 0
    for (series_code, size_code, canonical_value), frame_group in canon_map.items():
        keep = frame_group["ids"][0]
        cursor.execute("UPDATE cfg.SeriesFieldOption SET OptionValue=?, IsStandard=? "
                    "WHERE SeriesFieldOptionId=?", canonical_value, frame_group["std"], keep)
        frame_canon_updated += 1
        for dup in frame_group["ids"][1:]:
            cursor.execute("DELETE FROM cfg.SeriesFieldOption WHERE SeriesFieldOptionId=?", dup)
            frame_canon_deleted += 1
    connection.commit()
    print(f"[motor] FRAME_SIZE canonicalized (Dean): {frame_canon_updated} kept, "
          f"{frame_canon_deleted} case/VP dupes merged (applicability preserved)")

    # --- 2b) the 9 motor option fields: authority is the Pricing options block
    #         A1:AC72 (load_dean_motor_options.py; Motor STD = 'Included'). ---
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
    from load_dean_motor_options import apply_motor_options
    print("[motor] option fields:", apply_motor_options(cursor, family_id, publication_id))
    connection.commit()
    # --- 3) price.DeanMotorPrice (create + load) ---
    cursor.execute("""
        IF OBJECT_ID('price.DeanMotorPrice','U') IS NULL
        CREATE TABLE price.DeanMotorPrice(
            MotorCode char(4) NOT NULL PRIMARY KEY,
            Amount decimal(19,4) NULL,
            IsContactFactory bit NOT NULL,
            Brand nvarchar(50) NULL,
            SourceRow int NULL,
            LoadedAt datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME()
        );
    """)
    connection.commit()
    cursor.execute("IF COL_LENGTH('price.DeanMotorPrice','PermutationNo') IS NULL "
                "ALTER TABLE price.DeanMotorPrice ADD PermutationNo int NULL;")
    connection.commit()
    cursor.execute("DELETE FROM price.DeanMotorPrice;")
    connection.commit()
    insert_price_sql = ("INSERT INTO price.DeanMotorPrice "
            "(MotorCode, Amount, IsContactFactory, Brand, SourceRow, PermutationNo) VALUES (?,?,?,?,?,?)")
    price_rows = []
    for perm_no, source_row, _combo_key, code, combo_selections, price_raw in combos:
        amount, is_cf = _price_num(price_raw)
        price_rows.append((code, amount, 1 if is_cf else 0, combo_selections.get("BRAND"), source_row, perm_no))
    cursor.fast_executemany = True
    for i in range(0, len(price_rows), 2000):
        cursor.executemany(insert_price_sql, price_rows[i:i + 2000]); connection.commit()
    print(f"[motor] DeanMotorPrice rows: {len(price_rows):,} "
          f"(numeric {numeric} / C.F. {contact_factory_count})")

    watermarks_after = fybroc_watermarks(cursor, publication_id, dean_series_set)
    print("post Fybroc watermarks:", watermarks_after)
    assert watermarks_before == watermarks_after, f"FYBROC watermarks changed! pre={watermarks_before} post={watermarks_after}"
    print("FYBROC unchanged.")
    connection.close()
    print("DONE")


if __name__ == "__main__":
    main()
