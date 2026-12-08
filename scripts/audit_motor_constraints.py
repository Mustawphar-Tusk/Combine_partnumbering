"""Audit Fybroc Motor Constraints after the fix (bulk verify).

Purpose: for each series, sweep multiple Alt Sizes and assert the endpoint's
MOTOR_HP / MOTOR_RPM / FRAME_SIZE options are a faithful subset of the workbook
allow-lists (no illegal values leak). Also confirm a full valid walk (STD or first
option at each step) still completes on each series.

Source / inputs: cfg.MetadataPublication (Status='Active'), cfg.PumpFamily and
cfg.MotorConstraint (FYBROC; series scopes for 1500, 1530, 1600, 1630, 2530,
3000, 5500; first 4 Alt_Size values per series) plus the live API endpoint
/api/v2/families/FYBROC/configurations/evaluate.

Outputs / side effects: read-only (DB and API reads only). Prints one summary
line per series, the valid-walk completion per series, a final
`=== RESULT: <passed> passed, <failed> failed ===` and up to 15 failure details.

Run (API on 127.0.0.1:8080):
    $env:PYTHONPATH="."; uv run python scripts/audit_motor_constraints.py

Exit code: 0 iff every check passes (non-zero so run_all_fybroc_audits.py can
gate on it).
"""
import json, urllib.request, time, pyodbc

URL = "http://127.0.0.1:8080/api/v2/families/FYBROC/configurations/evaluate"
def evaluate(series, selections):
    """POST the selections to the evaluate endpoint and return the parsed response."""
    body = json.dumps({"series": series, "selections": selections}).encode()
    request = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as result: return json.loads(result.read())
# Wait up to ~40 s for the API to answer.
for _ in range(40):
    try: evaluate("1500", {}); break
    except Exception: time.sleep(1)

CONN = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;"
        "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
connection = pyodbc.connect(CONN); cursor = connection.cursor()
publication_id = cursor.execute("SELECT MetadataPublicationId FROM cfg.MetadataPublication WHERE Status='Active'").fetchone()[0]
family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='FYBROC'").fetchone()[0]
SERIES = ["1500", "1530", "1600", "1630", "2530", "3000", "5500"]

def find_series_scope(series):
    """Return the MotorConstraint SeriesScope that covers the series, or None."""
    result = cursor.execute("SELECT DISTINCT SeriesScope FROM cfg.MotorConstraint WHERE MetadataPublicationId=? AND PumpFamilyId=? "
        "AND (SeriesScope=? OR SeriesScope LIKE ? OR SeriesScope LIKE ? OR SeriesScope LIKE ?)",
        publication_id, family_id, series, f"{series} %", f"% {series}", f"% {series} %").fetchone()
    return result[0] if result else None

def read_motor_hp_rpm_values(scope, size):
    """Workbook 'HP-RPM' allow-list entries for the Alt Size (F_MotorHpRpm)."""
    return [str(result[0]) for result in cursor.execute("SELECT Dimension2Value FROM cfg.MotorConstraint "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? AND SeriesScope=? AND Dimension1Field='Alt_Size' "
        "AND Dimension2Field='F_MotorHpRpm' AND LOWER(Dimension1Value)=LOWER(?)", publication_id, family_id, scope, size)]
def read_frame_sizes(scope, size):
    """Workbook frame-size allow-list for the Alt Size (F_Frame_Size), lower-cased."""
    return {str(result[0]).strip().lower() for result in cursor.execute("SELECT Dimension2Value FROM cfg.MotorConstraint "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? AND SeriesScope=? AND Dimension1Field='Alt_Size' "
        "AND Dimension2Field='F_Frame_Size' AND LOWER(Dimension1Value)=LOWER(?)", publication_id, family_id, scope, size)}

def walk_to_field(series, forced_values, target_field):
    """Walk the configuration (forced values, else STD, else first option) until the
    target field is offered; return its allowable options, lower-cased."""
    selections = {}
    for _ in range(150):
        response = evaluate(series, selections); current_field = response.get("current_field")
        if current_field is None: break
        if target_field in response.get("allowable_options", {}) and all(field in selections for field in forced_values):
            return [str(value).strip().lower() for value in response["allowable_options"][target_field]]
        field_options = response["allowable_options"].get(current_field, []); standard_value = response.get("standard_defaults", {}).get(current_field)
        pick = forced_values.get(current_field) or (standard_value if standard_value in field_options else (field_options[0] if field_options else None))
        if pick is None: break
        selections[current_field] = pick
    return [str(value).strip().lower() for value in evaluate(series, selections).get("allowable_options", {}).get(target_field, [])]

