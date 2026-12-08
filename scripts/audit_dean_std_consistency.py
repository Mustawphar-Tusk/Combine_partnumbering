"""Audit that every Dean STD value set survives resolve-state unpruned (D110 STD-consistency).

Purpose: the authoritative Pump Constraints matrix marks exactly one STD value per
(series, size, field). That full STD set IS, by definition, a complete valid
shippable configuration, so seeding the whole STD set must resolve with EVERY STD
value kept (none pruned) and NONE reported as incompatible. This audit catches a
codependency allow-list whose vocabulary does not line up with the Pump Constraints
offered values and wrongly prunes a sheet-STD value (e.g. CNV206:
COOLING_PLAN=NONE + CASING_MOUNTING=NONE flagged as a conflict though both are STD).

For each sampled (or --all) Dean (series, size):
  1. read the DB STD set for that model,
  2. POST resolve-state with {"ALT_SIZE": size} (seeds the STD set),
  3. FAIL if any STD field is reported in `conflicts`, OR a STD field's value is
     absent from its own allowable list (pruned), OR resolve is not valid.

Source / inputs: PumpConfiguratorDB on localhost (cfg.PumpFamily and the active
IsStandard=1 rows of cfg.SeriesFieldOption for DEAN); the DEAN API at
/api/v2/families/DEAN/configurations/resolve-state. Expectations come from the DB.
Without --all it checks a bounded sample (CNV206 both sizes, plus one size each of
PH2140, R5140, DL200, RA3146, RM5140).

Outputs / side effects: read-only. Prints up to 40 [FAIL] lines, the count of
STD-consistent models and a final "RESULT: n passed, m failed" line.

Run (API on 127.0.0.1:8080):
  $env:PYTHONPATH="."; uv run python scripts/audit_dean_std_consistency.py [--all]

Exit code: 0 iff no sampled model has a wrongly-incompatible STD value (1 if any
model fails or the API is unreachable).
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request

import pyodbc

BASE = "http://127.0.0.1:8080/api/v2/families/DEAN"
CONNECTION_STRING = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;'
      'DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;'
      'TrustServerCertificate=yes;')
IDENTITY_FIELDS = {"SERIES", "SIZE", "ALT_SIZE"}


def post_json(path, payload):
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read().decode())


def wait_for_api():
    for _ in range(60):
        try:
            post_json("/configurations/resolve-state", {"series": "CNV206", "selections": {}})
            return True
        except Exception:
            time.sleep(0.5)
    return False


def normalize_value(value):
    return str(value).strip().lower()


def read_std_sets():
    """{(series,size): {field: std_value}} from DB DEAN active STD rows."""
    connection = pyodbc.connect(CONNECTION_STRING)
    cursor = connection.cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily "
                     "WHERE FamilyCode='DEAN'").fetchone()[0]
    rows = cursor.execute(
        "SELECT SeriesCode, SizeCode, FieldCode, OptionValue "
        "FROM cfg.SeriesFieldOption "
        "WHERE PumpFamilyId=? AND IsActive=1 AND IsStandard=1", dean_family_id).fetchall()
    connection.close()
    std_by_model = {}
    for series_code, size, field, option_value in rows:
        key = (str(series_code).strip(), str(size).strip() if size is not None else "")
        std_by_model.setdefault(key, {})[field] = option_value
    return std_by_model


def main():
    is_all_models = "--all" in sys.argv
    if not wait_for_api():
        print("FAIL: API not reachable on 127.0.0.1:8080")
        return 1

    std_sets = read_std_sets()
    sizes_by_series = {}
    for (series_code, size) in std_sets:
        sizes_by_series.setdefault(series_code, []).append(size)

    if is_all_models:
        sample = sorted(std_sets.keys())
    else:
        # broad, bounded sample (resolve-state ~30s/call). Always include CNV206
        # (the reported case) and a spread incl. a row-167+ family.
        must_include_series = ["CNV206", "PH2140", "R5140", "DL200", "RA3146", "RM5140"]
        sample = []
        for series_code in must_include_series:
            if series_code in sizes_by_series:
                for size_code in sorted(set(sizes_by_series[series_code])):
                    sample.append((series_code, size_code))
                    break  # one size per series keeps it bounded
        # ensure CNV206 BOTH sizes (the reported model is a specific size)
        for size_code in sorted(set(sizes_by_series.get("CNV206", []))):
            if ("CNV206", size_code) not in sample:
                sample.append(("CNV206", size_code))

    print("=" * 92)
    print(f"DEAN STD-CONSISTENCY AUDIT — {len(sample)} models "
          f"({'ALL' if is_all_models else 'broad sample'}), {len(sizes_by_series)} series")
    print("=" * 92)

    passed_count = failed_count = 0
    failing_models = []
    MAX_SHOWN_FAILURES = 40
    shown_count = 0

    def report_failure(message):
        nonlocal shown_count
        if shown_count < MAX_SHOWN_FAILURES:
            print(f"  [FAIL] {message}")
            shown_count += 1

    for (series_code, size) in sample:
        std_values = std_sets[(series_code, size)]
        try:
            state = post_json("/configurations/resolve-state",
                      {"series": series_code, "selections": {"ALT_SIZE": size}})
        except Exception as error:
            report_failure(f"{series_code}|{size}: resolve-state error {error}")
            failing_models.append((series_code, size))
            failed_count += 1
            continue

        is_model_bad = False

        # (a) resolve must be valid
        if state.get("valid") is not True:
            report_failure(f"{series_code}|{size}: resolve valid={state.get('valid')} errors={state.get('errors')}")
            is_model_bad = True

        # (b) no STD field may appear as a conflict
        conflicts = state.get("conflicts") or []
        conflict_fields = {(conflict.get("field") or "").upper() for conflict in conflicts}
        std_in_conflict = sorted(conflict_field for conflict_field in conflict_fields
                                 if conflict_field in std_values and conflict_field not in IDENTITY_FIELDS)
        if std_in_conflict:
            # include who they conflict with for clarity
            detail = []
            for conflict in conflicts:
                conflict_field = (conflict.get("field") or "").upper()
                if conflict_field in std_in_conflict:
                    detail.append(f"{conflict_field}={std_values.get(conflict_field)!r} vs {conflict.get('conflicts_with')}")
            report_failure(f"{series_code}|{size}: STD field(s) reported conflicting: {detail}")
            is_model_bad = True

        # (c) each STD field's STD value must survive in its own allowable list
        allowable_options = state.get("allowable_options") or {}
        for field, std_value in std_values.items():
            if field in IDENTITY_FIELDS:
                continue
            options = allowable_options.get(field)
            if options is None:
                continue  # field not applicable/offered in this projection (ok)
            normalized_values = {normalize_value(option["value"] if isinstance(option, dict) else option) for option in options}
            if normalize_value(std_value) not in normalized_values:
                report_failure(f"{series_code}|{size}:{field} STD {std_value!r} pruned from its own "
                     f"allowable {sorted(normalized_values)[:6]}")
                is_model_bad = True

        if is_model_bad:
            failing_models.append((series_code, size))
            failed_count += 1
        else:
            passed_count += 1

    if shown_count >= MAX_SHOWN_FAILURES:
        print(f"  ... (failure output capped at {MAX_SHOWN_FAILURES})")

    print(f"\nmodels STD-consistent: {passed_count}/{len(sample)}")
    if failing_models:
        print(f"models with STD incompatibility ({len(failing_models)}): "
              f"{failing_models[:15]}" + (" ..." if len(failing_models) > 15 else ""))

    print("\n" + "=" * 92)
    print(f"RESULT: {passed_count} passed, {failed_count} failed")
    print("=" * 92)
    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
