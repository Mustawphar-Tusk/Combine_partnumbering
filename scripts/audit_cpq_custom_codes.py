"""Audit the CPQ A4 governed per-grouping custom-segment-code mirror.

Purpose: prove that minting custom segment codes through the v2 API is
deterministic, per-grouping, fixed-width base-36, next-after-max, collision-free
and never changes an authoritative Dean part number. Self-cleaning, FULL mode.

Source / inputs: a running dev-mock API (default http://127.0.0.1:8080,
override with --base URL) and SQL Server PumpConfiguratorDB tables
stg.SegmentCombinationImport and cfg.CustomSegmentCode.
Checks:
  1. Reuse determinism: same spec -> same code; different spec -> different,
     strictly-incrementing code (next-after-max).
  2. Per-grouping independence: the same spec in two groupings mints from each
     grouping's own sequence.
  3. Width / radix: every minted code is fixed-width base-36 (0-9A-Z) == the
     grouping's authoritative ExpectedWidth.
  4. Next-after-max: a minted code decodes to realMax+1 (strictly above every
     real code) for a grouping with room; a full grouping (e.g. BASEPLATE 'ZZ')
     fails closed (409), never collides.
  5. NO real-custom collision anywhere (DB invariant; fails closed).
  6. Authoritative PN byte-UNCHANGED: a Dean resolve PN before == after minting.

Outputs / side effects: mints rows in cfg.CustomSegmentCode through the API and
then deletes every row it created (SpecText containing this run's id).
Prints one PASS/FAIL line per check.

Run (API on 127.0.0.1:8080):
    uv run python scripts/audit_cpq_custom_codes.py [--base URL]

Exit code: 0 iff every check passes, otherwise 1.
"""
import json, sys, urllib.error, urllib.request, uuid, hashlib
import pyodbc

base_url = "http://127.0.0.1:8080"
for i, argument in enumerate(sys.argv):
    if argument == "--base" and i + 1 < len(sys.argv):
        base_url = sys.argv[i + 1]
