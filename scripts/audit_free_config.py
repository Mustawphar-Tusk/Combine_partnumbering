"""Purpose: U150 audit of the free-edit configuration endpoint (POST /configurations/resolve-state):
STD auto-populate, allowable options, non-destructive upstream correction and resolvability.
Source / inputs: the FYBROC API at /api/v2/families/FYBROC (resolve-state and
configured-products/resolve) for series 1500 and 5500. No database access.

Outputs / side effects: read-only. Prints [PASS]/[FAIL] lines per check and a final
"=== RESULT: n passed, m failed ===" line.

Run: (API on 127.0.0.1:8080) uv run python scripts/audit_free_config.py

Exit code: 0 iff every check passes (1 if any fails or the API is unreachable).


Guards the free-edit UX contract for the new endpoint that powers the
configurator UI. Unlike the linear-walk /evaluate (one current field, blanket
prefix pruning), resolve-state exposes a COMPLETE configuration with per-field,
omni-directional allowable options and non-destructive upstream correction.

Asserts, for representative series (1500 horizontal, 5500 vertical):

  1. STD auto-populate: selecting a series (empty selections) seeds a value for
     EVERY configurable field that has a STANDARD default in the workbook, and
     the seeded config is internally consistent (valid=True). (Fields the
     workbook does not default - size, motor HP, impeller trim, length, etc. -
     are intentionally left unset but still offered valid options.)

  2. Allowable integrity: every applicable field's allowable option list is
     non-empty, and each seeded value is contained in its own field's allowable
     set (the STD is never an illegal option).

  3. Non-destructive upstream correction: after choosing downstream values, a
     valid change to an UPSTREAM field keeps the still-valid downstream picks
     untouched (nothing is reset or dropped that did not have to be).

  4. Invalidation is NON-DESTRUCTIVE and REPORTED: a change that makes a prior
     selection incompatible KEEPS that selection (never silently changes it) and
     reports it in `conflicts` with the field(s) it conflicts with and the
     recommended compatible options - so the user corrects it deliberately.

  5. Resolvability: a completed free-edit configuration still resolves to a Part
     Number / SKU with parity_ok (Python assembly == SQL assembly).
"""

import json
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8080/api/v2/families/FYBROC"
SERIES = ["1500", "5500"]


def post_json(path, payload):
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as http_response:
        return json.loads(http_response.read())


def wait_for_api():
    for _ in range(40):
        try:
            post_json("/configurations/resolve-state", {"series": "1500", "selections": {}})
            return True
        except Exception:
            time.sleep(1)
    return False


def normalize_value(raw_value):
    return str(raw_value).strip().lower()


def contains_option(value, options):
    return any(normalize_value(value) == normalize_value(candidate_option) for candidate_option in options)


