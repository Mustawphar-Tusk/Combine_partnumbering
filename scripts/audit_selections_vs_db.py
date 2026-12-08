"""Audit the Fybroc Selections X/STD grid against the live DB, all fields and all 10 series.

Purpose:
  Reproduces load_all_series.py's transform EXACTLY (field_code = UPPER, spaces
  and hyphens -> '_'; option value = lowercased; V6 flange authority drops
  DIN/JIS for series outside 1500/1530/1600/1630), then diffs the resulting
  "expected" (field_code, option_value, series, is_standard) set against the live
  cfg.SeriesFieldOption for the active publication.

  Any difference reported here is an UNEXPECTED divergence between the Rev0.4
  Selections authority (+ documented V6 flange rule) and the runtime DB. An empty
  diff is a clean bill of health.

  Rev0.4 SUPERSEDES Rev0.3 as the authoritative Fybroc config source (2026-08-26).
  The Selections X/STD grid over the enforced range is byte-identical between the
  two revisions (verified in docs/evidence/REV04_CONSTRAINTS/), so this audit's
  expectations are unchanged in content; the authority reference is updated.

Source / inputs:
  - workbooks/Fybroc/Fybroc Configuration Rev0.4.xlsx, sheet "Selections",
    header series in row 1 columns D:M, question/answer in columns B/C, rows 2-678.
  - DB (PumpConfiguratorDB): cfg.MetadataPublication (Status='Active'),
    cfg.PumpFamily (FYBROC), cfg.SeriesFieldOption (scoped to the FYBROC family).

Outputs / side effects:
  Read-only against the DB. Prints a report and writes
  docs/evidence/F120/FYBROC_SELECTIONS_DB_AUDIT.txt.

Run:
  uv run python scripts/audit_selections_vs_db.py
  (needs SQL Server on localhost; no API required)

Exit code: 0 iff the DB matches the authority exactly (no missing rows, no extra
rows, no IsStandard mismatches); 1 otherwise.
"""
from __future__ import annotations

import sys
from pathlib import Path

import openpyxl
import warnings
warnings.simplefilter("ignore")
import pyodbc

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from src.compiler.workbook_types import norm_series

WORKBOOK_PATH = PROJECT_ROOT / "workbooks" / "Fybroc" / "Fybroc Configuration Rev0.4.xlsx"
REPORT_PATH = PROJECT_ROOT / "docs" / "evidence" / "F120" / "FYBROC_SELECTIONS_DB_AUDIT.txt"
CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
        "Encrypt=yes;TrustServerCertificate=yes;")

# Mirrors load_all_series.py exactly.
V6_DIN_JIS_SERIES = {"1500", "1530", "1600", "1630"}
NON_ANSI_FLANGE_ANSWERS = {"din/iso flange", "jis flange"}


def build_expected() -> set[tuple[str, str, str, int]]:
    """Return (expected option rows, series codes) derived from the Selections sheet."""
    workbook = openpyxl.load_workbook(WORKBOOK_PATH, read_only=True, data_only=True)
    worksheet = workbook["Selections"]
    series_codes = []
    for column_number in range(4, 14):
        series_code = norm_series(worksheet.cell(row=1, column=column_number).value)
        if series_code:
            series_codes.append(series_code)

    expected: set[tuple[str, str, str, int]] = set()
    for row_number in range(2, 679):
        question = worksheet.cell(row=row_number, column=2).value
        answer = worksheet.cell(row=row_number, column=3).value
        if not question or not answer:
            continue
        question = str(question).strip()
        answer = str(answer).strip()
        field_code = question.upper().replace(" ", "_").replace("-", "_")
        for i, series in enumerate(series_codes):
            marker = worksheet.cell(row=row_number, column=4 + i).value
            marker = str(marker).strip() if marker is not None else ""
            marker_upper = marker.upper()
            if marker_upper in ("X", "STD"):
                if (field_code == "FLANGE_TYPE"
                        and answer.lower() in NON_ANSI_FLANGE_ANSWERS
                        and series not in V6_DIN_JIS_SERIES):
                    continue  # V6 flange authority
                is_standard = 1 if marker_upper == "STD" else 0
                expected.add((field_code, answer.lower(), series, is_standard))
    workbook.close()
    return expected, series_codes


