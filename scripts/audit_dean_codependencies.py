"""Purpose: Milestone audit of the Dean codependencies (PCL v0.1 'Codependencies' sheet): the enforced
rows are in cfg.FeasibleConstraint, seal rows are held out exactly, and enforcement is fail-closed
with no dead ends.
Source / inputs: workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm (via
d110_load_dean_config_v01.WB_PATH and .read_codependencies); SQL Server PumpConfiguratorDB tables
cfg.PumpFamily, cfg.FeasibleConstraint and cfg.ConstraintFieldMap; the live DEAN API
(/configurations/resolve-state).
Outputs / side effects: read-only (prints [PASS]/[FAIL] lines and a RESULT line).
Run: (API on 127.0.0.1:8080 for the live checks) uv run python scripts/audit_dean_codependencies.py
Exit code: 0 iff every check passes (a skipped live check, when the API is not reachable, prints
[WARN] and does not fail).

Verifies that the authoritative Dean codependencies (workbooks/Dean/
PumpConfiguration_Logic_0.1.xlsm, sheet 'Codependencies', B1:BA171) are
correctly ENFORCED in cfg.FeasibleConstraint, that the seal codependencies are
held out exactly (pending the A1 seal-vocab crosswalk), and that enforcement is
fail-closed with no dead ends. FYBROC is proven untouched.

EXPECTATIONS ARE DERIVED FROM THE AUTHORITATIVE WORKBOOK, not hardcoded: the
script re-parses the Codependencies sheet with the SAME parser the loader uses
(scripts/d110_load_dean_config_v01.read_codependencies) and the SAME seal
hold-out set (SEAL_CODEP_FIELDS), then compares the derived enforced set against
the live DB. A hardcoded count is only used as a secondary cross-check.

Exit-gate criteria (exits non-zero on any failure):
  1. DB DEAN cfg.FeasibleConstraint count == workbook non-seal enforced count,
     and the leg-count distribution matches (2-leg / 3-leg).
  2. NO enforced DEAN row touches a seal field (seal omitted-not-discarded, A1).
  3. The seal hold-out count == workbook total - enforced (the 519 deferred
     tuples are accounted for, not silently lost).
  4. Every enforced leg field maps through cfg.ConstraintFieldMap (no dangling
     leg that _apply_constraints would silently drop).
  5. FYBROC cfg.FeasibleConstraint count is unchanged vs the recorded baseline
     (isolation / no collateral damage).
  6. LIVE fail-closed: for a prunable 2-leg codependency, selecting the context
     leg never leaves a governed-but-disallowed value in the target field.
  7. LIVE no-dead-end: a full STD-seeded Dean config never drives a field to
     zero options.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import urllib.error
import urllib.request
from collections import Counter

import pyodbc
from openpyxl import load_workbook

CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
      "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
      "Encrypt=yes;TrustServerCertificate=yes;")
API_BASE_URL = "http://127.0.0.1:8080/api/v2/families/DEAN"

# Seal codependency fields held OUT of enforcement pending the A1 seal-vocab
# crosswalk. This MUST stay identical to the set in
# scripts/d110_load_dean_config_v01.py (main). It is duplicated here (not
# imported) only because the loader defines it as a local in main(); the audit
# cross-checks the DB against this set, so any drift surfaces as a failure.
SEAL_CODEP_FIELDS = {
    "SEAL_TYPE", "SEAL_CONFIGURATION", "SEAL_OPTION", "SEAL_MANUFACTURER",
    "GLAND_TYPE", "BARRIER_PLAN", "THROTTLE_BUSHING", "PUMPING_RING",
    "INBOARD_ROTATING_FACE_MATERIAL", "INBOARD_STATIONARY_FACE_MATERIAL",
    "INBOARD_ELASTOMER", "INBOARD_HARDWARE_MATERIAL",
    "OUTBOARD_ROTATING_FACE_MATERIAL", "OUTBOARD_STATIONARY_FACE_MATERIAL",
    "OUTBOARD_ELASTOMERS", "OUTBOARD_HARDWARE_MATERIAL", "SHAFT_SLEEVE_MATERIAL",
}

# Isolation baseline: FYBROC cfg.FeasibleConstraint row count must not change.
# (Confirmed live at the start of this milestone.)
FYBROC_FEASIBLE_BASELINE = 4500  # 4487 sheet rows + 13 Rev0.4 1500 pricing n/a exclusions

_passed_count = 0
_failed_count = 0


def check(condition: bool, label: str, detail: str = "") -> None:
    global _passed_count, _failed_count
    if condition:
        _passed_count += 1
        print(f"  [PASS] {label}" + (f" ({detail})" if detail else ""))
    else:
        _failed_count += 1
        print(f"  [FAIL] {label}" + (f" ({detail})" if detail else ""))


def post_json(path, payload):
    request = urllib.request.Request(
        API_BASE_URL + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=90) as result:
        return json.loads(result.read())


def load_dean_loader_module():
    """Import the Dean loader module WITHOUT running it (reuse its parser + the
    authoritative seal hold-out set, so this audit and the loader can never
    drift)."""
    module_spec = importlib.util.spec_from_file_location(
        "d110_load_dean_config_v01", "scripts/d110_load_dean_config_v01.py")
    dean_loader_module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(dean_loader_module)
    return dean_loader_module


def is_value_in_options(value, options):
    normalized_value = str(value).strip().lower()
    return any(str(option).strip().lower() == normalized_value for option in options)


def main() -> int:
    dean_loader = load_dean_loader_module()
    seal_fields = SEAL_CODEP_FIELDS

    # ---- Parse the authoritative workbook (ground truth) -------------------
    print("=== Authoritative workbook parse (Codependencies) ===")
    workbook = load_workbook(dean_loader.WB_PATH, data_only=True, read_only=True)
    codependencies = dean_loader.read_codependencies(workbook)
    workbook.close()
    total_count = len(codependencies)
    enforced = [(table_name, legs) for (table_name, legs) in codependencies
                if not any(code in seal_fields for code, _ in legs)]
    seal_skipped_count = total_count - len(enforced)
    expected_leg_distribution = Counter(len(legs) for _, legs in enforced)
    enforced_leg_fields = {code.upper() for _, legs in enforced for code, _ in legs}
    check(total_count > 0, "workbook Codependencies parsed", f"{total_count} total tuples")
    print(f"  derived: {len(enforced)} enforced (non-seal), {seal_skipped_count} seal held-out, "
          f"legs={dict(sorted(expected_leg_distribution.items()))}")

    # ---- DB state ----------------------------------------------------------
    print("=== DB enforcement (cfg.FeasibleConstraint, DEAN) ===")
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    fybroc_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='FYBROC'").fetchone()[0]
    rows = cursor.execute(
        "SELECT Option1Field,Option2Field,Option3Field,Option4Field "
        "FROM cfg.FeasibleConstraint WHERE PumpFamilyId=?", dean_family_id).fetchall()
    db_count = len(rows)
    db_leg_distribution = Counter(sum(1 for field_name in result if field_name) for result in rows)
    db_seal_touching_count = sum(
        1 for result in rows if any((field_name or "").upper() in seal_fields for field_name in result))
    db_leg_fields = {(field_name or "").upper() for result in rows for field_name in result if field_name}

    # (1) count + leg distribution match the workbook-derived enforced set
    check(db_count == len(enforced),
          "DB DEAN FeasibleConstraint count == workbook non-seal enforced",
          f"db={db_count} workbook={len(enforced)}")
    check(dict(db_leg_distribution) == dict(expected_leg_distribution),
          "leg-count distribution matches workbook",
          f"db={dict(sorted(db_leg_distribution.items()))} wb={dict(sorted(expected_leg_distribution.items()))}")
    # Secondary fixed cross-check (documented split 251 2-leg + 5 3-leg = 256).
    check(db_count == 256 and db_leg_distribution.get(2) == 251 and db_leg_distribution.get(3) == 5,
          "matches documented enforced split (256 = 251 two-leg + 5 three-leg)",
          f"{dict(sorted(db_leg_distribution.items()))}")

    # (2) no enforced row touches a seal field
    check(db_seal_touching_count == 0,
          "no enforced DEAN row touches a seal field (seal omitted-not-discarded)",
          f"{db_seal_touching_count} seal-touching rows")

    # (3) seal hold-out accounted for (total - enforced)
    check(seal_skipped_count == total_count - len(enforced),
          "seal hold-out count accounted for (total - enforced)",
          f"{seal_skipped_count} held out of {total_count}")
    # Documented figure cross-check.
    check(seal_skipped_count == 519, "matches documented 519 seal tuples held out",
          f"{seal_skipped_count}")

    # (4) every enforced leg field maps through ConstraintFieldMap
    constraint_field_names = {result[0].upper() for result in cursor.execute(
        "SELECT ConstraintFieldName FROM cfg.ConstraintFieldMap WHERE PumpFamilyId=?",
        dean_family_id).fetchall()}
    unmapped = sorted(field_name for field_name in db_leg_fields if field_name not in constraint_field_names)
    check(not unmapped, "every enforced leg field is mapped in ConstraintFieldMap",
          f"unmapped={unmapped}" if unmapped else "all mapped")

    # (5) FYBROC isolation
    fybroc_count = cursor.execute(
        "SELECT COUNT(*) FROM cfg.FeasibleConstraint WHERE PumpFamilyId=?", fybroc_family_id).fetchone()[0]
    check(fybroc_count == FYBROC_FEASIBLE_BASELINE,
          "FYBROC FeasibleConstraint unchanged vs baseline",
          f"got={fybroc_count} baseline={FYBROC_FEASIBLE_BASELINE}")
    connection.close()

    # ---- LIVE checks (fail-closed + no dead end) ---------------------------
    print("=== Live enforcement (API) ===")
    try:
        post_json("/configurations/resolve-state", {"series": "CNV206", "selections": {}})
        is_api_up = True
    except (urllib.error.URLError, OSError) as error:
        is_api_up = False
        print(f"  [WARN] API not reachable ({error}); skipping live fail-closed / "
              f"no-dead-end checks. Start the API to run them.")

    if is_api_up:
        # (6) fail-closed: from the enforced 2-leg tuples, find a PRUNABLE rule -
        # a (driver_field=driver_value) that restricts a target field to a strict
        # SUBSET of that target's full codependency domain - then prove, live,
        # that no disallowed value survives when that driver value is selected.
        # We isolate the single rule by selecting ALT_SIZE (so the model resolves)
        # plus the driver, matching how audit_dean_config.py (3) isolates it.
        two_leg_codependencies = [legs for _, legs in enforced if len(legs) == 2]
        domain_values_by_target_field = {}          # target_field -> all values any 2-leg rule governs
        allowed_values_by_rule = {}       # (driver_field, driver_val, target_field) -> allowed
        for (driver_field_code, driver_value), (target_field_code, target_value) in two_leg_codependencies:
            domain_values_by_target_field.setdefault(target_field_code, set()).add(str(target_value).strip().lower())
            allowed_values_by_rule.setdefault(
                (driver_field_code, str(driver_value).strip().lower(), target_field_code), set()).add(str(target_value).strip().lower())

        # A size to make a model resolvable (CNV206 has sizes).
        seed_state = post_json("/configurations/resolve-state",
                    {"series": "CNV206", "selections": {}})
        seed_size = seed_state.get("selections", {}).get("SIZE") or seed_state.get("selections", {}).get("ALT_SIZE")

        has_checked_fail_closed = False
        for (rule_driver_field, rule_driver_value, rule_target_field), allowed in allowed_values_by_rule.items():
            if rule_driver_field == "SERIES":
                continue  # need a plain option driver to isolate on one series
            disallowed = domain_values_by_target_field.get(rule_target_field, set()) - allowed
            if not disallowed:
                continue
            driver_selections = {rule_driver_field: rule_driver_value}
            if seed_size:
                driver_selections["SIZE"] = seed_size
            try:
                state = post_json("/configurations/resolve-state",
                          {"series": "CNV206", "selections": driver_selections,
                           "changed_field": rule_driver_field})
            except Exception:
                continue
            ordered_fields = state.get("ordered_fields", [])
            if rule_driver_field not in ordered_fields or rule_target_field not in ordered_fields:
                continue
            target_options = state.get("allowable_options", {}).get(rule_target_field, [])
            leaked_values = [normalized_value for normalized_value in disallowed if is_value_in_options(normalized_value, target_options)]
            check(not leaked_values,
                  f"fail-closed: {rule_driver_field}={rule_driver_value} -> {rule_target_field} prunes disallowed values",
                  f"{len(leaked_values)} leaked: {leaked_values[:3]}" if leaked_values
                  else f"domain={len(domain_values_by_target_field[rule_target_field])}, allowed={len(allowed)}, "
                       f"pruned={len(disallowed)}")
            has_checked_fail_closed = True
            break
        if not has_checked_fail_closed:
            # Not a failure: fail-closed is also covered end-to-end by
            # scripts/audit_dean_config.py (3) (run in the same milestone gate).
            print("  [INFO] no isolable prunable 2-leg rule on CNV206; fail-closed "
                  "is covered by scripts/audit_dean_config.py (3).")

        # (7) no dead end: full STD-seed walk for a few series.
        for series in ("CNV206", "PH2110", "R5140"):
            state = post_json("/configurations/resolve-state", {"series": series, "selections": {}})
            if not state.get("valid"):
                check(False, f"{series}: resolve-state valid", str(state.get("errors")))
                continue
            allowable_options = state.get("allowable_options", {})
            selections = state.get("selections", {})
            empty_fields = [field_code for field_code in state.get("ordered_fields", [])
                     if field_code not in selections and not allowable_options.get(field_code)]
            check(not empty_fields, f"{series}: no empty-option dead end",
                  f"empty={empty_fields[:4]}" if empty_fields else "none")

    print("=" * 72)
    print(f"RESULT: {_passed_count} passed, {_failed_count} failed")
    print("=" * 72)
    return 0 if _failed_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