BASE = base_url.rstrip("/") + "/api/v2"
CONN = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
RUN = uuid.uuid4().hex[:8]  # unique tag so cleanup removes only this run's rows
DIGITS = set("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def call(method, path, *, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode()
            return response.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as error:
        raw = error.read().decode()
        return error.code, (json.loads(raw) if raw.strip() else None)


def decode_base36(code):
    value = 0
    for character in code:
        value = value * 36 + "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ".index(character)
    return value


results = []
def check(name, condition, detail=""):
    results.append((name, bool(condition)))
    print(("PASS" if condition else "FAIL"), name, "-", detail)


def read_real_max(segment_code):
    connection = pyodbc.connect(CONN, autocommit=True)
    try:
        cursor = connection.cursor()
        max_value = cursor.execute("SELECT MAX(SegmentValue) FROM stg.SegmentCombinationImport "
                                   "WHERE FamilyCode='DEAN' AND SegmentCode=?", segment_code).fetchval()
        return max_value
    finally:
        connection.close()


def mint_custom_code(segment_code, spec_text):
    return call("POST", "/families/DEAN/custom-segment-codes",
                body={"segment_code": segment_code, "spec_text": spec_text})


def main():
    # Authoritative Dean PN BEFORE (byte-unchanged check).
    _, state_response = call("POST", "/families/DEAN/configurations/resolve-state",
                             body={"series": "RA3146", "selections": {}})
    selections = state_response.get("selections", {})
    _, resolve_before = call("POST", "/families/DEAN/configured-products/resolve",
                             body={"series": "RA3146", "selections": {"SERIES": "RA3146", **selections}})
    part_number_before = resolve_before.get("part_number")

    spec_a = f"Hastelloy C wet end {RUN}"
    spec_b = f"Titanium wet end {RUN}"

    wet_end_max = read_real_max("WET_END_OPTIONS")
    status_first, mint_first = mint_custom_code("WET_END_OPTIONS", spec_a)
    check("mint 201/200", status_first == 200, f"status={status_first}")
    code_a = mint_first.get("custom_code")
    check("minted code is width-4 base-36", code_a and len(code_a) == 4 and set(code_a) <= DIGITS, code_a)
    check("minted = realMax+1 (next-after-max)", decode_base36(code_a) == decode_base36(wet_end_max) + 1,
          f"{code_a}({decode_base36(code_a)}) vs realMax {wet_end_max}({decode_base36(wet_end_max)})+1")
    check("first mint not existing", mint_first.get("was_existing") is False)

    _, mint_repeat = mint_custom_code("WET_END_OPTIONS", spec_a)
    check("reuse same spec -> same code", mint_repeat.get("custom_code") == code_a and mint_repeat.get("was_existing") is True,
          f"{mint_repeat.get('custom_code')}")

    _, mint_second = mint_custom_code("WET_END_OPTIONS", spec_b)
    code_b = mint_second.get("custom_code")
    check("different spec -> strictly incrementing code", decode_base36(code_b) == decode_base36(code_a) + 1,
          f"{code_a} -> {code_b}")

    # Per-grouping independence: same spec in IMPELLER mints from ITS sequence.
    impeller_max = read_real_max("IMPELLER_OPTIONS")
    _, mint_impeller = mint_custom_code("IMPELLER_OPTIONS", spec_a)
    code_impeller = mint_impeller.get("custom_code")
    check("per-grouping independence (IMPELLER own sequence)",
          code_impeller and len(code_impeller) == 2 and decode_base36(code_impeller) == decode_base36(impeller_max) + 1,
          f"IMPELLER {code_impeller}({decode_base36(code_impeller) if code_impeller else '?'}) vs realMax {impeller_max}+1")

    # Full grouping fails closed (BASEPLATE real max 'ZZ').
    status_full, full_response = mint_custom_code("BASEPLATE_OPTIONS", spec_a)
    check("full grouping fails closed (409)", status_full == 409, f"status={status_full}")

    # Authoritative PN byte-UNCHANGED after minting.
    _, resolve_after = call("POST", "/families/DEAN/configured-products/resolve",
                            body={"series": "RA3146", "selections": {"SERIES": "RA3146", **selections}})
    check("authoritative PN byte-unchanged", resolve_after.get("part_number") == part_number_before,
          f"{part_number_before} == {resolve_after.get('part_number')}")

    # Library lists the minted codes.
    _, library = call("GET", "/families/DEAN/custom-segment-codes?segment_code=WET_END_OPTIONS")
    library_codes = {entry["custom_code"] for entry in library.get("custom_codes", [])}
    check("library lists minted WET_END codes", {code_a, code_b} <= library_codes, str(sorted(library_codes))[:80])

    # DB invariant: no SegmentValue collision between real and custom per (family, grouping).
    collisions = count_collisions()
    check("NO real-custom collision anywhere", collisions == 0, f"collisions={collisions}")

    delete_minted_codes()
    passed_count = sum(1 for _, is_passed in results if is_passed)
    print(f"\nCPQ A4 CUSTOM-CODE AUDIT: {passed_count}/{len(results)} checks passed")
    return 0 if passed_count == len(results) else 1


def count_collisions():
    connection = pyodbc.connect(CONN, autocommit=True)
    try:
        return connection.cursor().execute(
            "SELECT COUNT(*) FROM cfg.CustomSegmentCode csc "
            "JOIN stg.SegmentCombinationImport sci "
            "  ON sci.FamilyCode = csc.FamilyCode AND sci.SegmentCode = csc.SegmentCode "
            " AND sci.SegmentValue = csc.SegmentValue").fetchval()
    finally:
        connection.close()


def delete_minted_codes():
    connection = pyodbc.connect(CONN, autocommit=True)
    try:
        connection.cursor().execute("DELETE FROM cfg.CustomSegmentCode WHERE SpecText LIKE ?", f"%{RUN}%")
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
