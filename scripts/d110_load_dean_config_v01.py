"""D110 (re-base) — publish the Dean configuration model to SQL from the NEW
authoritative workbook workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm.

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

Run:  $env:PYTHONPATH="."; python scripts/d110_load_dean_config_v01.py [--dry-run]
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


def col_letter(i0):
    s = ""; c = i0 + 1
    while c > 0:
        c, r = divmod(c - 1, 26); s = chr(65 + r) + s
    return s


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


def read_flush_subfield_options(wb):
    """Read the Flush Plan Numbering OPTIONS block (header row 2, data rows 3..).

    Returns {canonical_code: [values...]} for the four flush SUB-fields only
    (routing / connections / temperature range / cooling media). 'Custom' is
    normalized to C/F (a configurable customer-request choice). Flush Plan
    itself is excluded here (per option (i) it stays per-model from Pump
    Constraints)."""
    ws = wb["Flush Plan Numbering"]
    rows = list(ws.iter_rows(min_row=1, max_row=min(ws.max_row, 25),
                             values_only=True))

    def cell(r0, c0):
        row = rows[r0] if 0 <= r0 < len(rows) else []
        return row[c0] if 0 <= c0 < len(row) else None

    # header row 2 (0-based idx 1); find each sub-field's column by its label
    hdr = rows[1] if len(rows) > 1 else ()
    col_code = {}
    for c0, v in enumerate(hdr):
        if v is None:
            continue
        code = FLUSH_SUBFIELD_HEADERS.get(str(v).strip().lower())
        if code:
            col_code[c0] = code

    out = {}
    for c0, code in col_code.items():
        vals = []
        for r0 in range(2, len(rows)):          # data rows 3..
            v = cell(r0, c0)
            if v is None or str(v).strip() == "":
                continue
            nv = _norm_value(code, str(v).strip())   # Custom -> C/F
            if nv not in vals:
                vals.append(nv)
        if vals:
            out[code] = vals
    return out


def _norm_value(field_code, value):
    v = str(value).strip()
    if field_code in ("BARRIER_PLAN", "FLUSH_PLAN") and v.upper().startswith("PLAN "):
        return "Plan " + v[5:]
    # "Custom" on the Pump Constraints sheet means a customer-specific option
    # OUTSIDE the standard offering (configure-to-order). We surface it with the
    # project's Contact-Factory marker C/F so it is clearly an engage-factory
    # placeholder rather than a selectable standard value; the downstream logic
    # that quotes/numbers a C/F selection is a pending-engineering item. Applied
    # uniformly to BOTH the per-model option rows AND the codependency allow-tuple
    # legs (both flow through here), so enforcement stays consistent. Dean-only.
    if v.lower() == "custom":
        return "C/F"
    return v


# ---------------------------------------------------------------------------
# Read Pump Constraints (per-model STD/X applicability matrix).
# Row 2 = group headers (option field), row 3 = per-value headers + A/B/C identity,
# data rows 4..209. Assign each value column to the nearest group header at/left.
# ---------------------------------------------------------------------------
def read_pump_constraints(wb):
    ws = wb["Pump Constraints"]
    rows = list(ws.iter_rows(min_row=1, max_row=ws.max_row, values_only=True))

    def cell(row, idx1):  # idx1 = 1-based col
        return row[idx1 - 1] if 0 <= idx1 - 1 < len(row) else None

    row2, row3 = rows[1], rows[2]
    ncol = max(len(row2), len(row3))

    # group header positions (row2)
    group_at = {}
    for c in range(1, ncol + 1):
        v = cell(row2, c)
        if v is not None and str(v).strip():
            group_at[c] = str(v).strip()
    group_cols = sorted(group_at)

    def group_for(col):
        g = None
        for gc in group_cols:
            if gc <= col:
                g = group_at[gc]
            else:
                break
        return g

    # identity columns (row3): A Number / Series / Size
    id_cols = {}
    for c in range(1, ncol + 1):
        v = cell(row3, c)
        if v is None:
            continue
        h = str(v).strip().lower()
        if h == "a number":
            id_cols["a"] = c
        elif h == "series":
            id_cols["series"] = c
        elif h == "size":
            id_cols["size"] = c

    # value columns: row3 has a value header AND the group maps to a canonical code
    col_to_code = {}
    col_to_value = {}
    field_domains = {}
    unmapped = set()
    for c in range(1, ncol + 1):
        vh = cell(row3, c)
        if vh is None or str(vh).strip() == "":
            continue
        if c in id_cols.values():
            continue
        group = group_for(c)
        if group is None:
            continue
        code = norm_label(group)
        if code is None:
            unmapped.add(group)
            continue
        val = str(vh).strip()
        col_to_code[c] = code
        col_to_value[c] = val
        field_domains.setdefault(code, []).append(val)

    # models: data rows 4.. while A Number present
    models = []
    ac = id_cols.get("a"); sc = id_cols.get("series"); zc = id_cols.get("size")
    for r in rows[3:]:
        anum = cell(r, ac) if ac else None
        ser = cell(r, sc) if sc else None
        size = cell(r, zc) if zc else None
        if ser is None or str(ser).strip() == "":
            continue
        cells = {}
        for c, code in col_to_code.items():
            m = cell(r, c)
            mm = str(m).strip().upper() if m is not None else ""
            if mm in ("STD", "X"):
                cells.setdefault(code, {})[col_to_value[c]] = mm
        models.append({"a": str(anum).strip() if anum else "",
                       "series": str(ser).strip(),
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


def _codep_is_note(v):
    s = str(v).strip()
    if s == "?":                       # revised sheet: disallow/exception marker, not a leg value
        return True
    return len(s) > 40 or s.lower().startswith(
        ("if ", "no ", "when ", "look ", "reference ", "refer ", "cannot "))


def read_codependencies(wb):
    """Return a list of allow tuples: each = [(code, value), ...] (2..4 legs).

    Revised layout (PumpConfiguration_Logic_0.1): field-label headers on ROW 8
    (CODEP_HEADER_ROW); column groups separated by blank columns; sub-blocks
    restart with a fresh header row inside a group. Data rows run from the header
    row downward. Seal-field tuples are filtered downstream (SEAL_CODEP_FIELDS,
    option A deferral) — this parser returns ALL tuples it finds."""
    ws = wb["Codependencies"]
    rows = list(ws.iter_rows(min_row=1, max_row=ws.max_row, values_only=True))
    ncol = ws.max_column
    hdr_h = rows[CODEP_HEADER_ROW - 1] if len(rows) >= CODEP_HEADER_ROW else ()

    def cell(rn, ci):
        r = rows[rn - 1] if rn - 1 < len(rows) else None
        return r[ci] if r and ci < len(r) else None

    # contiguous header groups on the header row
    groups = []
    c = 0
    while c < ncol:
        if c < len(hdr_h) and hdr_h[c] is not None and str(hdr_h[c]).strip():
            start = c
            while c < ncol and c < len(hdr_h) and hdr_h[c] is not None and str(hdr_h[c]).strip():
                c += 1
            groups.append(list(range(start, c)))
        else:
            c += 1

    group_hdr_labels = {str(hdr_h[c2]).strip().lower()
                        for grp in groups for c2 in grp if c2 < len(hdr_h) and hdr_h[c2]}
    valid_hdr = _CODEP_HEADER_LABELS | group_hdr_labels

    tuples = []
    for cols in groups:
        tname = "Codep_" + col_letter(cols[0])

        def is_header_row(rn):
            got = False
            for ci in cols:
                v = cell(rn, ci)
                if v is None or str(v).strip() == "":
                    continue
                got = True
                if norm_label(v) is None and str(v).strip().lower() != "series":
                    return False
                if str(v).strip().lower() not in valid_hdr:
                    return False
            return got

        cur_codes = None  # {col_idx: code} from the most recent header row
        for rn in range(CODEP_HEADER_ROW, len(rows) + 1):
            if is_header_row(rn):
                cur_codes = {}
                for ci in cols:
                    v = cell(rn, ci)
                    if v is not None and str(v).strip():
                        code = "SERIES" if str(v).strip().lower() == "series" else norm_label(v)
                        if code:
                            cur_codes[ci] = code
                continue
            if not cur_codes:
                continue
            legs = []
            bad = False
            for ci, code in cur_codes.items():
                v = cell(rn, ci)
                if v is None or str(v).strip() == "":
                    continue
                if _codep_is_note(v):
                    bad = True
                    break
                legs.append((code, str(v).strip()))
            if bad or len(legs) < 2:
                continue
            tuples.append((tname, legs))
    return tuples


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    print(f"Loading {WB_PATH} ...", flush=True)
    wb = load_workbook(WB_PATH, data_only=True, read_only=True)
    models, field_domains, unmapped = read_pump_constraints(wb)
    codeps = read_codependencies(wb)
    flush_sub = read_flush_subfield_options(wb)
    wb.close()

    series_set = sorted({m["series"] for m in models})
    n_std = sum(1 for m in models for vm in m["cells"].values()
                for mk in vm.values() if mk == "STD")
    print(f"Pump Constraints: {len(models)} models, {len(series_set)} series, "
          f"{len(field_domains)} mapped option fields, {n_std} STD cells")
    if unmapped:
        print(f"  UNMAPPED group headers (skipped): {unmapped}")
    print(f"Codependencies: {len(codeps)} driver->dependent allow tuples")
    print(f"Flush sub-field options: "
          f"{ {k: len(v) for k, v in flush_sub.items()} }")

    from collections import Counter
    leg_dist = Counter(len(legs) for _, legs in codeps)
    print(f"  codep leg-count distribution: {dict(leg_dist)}")
    if args.dry_run:
        print("\n[dry-run] sample models:")
        for m in models[:3]:
            print(f"  {m['a']} {m['series']} {m['size']}: "
                  f"{sum(len(v) for v in m['cells'].values())} option cells, "
                  f"fields={list(m['cells'])[:6]}...")
        print("[dry-run] sample codep tuples:")
        for t in codeps[:4] + codeps[-2:]:
            print("  ", t[0], t[1])
        print("[dry-run] flush sub-field domains:")
        for k, v in flush_sub.items():
            print("  ", k, v)
        return

    conn = pyodbc.connect(CS, autocommit=True); c = conn.cursor()
    dean = c.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    pub = c.execute("SELECT TOP 1 MetadataPublicationId FROM cfg.MetadataPublication "
                    "WHERE Status='Active' ORDER BY ActivatedAt DESC").fetchone()[0]
    print(f"DEAN family id={dean}  active publication id={pub}")

    fy = {t: c.execute(f"SELECT COUNT(*) FROM cfg.{t} WHERE PumpFamilyId<>?", dean).fetchone()[0]
          for t in ("FeasibleConstraint", "ConstraintFieldMap", "SeriesFieldOption")}
    print("pre non-DEAN:", fy)

    c.execute("DELETE FROM cfg.FeasibleConstraint WHERE PumpFamilyId=?", dean)
    c.execute("DELETE FROM cfg.ConstraintFieldMap WHERE PumpFamilyId=?", dean)
    c.execute("DELETE FROM cfg.SeriesFieldOption WHERE PumpFamilyId=?", dean)

    # ConstraintFieldMap: canonical code -> code (identity map; the constraint
    # legs already use canonical codes now). Includes SERIES (a valid constraint
    # leg though not an option field). Built AFTER seal-vocab filtering below, so
    # it covers exactly the enforced codes — computed here from the full set is
    # fine (extra map rows are harmless), but we recompute post-filter for clarity.
    seen_codes = sorted({code for _, legs in codeps for code, _ in legs})
    for code in seen_codes:
        c.execute("INSERT INTO cfg.ConstraintFieldMap (ConstraintFieldName, SFOFieldCode, PumpFamilyId) "
                  "VALUES (?, ?, ?)", code, code, dean)
    print(f"ConstraintFieldMap: {len(seen_codes)} DEAN rows")

    def insert_sfo(code, value, series_code, size_code, is_std, marker):
        c.execute(
            "INSERT INTO cfg.SeriesFieldOption "
            "(MetadataPublicationId, PumpFamilyId, SourceFieldCode, FieldCode, OptionValue, "
            " SeriesCode, SizeCode, WorkbookName, WorksheetName, SourceRow, SourceFieldCell, "
            " SourceValueCell, SourceSeriesCell, IsActive, CreatedAt, SelectionMarker, IsStandard) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, SYSUTCDATETIME(), ?, ?)",
            pub, dean, code, code, value, series_code, size_code, WORKBOOK,
            "Pump Constraints", 0, "", "", "", marker, 1 if is_std else 0,
        )

    n_sfo = 0
    for m in models:
        for code, valmap in m["cells"].items():
            for value, marker in valmap.items():
                insert_sfo(code, _norm_value(code, value), m["series"], m["size"],
                           marker == "STD", marker)
                n_sfo += 1
    print(f"SeriesFieldOption: {n_sfo} per-model rows")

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
    series_list = sorted({m["series"] for m in models})
    n_flush = 0
    for ser in series_list:
        for code, vals in flush_sub.items():
            for v in vals:
                insert_sfo(code, v, ser, None, False, "X")
                n_flush += 1
        # C/F as an always-available configurable Flush Plan choice
        insert_sfo("FLUSH_PLAN", "C/F", ser, None, False, "X")
        n_flush += 1
    print(f"SeriesFieldOption: +{n_flush} series-level flush rows "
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
    codeps_enforced = [(t, legs) for (t, legs) in codeps
                       if not any(code in SEAL_CODEP_FIELDS for code, _ in legs)]
    n_seal_skipped = len(codeps) - len(codeps_enforced)
    print(f"Codependencies: {len(codeps_enforced)} enforced, "
          f"{n_seal_skipped} seal-vocab tuples skipped (pending engineering A1)")
    codeps = codeps_enforced

    # FeasibleConstraint: ROW-ALIGNED multi-leg (2..4) Allowed tuples.
    n_fc = 0
    for tname, legs in codeps:
        legs4 = legs[:4] + [(None, None)] * (4 - len(legs))
        (o1f, o1v), (o2f, o2v), (o3f, o3v), (o4f, o4v) = legs4
        c.execute(
            "INSERT INTO cfg.FeasibleConstraint "
            "(TableName, Option1Field, Option1Value, Option2Field, Option2Value, "
            " Option3Field, Option3Value, Option4Field, Option4Value, "
            " Allowed, SeriesApplicability, Description, PumpFamilyId) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Allowed', 'ALL_SERIES', ?, ?)",
            tname,
            o1f, (_norm_value(o1f, o1v) if o1f else None),
            o2f, (_norm_value(o2f, o2v) if o2f else None),
            o3f, (_norm_value(o3f, o3v) if o3f else None),
            o4f, (_norm_value(o4f, o4v) if o4f else None),
            f"Dean codependency {tname}", dean,
        )
        n_fc += 1
    enforced_dist = Counter(len(legs) for _, legs in codeps)
    print(f"FeasibleConstraint: {n_fc} DEAN allow tuples (enforced legs: {dict(enforced_dist)})")

    # SEAL OPTIONS: SealNumbering.xlsx 'Master' is the authority for the seal
    # selection options and replaces the Pump Constraints seal options.
    # MOTOR OPTIONS: Motor Numbering.xlsm 'Pricing' A1:AC72 (the full DEAN SFO
    # rebuild above would otherwise leave the motor option fields empty).
    from load_dean_motor_options import apply_motor_options
    print("Motor options:", apply_motor_options(c, dean, pub))

    from load_dean_seal_master import apply_master_options
    print("Seal options (Master vocabulary, Pump Constraints offer/STD):",
          apply_master_options(c, dean, pub, models=models))

    fy2 = {t: c.execute(f"SELECT COUNT(*) FROM cfg.{t} WHERE PumpFamilyId<>?", dean).fetchone()[0]
           for t in ("FeasibleConstraint", "ConstraintFieldMap", "SeriesFieldOption")}
    print("post non-DEAN:", fy2)
    assert fy == fy2, "FYBROC rows changed!"
    print("FYBROC unchanged. DONE.")
    conn.close()


if __name__ == "__main__":
    main()
