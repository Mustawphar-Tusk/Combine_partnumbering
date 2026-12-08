"""Audit the Dean seal milestone: seal options, seal spec tables, resolver, API and cascade.

Purpose: re-runnable milestone audit. Expectations are derived from the seal
workbook and the DB, not hardcoded (except the Isolation counts in E):
  A. Master options: every DEAN (series,size) carrying a replaced seal field has
     EXACTLY the Master contiguous-block options for it; no 'C/F' option remains;
     SEAL_CHAMBER_CONFIG and SEAL_OPTION were NOT replaced.
  B. cfg.DeanSealSpec row counts / price classes / code widths per sheet equal the
     workbook; every non-'X' DeanSealReference key has spec rows; Combined Table
     and Type sheets were not loaded.
  C. Resolver: a sample of spec rows per sheet resolves back to a code (lowest code
     on source-duplicate combos) with the right price class; no seal configuration
     -> '000'; Seal Option/Manufacturer never affect the code; incomplete/C-F
     selection -> 'TBD'; series with ref 'X' -> 'TBD'.
  D. API: PN carries the seal code between power-frame and flush groups with
     python==SQL parity; Seal component priced / C/F as per price class.
  F. Option cascade: the Seal Reference sheet and the selected Seal Type decide
     the allowable options; STD seeds and defaults behave (runs before E).
  E. Isolation: non-DEAN SeriesFieldOption / FeasibleConstraint / ConstraintFieldMap
     unchanged (3638 / 4500 / 28), and non-DEAN stg.SegmentCombinationImport rows
     unchanged (300608).

Source / inputs: SealNumbering.xlsx (read through load_dean_seal_spec: SRC copied
to a temp file, sheets in SHEETS) and load_dean_seal_master (Master vocabulary,
Pump Constraints models); PumpConfiguratorDB on localhost (cfg.PumpFamily,
cfg.SeriesFieldOption, cfg.DeanSealReference, cfg.DeanSealSheet,
cfg.DeanSealSpec_* tables, cfg.DeanSealSpecDiscarded, cfg.FeasibleConstraint,
cfg.ConstraintFieldMap, stg.SegmentCombinationImport*); the DEAN API at
/api/v2/families/DEAN (resolve-state, configured-products/resolve).

Outputs / side effects: read-only for the database. Writes only a temporary copy
of the workbook. The API calls are resolve (compute) requests. Prints
[PASS]/[FAIL] lines and a final "RESULT: n passed, m failed" line.

Run (API on 127.0.0.1:8080):
  $env:PYTHONPATH="."; uv run python scripts/audit_dean_seal.py

Exit code: 0 iff every check passes (non-zero if any check fails).
"""
from __future__ import annotations

import json
import random
import re
import sys
import urllib.request
from collections import Counter

import pyodbc

sys.path.insert(0, ".")
sys.path.insert(0, "scripts")
import load_dean_seal_master as seal_master_loader  # noqa: E402
import load_dean_seal_spec as seal_spec_loader  # noqa: E402
from src.api import dean_seal as dean_seal_api  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
import shutil, tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

BASE = "http://127.0.0.1:8080/api/v2/families/DEAN"
CONNECTION_STRING = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;'
      'Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;')
passed_count = failed_count = 0


def check(condition, message, detail=""):
    global passed_count, failed_count
    if condition:
        passed_count += 1
        print(f"  [PASS] {message}")
    else:
        failed_count += 1
        print(f"  [FAIL] {message} {detail}")


def post_json(path, payload):
    request = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode())


