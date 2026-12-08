"""Audit that Dean BASEPLATE + COUPLING fields are always applicable (D110).

Purpose: per the authoritative Pump Constraints matrix, the nine Baseplate fields
and the two Coupling fields are marked STANDARD (value NONE / Not Required) on
every model - including Pump-Only models. They must therefore ALWAYS be displayed
and STD-seeded regardless of the PUMP_CONFIGURATION bundle (user decision:
option A, extended to Coupling). Only the Motor group (FRAME_SIZE) stays
bundle-gated.

For a broad sample of Dean (series, size), this audit asserts via the live API:
  (1) every baseplate/coupling field the sheet offers for that model is present
      in ordered_fields (displayed) and STD-seeded to exactly the sheet STD,
  (2) each such field's allowable set is within the sheet offered set (STD ∪ X),
  (3) FRAME_SIZE is NOT offered when the chosen PUMP_CONFIGURATION bundle excludes
      the motor (still bundle-gated).

Source / inputs: cfg.PumpFamily and cfg.SeriesFieldOption (DEAN, which the
field-accuracy audit proves equals the sheet) for the expected values, plus the
live API (resolve-state). Default is a sample of seven series (first size of
each); `--all` audits every (series, size).

Outputs / side effects: read-only (DB and API reads only). Prints up to 40
[FAIL] lines and a final `RESULT: <passed> passed, <failed> failed`.

Run (API on 127.0.0.1:8080):
    $env:PYTHONPATH="."; uv run python scripts/audit_dean_baseplate_coupling.py [--all]

Exit code: 0 iff every check passes (1 if any fail or the API is unreachable).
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

BASEPLATE = ["BASEPLATE_TYPE", "DRIP_PAN", "ALIGNMENT_LUGS", "LIFTING_LUGS",
             "LEVELLING_SCREWS", "GROUNDING_LUG", "GROUT_HOLE", "ISOLATION_PADS",
             "STILTS"]
COUPLING = ["COUPLING_TYPE", "COUPLING_GUARD"]
ALWAYS_FIELDS = BASEPLATE + COUPLING

# PUMP_CONFIGURATION bundles that EXCLUDE the motor (FRAME_SIZE must not be offered)
MOTOR_EXCLUDING = {"pump only", "pump and baseplate",
                   "pump, baseplate, and coupling", "pump and coupling"}


def post(path, payload):
    """POST a JSON payload to the DEAN family API and return the parsed response."""
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read().decode())


def wait_api():
    """Poll resolve-state for up to ~30 s; return True once the API answers."""
    for _ in range(60):
        try:
            post("/configurations/resolve-state", {"series": "CNV206", "selections": {}})
            return True
        except Exception:
            time.sleep(0.5)
    return False


def normalize_value(value):
    """Lower-case, stripped text used for case-insensitive comparison."""
    return str(value).strip().lower()


def load_expected():
    """{(series,size): {field: {'offered': set, 'std': val|None}}} for the 11
    always-on fields, from cfg.SeriesFieldOption DEAN (== sheet)."""
    connection = pyodbc.connect(CONNECTION_STRING)
    cursor = connection.cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily "
                                    "WHERE FamilyCode='DEAN'").fetchone()[0]
    rows = cursor.execute(
        "SELECT SeriesCode, SizeCode, FieldCode, OptionValue, IsStandard "
        "FROM cfg.SeriesFieldOption "
        "WHERE PumpFamilyId=? AND IsActive=1 AND SizeCode IS NOT NULL "
        "AND FieldCode IN ({})".format(",".join("?" * len(ALWAYS_FIELDS))),
        dean_family_id, *ALWAYS_FIELDS).fetchall()
    connection.close()
    expected_by_model = {}
    for series, size, field, option_value, is_standard in rows:
        model_key = (str(series).strip(), str(size).strip())
        field_expectation = expected_by_model.setdefault(model_key, {}).setdefault(field, {"offered": set(), "std": None})
        field_expectation["offered"].add(normalize_value(option_value))
        if is_standard:
            field_expectation["std"] = normalize_value(option_value)
    return expected_by_model


def main():
    want_all = "--all" in sys.argv
    if not wait_api():
        print("FAIL: API not reachable on 127.0.0.1:8080")
        return 1

    expected_by_model = load_expected()
    sizes_by_series = {}
    for (series, size) in expected_by_model:
        sizes_by_series.setdefault(series, []).append(size)

    if want_all:
        sample = sorted(expected_by_model.keys())
    else:
        sample_series = ["RA2096", "CNV206", "PH2140", "R5140", "DL200", "RA3146", "RM5140"]
        sample = []
        for series in sample_series:
            if series in sizes_by_series:
                sample.append((series, sorted(sizes_by_series[series])[0]))

    print("=" * 92)
    print(f"DEAN BASEPLATE+COUPLING always-applicable audit — {len(sample)} models "
          f"({'ALL' if want_all else 'sample'})")
    print("=" * 92)

    passed_count = failed_count = 0
    shown_count = 0
    MAX_FAILURES_SHOWN = 40

    def check(condition, message):
        nonlocal passed_count, failed_count, shown_count
        if condition:
            passed_count += 1
        else:
            failed_count += 1
            if shown_count < MAX_FAILURES_SHOWN:
                print(f"  [FAIL] {message}")
                shown_count += 1

    for (series, size) in sample:
        expected_fields = expected_by_model[(series, size)]
        state = post("/configurations/resolve-state",
                     {"series": series, "selections": {"ALT_SIZE": size}})
        ordered_fields = {field_name.upper() for field_name in (state.get("ordered_fields") or [])}
        selections = {key.upper(): normalize_value(value) for key, value in (state.get("selections") or {}).items()}
        allowable_options = state.get("allowable_options") or {}

        for field in ALWAYS_FIELDS:
            info = expected_fields.get(field)
            if not info or not info["offered"]:
                continue  # sheet doesn't offer this field for this model (e.g.
                          # DRIP_PAN only on 127 models) -> nothing to assert
            # (1) displayed
            check(field in ordered_fields, f"{series}|{size}:{field} displayed (in ordered_fields)")
            # (2) STD-seeded to sheet STD
            if info["std"] is not None:
                check(selections.get(field) == info["std"],
                      f"{series}|{size}:{field} STD seed got={selections.get(field)!r} want={info['std']!r}")
            # (3) allowable ⊆ sheet offered set. The API may legitimately prune a
            # per-field X option once the whole model is STD-seeded (an
            # authoritative codependency / numbering-combination narrows it in
            # context - e.g. COUPLING_GUARD 'C/F' or BASEPLATE_TYPE 'API' given the
            # STD coupling/baseplate combo). So we assert the API never offers a
            # value the sheet does NOT (no leak); the STD value itself is checked
            # for exactness in (2). The full per-field equality lives in the
            # DB==sheet field-accuracy audit.
            field_options = allowable_options.get(field)
            api_values = None if field_options is None else {
                normalize_value(option["value"] if isinstance(option, dict) else option) for option in field_options}
            if api_values is not None:
                extra_values = api_values - info["offered"]
                check(not extra_values,
                      f"{series}|{size}:{field} allowable subset of sheet "
                      f"(extra={sorted(extra_values)[:3]})")
                # the field's STD value must always survive in its own allowable
                if info["std"] is not None:
                    check(info["std"] in api_values,
                          f"{series}|{size}:{field} STD {info['std']!r} present in allowable")
            else:
                check(False, f"{series}|{size}:{field} offered nothing (sheet has "
                             f"{sorted(info['offered'])[:3]})")

        # (4) FRAME_SIZE motor-gating preserved
        pump_configuration = selections.get("PUMP_CONFIGURATION", "")
        is_frame_size_offered = allowable_options.get("FRAME_SIZE") is not None or "FRAME_SIZE" in ordered_fields
        if pump_configuration in MOTOR_EXCLUDING:
            check(not is_frame_size_offered,
                  f"{series}|{size}: FRAME_SIZE motor-gated under '{pump_configuration}' (offered={is_frame_size_offered})")

    print(f"\nchecks: {passed_count} passed, {failed_count} failed  (models: {len(sample)})")
    print("=" * 92)
    print(f"RESULT: {passed_count} passed, {failed_count} failed")
    print("=" * 92)
    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
