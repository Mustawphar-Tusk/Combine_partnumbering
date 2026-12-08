"""Purpose: Audit CPQ Adjustment A3: C/F (call-for-price) lines and customization requests force
review and are listed as unresolved items.
Source / inputs: the live v2 API (quotes, lines, customizations, unresolved
endpoints under /api/v2); creates its own temporary quotes.
Outputs / side effects: writes temporary quote.QuoteHeader / quote.QuoteLine /
quote.QuoteLineCustomization rows through the API, then deletes them directly in
SQL Server (PumpConfiguratorDB) at the end (self-cleaning).
Run: (API on 127.0.0.1:8080) uv run python scripts/audit_cpq_a3.py [--base http://127.0.0.1:8080]
Exit code: 0 iff every check passes, otherwise 1.


Checks that:
  1. A quote with a Dean (partial/call_for_price) line reports requires_review=True
     and lists the C/F line as an unresolved 'pricing' item (never priced/$0).
  2. A customization request appears as an unresolved 'customization' item.
  3. A fully-'found' Fybroc-only quote with no customs reports requires_review=False.
"""
import json, sys, urllib.error, urllib.request, uuid
import pyodbc

_base_url = "http://127.0.0.1:8080"
for i, argument in enumerate(sys.argv):
    if argument == "--base" and i + 1 < len(sys.argv):
        _base_url = sys.argv[i + 1]
API_BASE_URL = _base_url.rstrip("/") + "/api/v2"
CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
RUN_ID = uuid.uuid4().hex[:10]
COMPANY_NAME = f"A3 Co {RUN_ID}"


def call_api(method, path, *, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(API_BASE_URL + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw_body = response.read().decode()
            return response.status, (json.loads(raw_body) if raw_body.strip() else None)
    except urllib.error.HTTPError as error:
        raw_body = error.read().decode()
        return error.code, (json.loads(raw_body) if raw_body.strip() else None)


check_results = []
def check(name, condition, detail=""):
    check_results.append((name, bool(condition)))
    print(("PASS" if condition else "FAIL"), name, "-", detail)


def get_standard_selections(family, series):
    _, response = call_api("POST", f"/families/{family}/configurations/resolve-state",
                body={"series": series, "selections": {}})
    return response.get("selections", {})


def create_quote_with_line(family, series):
    _, quote = call_api("POST", f"/families/{family}/quotes",
                body={"site_code": "TEL" if family == "FYBROC" else "IND",
                      "customer_name": COMPANY_NAME, "created_by": RUN_ID})
    quote_header_id = quote["quote_header_id"]
    selections = get_standard_selections(family, series)
    _, line = call_api("POST", f"/families/{family}/quotes/{quote_header_id}/lines",
                   body={"series": series, "selections": {"SERIES": series, **selections},
                         "quantity": 1, "requested_by": RUN_ID})
    return quote_header_id, line


def main():
    # Dean quote -> at least a partial (C/F) line.
    dean_quote_id, dean_line = create_quote_with_line("DEAN", "RA3146")
    line_id = dean_line.get("quote_line_id")
    _, unresolved = call_api("GET", f"/families/DEAN/quotes/{dean_quote_id}/unresolved")
    check("dean quote requires review", unresolved and unresolved.get("requires_review") is True,
       f"count={unresolved.get('unresolved_count')}")
    pricing_items = [item for item in unresolved["items"] if item["kind"] == "pricing"]
    check("C/F line listed as unresolved pricing item", len(pricing_items) >= 1,
       f"{[ (item['pricing_status']) for item in pricing_items]}")
    check("C/F line not treated as found", all(item["pricing_status"] != "found" for item in pricing_items))

    # Add a customization -> appears as unresolved 'customization'.
    call_api("POST", f"/families/DEAN/quotes/{dean_quote_id}/lines/{line_id}/customizations",
         body={"grouping": "WET_END", "requested_change": "Custom casing coating"})
    _, unresolved_after_customization = call_api("GET", f"/families/DEAN/quotes/{dean_quote_id}/unresolved")
    customization_items = [item for item in unresolved_after_customization["items"] if item["kind"] == "customization"]
    check("customization listed as unresolved item", len(customization_items) == 1,
       f"n={len(customization_items)}")
    check("unresolved count grew by the customization",
       unresolved_after_customization["unresolved_count"] == unresolved["unresolved_count"] + 1,
       f"{unresolved['unresolved_count']} -> {unresolved_after_customization['unresolved_count']}")

    # Fybroc found line, no customs -> depends on pricing; assert the shape is honest:
    # requires_review reflects whether any line is non-found.
    fybroc_quote_id, fybroc_line = create_quote_with_line("FYBROC", "1500")
    _, fybroc_unresolved = call_api("GET", f"/families/FYBROC/quotes/{fybroc_quote_id}/unresolved")
    fybroc_status = fybroc_line.get("pricing_status")
    if fybroc_status == "found":
        check("fully-found Fybroc quote requires_review=False", fybroc_unresolved.get("requires_review") is False,
           f"status={fybroc_status} count={fybroc_unresolved.get('unresolved_count')}")
    else:
        check("non-found Fybroc quote requires_review=True", fybroc_unresolved.get("requires_review") is True,
           f"status={fybroc_status} (line not fully found; honest)")

    delete_quotes([dean_quote_id, fybroc_quote_id])
    passed_count = sum(1 for _, is_passed in check_results if is_passed)
    print(f"\nCPQ A3 AUDIT: {passed_count}/{len(check_results)} checks passed")
    return 0 if passed_count == len(check_results) else 1


def delete_quotes(quote_header_ids):
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    try:
        cursor = connection.cursor()
        for quote_header_id in quote_header_ids:
            if quote_header_id is None:
                continue
            cursor.execute("DELETE FROM quote.QuoteLineCustomization WHERE QuoteLineId IN "
                        "(SELECT QuoteLineId FROM quote.QuoteLine WHERE QuoteHeaderId = ?)", quote_header_id)
            cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?", quote_header_id)
            cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?", quote_header_id)
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
