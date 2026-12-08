"""Purpose: Report where the Rev0.4 Fybroc constraint/selection model differs from Rev0.3 (read-only:
no database, the only write is an evidence report).
Source / inputs: workbooks/Fybroc/Fybroc Configuration Rev0.3.xlsx and
Rev0.4.xlsx (sheets Constraints, Constraint Index, Feasible Constraints,
Selections), parsed with scripts/compile_fybroc_constraint_model.py.
Outputs / side effects: writes docs/evidence/REV04_CONSTRAINTS/
REV04_vs_REV03_CONSTRAINT_DIFF.{md,json} and prints a console summary. No
database access.
Run: uv run python scripts/compile_fybroc_rev04_constraint_diff.py
Exit code: 0 on completion (differences are reported, not treated as failures).

Nothing is loaded into SQL. This is the "see where they differ" step BEFORE any
supersession decision.


Reuses the authoritative Rev0.3 compiler functions (compile_fybroc_constraint_model)
against BOTH workbooks and reports, per structure, exactly where Rev0.4 differs from
Rev0.3:

  1. Feasible-Constraint tables (ConstraintTableN): tables added/removed; and per
     shared table, allow/deny rows added/removed/changed (keyed on the option-value
     tuple, comparing the Allowed? verdict).
  2. Constraint Index (named entries: Option1/2/3/TableName/Description).
  3. Combination Matrix (per target field: list1/list2, per-series verdict,
     combination verdict, answer ref, applicable sizes).
  4. Selections (option domains): (field_code, answer, series, X/STD) set diff,
     applying the SAME transform the runtime loader/audit uses (UPPER field, V6
     flange rule) so the diff reflects what would actually change in the DB.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import scripts.compile_fybroc_constraint_model as constraint_model_compiler  # noqa: E402
from src.compiler.workbook_types import norm_series  # noqa: E402

REV03_WORKBOOK_PATH = PROJECT_ROOT / "workbooks" / "Fybroc" / "Fybroc Configuration Rev0.3.xlsx"
REV04_WORKBOOK_PATH = PROJECT_ROOT / "workbooks" / "Fybroc" / "Fybroc Configuration Rev0.4.xlsx"
OUTPUT_DIRECTORY = PROJECT_ROOT / "docs" / "evidence" / "REV04_CONSTRAINTS"

# Selections transform (mirror audit_selections_vs_db.py / load_all_series.py)
V6_DIN_JIS_SERIES = {"1500", "1530", "1600", "1630"}
NON_ANSI_FLANGE_ANSWERS = {"din/iso flange", "jis flange"}


# ---------------------------------------------------------------------------
# Extraction helpers (read-only)
# ---------------------------------------------------------------------------
def extract_constraints(path: Path) -> dict:
    workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    matrix = constraint_model_compiler.compile_combination_matrix(workbook["Constraints"])
    index = constraint_model_compiler.compile_constraint_index(workbook["Constraint Index"])
    feasible = constraint_model_compiler.compile_feasible_constraints(workbook["Feasible Constraints"])
    workbook.close()
    return {"matrix": matrix, "index": index, "feasible": feasible}


def extract_selections(path: Path) -> set:
    """(field_code, answer_lower, series, is_standard) after V6 flange rule."""
    workbook = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    worksheet = workbook["Selections"]
    series_codes = []
    for column_number in range(4, 14):
        series_code = norm_series(worksheet.cell(row=1, column=column_number).value)
        if series_code:
            series_codes.append(series_code)
    selection_rows = set()
    for row_number in range(2, worksheet.max_row + 1):
        question_cell = worksheet.cell(row=row_number, column=2).value
        item = worksheet.cell(row=row_number, column=3).value
        if not question_cell or not item:
            continue
        field_code = str(question_cell).strip().upper().replace(" ", "_").replace("-", "_")
        answer = str(item).strip()
        for i, series in enumerate(series_codes):
            marker = worksheet.cell(row=row_number, column=4 + i).value
            marker_text = (str(marker).strip().upper() if marker is not None else "")
            if marker_text in ("X", "STD"):
                if (field_code == "FLANGE_TYPE"
                        and answer.lower() in NON_ANSI_FLANGE_ANSWERS
                        and series not in V6_DIN_JIS_SERIES):
                    continue
                selection_rows.add((field_code, answer.lower(), series, 1 if marker_text == "STD" else 0))
    workbook.close()
    return selection_rows, series_codes


# ---------------------------------------------------------------------------
# Diff helpers
# ---------------------------------------------------------------------------
def build_table_row_key(headers, row):
    """Key a constraint-table row by its option-value tuple (all headers except
    the 'Allowed?' column), and return (key_tuple, allowed_verdict)."""
    allowed_index = next(
        (i for i, header in enumerate(headers)
         if str(header).strip().lower().rstrip("?") == "allowed"),
        len(headers) - 1,
    )
    cell_values = [row.get(header) for header in headers]
    entry_key = tuple(("" if cell_values[i] is None else str(cell_values[i]).strip())
                for i in range(len(headers)) if i != allowed_index)
    verdict = ("" if cell_values[allowed_index] is None else str(cell_values[allowed_index]).strip())
    return entry_key, verdict


def diff_feasible(rev03_tables: dict, rev04_tables: dict) -> dict:
    rev03_names, rev04_names = set(rev03_tables), set(rev04_tables)
    report = {
        "tables_added": sorted(rev04_names - rev03_names),
        "tables_removed": sorted(rev03_names - rev04_names),
        "tables_changed": {},
        "tables_identical": [],
    }
    for name in sorted(rev03_names & rev04_names):
        rev03_table, rev04_table = rev03_tables[name], rev04_tables[name]
        rev03_headers, rev04_headers = rev03_table["headers"], rev04_table["headers"]
        rev03_map = {}
        for row in rev03_table["rows"]:
            item_key, verdict_value = build_table_row_key(rev03_headers, row)
            rev03_map[item_key] = verdict_value
        rev04_map = {}
        for row in rev04_table["rows"]:
            item_key, verdict_value = build_table_row_key(rev04_headers, row)
            rev04_map[item_key] = verdict_value
        added = sorted(set(rev04_map) - set(rev03_map))
        removed = sorted(set(rev03_map) - set(rev04_map))
        changed = sorted(item_key for item_key in (set(rev03_map) & set(rev04_map)) if rev03_map[item_key] != rev04_map[item_key])
        is_header_changed = (rev03_headers != rev04_headers)
        if not added and not removed and not changed and not is_header_changed:
            report["tables_identical"].append(name)
        else:
            report["tables_changed"][name] = {
                "headers_rev03": rev03_headers, "headers_rev04": rev04_headers,
                "header_changed": is_header_changed,
                "rows_rev03": rev03_table["row_count"], "rows_rev04": rev04_table["row_count"],
                "added": [{"key": list(item_key), "allowed": rev04_map[item_key]} for item_key in added],
                "removed": [{"key": list(item_key), "allowed": rev03_map[item_key]} for item_key in removed],
                "verdict_changed": [
                    {"key": list(item_key), "rev03": rev03_map[item_key], "rev04": rev04_map[item_key]} for item_key in changed
                ],
            }
    return report


def diff_index(rev03_entries: list, rev04_entries: list) -> dict:
    def entry_key(entry):
        return entry.get("table_name") or f"(noTable) {entry.get('option1')}|{entry.get('option2')}|{entry.get('option3')}"
    rev03_map = {entry_key(entry): entry for entry in rev03_entries}
    rev04_map = {entry_key(entry): entry for entry in rev04_entries}
    changed = {}
    for item_key in sorted(set(rev03_map) & set(rev04_map)):
        item, other_item = rev03_map[item_key], rev04_map[item_key]
        fields = {}
        for field_name in ("option1", "option2", "option3", "description", "series_applicability"):
            if (item.get(field_name) or "") != (other_item.get(field_name) or ""):
                fields[field_name] = {"rev03": item.get(field_name), "rev04": other_item.get(field_name)}
        if fields:
            changed[item_key] = fields
    return {
        "added": sorted(set(rev04_map) - set(rev03_map)),
        "removed": sorted(set(rev03_map) - set(rev04_map)),
        "changed": changed,
    }


def diff_matrix(rev03_map: dict, rev04_map: dict) -> dict:
    def build_rows_by_field(matrix_info):
        return {row["field"]: row for row in matrix_info["rows"]}
    rev03_rows_by_field, rev04_rows_by_field = build_rows_by_field(rev03_map), build_rows_by_field(rev04_map)
    changed = {}
    for field_name in sorted(set(rev03_rows_by_field) & set(rev04_rows_by_field)):
        item, other_item = rev03_rows_by_field[field_name], rev04_rows_by_field[field_name]
        field_diff = {}
        for item_key in ("list1", "list2", "combination_verdict", "answer_ref"):
            if (item.get(item_key) or "") != (other_item.get(item_key) or ""):
                field_diff[item_key] = {"rev03": item.get(item_key), "rev04": other_item.get(item_key)}
        if item.get("series_verdicts") != other_item.get("series_verdicts"):
            field_diff["series_verdicts"] = {"rev03": item.get("series_verdicts"),
                                    "rev04": other_item.get("series_verdicts")}
        if sorted(item.get("applicable_sizes") or []) != sorted(other_item.get("applicable_sizes") or []):
            rev03_set = set(item.get("applicable_sizes") or [])
            rev04_set = set(other_item.get("applicable_sizes") or [])
            field_diff["applicable_sizes"] = {"added": sorted(rev04_set - rev03_set), "removed": sorted(rev03_set - rev04_set)}
        if field_diff:
            changed[field_name] = field_diff
    return {
        "fields_added": sorted(set(rev04_rows_by_field) - set(rev03_rows_by_field)),
        "fields_removed": sorted(set(rev03_rows_by_field) - set(rev04_rows_by_field)),
        "series_codes_rev03": rev03_map.get("series_codes"),
        "series_codes_rev04": rev04_map.get("series_codes"),
        "changed": changed,
    }


def diff_selections(rev03_set: set, rev04_set: set) -> dict:
    added = sorted(rev04_set - rev03_set)
    removed = sorted(rev03_set - rev04_set)
    # split "flag-only" (same field/answer/series present, X<->STD flip) from
    # true add/remove of an option
    standard_flag_by_option_rev03 = {(field_name, item, series_code): is_standard for (field_name, item, series_code, is_standard) in rev03_set}
    standard_flag_by_option_rev04 = {(field_name, item, series_code): is_standard for (field_name, item, series_code, is_standard) in rev04_set}
    flag_flips = sorted(
        (field_name, item, series_code, standard_flag_by_option_rev03[(field_name, item, series_code)], standard_flag_by_option_rev04[(field_name, item, series_code)])
        for (field_name, item, series_code) in (set(standard_flag_by_option_rev03) & set(standard_flag_by_option_rev04)) if standard_flag_by_option_rev03[(field_name, item, series_code)] != standard_flag_by_option_rev04[(field_name, item, series_code)]
    )
    true_added = sorted(item_key for item_key in (set(standard_flag_by_option_rev04) - set(standard_flag_by_option_rev03)))
    true_removed = sorted(item_key for item_key in (set(standard_flag_by_option_rev03) - set(standard_flag_by_option_rev04)))
    return {
        "true_added": [list(item_key) for item_key in true_added],
        "true_removed": [list(item_key) for item_key in true_removed],
        "std_flag_flips": [list(flip) for flip in flag_flips],
        "count_rev03": len(rev03_set), "count_rev04": len(rev04_set),
    }


# ---------------------------------------------------------------------------
def main() -> int:
    rev03_constraints = extract_constraints(REV03_WORKBOOK_PATH)
    rev04_constraints = extract_constraints(REV04_WORKBOOK_PATH)
    rev03_selections, rev03_series_codes = extract_selections(REV03_WORKBOOK_PATH)
    rev04_selections, rev04_series_codes = extract_selections(REV04_WORKBOOK_PATH)

    feasible_diff = diff_feasible(rev03_constraints["feasible"], rev04_constraints["feasible"])
    index_diff = diff_index(rev03_constraints["index"], rev04_constraints["index"])
    matrix_info = diff_matrix(rev03_constraints["matrix"], rev04_constraints["matrix"])
    selections_diff = diff_selections(rev03_selections, rev04_selections)

    result = {
        "artifact": "REV04_vs_REV03_CONSTRAINT_DIFF",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "rev03_workbook": REV03_WORKBOOK_PATH.name,
        "rev04_workbook": REV04_WORKBOOK_PATH.name,
        "feasible": feasible_diff,
        "constraint_index": index_diff,
        "combination_matrix": matrix_info,
        "selections": selections_diff,
    }
    OUTPUT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    (OUTPUT_DIRECTORY / "REV04_vs_REV03_CONSTRAINT_DIFF.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    # ---- markdown report ----
    report_lines = []
    report_lines.append("# Rev0.4 vs Rev0.3 — FYBROC constraint & selection diff\n")
    report_lines.append(f"_Generated {result['generated_utc']}_  ")
    report_lines.append(f"Rev0.3: `{REV03_WORKBOOK_PATH.name}`  Rev0.4: `{REV04_WORKBOOK_PATH.name}`\n")
    report_lines.append("Read-only extraction via the authoritative Rev0.3 compiler functions "
             "run against both workbooks. Nothing was loaded to SQL.\n")

    report_lines.append("\n## 1. Feasible Constraint tables\n")
    report_lines.append(f"- tables only in Rev0.4 (added): {feasible_diff['tables_added'] or '—'}\n")
    report_lines.append(f"- tables only in Rev0.3 (removed): {feasible_diff['tables_removed'] or '—'}\n")
    report_lines.append(f"- identical tables: {len(feasible_diff['tables_identical'])} "
             f"({', '.join(feasible_diff['tables_identical']) or '—'})\n")
    report_lines.append(f"- CHANGED tables: {len(feasible_diff['tables_changed'])}\n")
    for name, table_change in feasible_diff["tables_changed"].items():
        report_lines.append(f"\n### {name}  (rows {table_change['rows_rev03']} → {table_change['rows_rev04']})\n")
        if table_change["header_changed"]:
            report_lines.append(f"- headers changed: {table_change['headers_rev03']} → {table_change['headers_rev04']}\n")
        if table_change["added"]:
            report_lines.append(f"- **added rows ({len(table_change['added'])})**:\n")
            for item in table_change["added"]:
                report_lines.append(f"    - `{item['key']}` → {item['allowed']}\n")
        if table_change["removed"]:
            report_lines.append(f"- **removed rows ({len(table_change['removed'])})**:\n")
            for item in table_change["removed"]:
                report_lines.append(f"    - `{item['key']}` → {item['allowed']}\n")
        if table_change["verdict_changed"]:
            report_lines.append(f"- **verdict changed ({len(table_change['verdict_changed'])})**:\n")
            for item in table_change["verdict_changed"]:
                report_lines.append(f"    - `{item['key']}`: {item['rev03']} → {item['rev04']}\n")

    report_lines.append("\n## 2. Constraint Index\n")
    report_lines.append(f"- added: {index_diff['added'] or '—'}\n")
    report_lines.append(f"- removed: {index_diff['removed'] or '—'}\n")
    report_lines.append(f"- changed: {len(index_diff['changed'])}\n")
    for item_key, fields in index_diff["changed"].items():
        report_lines.append(f"    - {item_key}: {json.dumps(fields, ensure_ascii=False)}\n")

    report_lines.append("\n## 3. Combination Matrix\n")
    report_lines.append(f"- series codes Rev0.3: {matrix_info['series_codes_rev03']}\n")
    report_lines.append(f"- series codes Rev0.4: {matrix_info['series_codes_rev04']}\n")
    report_lines.append(f"- fields added: {matrix_info['fields_added'] or '—'}\n")
    report_lines.append(f"- fields removed: {matrix_info['fields_removed'] or '—'}\n")
    report_lines.append(f"- fields changed: {len(matrix_info['changed'])}\n")
    for field_name, field_diff in matrix_info["changed"].items():
        report_lines.append(f"    - **{field_name}**: {json.dumps(field_diff, ensure_ascii=False)}\n")

    report_lines.append("\n## 4. Selections (option domains, post V6 flange rule)\n")
    report_lines.append(f"- Rev0.3 rows: {selections_diff['count_rev03']}   Rev0.4 rows: {selections_diff['count_rev04']}\n")
    report_lines.append(f"- options ADDED by Rev0.4 ({len(selections_diff['true_added'])}):\n")
    for item_key in selections_diff["true_added"]:
        report_lines.append(f"    - {item_key[2]:6}  {item_key[0]:26}  {item_key[1]!r}\n")
    report_lines.append(f"- options REMOVED by Rev0.4 ({len(selections_diff['true_removed'])}):\n")
    for item_key in selections_diff["true_removed"]:
        report_lines.append(f"    - {item_key[2]:6}  {item_key[0]:26}  {item_key[1]!r}\n")
    report_lines.append(f"- STD/X flag flips ({len(selections_diff['std_flag_flips'])}):\n")
    for flip in selections_diff["std_flag_flips"]:
        report_lines.append(f"    - {flip[2]:6}  {flip[0]:26}  {flip[1]!r}  is_standard {flip[3]} → {flip[4]}\n")

    (OUTPUT_DIRECTORY / "REV04_vs_REV03_CONSTRAINT_DIFF.md").write_text("".join(report_lines), encoding="utf-8")

    # ---- console summary ----
    print("=" * 90)
    print("REV0.4 vs REV0.3 FYBROC CONSTRAINT/SELECTION DIFF")
    print("=" * 90)
    print(f"Feasible tables: added={feasible_diff['tables_added']} removed={feasible_diff['tables_removed']} "
          f"changed={list(feasible_diff['tables_changed'])} identical={len(feasible_diff['tables_identical'])}")
    for name, table_change in feasible_diff["tables_changed"].items():
        print(f"  {name}: rows {table_change['rows_rev03']}->{table_change['rows_rev04']}  "
              f"+{len(table_change['added'])} -{len(table_change['removed'])} ~{len(table_change['verdict_changed'])}"
              f"{'  HEADERS CHANGED' if table_change['header_changed'] else ''}")
    print(f"Constraint Index: added={index_diff['added']} removed={index_diff['removed']} "
          f"changed={list(index_diff['changed'])}")
    print(f"Combination Matrix: fields_added={matrix_info['fields_added']} "
          f"fields_removed={matrix_info['fields_removed']} changed={list(matrix_info['changed'])}")
    print(f"  series Rev0.3={matrix_info['series_codes_rev03']}")
    print(f"  series Rev0.4={matrix_info['series_codes_rev04']}")
    print(f"Selections: rev03={selections_diff['count_rev03']} rev04={selections_diff['count_rev04']}  "
          f"true_added={len(selections_diff['true_added'])} true_removed={len(selections_diff['true_removed'])} "
          f"std_flips={len(selections_diff['std_flag_flips'])}")
    print(f"\nEvidence: {OUTPUT_DIRECTORY / 'REV04_vs_REV03_CONSTRAINT_DIFF.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