passed_counter = [0]; failed_counter = [0]; failure_details = []
def record_result(is_passed, message):
    """Count one check result and keep the message of each failure."""
    passed_counter[0] += is_passed; failed_counter[0] += (not is_passed)
    if not is_passed: failure_details.append(message)

print("="*92); print("MOTOR CONSTRAINT BULK VERIFY (post-fix)"); print("="*92)
for series in SERIES:
    scope = find_series_scope(series)
    if not scope: continue
    sizes = [result[0] for result in cursor.execute("SELECT DISTINCT Dimension1Value FROM cfg.MotorConstraint "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? AND SeriesScope=? AND Dimension1Field='Alt_Size' "
        "AND Dimension2Field='F_MotorHpRpm'", publication_id, family_id, scope)][:4]
    hp_passed = rpm_passed = frame_passed = 0; hp_total = rpm_total = frame_total = 0
    for size in sizes:
        hp_rpm_values = read_motor_hp_rpm_values(scope, size)
        workbook_hp_values = {hp_rpm_entry.split("-", 1)[0].strip().lower() for hp_rpm_entry in hp_rpm_values if "-" in hp_rpm_entry}
        # HP
        api_hp_values = set(walk_to_field(series, {"ALT_SIZE": size}, "MOTOR_HP"))
        leaked_hp_values = api_hp_values - workbook_hp_values
        hp_total += 1; is_passed = (len(leaked_hp_values) == 0 and len(api_hp_values) > 0); hp_passed += is_passed
        record_result(is_passed, f"{series}/{size} HP leak {sorted(leaked_hp_values)}")
        # RPM given a chosen HP (pick an allowed HP)
        if workbook_hp_values:
            chosen_hp = sorted(workbook_hp_values, key=lambda hp_text: float(hp_text))[0]
            workbook_rpm_values = {hp_rpm_entry.split("-", 1)[1].strip().lower() for hp_rpm_entry in hp_rpm_values if hp_rpm_entry.split("-", 1)[0].strip().lower() == chosen_hp}
            api_rpm_values = set(walk_to_field(series, {"ALT_SIZE": size, "MOTOR_HP": chosen_hp}, "MOTOR_RPM"))
            leaked_rpm_values = api_rpm_values - workbook_rpm_values
            rpm_total += 1; is_passed = (len(leaked_rpm_values) == 0 and len(api_rpm_values) > 0); rpm_passed += is_passed
            record_result(is_passed, f"{series}/{size} HP={chosen_hp} RPM leak {sorted(leaked_rpm_values)} (wb {sorted(workbook_rpm_values)})")
        # Frame
        workbook_frame_values = read_frame_sizes(scope, size)
        api_frame_values = set(walk_to_field(series, {"ALT_SIZE": size}, "FRAME_SIZE"))
        leaked_frame_values = api_frame_values - workbook_frame_values
        frame_total += 1; is_passed = (len(leaked_frame_values) == 0 and len(api_frame_values) > 0); frame_passed += is_passed
        record_result(is_passed, f"{series}/{size} FRAME leak {sorted(leaked_frame_values)[:4]}")
    print(f"  {series} (scope={scope!r}): HP {hp_passed}/{hp_total}  RPM {rpm_passed}/{rpm_total}  FRAME {frame_passed}/{frame_total}")

# valid walks still complete
print("\n  valid-walk completion:")
for series in SERIES:
    selections = {}; step_count = 0; stalled_field = None
    for _ in range(160):
        response = evaluate(series, selections); current_field = response.get("current_field")
        if current_field is None: break
        field_options = response["allowable_options"].get(current_field, []); standard_value = response.get("standard_defaults", {}).get(current_field)
        pick = standard_value if standard_value in field_options else (field_options[0] if field_options else None)
        if pick is None: stalled_field = current_field; break
        selections[current_field] = pick; step_count += 1
    print(f"    {series}: {'COMPLETE' if stalled_field is None else 'STALL '+stalled_field} ({step_count})")
    record_result(stalled_field is None, f"{series} stalled at {stalled_field}")

print(f"\n=== RESULT: {passed_counter[0]} passed, {failed_counter[0]} failed ===")
for response in failure_details[:15]: print("  FAIL:", response)
connection.close()

# Non-zero exit on any failure so orchestration (run_all_fybroc_audits.py) can
# gate on it.
import sys as system_module
system_module.exit(0 if failed_counter[0] == 0 else 1)