def main():
    if not wait_for_api():
        print("FAIL: API server not reachable on 127.0.0.1:8080")
        return 1

    passed_counter = [0]
    failed_counter = [0]

    def check(condition, message):
        condition = bool(condition)
        passed_counter[0] += condition
        failed_counter[0] += (not condition)
        print(f"  [{'PASS' if condition else 'FAIL'}] {message}")

    for series in SERIES:
        print(f"\n=== {series}: free-edit resolve-state ===")

        # --- (1) STD auto-populate on series select --------------------------
        seed = post_json("/configurations/resolve-state",
                    {"series": series, "selections": {}})
        check(seed.get("valid") is True, f"{series}: seed valid=True")
        ordered_fields = seed.get("ordered_fields", [])
        selections = seed.get("selections", {})
        allowable_options = seed.get("allowable_options", {})
        standard_defaults = seed.get("standard_defaults", {})
        check(len(ordered_fields) > 0, f"{series}: has applicable fields ({len(ordered_fields)})")

        # Every field that HAS a STD default must be seeded to that STD.
        std_fields = [field_code for field_code in ordered_fields if field_code in standard_defaults]
        unseeded_std = [field_code for field_code in std_fields if field_code not in selections]
        check(not unseeded_std,
           f"{series}: every field with a STD is seeded "
           f"({len(std_fields)} std fields, {len(unseeded_std)} unseeded)")
        wrong_std = [field_code for field_code in std_fields
                     if field_code in selections and normalize_value(selections[field_code]) != normalize_value(standard_defaults[field_code])]
        check(not wrong_std,
           f"{series}: seeded values equal their STD ({len(wrong_std)} mismatched)")

        # --- (2) Allowable integrity ----------------------------------------
        empty_allow = [field_code for field_code in ordered_fields if not allowable_options.get(field_code)]
        check(not empty_allow,
           f"{series}: every field has non-empty allowable ({len(empty_allow)} empty)")
        bad_membership = [
            field_code for field_code, selected_value in selections.items()
            if field_code in allowable_options and not contains_option(selected_value, allowable_options[field_code])
        ]
        check(not bad_membership,
           f"{series}: every seeded value is within its allowable "
           f"({len(bad_membership)} out-of-range)")

        # --- (3) Non-destructive upstream correction ------------------------
        # Choose a couple of downstream values (size + a motor HP), then make a
        # valid upstream correction (PUMP_MATERIAL) and confirm downstream picks
        # that do not depend on it are kept.
        sizes = allowable_options.get("ALT_SIZE", [])
        motor_hp_options = allowable_options.get("MOTOR_HP", [])
        if sizes and motor_hp_options:
            chosen = dict(selections)
            chosen["ALT_SIZE"] = sizes[0]
            step = post_json("/configurations/resolve-state",
                        {"series": series, "selections": chosen,
                         "changed_field": "ALT_SIZE"})
            # Pick an HP valid under this size.
            hp_options = step["allowable_options"].get("MOTOR_HP", [])
            if hp_options:
                chosen = dict(step["selections"])
                chosen["MOTOR_HP"] = hp_options[0]
                step = post_json("/configurations/resolve-state",
                            {"series": series, "selections": chosen,
                             "changed_field": "MOTOR_HP"})
                kept_hp = step["selections"].get("MOTOR_HP")
                pump_material_options = step["allowable_options"].get("PUMP_MATERIAL", [])
                current_pump_material = step["selections"].get("PUMP_MATERIAL")
                other_materials = [candidate_option for candidate_option in pump_material_options if normalize_value(candidate_option) != normalize_value(current_pump_material or "")]
                if other_materials:
                    selections_after_correction = dict(step["selections"])
                    selections_after_correction["PUMP_MATERIAL"] = other_materials[0]
                    correction = post_json("/configurations/resolve-state",
                                {"series": series, "selections": selections_after_correction,
                                 "changed_field": "PUMP_MATERIAL"})
                    check(correction["selections"].get("PUMP_MATERIAL") == other_materials[0],
                       f"{series}: upstream PUMP_MATERIAL change applied ({other_materials[0]})")
                    check(correction["selections"].get("MOTOR_HP") == kept_hp,
                       f"{series}: downstream MOTOR_HP kept across upstream "
                       f"correction (={kept_hp})")
                    check("MOTOR_HP" not in correction.get("reset_fields", {})
                       and "MOTOR_HP" not in correction.get("dropped_fields", []),
                       f"{series}: MOTOR_HP not needlessly reset/dropped "
                       f"(non-destructive)")
                else:
                    check(True, f"{series}: PUMP_MATERIAL single-option, "
                             f"non-destructive check skipped")
            else:
                check(False, f"{series}: no MOTOR_HP options under size {sizes[0]}")
        else:
            check(True, f"{series}: no ALT_SIZE/MOTOR_HP fields, "
                     f"non-destructive check skipped")

        # --- (4) Invalidation is KEPT and REPORTED (non-destructive) --------
        # Find a size A + HP where that HP is invalid under some other size B,
        # then change A->B and assert the endpoint does NOT silently change the
        # HP: the value is KEPT and reported in `conflicts` with the field(s) it
        # conflicts with and recommended compatible options.
        motor_hp_by_size = {}
        for size_option in sizes:
            size_state = post_json("/configurations/resolve-state",
                     {"series": series, "selections": {**selections, "ALT_SIZE": size_option}})
            motor_hp_by_size[size_option] = size_state["allowable_options"].get("MOTOR_HP", [])
        pair = None
        for from_size in sizes:
            for to_size in sizes:
                if from_size == to_size:
                    continue
                extra_motor_hps = [motor_hp for motor_hp in motor_hp_by_size[from_size]
                         if not contains_option(motor_hp, motor_hp_by_size[to_size])]
                if extra_motor_hps:
                    pair = (from_size, to_size, extra_motor_hps[0])
                    break
            if pair:
                break

        if pair:
            from_size, to_size, motor_hp = pair
            picked = post_json("/configurations/resolve-state",
                          {"series": series,
                           "selections": {**selections, "ALT_SIZE": from_size, "MOTOR_HP": motor_hp},
                           "changed_field": "MOTOR_HP"})
            check(picked["selections"].get("MOTOR_HP") == motor_hp,
               f"{series}: picked MOTOR_HP={motor_hp} valid under size {from_size}")
            selections_to_size = dict(picked["selections"])
            selections_to_size["ALT_SIZE"] = to_size
            invalid_result = post_json("/configurations/resolve-state",
                         {"series": series, "selections": selections_to_size,
                          "changed_field": "ALT_SIZE"})
            # Non-destructive: the incompatible MOTOR_HP is KEPT, not changed.
            check(invalid_result["selections"].get("MOTOR_HP") == motor_hp,
               f"{series}: incompatible MOTOR_HP KEPT (not silently changed) "
               f"(={invalid_result['selections'].get('MOTOR_HP')})")
            check("MOTOR_HP" not in invalid_result.get("reset_fields", {})
               and "MOTOR_HP" not in invalid_result.get("dropped_fields", []),
               f"{series}: MOTOR_HP not silently reset/dropped")
            # Reported as a conflict with recommendations.
            conflicts_by_field = {conflict["field"]: conflict for conflict in invalid_result.get("conflicts", [])}
            check("MOTOR_HP" in conflicts_by_field,
               f"{series}: MOTOR_HP reported in conflicts")
            motor_hp_conflict = conflicts_by_field.get("MOTOR_HP", {})
            check(bool(motor_hp_conflict.get("recommended")) and all(
                contains_option(recommended_option, motor_hp_by_size[to_size]) for recommended_option in motor_hp_conflict.get("recommended", [])),
               f"{series}: MOTOR_HP conflict recommends valid options under "
               f"size {to_size} ({motor_hp_conflict.get('recommended')})")
        else:
            # No size differentiates HP for this series - skip honestly.
            check(True, f"{series}: no size invalidates a motor HP "
                     f"(no differentiating constraint) - invalidation check skipped")

        # --- (5) Resolvability ----------------------------------------------
        # Complete the seeded config by picking the first allowable for any
        # unset field, settle once, then resolve to a PN/SKU.
        state = post_json("/configurations/resolve-state",
                  {"series": series, "selections": {}})
        completed_selections = dict(state["selections"])
        for field_code, field_options in state["allowable_options"].items():
            if field_code not in completed_selections and field_options:
                completed_selections[field_code] = field_options[0]
        settled_state = post_json("/configurations/resolve-state",
                   {"series": series, "selections": completed_selections})
        completed_selections = dict(settled_state["selections"])
        for field_code, field_options in settled_state["allowable_options"].items():
            if field_code not in completed_selections and field_options:
                completed_selections[field_code] = field_options[0]
        payload = {"series": series, "selections": {"SERIES": series, **completed_selections},
                   "segment_codes": {}, "requested_by": "audit_free_config"}
        try:
            resolve_response = post_json("/configured-products/resolve", payload)
            part_number = resolve_response.get("part_number")
            check(bool(part_number) and "?" not in part_number,
               f"{series}: free config resolves to a PN ({part_number})")
            check(resolve_response.get("parity_ok") is True,
               f"{series}: resolved PN parity_ok (python==sql)")
        except urllib.error.HTTPError as error:
            check(False, f"{series}: resolve HTTP {error.code} {error.read().decode()[:120]}")

    print(f"\n=== RESULT: {passed_counter[0]} passed, {failed_counter[0]} failed ===")
    return 0 if failed_counter[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
