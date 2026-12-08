"""Audit the U140 Quote Engine exit gate: a complete quote is reproducibly persisted and rendered.

Purpose: creates a quote, adds lines from resolved Fybroc configurations, and asserts
that, per line, the persisted quote carries: configured product, family, site,
Part Number, SKU, BOM link (signature), quantity, unit price, extended price
(= qty * unit), pricing status, and publication lineage. The rendered document must
be reproducible (same quote -> identical rendered text on re-fetch).

Source / inputs: the FYBROC API at /api/v2/families/FYBROC (configurations/evaluate,
quotes, quotes/<id>/lines, quotes/<id>) for series 1500, 1530 and 5500.

Outputs / side effects: creates one quote (site TEL, customer "Audit Co") with one
line per series through the API, then deletes that quote header and its lines from
quote.QuoteHeader / quote.QuoteLine in PumpConfiguratorDB (best effort: a cleanup
failure prints a warning and never changes the result). Prints [PASS]/[FAIL] lines,
a "=== RESULT: n passed, m failed ===" line and, when all pass, the rendered quote.

Run (API on 127.0.0.1:8080):
  uv run python scripts/audit_quote_engine.py

Exit code: 0 iff every check passes (1 if any fails or the API is unreachable).
"""
import json, urllib.request, urllib.error, time, sys

BASE = "http://127.0.0.1:8080/api/v2/families/FYBROC"

CASES = ["1500", "1530", "5500"]  # horizontal + vertical representatives


def post_json(path, payload):
    request = urllib.request.Request(BASE + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return json.loads(response.read())


def get_json(path):
    with urllib.request.urlopen(BASE + path, timeout=90) as response:
        return json.loads(response.read())


def wait_for_api():
    for _ in range(40):
        try:
            post_json("/configurations/evaluate", {"series": "1500", "selections": {}}); return True
        except Exception:
            time.sleep(1)
    return False


def delete_audit_quote(quote_id):
    """Delete the quote (+ lines) THIS audit created so it leaves no residue in
    quote.QuoteHeader/QuoteLine. Scoped to the single header id. Best-effort: a
    cleanup failure never changes the audit's pass/fail result."""
    if not quote_id:
        return
    try:
        import pyodbc
        connection = pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;"
            "TrustServerCertificate=yes;", autocommit=True)
        cursor = connection.cursor()
        cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?;", quote_id)
        cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?;", quote_id)
        connection.close()
    except Exception as error:
        print(f"  [warn] cleanup of quote {quote_id} skipped: {error}")


def build_full_config(series):
    selections = {}
    for _ in range(160):
        evaluation = post_json("/configurations/evaluate", {"series": series, "selections": selections})
        current_field = evaluation.get("current_field")
        if current_field is None:
            break
        options = evaluation["allowable_options"].get(current_field, [])
        standard_default = evaluation.get("standard_defaults", {}).get(current_field)
        pick = standard_default if standard_default in options else (options[0] if options else None)
        if pick is None:
            break
        selections[current_field] = pick
    return selections


def main():
    if not wait_for_api():
        print("FAIL: API server not reachable on 127.0.0.1:8080")
        return 1

    passed_counter = [0]; failed_counter = [0]
    def check(condition, message):
        passed_counter[0] += condition; failed_counter[0] += (not condition)
        print(f"  [{'PASS' if condition else 'FAIL'}] {message}")

    print("=== U140 quote engine ===")

    # 1) Create a quote.
    try:
        quote = post_json("/quotes", {"site_code": "TEL", "customer_name": "Audit Co",
                             "created_by": "audit_quote_engine"})
    except urllib.error.HTTPError as error:
        print(f"FAIL: create quote HTTP {error.code}: {error.read().decode()[:160]}")
        return 1
    quote_id = quote.get("quote_header_id")
    check(bool(quote_id), f"quote created ({quote.get('quote_number')})")
    check(quote.get("site_code") == "TEL", "quote site persisted (TEL)")

    try:
        return_code = run_quote_checks(quote_id, check, passed_counter, failed_counter)
    finally:
        # Always remove the quote this audit created (pass or fail): a
        # verification must not accumulate quote rows in the DB.
        delete_audit_quote(quote_id)
    return return_code


def run_quote_checks(quote_id, check, passed_counter, failed_counter):
    # 2) Add a line per representative config.
    expected_lines = 0
    for series in CASES:
        selections = build_full_config(series)
        try:
            line = post_json(f"/quotes/{quote_id}/lines",
                        {"series": series, "selections": {"SERIES": series, **selections},
                         "quantity": 2, "requested_by": "audit_quote_engine"})
        except urllib.error.HTTPError as error:
            check(False, f"{series}: add line HTTP {error.code}: {error.read().decode()[:160]}")
            continue
        expected_lines += 1
        part_number = line.get("part_number"); sku = line.get("sku")
        check(bool(part_number) and "?" not in part_number, f"{series}: line PN present ({part_number})")
        check(bool(sku), f"{series}: line SKU present ({sku})")
        check(bool(line.get("bom_signature")), f"{series}: line linked to a BOM (signature present)")
        unit_price = float(line.get("unit_price") or 0.0); extended_price = float(line.get("extended_price") or 0.0)
        check(abs(extended_price - unit_price * 2) < 0.005, f"{series}: extended = qty*unit ({extended_price} == {unit_price}*2)")
        check(line.get("pricing_status") in ("found", "partial", "call_for_price"),
           f"{series}: honest pricing status ({line.get('pricing_status')})")

    # 3) Fetch + render, and assert completeness + reproducibility.
    try:
        first_document = get_json(f"/quotes/{quote_id}")
        second_document = get_json(f"/quotes/{quote_id}")
    except urllib.error.HTTPError as error:
        check(False, f"get quote HTTP {error.code}"); print(f"\n=== RESULT: {passed_counter[0]} passed, {failed_counter[0]} failed ==="); return 1

    check(first_document.get("line_count") == expected_lines,
       f"quote has all lines ({first_document.get('line_count')} == {expected_lines})")
    check(bool(first_document.get("rendered_text")), "quote renders (rendered_text present)")
    # every line persisted the required fields
    has_required_fields = all(
        line_item.get("part_number") and line_item.get("sku") and line_item.get("bom_signature")
        and line_item.get("publication_version") is not None
        and line_item.get("quantity") and line_item.get("unit_price") is not None
        and line_item.get("extended_price") is not None and line_item.get("pricing_status")
        for line_item in first_document.get("lines", [])
    )
    check(has_required_fields, "every line persisted PN/SKU/BOM/qty/price/status/publication lineage")
    # total = sum of extended
    total = sum(float(line_item.get("extended_price") or 0) for line_item in first_document.get("lines", []))
    check(abs(total - float(first_document.get("total_price") or 0)) < 0.005, "quote total = sum of extended prices")
    # reproducible render
    check(first_document.get("rendered_text") == second_document.get("rendered_text"),
       "rendered document is reproducible (identical on re-fetch)")

    print(f"\n=== RESULT: {passed_counter[0]} passed, {failed_counter[0]} failed ===")
    if failed_counter[0] == 0 and first_document.get("rendered_text"):
        print("\n--- sample rendered quote ---")
        print(first_document["rendered_text"])
    return 0 if failed_counter[0] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
