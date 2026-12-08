"""Purpose: Phase C (CPQ Quotes UI) milestone audit: the quote list endpoint
GET /api/v2/families/{family}/quotes against the per-quote document, plus a create / add-line /
list / open round-trip.
Source / inputs: the live v2 API (resolve-state, quotes, quote lines, quote list)
on 127.0.0.1:8080; no workbook or JSON input.
Outputs / side effects: creates one quote (site TEL) with two lines through the
API, then deletes that quote's quote.QuoteLine and quote.QuoteHeader rows directly
in PumpConfiguratorDB (best-effort cleanup, always attempted). Prints one
PASS/FAIL line per check and a final "RESULT: N passed, M failed" line.
Run: (API on 127.0.0.1:8080) uv run python scripts/audit_cpq_quotes_ui.py
Exit code: 0 iff every check passes; 1 on any failed check or if the API is not
reachable.


Verifies the Quotes-page backing: the NEW list endpoint
GET /api/v2/families/{family}/quotes and its correctness against the
authoritative per-quote document (GET .../quotes/{id}), plus a full
create -> add-line (both families) -> list -> open round-trip.

Exit gate (all must pass):
  1. Create a quote (site persisted).
  2. Add a Fybroc line AND a Dean line from fully-resolved STD configs; each
     line persists PN/SKU/qty/extended=qty*unit/honest status.
  3. The list endpoint returns the quote with line_count == 2 and
     total_price == sum of the two lines' extended prices (== get-quote total).
  4. The list endpoint's (count, total) for the quote EXACTLY matches the
     authoritative get-quote document for that quote.
  5. Round-trip: the created quote appears in the list.
"""
import json
import sys
import time
import urllib.error
import urllib.request

API = "http://127.0.0.1:8080/api/v2"


def _send_request(method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    request = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read())


def _wait_for_api():
    for _ in range(40):
        try:
            _send_request("POST", "/families/FYBROC/configurations/resolve-state",
                 {"series": "1500", "selections": {}})
            return True
        except Exception:
            time.sleep(1)
    return False


def _cleanup_quote(quote_header_id):
    """Delete the quote (and its lines) THIS audit created, so the audit leaves no
    residue in quote.QuoteHeader/QuoteLine. Scoped to the single header id we were
    handed. Best-effort: a cleanup failure must never fail the audit."""
    if not quote_header_id:
        return
    try:
        import pyodbc
        connection = pyodbc.connect(
            "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
            "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;"
            "TrustServerCertificate=yes;", autocommit=True)
        cursor = connection.cursor()
        cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?;", quote_header_id)
        cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?;", quote_header_id)
        connection.close()
    except Exception as error:
        print(f"  [warn] cleanup of quote {quote_header_id} skipped: {error}")


def std_selections(family, series):
    """Resolve-state once, then echo its STD-seeded selections back (the state
    the UI holds) so the add-line resolve has a complete config."""
    response = _send_request("POST", f"/families/{family}/configurations/resolve-state",
             {"series": series, "selections": {}})
    return response.get("selections", {})


def main():
    if not _wait_for_api():
        print("FAIL: API not reachable on 127.0.0.1:8080")
        return 1

    passed_count = [0]
    failed_count = [0]

    def check(condition, message):
        passed_count[0] += bool(condition)
        failed_count[0] += (not condition)
        print(f"  [{'PASS' if condition else 'FAIL'}] {message}")

    print("=== Phase C: CPQ Quotes UI audit ===")

    # 1) Create a quote.
    created_quote = _send_request("POST", "/families/DEAN/quotes",
             {"site_code": "TEL", "customer_name": "Phase C Audit",
              "customer_account": "PCQ-1", "created_by": "audit_cpq_quotes_ui"})
    quote_header_id = created_quote.get("quote_header_id")
    check(bool(quote_header_id), f"quote created ({created_quote.get('quote_number')})")
    check(created_quote.get("site_code") == "TEL", "quote site persisted (TEL)")

    try:
        _run_checks(quote_header_id, check)
    finally:
        # Always remove the quote this audit created (pass or fail): the audit is
        # a verification, not a data source, so it must leave no quote residue.
        _cleanup_quote(quote_header_id)

    print(f"\n=== RESULT: {passed_count[0]} passed, {failed_count[0]} failed ===")
    return 0 if failed_count[0] == 0 else 1


def _run_checks(quote_header_id, check):
    # 2) Add a Fybroc line AND a Dean line.
    cases = [("FYBROC", "1500"), ("DEAN", "Deanline")]
    expected_total = 0.0
    added = 0
    for family_code, series in cases:
        family_selections = std_selections(family_code, series)
        try:
            line = _send_request("POST", f"/families/{family_code}/quotes/{quote_header_id}/lines",
                        {"series": series, "selections": {"SERIES": series, **family_selections},
                         "quantity": 2, "requested_by": "audit_cpq_quotes_ui"})
        except urllib.error.HTTPError as error:
            check(False, f"{family_code} {series}: add line HTTP {error.code}: {error.read().decode()[:160]}")
            continue
        unit_price = float(line.get("unit_price") or 0.0)
        extended_price = float(line.get("extended_price") or 0.0)
        check(bool(line.get("part_number")), f"{family_code} {series}: line PN present ({line.get('part_number')})")
        check(bool(line.get("sku")), f"{family_code} {series}: line SKU present")
        check(abs(extended_price - unit_price * 2) < 0.005, f"{family_code} {series}: extended == qty*unit ({extended_price} == {unit_price}*2)")
        check(line.get("pricing_status") in ("found", "partial", "call_for_price"),
           f"{family_code} {series}: honest pricing status ({line.get('pricing_status')})")
        expected_total += extended_price
        added += 1

    # 3+4) List endpoint: find our quote; assert count + total match get-quote.
    quote_list = _send_request("GET", "/families/DEAN/quotes")
    quotes = quote_list.get("quotes", [])
    our_quote = next((quote_row for quote_row in quotes if quote_row.get("quote_header_id") == quote_header_id), None)
    check(our_quote is not None, "created quote appears in the list endpoint")

    quote_document = _send_request("GET", f"/families/DEAN/quotes/{quote_header_id}")
    if our_quote is not None:
        check(our_quote.get("line_count") == added,
           f"list line_count == lines added ({our_quote.get('line_count')} == {added})")
        check(abs(float(our_quote.get("total_price") or 0) - expected_total) < 0.005,
           f"list total == sum of extended prices ({our_quote.get('total_price')} == {expected_total})")
        check(abs(float(our_quote.get("total_price") or 0) - float(quote_document.get("total_price") or 0)) < 0.005,
           f"list total == get-quote total ({our_quote.get('total_price')} == {quote_document.get('total_price')})")
        check(our_quote.get("line_count") == quote_document.get("line_count"),
           f"list line_count == get-quote line_count ({our_quote.get('line_count')} == {quote_document.get('line_count')})")

    # 5) The list `count` is consistent (>= the quotes returned, and our quote in it).
    check(quote_list.get("count") == len(quotes), f"list count matches returned rows ({quote_list.get('count')})")


if __name__ == "__main__":
    sys.exit(main())
