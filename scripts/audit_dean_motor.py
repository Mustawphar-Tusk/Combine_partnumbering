"""Purpose: Audit the Dean motor numbering load (Motor Numbering.xlsm): motor option values, block and
combination consistency, motor prices, API behaviour and isolation of non-DEAN rows.
Source / inputs: Motor Numbering.xlsm and the Dean PumpConfiguration_Logic workbook (copied to temp
files before opening), PumpConfiguratorDB tables cfg.SeriesFieldOption / cfg.FeasibleConstraint /
cfg.ConstraintFieldMap / stg.SegmentCombinationImport / price.DeanMotorPrice, and the live v2 API.
Outputs / side effects: read-only for the database; creates temp workbook copies; the API calls
(resolve-state, configured-products/resolve) may record resolved configured products. Prints
PASS/FAIL lines and a final RESULT line.
Run: (API on 127.0.0.1:8080) uv run python scripts/audit_dean_motor.py
Exit code: 0 iff every check passes; 1 otherwise.

Expectations come from Motor Numbering.xlsm 'Pricing' (options block A1:AC72 and
the motor combinations) and Pump Constraints (per-series frame sizes):
  A. Options: every Dean series offers exactly the Pricing-block values for the 9
     motor fields; Motor STD = 'Included', no other motor STD; FRAME_SIZE per
     (series, size) == the Pump Constraints frame set (canonical form).
  B. Block <-> combinations: every block value occurs in the motor combinations
     and every combination value is in the block.
  C. Price: one price.DeanMotorPrice row per combination code; numeric vs C.F.
     split equals the workbook.
  D. API: Motor auto-selected 'Included' for every bundle that includes a motor
     (fresh seed and on change); bundles without a motor drop the motor fields; a
     full motor spec gives the combination's code in the PN and its price / C.F.;
     frame options shown == Pump Constraints frames that have a motor combination.
  E. Isolation: non-DEAN rows unchanged.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

import pyodbc

sys.path.insert(0, "scripts")
import load_dean_motor_options as motor_options_module  # noqa: E402
import load_dean_motor_numbering as motor_numbering_module  # noqa: E402

CONNECTION_STRING = motor_options_module.CS
API_BASE_URL = "http://127.0.0.1:8080/api/v2/families/DEAN"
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
    request = urllib.request.Request(API_BASE_URL + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=180) as row:
        return json.loads(row.read().decode())


def main():
    cursor = pyodbc.connect(CONNECTION_STRING).cursor()
    dean = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    block = motor_options_module.read_block()

    print("A. Motor options and frame sizes")
    series = sorted({row[0] for row in cursor.execute(
        "SELECT DISTINCT SeriesCode FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND FieldCode='PUMP_CONFIGURATION'", dean)})
    motor_values_by_series_field = defaultdict(list)
    standard_by_series_field = {}
    for series_code, field_code, value, is_standard in cursor.execute(
            "SELECT SeriesCode, FieldCode, OptionValue, IsStandard FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? "
            "AND FieldCode IN (%s) AND SizeCode IS NULL" % ",".join("?" * len(motor_options_module.OPTION_FIELDS)), dean, *motor_options_module.OPTION_FIELDS):
        motor_values_by_series_field[(series_code, field_code)].append(value)
        if is_standard:
            standard_by_series_field[(series_code, field_code)] = value
    bad = [(series_code, field_code) for series_code in series for field_code in motor_options_module.OPTION_FIELDS if sorted(motor_values_by_series_field.get((series_code, field_code), [])) != sorted(block[field_code])]
    check(not bad, f"{len(series)} series x {len(motor_options_module.OPTION_FIELDS)} motor fields == Pricing A1:AC72 values", str(bad[:4]))
    check(all(standard_by_series_field.get((series_code, "MOTOR")) == "Included" for series_code in series) and
       all(field_code == "MOTOR" for (_series, field_code) in standard_by_series_field), "Motor STD = 'Included' on every series; no other motor field has a STD")
    # FRAME_SIZE vs Pump Constraints
    import d110_load_dean_config_v01 as dean_config_loader
    temp_workbook_path = Path(tempfile.mkdtemp()) / dean_config_loader.WB_PATH.name
    shutil.copy(dean_config_loader.WB_PATH, temp_workbook_path)
    from openpyxl import load_workbook
    workbook = load_workbook(temp_workbook_path, data_only=True, read_only=True)
    models, _unused_second, _unused_third = dean_config_loader.read_pump_constraints(workbook)
    workbook.close()
    pump_constraint_frames = {(model["series"], model["size"]): {motor_options_module.canon_frame(dean_config_loader._norm_value("FRAME_SIZE", value))
                                            for value in (model["cells"].get("FRAME_SIZE") or {})} for model in models}
    db_frames = defaultdict(set)
    for series_code, size, value in cursor.execute("SELECT SeriesCode, SizeCode, OptionValue FROM cfg.SeriesFieldOption "
                                  "WHERE PumpFamilyId=? AND FieldCode='FRAME_SIZE'", dean):
        db_frames[(series_code, size)].add(value)
    bad_frame_keys = [entry_key for entry_key in pump_constraint_frames if pump_constraint_frames[entry_key] != db_frames.get(entry_key, set())]
    check(not bad_frame_keys, f"FRAME_SIZE per (series,size) == Pump Constraints ({len(pump_constraint_frames)} models)", str(bad_frame_keys[:3]))
    no_frames = sorted({entry_key[0] for entry_key, value in pump_constraint_frames.items() if not value})
    print(f"    series with no Pump Constraints frame size: {no_frames}")

    print("B. Pricing block <-> motor combinations")
    combo_values_by_field = motor_options_module.combo_values(cursor)
    diff = {field_code: (sorted(set(block[field_code]) - combo_values_by_field[field_code]), sorted(combo_values_by_field[field_code] - set(block[field_code]))) for field_code in block
            if set(block[field_code]) != combo_values_by_field[field_code]}
    check(not diff, "every block value has combinations and every combination value is in the block", str(diff)[:200])
    combo_counts = cursor.execute("SELECT COUNT(*), COUNT(DISTINCT SegmentValue) FROM stg.SegmentCombinationImport "
                       "WHERE FamilyCode='DEAN' AND SegmentCode='MOTOR_SPEC'").fetchone()

    print("C. Motor price")
    motor_temp_workbook_path = Path(tempfile.mkdtemp()) / motor_numbering_module.WB_PATH.name
    shutil.copy(motor_numbering_module.WB_PATH, motor_temp_workbook_path)
    motor_workbook = load_workbook(motor_temp_workbook_path, data_only=True, read_only=True)
    combos = list(motor_numbering_module.read_combos(motor_workbook))
    motor_workbook.close()
    workbook_numeric_count = sum(1 for *_rest, price in combos if motor_numbering_module._price_num(price)[1] is False)
    price = cursor.execute("SELECT COUNT(*), SUM(CASE WHEN IsContactFactory=0 THEN 1 ELSE 0 END) FROM price.DeanMotorPrice").fetchone()
    check(combo_counts[0] == len(combos) == combo_counts[1], f"MOTOR_SPEC combinations == workbook ({len(combos):,}, codes unique)", str(tuple(combo_counts)))
    check(tuple(price) == (len(combos), workbook_numeric_count), f"price.DeanMotorPrice rows/numeric == workbook ({len(combos):,} / {workbook_numeric_count}; rest C.F.)", str(tuple(price)))
    price_header_workbook = load_workbook(motor_temp_workbook_path, data_only=True, read_only=True)
    pre_combo_codes = [row[motor_numbering_module.COL_COMBINED - 1] for row in price_header_workbook["Pricing"].iter_rows(min_row=96, max_row=motor_numbering_module.COMBO_FIRST_DATA_ROW - 1,
                                                                       max_col=motor_numbering_module.COL_PRICE, values_only=True)]
    price_header_workbook.close()
    leaked = cursor.execute("SELECT COUNT(*) FROM stg.SegmentCombinationImport WHERE FamilyCode='DEAN' AND SegmentCode='MOTOR_SPEC' "
                       "AND SegmentValue IN (%s)" % ",".join("?" * len(pre_combo_codes)), *pre_combo_codes).fetchone()[0] if pre_combo_codes else 0
    check(motor_numbering_module.COMBO_FIRST_DATA_ROW == 98 and min(row[1] for row in combos) == 98 and max(row[1] for row in combos) == 34179 and leaked == 0,
       f"combinations come from rows 98..34179 only (rows 96-97 codes {pre_combo_codes} not loaded)")
    permutation_numbers = [row[0] for row in cursor.execute("SELECT SourceId FROM stg.SegmentCombinationImport WHERE FamilyCode='DEAN' "
                                    "AND SegmentCode='MOTOR_SPEC' ORDER BY SourceRow")]
    check(permutation_numbers == list(range(1, len(permutation_numbers) + 1)),
       f"regenerated permutation numbers are 1..{len(permutation_numbers)}, increasing in sheet order, unique")
    distinct_key_count = cursor.execute("SELECT COUNT(DISTINCT CombinationKey) FROM stg.SegmentCombinationImport WHERE FamilyCode='DEAN' "
                   "AND SegmentCode='MOTOR_SPEC'").fetchone()[0]
    check(distinct_key_count == len(permutation_numbers), "no permutation collision: every motor combination (10 spec values) is unique", f"{distinct_key_count} vs {len(permutation_numbers)}")
    permutation_mismatch_count = cursor.execute("SELECT COUNT(*) FROM price.DeanMotorPrice p JOIN stg.SegmentCombinationImport s ON s.SegmentValue=p.MotorCode "
                   "AND s.FamilyCode='DEAN' AND s.SegmentCode='MOTOR_SPEC' WHERE s.SourceId<>p.PermutationNo").fetchone()[0]
    check(permutation_mismatch_count == 0, "price.DeanMotorPrice.PermutationNo matches the spec permutation for every code")
    missing_price_count = cursor.execute("SELECT COUNT(*) FROM stg.SegmentCombinationImport s LEFT JOIN price.DeanMotorPrice p "
                     "ON p.MotorCode=s.SegmentValue WHERE s.FamilyCode='DEAN' AND s.SegmentCode='MOTOR_SPEC' "
                     "AND p.MotorCode IS NULL").fetchone()[0]
    check(missing_price_count == 0, "every motor code has a price row (numeric or C.F.)", str(missing_price_count))

    print("D. API behaviour")
    combo_frames = combo_values_by_field["FRAME_SIZE"]
    # fresh seeds
    bad_seed, bad_drop, bad_auto, bad_frames = [], [], [], []
    for series_code in series:
        state = post_json("/configurations/resolve-state", {"series": series_code, "selections": {}})
        selections = state.get("selections") or {}
        pump_configuration = str(selections.get("PUMP_CONFIGURATION") or "")
        has_motor = "motor" in pump_configuration.lower()
        if has_motor and selections.get("MOTOR") != "Included":
            bad_seed.append((series_code, pump_configuration, selections.get("MOTOR")))
        if not has_motor and any(field_code in selections for field_code in motor_options_module.OPTION_FIELDS + ["FRAME_SIZE"]):
            bad_drop.append((series_code, pump_configuration))
        allowable_options = state.get("allowable_options") or {}
        pump_configurations = allowable_options.get("PUMP_CONFIGURATION") or []
        motor_bundle = next((bundle for bundle in pump_configurations if "motor" in bundle.lower()), None)
        if motor_bundle:
            reseeded_selections = {entry_key: value for entry_key, value in selections.items() if entry_key not in motor_options_module.OPTION_FIELDS}
            reseeded_selections["PUMP_CONFIGURATION"] = motor_bundle
            state_after_switch = post_json("/configurations/resolve-state", {"series": series_code, "selections": reseeded_selections,
                                                         "changed_field": "PUMP_CONFIGURATION"})
            selections_after_switch = state_after_switch.get("selections") or {}
            if selections_after_switch.get("MOTOR") != "Included" or (state_after_switch.get("reset_fields") or {}).get("MOTOR") != "Included":
                bad_auto.append((series_code, motor_bundle, selections_after_switch.get("MOTOR")))
            size_text = str(selections_after_switch.get("ALT_SIZE") or selections_after_switch.get("SIZE") or "").lower()
            key = next((entry_key for entry_key in pump_constraint_frames if entry_key[0] == series_code and str(entry_key[1]).lower() == size_text), None)
            expected = {frame_size for frame_size in pump_constraint_frames.get(key, set()) if frame_size in combo_frames}
            api_frames = set((state_after_switch.get("allowable_options") or {}).get("FRAME_SIZE") or [])
            if api_frames != expected:
                bad_frames.append((series_code, len(api_frames), len(expected), sorted(api_frames ^ expected)[:3]))
    check(not bad_seed, "fresh configuration with a motor bundle seeds Motor = 'Included'", str(bad_seed[:4]))
    check(not bad_drop, "bundles without a motor carry no motor fields", str(bad_drop[:4]))
    check(not bad_auto, "switching to a motor bundle auto-selects Motor = 'Included' (reported in reset_fields)", str(bad_auto[:4]))
    check(not bad_frames, "frame options shown == Pump Constraints frames that have a motor combination (all series)", str(bad_frames[:4]))

    # full motor spec -> PN code + price
    fields = motor_numbering_module.MOTOR_FIELD_ORDER
    by_frame = defaultdict(list)
    for _source_id, _source_row, _combination_key, code, selections, combo_price in combos:
        by_frame[selections["FRAME_SIZE"]].append((code, selections, combo_price))
    checked = 0
    for want_contact_factory in (False, True):
        for series_code in ("R4140", "RA3146", "DL200"):
            state = post_json("/configurations/resolve-state", {"series": series_code, "selections": {}})
            selections = dict(state.get("selections") or {})
            size_text = str(selections.get("ALT_SIZE") or selections.get("SIZE") or "").lower()
            key = next((entry_key for entry_key in pump_constraint_frames if entry_key[0] == series_code and str(entry_key[1]).lower() == size_text), None)
            candidates = [item for frame_size in sorted(pump_constraint_frames.get(key, set())) for item in by_frame.get(frame_size, [])
                    if motor_numbering_module._price_num(item[2])[1] is want_contact_factory]
            if not candidates:
                continue
            code, motor_selections, combo_price = candidates[0]
            selections.update({"PUMP_CONFIGURATION": "Pump and Motor", **motor_selections, "SERIES": series_code})
            resolved_product = post_json("/configured-products/resolve", {"series": series_code, "selections": selections, "requested_by": "motor-audit"})
            part_number = resolved_product.get("part_number") or ""
            motor_components = [item for item in resolved_product.get("component_pricing") or [] if item.get("component") == "Motor"]
            amount = motor_numbering_module._price_num(combo_price)[0]
            is_expected_result = part_number.endswith("-" + code) and resolved_product.get("parity_ok") is True and motor_components and (
                (motor_components[0].get("amount") is None) if want_contact_factory else abs((motor_components[0].get("amount") or 0) - amount) < 0.01)
            check(is_expected_result, f"{series_code}: motor {'C.F.' if want_contact_factory else 'priced'} spec -> PN ...-{code}, Motor line "
               f"{'C/F' if want_contact_factory else amount}", f"pn={part_number} comp={motor_components}")
            checked += 1
            break

    # Motor Frame PN code: every offered frame that exists in the Motor Frame table
    # (in either the HP or the workbook VP spelling) must code, never '00'.
    sys.path.insert(0, ".")
    from src.api import dean_identifier as dean_identifier_module
    import re as regex_module
    motor_frame_table = {row[0].upper() for row in cursor.execute("SELECT CombinationKey FROM stg.SegmentCombinationImport "
                                            "WHERE FamilyCode='DEAN' AND SegmentCode='MOTOR_FRAME'")}
    offered = sorted({row[0] for row in cursor.execute("SELECT DISTINCT OptionValue FROM cfg.SeriesFieldOption "
                                              "WHERE PumpFamilyId=? AND FieldCode='FRAME_SIZE'", dean)})
    in_table = [frame_size for frame_size in offered if frame_size.upper() in motor_frame_table or regex_module.sub(r"HP$", "VP", frame_size.upper()) in motor_frame_table]
    uncoded = [frame_size for frame_size in in_table if dean_identifier_module.resolve_motor_frame(cursor, {"FRAME_SIZE": frame_size}) == "00"]
    check(not uncoded, f"Motor Frame PN code resolves for every offered frame in the frame table "
       f"({len(in_table)} of {len(offered)}; HP frames match the table's VP spelling)", str(uncoded[:5]))
    print(f"    offered frames with no Motor Frame code: {sorted(set(offered) - set(in_table))}")

    print("E. Isolation")
    for table_name, expected in (("SeriesFieldOption", 3638), ("FeasibleConstraint", 4500), ("ConstraintFieldMap", 28)):
        value = cursor.execute(f"SELECT COUNT(*) FROM cfg.{table_name} WHERE PumpFamilyId<>?", dean).fetchone()[0]
        check(value == expected, f"non-DEAN cfg.{table_name} == {expected}", str(value))
    print(f"\nRESULT: {passed_count} passed, {failed_count} failed")
    return 1 if failed_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