def main():
    connection = pyodbc.connect(CONNECTION_STRING)
    cursor = connection.cursor()
    dean = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    domains = seal_master_loader.read_master()
    misc_series = {row[0] for row in cursor.execute(
        "SELECT SeriesCode FROM cfg.DeanSealReference WHERE SealRefKey='Misc.'")}

    print("A. Seal options: Master vocabulary, Pump Constraints offer + STD per model")
    pc_models = seal_master_loader.read_pc_models()
    canonical_by_field = {field: {dean_seal_api._n(value): value for value in seal_values} for field, seal_values in domains.items()}
    expected_offers, expected_standards = {}, {}
    for model in pc_models:
        for field_code in domains:
            if field_code == "GLAND_GASKET":
                if model["series"] in misc_series:
                    expected_offers[(model["series"], model["size"], field_code)] = set(domains[field_code])
                continue
            for value, marker in (model["cells"].get(field_code) or {}).items():
                canonical_value = seal_master_loader.to_master(field_code, value, canonical_by_field)
                if canonical_value is None:
                    continue
                expected_offers.setdefault((model["series"], model["size"], field_code), set()).add(canonical_value)
                if marker == "STD":
                    expected_standards[(model["series"], model["size"], field_code)] = canonical_value
    rows = cursor.execute("SELECT SeriesCode, SizeCode, FieldCode, OptionValue, IsStandard FROM cfg.SeriesFieldOption "
                     "WHERE PumpFamilyId=? AND FieldCode IN (%s)" % ",".join("?" * len(domains)),
                     dean, *domains).fetchall()
    actual_options, actual_standards = {}, {}
    for series_code, size_code, field_code, value, is_standard in rows:
        actual_options.setdefault((series_code, size_code, field_code), []).append(value)
        if is_standard:
            actual_standards[(series_code, size_code, field_code)] = value
    failures = [key for key in set(actual_options) | set(expected_offers) if set(actual_options.get(key, [])) != expected_offers.get(key, set())]
    check(not failures, f"all {len(expected_offers)} (series,size,field) option sets == Pump Constraints offer in Master spelling", str(failures[:3]))
    check(all(value in domains[key[2]] for key, values in actual_options.items() for value in values), "every seal option value is a Master value")
    check(actual_standards == expected_standards, f"STD per (series,size,field) == Pump Constraints STD ({len(expected_standards)} STD cells)",
       f"diff={[key for key in set(actual_standards) ^ set(expected_standards)][:3]}")
    check(len({(key[0], key[1]) for key in actual_standards}) == len({(model['series'], model['size']) for model in pc_models}),
       "every model has seal STD values from Pump Constraints")
    check(not any(value == "C/F" for values in actual_options.values() for value in values), "no 'C/F' option in replaced seal fields")
    gasket_keys = [key for key in actual_options if key[2] == "GLAND_GASKET"]
    check(gasket_keys and all(key[0] in misc_series for key in gasket_keys), f"GLAND_GASKET only for Misc. series ({len(gasket_keys)} sets)")
    chamber_stats = cursor.execute("SELECT COUNT(*), SUM(CASE WHEN OptionValue LIKE 'Large Taper%' OR OptionValue LIKE '%Jacketed%' THEN 1 ELSE 0 END) "
                   "FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND FieldCode='SEAL_CHAMBER_CONFIG'", dean).fetchone()
    check(chamber_stats[0] == 616 and chamber_stats[1] > 0, "SEAL_CHAMBER_CONFIG left untouched (616 rows, wet-end values intact)", str(tuple(chamber_stats)))
    seal_option_count = cursor.execute("SELECT COUNT(*) FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND FieldCode='SEAL_OPTION'", dean).fetchone()[0]
    check(seal_option_count == 365, "SEAL_OPTION left untouched (365 rows)", str(seal_option_count))
    junk = {"Hastelloy C", "Tandem Component", "Standard Bore Jacketed"}
    check(not any(value in junk for values in actual_options.values() for value in values), "old-vocabulary / junk values absent from replaced fields")


    print("B. One spec table per sheet mirrors the workbook; duplicate permutations resolved (earlier row kept)")
    temp_workbook_path = Path(tempfile.mkdtemp()) / "s.xlsx"
    shutil.copy(seal_spec_loader.SRC, temp_workbook_path)
    workbook = load_workbook(temp_workbook_path, data_only=True, read_only=True)
    all_rows = {}
    for sheet_key in seal_spec_loader.SHEETS:
        all_rows[sheet_key] = seal_spec_loader.read_sheet(workbook, sheet_key)
    workbook.close()
    sheet_rows, collision_rows = {}, {}
    for sheet_key, spec_rows in all_rows.items():
        sheet_rows[sheet_key], collision_rows[sheet_key] = seal_spec_loader.dedupe(spec_rows)
    for sheet_key in seal_spec_loader.SHEETS:
        table = "cfg.DeanSealSpec_" + dean_seal_api.SHEET_TABLE[sheet_key]
        db_counts = cursor.execute(f"SELECT COUNT(*), COUNT(DISTINCT SealCode), COUNT(DISTINCT ComboHash), "
                       f"SUM(CASE WHEN PriceStatus='PRICED' THEN 1 ELSE 0 END), "
                       f"SUM(CASE WHEN PriceStatus='CF' THEN 1 ELSE 0 END), SUM(CASE WHEN PriceStatus='TBD' THEN 1 ELSE 0 END) "
                       f"FROM {table}").fetchone()
        state = Counter(row[6] for row in sheet_rows[sheet_key])
        count = len(sheet_rows[sheet_key])
        expected_count = (count, count, count, state["PRICED"], state["CF"], state["TBD"])
        check(tuple(db_counts) == expected_count, f"{table}: rows/codes/permutations/priced/CF/TBD = {expected_count} (permutation unique)", f"db={tuple(db_counts)}")
        discarded_count = cursor.execute("SELECT COUNT(*) FROM cfg.DeanSealSpecDiscarded WHERE SealRefKey=?", sheet_key).fetchone()[0]
        check(discarded_count == len(collision_rows[sheet_key]), f"{sheet_key}: {len(collision_rows[sheet_key])} later duplicate rows discarded and logged", f"db={discarded_count}")
        check(count + len(collision_rows[sheet_key]) == len(all_rows[sheet_key]), f"{sheet_key}: kept + discarded == workbook coded rows ({len(all_rows[sheet_key])})")
        numbers = [row[0] for row in cursor.execute(f"SELECT PermutationNo FROM {table} ORDER BY SourceRow")]
        check(numbers == list(range(1, count + 1)), f"{sheet_key}: permutation numbers re-sequenced 1..{count} in sheet order")
        wrong_count = cursor.execute(f"SELECT COUNT(*) FROM cfg.DeanSealSpecDiscarded d JOIN {table} t ON t.ComboHash=d.ComboHash "
                          f"WHERE d.SealRefKey=? AND (t.SealCode<>d.KeptSealCode OR t.SourceRow>=d.SourceRow OR t.SealCode=d.SealCode)", sheet_key).fetchone()[0]
        check(wrong_count == 0, f"{sheet_key}: every discarded row is LATER than the retained row of its permutation and its code is dropped")
        surviving_count = cursor.execute(f"SELECT COUNT(*) FROM cfg.DeanSealSpecDiscarded d JOIN {table} t ON t.SealCode=d.SealCode WHERE d.SealRefKey=?", sheet_key).fetchone()[0]
        check(surviving_count == 0, f"{sheet_key}: no discarded code survives in the sheet table")
    model = dict(cursor.execute("SELECT SealRefKey, SpecTable FROM cfg.DeanSealSheet").fetchall())
    check(model == {key: "DeanSealSpec_" + value for key, value in dean_seal_api.SHEET_TABLE.items()}, "cfg.DeanSealSheet maps each Seal Reference key to its own table")
    refs = {row[0] for row in cursor.execute("SELECT DISTINCT SealRefKey FROM cfg.DeanSealReference WHERE SealRefKey<>'X'")}
    check(refs <= set(model), f"every Seal Reference key has its own table {sorted(refs)}")
    check(cursor.execute("SELECT OBJECT_ID('cfg.DeanSealSpec','U')").fetchone()[0] is None,
       "no combined seal table remains (no cross-sheet permutation mixing)")

    print("C. Resolver round-trip and duplicate-permutation handling")
    random.seed(7)
    for sheet_key, spec_rows in sheet_rows.items():
        series = cursor.execute("SELECT TOP 1 SeriesCode FROM cfg.DeanSealReference WHERE SealRefKey=?", sheet_key).fetchone()[0]
        sample = random.sample(spec_rows, 150)
        failures = 0
        fields = [field for field in dean_seal_api.SEAL_KEY_FIELDS if not (field == "GLAND_GASKET" and sheet_key not in dean_seal_api.GASKET_SHEETS)]
        for row in sample:
            selections = dict(zip(fields, row[2].split("*")))
            selections["SEAL_OPTION"] = "Included"
            response = dean_seal_api.resolve_seal_spec(cursor, series, selections)
            if response["status"] != "resolved" or response["code"] != row[1]:
                failures += 1
        check(failures == 0, f"{sheet_key}: 150 sampled permutations resolve to their code", f"bad={failures}")
    for sheet_key, collided_rows in collision_rows.items():
        if not collided_rows:
            continue
        series = cursor.execute("SELECT TOP 1 SeriesCode FROM cfg.DeanSealReference WHERE SealRefKey=?", sheet_key).fetchone()[0]
        fields = [field for field in dean_seal_api.SEAL_KEY_FIELDS if not (field == "GLAND_GASKET" and sheet_key not in dean_seal_api.GASKET_SHEETS)]
        failures = 0
        for row in collided_rows[:60]:
            selections = dict(zip(fields, row[2].split("*")))
            selections["SEAL_OPTION"] = "Included"
            response = dean_seal_api.resolve_seal_spec(cursor, series, selections)
            if not (response["status"] == "resolved" and response["code"] == row[8][1] and response["code"] != row[1]):
                failures += 1
        check(failures == 0, f"{sheet_key}: a duplicated permutation resolves to the EARLIER row's code (never the discarded one)", f"bad={failures}")
    check(dean_seal_api.resolve_seal_spec(cursor, "RA2096", {})["code"] == "000", "no seal configuration field selected -> '000'")
    check(dean_seal_api.resolve_seal_spec(cursor, "RA2096", {"SEAL_OPTION": "Included", "SEAL_MANUFACTURER": "John Crane", "SEAL_CHAMBER_CONFIG": "Standard Bore"})["code"] == "000",
       "Seal Option / Seal Manufacturer / Seal Chamber Config alone never create a seal code ('000')")
    x_series = cursor.execute("SELECT TOP 1 SeriesCode FROM cfg.DeanSealReference WHERE SealRefKey='X'").fetchone()[0]
    x_series_response = dean_seal_api.resolve_seal_spec(cursor, x_series, {"SEAL_TYPE": domains["SEAL_TYPE"][0]})
    check(x_series_response["code"] == "TBD" and x_series_response["status"] == "pending", "series with ref 'X' + a seal selection -> 'TBD' (engineering)")
    incomplete_response = dean_seal_api.resolve_seal_spec(cursor, "DL200", {"SEAL_TYPE": domains["SEAL_TYPE"][0]})
    check(incomplete_response["code"] == "TBD", "incomplete seal selection -> 'TBD'")
    # Seal Option and Seal Manufacturer must not drive or affect the seal code
    variants = [{}] + [{"SEAL_OPTION": option} for option in ("Included", "Supplied by others, installed by Dean", "Supplied by others, installed by Others")] \
        + [{"SEAL_MANUFACTURER": manufacturer} for manufacturer in domains["SEAL_MANUFACTURER"]] \
        + [{"SEAL_OPTION": "Included", "SEAL_MANUFACTURER": "Custom"}]
    for sheet_key, spec_rows in sheet_rows.items():
        series = cursor.execute("SELECT TOP 1 SeriesCode FROM cfg.DeanSealReference WHERE SealRefKey=?", sheet_key).fetchone()[0]
        fields = [field for field in dean_seal_api.SEAL_KEY_FIELDS if not (field == "GLAND_GASKET" and sheet_key not in dean_seal_api.GASKET_SHEETS)]
        failures = 0
        for row in random.sample(spec_rows, 25):
            for value in variants:
                selections = {**dict(zip(fields, row[2].split("*"))), **value}
                response = dean_seal_api.resolve_seal_spec(cursor, series, selections)
                if response["code"] != row[1] or response["status"] != "resolved":
                    failures += 1
        check(failures == 0, f"{sheet_key}: Seal Option / Seal Manufacturer variants never change the seal code (25 permutations x {len(variants)} variants)", f"bad={failures}")
    print("D. API: PN slot, parity, pricing")
    count = 0
    for sheet_key in ['1.000" Shafts', "3.000" + '" Shafts', "Misc."]:
        series = cursor.execute("SELECT TOP 1 SeriesCode FROM cfg.DeanSealReference WHERE SealRefKey=?", sheet_key).fetchone()[0]
        spec_rows = sheet_rows[sheet_key]
        for want in (("PRICED", "BLANK") if sheet_key == "Misc." else ("PRICED", "CF")):
            state = post_json("/configurations/resolve-state", {"series": series, "selections": {}})
            selections = dict(state.get("selections") or {})
            selections["SERIES"] = series
            chamber_class = dean_seal_api.normalize_chamber(selections.get("SEAL_CHAMBER_CONFIG", "Standard Bore"))
            chamber_index = dean_seal_api.SEAL_KEY_FIELDS.index("SEAL_CHAMBER_CONFIG") - (
                0 if sheet_key in dean_seal_api.GASKET_SHEETS else 0)
            row = next((candidate for candidate in spec_rows if candidate[6] == want and candidate[0] == sheet_key
                      and candidate[2].split("*")[chamber_index] == chamber_class), None)
            if row is None:       # no row in the STD bore class (e.g. only 4 priced Misc. rows)
                row = next(candidate for candidate in spec_rows if candidate[6] == want and candidate[0] == sheet_key)
                chamber_class = row[2].split("*")[chamber_index]
                selections["SEAL_CHAMBER_CONFIG"] = "Large Bore" if "large" in chamber_class else "Standard Bore"
            fields = [field for field in dean_seal_api.SEAL_KEY_FIELDS if not (field == "GLAND_GASKET" and sheet_key not in dean_seal_api.GASKET_SHEETS)]
            seal_values = dict(zip(fields, row[2].split("*")))
            # restore Master casing for the values
            for field, value in seal_values.items():
                for master_value in domains.get(field, []):
                    if dean_seal_api._n(master_value) == value:
                        seal_values[field] = master_value
            seal_values["SEAL_CHAMBER_CONFIG"] = selections.get("SEAL_CHAMBER_CONFIG", "Standard Bore")
            selections.update(seal_values)
            selections["SEAL_OPTION"] = "Included"
            response = post_json("/configured-products/resolve", {"series": series, "selections": selections, "requested_by": "seal-audit"})
            numbers = response.get("part_number") or ""
            debug = response.get("segment_debug") or {}
            spec = debug.get("seal_spec") or {}
            slot = re.search(r"-%s-" % re.escape(debug.get("seal_code", "?")), numbers)
            seal_components = [pricing_line for pricing_line in (response.get("component_pricing") or []) if pricing_line.get("component") == "Seal"]
            if spec.get("status") == "resolved":
                is_expected_status = (spec.get("price_status") == want or (want == "CF" and spec.get("price_status") in ("CF",)))
                has_expected_component_price = bool(seal_components) and (seal_components[0].get("amount") is not None) == (want == "PRICED")
                check(bool(slot) and response.get("parity_ok") is True and is_expected_status and has_expected_component_price,
                   f"{sheet_key} {want}: PN {numbers} parity ok, Seal component {'priced' if want=='PRICED' else 'C/F'}",
                   f"spec={spec} comp={seal_components}")
            else:
                check(False, f"{sheet_key} {want}: seal did not resolve via API", f"spec={spec}")
            count += 1
    # PN independence from Seal Option / Seal Manufacturer, end to end (API)
    series = cursor.execute("SELECT TOP 1 SeriesCode FROM cfg.DeanSealReference WHERE SealRefKey='1.000\" Shafts'").fetchone()[0]
    first_row = sheet_rows['1.000" Shafts'][0]
    base = dict(post_json("/configurations/resolve-state", {"series": series, "selections": {}}).get("selections") or {})
    base["SERIES"] = series
    seal_values = dict(zip([field for field in dean_seal_api.SEAL_KEY_FIELDS if field != "GLAND_GASKET"], first_row[2].split("*")))
    for field in seal_values:
        for master_value in domains.get(field, []):
            if dean_seal_api._n(master_value) == seal_values[field]:
                seal_values[field] = master_value
    seal_values["SEAL_CHAMBER_CONFIG"] = base.get("SEAL_CHAMBER_CONFIG", "Standard Bore")
    part_numbers, price_lines_by_variant = set(), {}
    for seal_option in ("Included", "Supplied by others, installed by Dean"):
        for manufacturer in ("Dean Choice", "John Crane", "Custom"):
            selections = {**base, **seal_values, "SEAL_OPTION": seal_option, "SEAL_MANUFACTURER": manufacturer}
            response = post_json("/configured-products/resolve", {"series": series, "selections": selections, "requested_by": "seal-audit"})
            part_numbers.add(response["part_number"])
            price_lines_by_variant[(seal_option, manufacturer)] = [candidate for candidate in response["component_pricing"] if candidate["component"] == "Seal"]
    check(len(part_numbers) == 1 and f"-{first_row[1]}-" in next(iter(part_numbers)),
       f"API: Seal Option x Seal Manufacturer variants (6) give ONE identical PN carrying the seal code {first_row[1]}", str(part_numbers))
    check(all(bool(value) for (option, manufacturer), value in price_lines_by_variant.items() if option == "Included")
       and not any(value for (option, manufacturer), value in price_lines_by_variant.items() if option != "Included"),
       "Seal price line follows Seal Option (pricing only); the PN does not")
    selections = dict(base)
    for field in dean_seal_api.CASCADE_FIELDS:
        selections.pop(field, None)
    response = post_json("/configured-products/resolve", {"series": series, "selections": {**selections, "SEAL_OPTION": "Included", "SEAL_MANUFACTURER": "John Crane"}, "requested_by": "seal-audit"})
    parts = (response.get("part_number") or "").split("-")
    check(len(parts) >= 5 and parts[4] == "000" and response.get("parity_ok") is True,
       f"no seal configuration selected -> '-000-' slot even with Seal Option Included ({response.get('part_number')})")
    print("F. Option cascade: Seal Reference sheet + selected Seal Type decide the options")
    cascade_fields = dean_seal_api.CASCADE_FIELDS
    sheet_tuples = {}
    for sheet_key, spec_rows in all_rows.items():
        sheet_fields = [field for field in dean_seal_api.SEAL_KEY_FIELDS if not (field == "GLAND_GASKET" and sheet_key not in dean_seal_api.GASKET_SHEETS)]
        sheet_tuples[sheet_key] = [dict(zip(sheet_fields, row[2].split("*"))) for row in spec_rows]

    def compute_expected_options(ref, context, field, series=None, size=None):
        context = {key: dean_seal_api.canon_value(key, value) for key, value in context.items()}
        seal_values = {permutation[field] for permutation in sheet_tuples[ref] if field in permutation and all(permutation.get(key) == value for key, value in context.items())}
        offer = expected_offers.get((series, size, field), set(domains[field])) if series else set(domains[field])
        return {dean_seal_api._n(option) for option in offer if dean_seal_api.canon_value(field, option) in seal_values}
    def read_allowable_options(series, size, selections):
        state = post_json("/configurations/resolve-state", {"series": series, "selections": {"ALT_SIZE": size, **selections}})
        return state.get("allowable_options") or {}

    for sheet_key in sheet_rows:
        series = cursor.execute("SELECT TOP 1 SeriesCode FROM cfg.DeanSealReference WHERE SealRefKey=?", sheet_key).fetchone()[0]
        size = cursor.execute("SELECT TOP 1 SizeCode FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND SeriesCode=? "
                         "AND SizeCode IS NOT NULL ORDER BY SizeCode", dean, series).fetchone()[0]
        types_master = domains["SEAL_TYPE"]
        initial_options = read_allowable_options(series, size, {})
        expected_types = compute_expected_options(sheet_key, {}, "SEAL_TYPE", series, size)
        actual_types = {dean_seal_api._n(value) for value in initial_options.get("SEAL_TYPE", [])}
        check(actual_types == expected_types,
           f"{sheet_key} ({series}): Seal Type options == offered types present on the sheet ({len(expected_types)})",
           f"extra={sorted(actual_types - expected_types)[:3]} missing={sorted(expected_types - actual_types)[:3]}")
        failures = []
        for seal_type in sorted(expected_types)[:4]:
            original_value = next(option for option in domains["SEAL_TYPE"] if dean_seal_api._n(option) == seal_type)
            narrowed_options = read_allowable_options(series, size, {"SEAL_TYPE": original_value})
            for field in cascade_fields:
                if field == "SEAL_TYPE" or field not in narrowed_options:
                    continue
                actual_set = {dean_seal_api._n(value) for value in narrowed_options.get(field, [])}
                expected_set = compute_expected_options(sheet_key, {"SEAL_TYPE": seal_type}, field, series, size)
                if actual_set != expected_set:
                    failures.append((seal_type[:25], field[:20], sorted(actual_set ^ expected_set)[:3]))
        check(not failures, f"{sheet_key}: every seal field's options == sheet values for the selected Seal Type (4 types)", str(failures[:3]))
        # second level: Seal Type + Seal Configuration
        seal_type = sorted(expected_types)[0]
        original_value = next(option for option in domains["SEAL_TYPE"] if dean_seal_api._n(option) == seal_type)
        seal_configurations = sorted(compute_expected_options(sheet_key, {"SEAL_TYPE": seal_type}, "SEAL_CONFIGURATION", series, size))
        original_configuration = next(option for option in domains["SEAL_CONFIGURATION"] if dean_seal_api._n(option) == seal_configurations[0])
        narrowed_options = read_allowable_options(series, size, {"SEAL_TYPE": original_value, "SEAL_CONFIGURATION": original_configuration})
        failures = [field for field in cascade_fields if field in narrowed_options and field not in ("SEAL_TYPE", "SEAL_CONFIGURATION")
               and {dean_seal_api._n(value) for value in narrowed_options[field]} != compute_expected_options(sheet_key, {"SEAL_TYPE": seal_type, "SEAL_CONFIGURATION": seal_configurations[0]}, field, series, size)]
        check(not failures, f"{sheet_key}: Seal Type + Seal Configuration narrows further to the sheet", str(failures[:3]))

    # STD seed: Pump Constraints STD values seeded; drivers form a permutation,
    # each default valid with the drivers; defaults never narrow Seal Type.
    bad_seed, bad_narrow, bad_pick, seeded_count = [], [], [], 0
    for series_code, ref in cursor.execute("SELECT SeriesCode, SealRefKey FROM cfg.DeanSealReference WHERE SealRefKey<>'X'").fetchall():
        sizes = [row[0] for row in cursor.execute("SELECT DISTINCT SizeCode FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? "
                                          "AND SeriesCode=? AND SizeCode IS NOT NULL ORDER BY SizeCode", dean, series_code)]
        if not sizes:
            continue
        state = post_json("/configurations/resolve-state", {"series": series_code, "selections": {}})
        selections = state.get("selections") or {}
        size_text = str(selections.get("ALT_SIZE") or selections.get("SIZE") or sizes[0]).lower()
        size = next((candidate_size for candidate_size in sizes if candidate_size.lower() == size_text), sizes[0])
        standard_by_field = {field: expected_standards[(series_code, size, field)] for field in cascade_fields if (series_code, size, field) in expected_standards}
        want = dict(standard_by_field)
        dean_seal_api.prune_seed(cursor, series_code, want)
        have = {field: selections[field] for field in cascade_fields if selections.get(field)}
        seeded_count += len(have)
        if {field: dean_seal_api._n(value) for field, value in have.items()} != {field: dean_seal_api._n(value) for field, value in want.items()}:
            bad_seed.append((series_code, sorted(set(have) ^ set(want))[:4]))
        drivers = {field: dean_seal_api._n(selections[field]) for field in dean_seal_api.DRIVER_FIELDS if selections.get(field)}
        expected_driver_types = compute_expected_options(ref, drivers, "SEAL_TYPE", series_code, size) if "SEAL_TYPE" not in drivers else \
            compute_expected_options(ref, {key: value for key, value in drivers.items() if key != "SEAL_TYPE"}, "SEAL_TYPE", series_code, size)
        actual_driver_types = {dean_seal_api._n(value) for value in (state.get("allowable_options") or {}).get("SEAL_TYPE", [])}
        if actual_driver_types != expected_driver_types:
            bad_narrow.append((series_code, len(actual_driver_types), len(expected_driver_types)))
        if "SEAL_TYPE" not in drivers and expected_driver_types:
            pick = sorted(expected_driver_types)[-1]
            original_value = next(option for option in domains["SEAL_TYPE"] if dean_seal_api._n(option) == pick)
            state_after_pick = post_json("/configurations/resolve-state", {"series": series_code, "selections": {**selections, "SEAL_TYPE": original_value},
                                                         "changed_field": "SEAL_TYPE"})
            selections_after_pick = state_after_pick.get("selections") or {}
            context = {field: dean_seal_api.canon_value(field, selections_after_pick[field]) for field in cascade_fields if selections_after_pick.get(field) and field in sheet_tuples[ref][0]}
            seal_conflicts = [candidate for candidate in state_after_pick.get("conflicts") or [] if candidate["field"] in cascade_fields]
            if seal_conflicts or not any(all(permutation.get(key) == value for key, value in context.items()) for permutation in sheet_tuples[ref]):
                bad_pick.append((series_code, pick[:30], [candidate["field"] for candidate in seal_conflicts][:3]))
    check(not bad_seed, f"fresh configuration seeds the Pump Constraints seal STD values for every series ({seeded_count} seeded values)", str(bad_seed[:4]))
    check(not bad_narrow, "seeded defaults never narrow Seal Type (offered types on the sheet, filtered only by Seal Configuration)", str(bad_narrow[:4]))
    check(not bad_pick, "picking a Seal Type clears defaults that do not fit it: no seal conflicts, remaining seal values form a sheet permutation", str(bad_pick[:4]))
    print("E. Isolation (Fybroc / non-DEAN unchanged)")
    for table_name, expected_count in (("SeriesFieldOption", 3638), ("FeasibleConstraint", 4500), ("ConstraintFieldMap", 28)):
        value = cursor.execute(f"SELECT COUNT(*) FROM cfg.{table_name} WHERE PumpFamilyId<>?", dean).fetchone()[0]
        check(value == expected_count, f"non-DEAN cfg.{table_name} == {expected_count}", str(value))
    staging_count = cursor.execute("SELECT COUNT(*) FROM stg.SegmentCombinationImport i JOIN stg.SegmentCombinationImportBatch b "
                    "ON b.ImportBatchId=i.ImportBatchId WHERE b.FamilyCode<>'DEAN'").fetchone()[0]
    check(staging_count == 300608, "non-DEAN stg.SegmentCombinationImport == 300608", str(staging_count))

    print(f"\nRESULT: {passed_count} passed, {failed_count} failed")
    return 1 if failed_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