def load_db() -> set[tuple[str, str, str, int]]:
    """Return (live option rows, active publication id) for the FYBROC family."""
    connection = pyodbc.connect(CONNECTION_STRING)
    cursor = connection.cursor()
    publication_id = cursor.execute(
        "SELECT MetadataPublicationId FROM cfg.MetadataPublication WHERE Status='Active'"
    ).fetchone()[0]
    # Scope to the FYBROC family: cfg.SeriesFieldOption is shared across families
    # (Dean rows were added in D110), so this Fybroc authority audit must filter
    # by PumpFamilyId or it would see Dean rows as spurious "EXTRA".
    fybroc_family_id = cursor.execute(
        "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='FYBROC'"
    ).fetchone()[0]
    live_rows = set()
    for row in cursor.execute(
        "SELECT FieldCode, OptionValue, SeriesCode, IsStandard "
        "FROM cfg.SeriesFieldOption WHERE MetadataPublicationId=? AND PumpFamilyId=?",
        publication_id, fybroc_family_id):
        live_rows.add((str(row[0]).strip(), str(row[1]).strip(),
                 str(row[2]).strip(), 1 if row[3] else 0))
    connection.close()
    return live_rows, publication_id


def main() -> int:
    expected, series_codes = build_expected()
    db_rows, publication_id = load_db()

    # Compare on the full 4-tuple (field, value, series, is_standard).
    missing = expected - db_rows       # authoritative-allowed but not in DB
    extra = db_rows - expected         # in DB but not authoritative-allowed

    # Also compare ignoring is_standard, to separate "row missing" from
    # "STD flag differs".
    expected_keys = {(field, value, series_code)
                     for field, value, series_code, _ in expected}
    db_keys = {(field, value, series_code)
               for field, value, series_code, _ in db_rows}
    missing_keys = expected_keys - db_keys
    extra_keys = db_keys - expected_keys
    std_flag_diffs = (missing | extra) - {
        item for item in (missing | extra)
        if (item[0], item[1], item[2]) in (missing_keys | extra_keys)
    }

    lines = []
    separator = "=" * 92
    lines.append(f"{separator}\r\nFYBROC SELECTIONS -> DB FULL AUDIT (all fields, all series)\r\n{separator}\r\n\r\n")
    lines.append(f"Active publication: {publication_id}\r\n")
    lines.append(f"Series audited: {series_codes}\r\n\r\n")
    lines.append(f"Authoritative expected rows (X/STD, post V6 flange rule): {len(expected)}\r\n")
    lines.append(f"DB rows:                                                 {len(db_rows)}\r\n\r\n")

    lines.append(f"--- MISSING: allowed by Rev0.4(+V6) but NOT in DB ({len(missing_keys)}) ---\r\n")
    for field, value, series_code in sorted(missing_keys):
        lines.append(f"    {series_code:6s} {field:26s} {value!r}\r\n")
    if not missing_keys:
        lines.append("    (none)\r\n")

    lines.append(f"\r\n--- EXTRA: in DB but NOT allowed by Rev0.4(+V6) ({len(extra_keys)}) ---\r\n")
    for field, value, series_code in sorted(extra_keys):
        lines.append(f"    {series_code:6s} {field:26s} {value!r}\r\n")
    if not extra_keys:
        lines.append("    (none)\r\n")

    lines.append(f"\r\n--- STD-flag mismatches (row present, IsStandard differs) ({len(std_flag_diffs)}) ---\r\n")
    for field, value, series_code, expected_is_standard in sorted(std_flag_diffs):
        lines.append(f"    {series_code:6s} {field:26s} {value!r} expected_is_standard={expected_is_standard}\r\n")
    if not std_flag_diffs:
        lines.append("    (none)\r\n")

    is_clean = not missing_keys and not extra_keys and not std_flag_diffs
    lines.append(f"\r\n{separator}\r\nRESULT: {'CLEAN - DB matches Rev0.4 Selections + V6 flange authority exactly' if is_clean else 'DIVERGENCES FOUND (see above)'}\r\n{separator}\r\n")

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("".join(lines), encoding="utf-8")

    # console summary
    print("".join(lines))
    return 0 if is_clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
