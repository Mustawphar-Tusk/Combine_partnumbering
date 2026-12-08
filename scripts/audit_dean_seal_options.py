"""Dean seal OPTION-COMPLETENESS audit: no selectable seal option is lost by accident.

Purpose:
  For every Dean model (series x size) in Pump Constraints and every seal field, each
  option Pump Constraints offers is traced to what the configurator actually offers
  on a fresh configuration, and every omission is classified:

    OFFERED            selectable on a fresh configuration
    NOT_ON_MASTER      value has no SealNumbering 'Master' equivalent (e.g. 'Custom',
                       'Tandem Component'); excluded by the owner rule (Master is the
                       vocabulary authority)
    NO_SHEET           series has Seal Reference 'X' / no sheet: not narrowed, so this
                       cannot occur for a loaded value (checked)
    NARROWED_BY_STD    on the series' sheet, but not with the seeded Seal Configuration /
                       Seal Type STD (legitimate; selectable after changing them)
    NOT_ON_SHEET       Master value that never appears on the series' sheet (the sheet
                       has no permutation for it)
    SPELLING_MISMATCH  NOT_ON_SHEET, but the sheet carries a value that looks like the
                       same option spelled differently  -> FAIL (vocabulary bug)
    LOADER_LOSS        mapped to Master but missing from cfg.SeriesFieldOption -> FAIL

  Also: Master values never offered by any model, and an API spot check that the
  live resolve-state option lists equal this audit's computed lists.

Source / inputs:
  - Workbook data via load_dean_seal_master.read_master() / read_pc_models()
    (SealNumbering 'Master' vocabulary and the Pump Constraints models).
  - DB (PumpConfiguratorDB): cfg.PumpFamily, cfg.DeanSealReference,
    cfg.SeriesFieldOption, and the seal sheet tables read through src.api.dean_seal.
  - Live API (unless --no-api): POST /api/v2/families/DEAN/configurations/resolve-state.

Outputs / side effects:
  Read-only. Prints the report to the console; no files or tables are written.

Run (API on 127.0.0.1:8080 for the spot check):
  $env:PYTHONPATH="."; uv run python scripts/audit_dean_seal_options.py [--no-api]

Exit code: 0 iff every check passes; 1 on any FAIL.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from collections import Counter, defaultdict

import pyodbc

sys.path.insert(0, ".")
sys.path.insert(0, "scripts")
import load_dean_seal_master as dean_seal_master  # noqa: E402
from src.api import dean_seal as dean_seal_module  # noqa: E402

CONNECTION_STRING = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;'
      'Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;')
API_BASE_URL = "http://127.0.0.1:8080/api/v2/families/DEAN"
FIELDS = dean_seal_module.CASCADE_FIELDS + ("SEAL_OPTION", "SEAL_MANUFACTURER")
# Words ignored when deciding whether two option spellings are "the same option".
_STOP_WORDS = {"jc", "fas", "type", "seal", "psi"}


def _tokenize_text(value):
    return {token for token in re.split(r"[^a-z0-9]+", dean_seal_module._n(value)) if token and token not in _STOP_WORDS}


def looks_like_same_option(first_value, second_value):
    first_tokens, second_tokens = _tokenize_text(first_value), _tokenize_text(second_value)
    return bool(first_tokens) and bool(second_tokens) and (
        first_tokens == second_tokens or first_tokens <= second_tokens or second_tokens <= first_tokens)


def post(path, payload):
    request = urllib.request.Request(API_BASE_URL + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read().decode())


def main():
    use_api = "--no-api" not in sys.argv
    cursor = pyodbc.connect(CONNECTION_STRING).cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    domains = dean_seal_master.read_master()
    canonical_by_field = {field: {dean_seal_module._n(value): value for value in field_values} for field, field_values in domains.items()}
    sheet_ref_by_series = dict(cursor.execute("SELECT SeriesCode, SealRefKey FROM cfg.DeanSealReference").fetchall())
    options_by_series_size_field = defaultdict(list)
    standard_values_by_model = defaultdict(dict)
    for series, size, field_code, value, is_standard in cursor.execute(
            "SELECT SeriesCode, SizeCode, FieldCode, OptionValue, IsStandard FROM cfg.SeriesFieldOption "
            "WHERE PumpFamilyId=? AND FieldCode IN (%s) ORDER BY SeriesFieldOptionId" % ",".join("?" * len(FIELDS)),
            dean_family_id, *FIELDS):
        options_by_series_size_field[(series, size, field_code)].append(value)
        if is_standard:
            standard_values_by_model[(series, size)][field_code] = value
    sheet_values_by_ref = {}
    for sheet_ref in dean_seal_module.SHEET_TABLE:
        fields, rows, _ = dean_seal_module._sheet_rows(cursor, sheet_ref)
        sheet_values_by_ref[sheet_ref] = {field: {row[i] for row in rows} for i, field in enumerate(fields)}

    models = dean_seal_master.read_pc_models()
    status_counts = Counter()
    status_by_series = defaultdict(Counter)
    detail_series_by_key = defaultdict(set)          # (category, field, value) -> series
    computed_options_by_model = {}                   # (series, size) -> {field: [options]}
    for model in models:
        series, size = model["series"], model["size"]
        sheet_ref = sheet_ref_by_series.get(series)
        seed = {field: value for field, value in standard_values_by_model[(series, size)].items() if field in dean_seal_module.CASCADE_FIELDS}
        dean_seal_module.prune_seed(cursor, series, seed) if sheet_ref and sheet_ref != "X" else None
        allowed_options = {field: list(options_by_series_size_field.get((series, size, field), [])) for field in FIELDS}
        dean_seal_module.filter_options(cursor, series, seed, allowed_options, std=standard_values_by_model[(series, size)])
        computed_options_by_model[(series, size)] = allowed_options
        for field in FIELDS:
            for value, _marker in (model["cells"].get(field) or {}).items():
                if field in canonical_by_field:
                    master_value = dean_seal_master.to_master(field, value, canonical_by_field)
                    if master_value is None:
                        outcome = "NOT_ON_MASTER"
                    elif master_value not in options_by_series_size_field.get((series, size, field), []):
                        outcome = "LOADER_LOSS"
                    elif master_value in allowed_options[field]:
                        outcome = "OFFERED"
                    elif not sheet_ref or sheet_ref == "X":
                        outcome = "NO_SHEET"
                    else:
                        is_on_sheet = dean_seal_module.canon_value(field, master_value) in sheet_values_by_ref[sheet_ref].get(field, set())
                        if is_on_sheet:
                            outcome = "NARROWED_BY_STD"
                        else:
                            near_values = [sheet_value for sheet_value in sheet_values_by_ref[sheet_ref].get(field, set())
                                    if sheet_value not in {dean_seal_module._n(candidate) for candidate in domains[field]} and looks_like_same_option(sheet_value, master_value)]
                            outcome = "SPELLING_MISMATCH" if near_values else "NOT_ON_SHEET"
                            if near_values:
                                detail_series_by_key[("NEAR", field, master_value)].update(near_values)
                else:   # SEAL_OPTION: not on Master, loaded from Pump Constraints as-is
                    outcome = "OFFERED" if dean_seal_module._n(value) in {dean_seal_module._n(candidate) for candidate in allowed_options[field]} else "LOADER_LOSS"
                status_counts[outcome] += 1
                status_by_series[series][outcome] += 1
                if outcome != "OFFERED":
                    detail_series_by_key[(outcome, field, master_value if field in canonical_by_field and outcome != "NOT_ON_MASTER" else value)].add(series)

    # Master values no model offers at all
    offered_values_by_field = defaultdict(set)
    for (series, size, field), field_values in options_by_series_size_field.items():
        offered_values_by_field[field].update(field_values)
    never_offered_by_field = {field: [value for value in field_values if value not in offered_values_by_field[field]] for field, field_values in domains.items()}

    print("=" * 96)
    print(f"DEAN SEAL OPTION-COMPLETENESS AUDIT - {len(models)} models, {len(FIELDS)} seal fields")
    print("=" * 96)
    print("Pump Constraints offered values by outcome:", dict(status_counts))
    print("\nPer series (non-OFFERED outcomes):")
    for series in sorted(status_by_series):
        non_offered_counts = {entry_key: value for entry_key, value in status_by_series[series].items() if entry_key != "OFFERED"}
        print(f"  {series:18} {sheet_ref_by_series.get(series, '-'):14} offered={status_by_series[series]['OFFERED']:4} {non_offered_counts}")
    print("\nOmitted values (category, field, value -> series):")
    for (outcome, field, value), series_set in sorted(detail_series_by_key.items()):
        if outcome == "NEAR":
            continue
        extra = ""
        if outcome == "SPELLING_MISMATCH":
            extra = f"  sheet spelling: {sorted(detail_series_by_key[('NEAR', field, value)])}"
        print(f"  {outcome:17} {field:34} {value!r:48} {len(series_set):2} series{extra}")
    print("\nMaster values no Dean model offers:")
    for field, unoffered_values in never_offered_by_field.items():
        if unoffered_values:
            print(f"  {field}: {unoffered_values}")

    print("\nSheet values with no Master spelling (their permutations cannot be selected):")
    for sheet_ref in dean_seal_module.SHEET_TABLE:
        fields, rows, _ = dean_seal_module._sheet_rows(cursor, sheet_ref)
        for i, field in enumerate(fields):
            if field not in canonical_by_field:
                continue
            extra = Counter(row[i] for row in rows if row[i] not in canonical_by_field[field])
            for value, count in sorted(extra.items()):
                print(f"  {sheet_ref:14} {field:34} {value!r:34} {count:6} permutations")

    failed = 0
    for outcome in ("SPELLING_MISMATCH", "LOADER_LOSS"):
        count = status_counts[outcome]
        print(f"\n[{'PASS' if count == 0 else 'FAIL'}] no {outcome} ({count})")
        failed += count > 0
    no_sheet_count = status_counts["NO_SHEET"]
    print(f"[{'PASS' if no_sheet_count == 0 else 'FAIL'}] series without a sheet are never narrowed ({no_sheet_count})")
    failed += no_sheet_count > 0

    if use_api:
        mismatches = []
        sample_series = ["DL200", "CNV206", "PH2140", "R4240", "RA2096", "RTA3146", "RWA4166", "RS", "M300 (FRAME III)"]
        for series in sample_series:
            state = post("/configurations/resolve-state", {"series": series, "selections": {}})
            selections = state.get("selections") or {}
            size_text = str(selections.get("ALT_SIZE") or selections.get("SIZE") or "").lower()
            key = next((entry_key for entry_key in computed_options_by_model if entry_key[0] == series and str(entry_key[1]).lower() == size_text), None)
            if key is None:
                mismatches.append((series, "size not found"))
                continue
            api_options = state.get("allowable_options") or {}
            for field in FIELDS:
                if field in api_options and sorted(api_options[field]) != sorted(computed_options_by_model[key][field]):
                    mismatches.append((series, field, sorted(set(api_options[field]) ^ set(computed_options_by_model[key][field]))[:3]))
        is_ok = not mismatches
        print(f"[{'PASS' if is_ok else 'FAIL'}] API resolve-state seal option lists == audit lists ({len(sample_series)} series)"
              + ("" if is_ok else f" {mismatches[:4]}"))
        failed += not is_ok
        state = post("/configurations/resolve-state", {"series": "DL200", "selections": {}})
        offers_8bith = "JC Type 8BITH/8-1T" in (state.get("allowable_options") or {}).get("SEAL_TYPE", [])
        print(f"[{'PASS' if offers_8bith else 'FAIL'}] DL200 offers 'JC Type 8BITH/8-1T' (owner report)")
        failed += not offers_8bith

    print(f"\nRESULT: {'FAIL' if failed else 'PASS'} ({failed} failing checks)")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
