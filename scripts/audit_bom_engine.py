"""Audit: U130 Reusable BOM Engine.

Purpose: for a representative matrix of series, check that the BOM engine is
grounded, deterministic and reusable (same BOM = same part number).

Source / inputs: the FYBROC v2 API at http://127.0.0.1:8080/api/v2/families/FYBROC
(`/configurations/evaluate` to build a full configuration per series,
`/configured-products/resolve` to resolve it twice).

Outputs / side effects: no files written. Calls `/configured-products/resolve`
(which may create a configured product / BOM row on the first resolve).

Run: API on 127.0.0.1:8080, then `uv run python scripts/audit_bom_engine.py`.

Exit code: 0 iff every check passes, 1 otherwise (also 1 if the API is not
reachable).

For a representative matrix of full configurations, resolves each via the API and
asserts the BOM engine invariants (grounded, deterministic, reusable identity):

  - a BOM is generated (non-empty: >= the structural lines)
  - bom_parity_ok is True (Python-computed BOM signature == SQL's)
  - deterministic: a second identical resolve returns the SAME bom_signature
  - reuse: the second resolve reports existing_bom = True (no duplicate BOM)
  - BOM <-> PN is 1:1 across the matrix: no PN maps to >1 BOM signature and no
    BOM signature maps to >1 PN  (this is the "same BOM = same PN" invariant)

"""
import json, urllib.request, urllib.error, time, sys

API_BASE_URL = "http://127.0.0.1:8080/api/v2/families/FYBROC"

SERIES_CASES = ["1500", "1530", "1600", "2530", "3000", "5500"]


def post_json(path, payload):
    request = urllib.request.Request(API_BASE_URL + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as http_response:
        return json.loads(http_response.read())


def wait_for_api():
    for _ in range(40):
        try:
            post_json("/configurations/evaluate", {"series": "1500", "selections": {}}); return True
        except Exception:
            time.sleep(1)
    return False


def build_full_config(series):
    selections = {}
    for _ in range(160):
        response = post_json("/configurations/evaluate", {"series": series, "selections": selections})
        current_field = response.get("current_field")
        if current_field is None:
            break
        options = response["allowable_options"].get(current_field, [])
        standard_default = response.get("standard_defaults", {}).get(current_field)
        pick = standard_default if standard_default in options else (options[0] if options else None)
        if pick is None:
            break
        selections[current_field] = pick
    return selections


def main():
    if not wait_for_api():
        print("FAIL: API server not reachable on 127.0.0.1:8080")
        return 1

    passed_count = [0]; failed_count = [0]
    def check(condition, message):
        passed_count[0] += condition; failed_count[0] += (not condition)
        print(f"  [{'PASS' if condition else 'FAIL'}] {message}")

    signatures_by_part_number, part_numbers_by_signature = {}, {}
    print("=== U130 BOM engine ===")
    for series in SERIES_CASES:
        selections = build_full_config(series)
        payload = {"series": series, "selections": {"SERIES": series, **selections},
                   "segment_codes": {}, "requested_by": "audit_bom_engine"}
        try:
            first_response = post_json("/configured-products/resolve", payload)
            second_response = post_json("/configured-products/resolve", payload)
        except urllib.error.HTTPError as error:
            check(False, f"{series}: resolve HTTP {error.code}")
            continue

        part_number = first_response.get("part_number")
        first_bom = first_response.get("bom"); second_bom = second_response.get("bom")
        check(bool(first_bom), f"{series}: BOM present in response")
        if not first_bom:
            continue
        signature = first_bom.get("bom_signature") or ""
        check(first_bom.get("line_count", 0) >= 6, f"{series}: BOM has structural lines (line_count={first_bom.get('line_count')})")
        check(len(signature) == 64, f"{series}: BOM signature is 64-hex")
        check(first_bom.get("bom_parity_ok") is True, f"{series}: bom_parity_ok=True (python==sql BOM signature)")
        check(bool(second_bom) and second_bom.get("bom_signature") == signature,
           f"{series}: deterministic (2nd resolve same BOM signature)")
        check(bool(second_bom) and second_bom.get("existing_bom") is True,
           f"{series}: BOM reused on 2nd resolve (existing_bom=True)")
        signatures_by_part_number.setdefault(part_number, set()).add(signature)
        part_numbers_by_signature.setdefault(signature, set()).add(part_number)

    # same BOM = same PN : 1:1 both directions.
    check(all(len(signatures) == 1 for signatures in signatures_by_part_number.values()),
       f"no PN maps to >1 BOM signature ({sum(len(signatures) > 1 for signatures in signatures_by_part_number.values())} violations)")
    check(all(len(part_numbers) == 1 for part_numbers in part_numbers_by_signature.values()),
       f"no BOM signature maps to >1 PN ({sum(len(part_numbers) > 1 for part_numbers in part_numbers_by_signature.values())} violations)")

    print(f"\n=== RESULT: {passed_count[0]} passed, {failed_count[0]} failed ===")
    return 0 if failed_count[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
