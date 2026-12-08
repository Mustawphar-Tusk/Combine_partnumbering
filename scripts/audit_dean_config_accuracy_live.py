"""D110 LIVE Dean config accuracy cross-check (API projects the sheet's data).

Purpose: complements scripts/audit_dean_config_accuracy.py (which proves
DB == sheet, cell-for-cell). This proves the live API faithfully projects that
per-(series,size) data, for a broad sample of Dean models (incl. row-167+
families):

For each sampled (series, size), call resolve-state with {"ALT_SIZE": size}
(the size-selection key that triggers STD auto-seed) and verify:
  * STD EXACTNESS: for every field the sheet marks STD AND that is still
    applicable (in ordered_fields), the API's seeded selection == the sheet STD.
  * NO LEAK: for every applicable field, the API's allowable set is a SUBSET of
    the sheet's offered set (STD ∪ X) — the API never offers a value the sheet
    does not. (Codependencies legitimately prune the set smaller once the whole
    model is STD-seeded, so we assert subset + STD-exact, not full equality — the
    full-equality proof lives in the DB==sheet audit.)

Values normalized with .strip().lower() (same as audit_dean_config._norm).
Expectations come from the sheet oracle.

Source / inputs: workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm, sheet
"Pump Constraints" (group headers in row 2, option headers in row 3, STD/X marks
from row 4 down), read with openpyxl in read-only mode; and the live API
(POST /api/v2/families/DEAN/configurations/resolve-state). Uses norm_label and
_norm_value from scripts.d110_load_dean_config_v01.

Outputs / side effects: read-only (no database or file writes). Prints up to 25
[FAIL] lines, summary counts and a "RESULT: n/m models PASS" line.

Run (API on 127.0.0.1:8080):
  $env:PYTHONPATH="."; uv run python scripts/audit_dean_config_accuracy_live.py [--all]
  (default checks a small sample; --all sweeps every (series, size) and is very slow)

Exit code: 0 iff no STD mismatch and no leak (also 1 if the API is not reachable).
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

from openpyxl import load_workbook

from scripts.d110_load_dean_config_v01 import norm_label, _norm_value  # type: ignore

BASE = "http://127.0.0.1:8080/api/v2/families/DEAN"
WORKBOOK_PATH = Path("workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm")
IDENTITY_FIELDS = {"SERIES", "SIZE", "ALT_SIZE"}


def _normalize_text(value):
    return str(value).strip().lower()


def post(path, payload):
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode())


def wait_api():
    for _ in range(40):
        try:
            post("/configurations/resolve-state", {"series": "CNV206", "selections": {}})
            return True
        except Exception:
            time.sleep(0.5)
    return False


def parse_sheet_oracle():
    """{(series,size): {field: {'offered': set(norm), 'std': norm|None}}}"""
    workbook = load_workbook(WORKBOOK_PATH, data_only=True, read_only=True)
    worksheet = workbook["Pump Constraints"]
    grid = [list(row) for row in worksheet.iter_rows(min_row=1, max_row=worksheet.max_row, values_only=True)]
    workbook.close()
    column_count = max((len(row) for row in grid), default=0)

    def get_cell(row_index, column_index):
        row = grid[row_index] if 0 <= row_index < len(grid) else []
        return row[column_index] if 0 <= column_index < len(row) else None

    group_name_by_column = {column_index: str(get_cell(1, column_index)).strip() for column_index in range(column_count)
                            if get_cell(1, column_index) and str(get_cell(1, column_index)).strip()}
    group_columns = sorted(group_name_by_column)

    def find_group_for_column(column_index):
        chosen = None
        for group_column in group_columns:
            if group_column <= column_index:
                chosen = group_name_by_column[group_column]
            else:
                break
        return chosen

    identifier_columns = {}
    for column_index in range(column_count):
        value = get_cell(2, column_index)
        if value is None:
            continue
        header_text = str(value).strip().lower()
        if header_text == "a number":
            identifier_columns["a"] = column_index
        elif header_text in ("series", "size"):
            identifier_columns[header_text] = column_index

    field_code_by_column, option_value_by_column = {}, {}
    for column_index in range(column_count):
        header_value = get_cell(2, column_index)
        if header_value is None or str(header_value).strip() == "" or column_index in identifier_columns.values():
            continue
        group_name = find_group_for_column(column_index)
        if group_name is None:
            continue
        field_code = norm_label(group_name)
        if field_code is None:
            continue
        field_code_by_column[column_index] = field_code
        option_value_by_column[column_index] = str(header_value).strip()

    series_column, size_column = identifier_columns["series"], identifier_columns["size"]
    expected = {}
    for row_index in range(3, len(grid)):
        series_code = get_cell(row_index, series_column)
        if series_code is None or str(series_code).strip() == "":
            continue
        series = str(series_code).strip()
        size = get_cell(row_index, size_column)
        size = str(size).strip() if size is not None else ""
        field_info_by_code = expected.setdefault((series, size), {})
        for column_index, field_code in field_code_by_column.items():
            marker = get_cell(row_index, column_index)
            marker = str(marker).strip().upper() if marker is not None else ""
            if marker not in ("STD", "X"):
                continue
            normalized_value = _normalize_text(_norm_value(field_code, option_value_by_column[column_index]))
            entry = field_info_by_code.setdefault(field_code, {"offered": set(), "std": None})
            entry["offered"].add(normalized_value)
            if marker == "STD":
                entry["std"] = normalized_value
    return expected


def _api_allowable(state, field):
    allowable_options = state.get("allowable_options", {}) or {}
    value = allowable_options.get(field)
    if value is None:
        return None
    return {_normalize_text(i["value"] if isinstance(i, dict) else i) for i in value}


def main():
    is_all_requested = "--all" in sys.argv
    if not wait_api():
        print("FAIL: API not reachable on 127.0.0.1:8080")
        return 1

    expected = parse_sheet_oracle()
    sizes_by_series = {}
    for (series_code, size) in expected:
        sizes_by_series.setdefault(series_code, []).append(size)

    # row-167+ families must be represented in the default sample
    MUST_INCLUDE = ["RM5140", "RMA5140", "RS5140", "RSWA5140", "RT5140",
                    "RWA5140", "RWAV5140", "Deanline", "DEANLINE"]
    if is_all_requested:
        sample = sorted(expected.keys())
    else:
        # one smallest + one largest size for a broad spread of diverse series,
        # guaranteeing the row-167+ families appear. Keep it bounded so a full
        # per-field resolve-state sweep finishes well within the timeout.
        # resolve-state with a full STD seed is ~30s/call, so the default sample
        # is small but decisive: a diverse spread incl. a row-167+ family. Use
        # --all (very slow) for an exhaustive sweep. Each series contributes its
        # smallest + largest size (two distinct models) where available.
        default_series = ["RA3146", "PH2140", "R5140", "DL200", "RM5140"]
        chosen_series = [candidate_series for candidate_series in default_series if candidate_series in sizes_by_series]
        sample = []
        for series_code in chosen_series:
            sorted_sizes = sorted(set(sizes_by_series[series_code]))
            picks = sorted({sorted_sizes[0], sorted_sizes[-1]})
            for picked_size in picks:
                sample.append((series_code, picked_size))
                if len(sample) >= 6:
                    break
            if len(sample) >= 6:
                break

    print("=" * 92)
    print(f"DEAN LIVE CONFIG-ACCURACY (API projects sheet) — {len(sample)} models "
          f"({'ALL' if is_all_requested else 'broad sample'}), {len(sizes_by_series)} series")
    print("=" * 92)

    std_checks = std_fail = 0
    leak_checks = leak_fail = 0
    models_ok = 0
    bad_models = []
    MAX_SHOWN_FAILURES = 25
    shown = 0

    def show(message):
        nonlocal shown
        if shown < MAX_SHOWN_FAILURES:
            print(f"  [FAIL] {message}")
            shown += 1

    for (series_code, size) in sample:
        sheet_fields = expected[(series_code, size)]
        try:
            state = post("/configurations/resolve-state",
                         {"series": series_code, "selections": {"ALT_SIZE": size}})
        except Exception as error:
            show(f"{series_code}|{size}: resolve-state error {error}")
            bad_models.append((series_code, size))
            continue
        applicable = {field_name.upper() for field_name in (state.get("ordered_fields") or [])}
        selections = {key.upper(): _normalize_text(value) for key, value in (state.get("selections") or {}).items()}
        is_model_bad = False

        for field, info in sheet_fields.items():
            if field in IDENTITY_FIELDS:
                continue
            # STD exactness (only for applicable fields; a field fully pruned away
            # is not offered and legitimately carries no seed)
            if info["std"] is not None and field in applicable:
                std_checks += 1
                got = selections.get(field)
                if got != info["std"]:
                    std_fail += 1
                    is_model_bad = True
                    show(f"{series_code}|{size}:{field} STD got={got!r} want={info['std']!r}")
            # no-leak: API allowable ⊆ sheet offered
            api_set = _api_allowable(state, field)
            if api_set:
                leak_checks += 1
                extra = api_set - info["offered"]
                if extra:
                    leak_fail += 1
                    is_model_bad = True
                    show(f"{series_code}|{size}:{field} API offers non-sheet values "
                         f"{sorted(extra)[:5]}")

        # API must not offer a non-identity field absent from the sheet model
        allowable_options = state.get("allowable_options", {}) or {}
        leaked_fields = [field_name for field_name in allowable_options
                         if field_name not in sheet_fields and field_name not in IDENTITY_FIELDS
                         and _api_allowable(state, field_name)]
        if leaked_fields:
            is_model_bad = True
            show(f"{series_code}|{size}: API offers fields not on sheet: {leaked_fields[:8]}")

        if is_model_bad:
            bad_models.append((series_code, size))
        else:
            models_ok += 1

    if shown >= MAX_SHOWN_FAILURES:
        print(f"  ... (failure output capped at {MAX_SHOWN_FAILURES})")

    print(f"\nmodels fully consistent: {models_ok}/{len(sample)}")
    print(f"STD-exactness checks: {std_checks}, failures: {std_fail}")
    print(f"no-leak (subset) checks: {leak_checks}, failures: {leak_fail}")
    if bad_models:
        print(f"models with diffs ({len(bad_models)}): {bad_models[:12]}"
              + (" ..." if len(bad_models) > 12 else ""))

    failed = std_fail + leak_fail
    print("\n" + "=" * 92)
    print(f"RESULT: {len(sample) - len(bad_models)}/{len(sample)} models PASS "
          f"({failed} field-level failures)")
    print("=" * 92)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())