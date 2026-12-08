"""Purpose: Audit F150 SQL Identifier Authority parity (Option B): SQL owns the Part Number / SKU,
Python assembly matches SQL assembly, and repeated resolves reuse the persisted product.
Source / inputs: the live FYBROC v2 API (/configurations/evaluate and
/configured-products/resolve) for series 1500, 1530, 1600, 2530, 3000, 5500.
Outputs / side effects: no files; the resolve calls may persist configured
products through the API (first resolve creates, second reuses). Prints
[PASS]/[FAIL] lines and a RESULT line.
Run: (API on 127.0.0.1:8080) uv run python scripts/audit_identifier_parity.py
Exit code: 0 iff every check passes (also 1 if the API is unreachable).


For a representative matrix of full configurations, resolves each via the API
and asserts:
  - identity_authority == 'sql'            (SQL owns identity, not Python)
  - parity_ok == True                      (Python assembly == SQL assembly)
  - part_number and sku are non-empty
  - configuration_signature is a 64-char hex SHA-256
  - reuse works: a second identical resolve returns existing_configuration=True
    with the SAME part_number / sku / signature (deterministic + persisted)
"""
import json, urllib.request, urllib.error, time, sys, re, hashlib

API_BASE_URL = "http://127.0.0.1:8080/api/v2/families/FYBROC"
SHA256_HEX_PATTERN = re.compile(r"^[0-9A-Fa-f]{64}$")

# Representative configs: horizontal + vertical series, varied size/material.
CASES = [
    ("1500", {}),
    ("1530", {}),
    ("1600", {}),
    ("2530", {}),
    ("3000", {}),
    ("5500", {}),
]


def post_json(path, payload):
    request = urllib.request.Request(API_BASE_URL + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read())


def wait_for_api():
    for _ in range(40):
        try:
            post_json("/configurations/evaluate", {"series": "1500", "selections": {}}); return True
        except Exception:
            time.sleep(1)
    return False


def build_full_config(series):
    """Walk the hierarchy picking STD/first option to produce a complete config."""
    selections = {}
    for _ in range(160):
        evaluation = post_json("/configurations/evaluate", {"series": series, "selections": selections})
        current_field = evaluation.get("current_field")
        if current_field is None:
            break
        allowable_options = evaluation["allowable_options"].get(current_field, [])
        standard_default = evaluation.get("standard_defaults", {}).get(current_field)
        pick = standard_default if standard_default in allowable_options else (allowable_options[0] if allowable_options else None)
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

    pn_sku_pairs = []
    print("=== F150 identifier-authority parity ===")
    for series, extra_selections in CASES:
        selections = build_full_config(series)
        selections.update(extra_selections)
        payload = {"series": series, "selections": {"SERIES": series, **selections},
                   "segment_codes": {}, "requested_by": "audit_identifier_parity"}
        try:
            first_response = post_json("/configured-products/resolve", payload)
        except urllib.error.HTTPError as error:
            check(False, f"{series}: resolve HTTP {error.code} {error.read().decode()[:120]}")
            continue

        part_number = first_response.get("part_number"); sku = first_response.get("sku")
        signature = first_response.get("configuration_signature") or ""
        check(first_response.get("identity_authority") == "sql", f"{series}: identity_authority=sql (got {first_response.get('identity_authority')})")
        check(first_response.get("parity_ok") is True, f"{series}: parity_ok=True (python==sql PN)")
        check(bool(part_number) and "?" not in part_number, f"{series}: part_number present + no '?' ({part_number})")
        check(bool(sku), f"{series}: sku present ({sku})")
        check(bool(SHA256_HEX_PATTERN.match(signature)), f"{series}: signature is 64-hex")
        # SKU is derived from the PN (SKU<->PN 1:1): token = first 8 hex of SHA-256(PN).
        expected_token = hashlib.sha256(part_number.encode()).hexdigest().upper()[:8] if part_number else ""
        check(first_response.get("sku_pn_ok") is True and expected_token in (sku or ""),
           f"{series}: SKU derived from PN (token {expected_token} in {sku})")
        pn_sku_pairs.append((part_number, sku))

        # reuse
        try:
            reuse_response = post_json("/configured-products/resolve", payload)
            is_reuse_ok = (reuse_response.get("existing_configuration") is True
                        and reuse_response.get("part_number") == part_number
                        and reuse_response.get("sku") == sku
                        and reuse_response.get("configuration_signature") == signature)
            check(is_reuse_ok, f"{series}: reuse deterministic (existing=True, same PN/SKU/sig)")
        except urllib.error.HTTPError as error:
            check(False, f"{series}: reuse resolve HTTP {error.code}")

    # SKU <-> PN must be strictly 1:1 across every resolve this run:
    # no PN with two SKUs, no SKU with two PNs.
    skus_by_part_number, part_numbers_by_sku = {}, {}
    for part_number, sku in pn_sku_pairs:
        skus_by_part_number.setdefault(part_number, set()).add(sku)
        part_numbers_by_sku.setdefault(sku, set()).add(part_number)
    check(all(len(skus) == 1 for skus in skus_by_part_number.values()),
       f"no PN maps to >1 SKU ({sum(len(skus) > 1 for skus in skus_by_part_number.values())} violations)")
    check(all(len(part_numbers) == 1 for part_numbers in part_numbers_by_sku.values()),
       f"no SKU maps to >1 PN ({sum(len(part_numbers) > 1 for part_numbers in part_numbers_by_sku.values())} violations)")

    print(f"\n=== RESULT: {passed_count[0]} passed, {failed_count[0]} failed ===")
    return 0 if failed_count[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
