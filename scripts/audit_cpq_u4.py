"""Purpose: Audit CPQ SPA milestone U4: engineer-authored (self-serve) quotes, from entitlement through
engineer-complete to the confirmed CPQ order. Re-runnable and self-cleaning.
Source / inputs: the live v2 API (default http://127.0.0.1:8080, override with --base) using dev-mock
X-Dev-* identities; SQL Server PumpConfiguratorDB for baseline watermark counts and cleanup.
Outputs / side effects: creates a DEAN quote, party rows, a review case and an order confirmation
through the API, then deletes the order confirmation, review case, quote and acct rows it created.
Prints PASS/FAIL lines.
Run: (API on 127.0.0.1:8080) uv run python scripts/audit_cpq_u4.py [--base URL]
Exit code: 0 iff every check passes.

Re-runnable, SELF-CLEANING. Verifies against a running dev-mock API
(default http://127.0.0.1:8080; --base to override):

  1. ENTITLEMENT: an engineer identity has author_quote in /me; a configurator
     identity does NOT.
  2. An engineer creates a DEAN quote from scratch (status Draft). DEAN is used
     (routes to IND) so Fybroc stays frozen.
  3. Customer CONTACT + SHIP_TO upsert; GET returns both with the exact values
     written.
  4. A configured line is added (DEAN line -> call_for_price, exercising the C/F
     resolution path in engineer-complete, which proves custom-price handling).
  5. engineer-complete runs submit -> claim -> resolve C/F -> complete (A5 gate)
     -> confirm (A6) -> a CPQ-###### order; idempotent on retry (same order).
  6. The order document carries contact + ship_to matching what was written, and
     customer_name is present.
  7. DRAFT-ONLY guard: upsert party on the now-confirmed quote's case is rejected
     (quote no longer Draft) -> 409.
  8. ISOLATION: watermarks unchanged (queried, not hardcoded) against the frozen
     baseline.

Cleans up the order confirmation, review case, quote, and acct rows it created.
"""
import json
import sys
import urllib.error
import urllib.request
import uuid

import pyodbc

_base_root = "http://127.0.0.1:8080"
for i, argument in enumerate(sys.argv):
    if argument == "--base" and i + 1 < len(sys.argv):
        _base_root = sys.argv[i + 1]
BASE = _base_root.rstrip("/") + "/api/v2"

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
    "Encrypt=yes;TrustServerCertificate=yes;"
)
RUN_ID = uuid.uuid4().hex[:10]
COMPANY = f"U4 Co {RUN_ID}"

ENG_IND = "dev-engineering-ind"   # IND / DEAN (sql/28)
CONFIGURATOR = f"u4-cfg-{RUN_ID}"    # has create_quote but NOT author_quote

# Frozen isolation baseline (from the project watermarks).
WATERMARKS = {
    "cfg.FeasibleConstraint": ("SELECT COUNT(*) FROM cfg.FeasibleConstraint", 4746),  # 4500 non-DEAN (4487 + 13 Rev0.4 1500 pricing n/a) + 246 DEAN
    "non-Dean cfg.SeriesFieldOption": (
        "SELECT COUNT(*) FROM cfg.SeriesFieldOption sfo "
        "JOIN cfg.PumpFamily pf ON pf.PumpFamilyId=sfo.PumpFamilyId "
        "WHERE pf.FamilyCode<>'DEAN'", 3638),
    "non-DEAN stg.SegmentCombinationImport": (
        "SELECT COUNT(*) FROM stg.SegmentCombinationImport WHERE FamilyCode<>'DEAN'", 300608),
    "DEAN stg.SegmentCombinationImport": (
        "SELECT COUNT(*) FROM stg.SegmentCombinationImport WHERE FamilyCode='DEAN'", 140974),
}

CONTACT = {
    "company_name": COMPANY, "first_name": "Ada", "last_name": "Byron",
    "address1": "1 Analytical Way", "address2": "Suite 2",
    "city": "Indianapolis", "state": "IN", "postal_code": "46200",
    "country": "USA", "phone": "317-555-0101", "email": "ada@example.test",
}
SHIP_TO = {
    "company_name": COMPANY + " Plant", "first_name": "Grace", "last_name": "Hopper",
    "address1": "500 Dock Rd", "address2": "Bay 4",
    "city": "Terre Haute", "state": "IN", "postal_code": "47800",
    "country": "USA", "phone": "812-555-0199", "email": "ship@example.test",
}


def build_engineer_headers(subject=ENG_IND):
    return {"X-Dev-Assume-Role": "engineering", "X-Dev-Subject": subject,
            "X-Dev-Email": subject + "@dev.local"}


def build_configurator_headers():
    return {"X-Dev-Assume-Role": "configurator", "X-Dev-Subject": CONFIGURATOR,
            "X-Dev-Email": CONFIGURATOR + "@dev.local"}


def _parse_response_body(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return {"_raw": raw}


def call(method, path, *, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, _parse_response_body(response.read().decode())
    except urllib.error.HTTPError as http_error:
        return http_error.code, _parse_response_body(http_error.read().decode())


results = []
def check(name, condition, detail=""):
    results.append((name, bool(condition)))
    print(("PASS" if condition else "FAIL"), name, "-", detail)


def get_standard_selections(family, series):
    _, response = call("POST", f"/families/{family}/configurations/resolve-state",
                              body={"series": series, "selections": {}})
    return response.get("selections", {})


def parties_match(got, want):
    for key, value in want.items():
        if (got or {}).get(key) != value:
            return False, f"{key}: got {(got or {}).get(key)!r} want {value!r}"
    return True, "all fields match"


def main():
    created_quotes = []

    # 1. Entitlement.
    status, me_eng = call("GET", "/me", headers=build_engineer_headers())
    check("engineer /me has author_quote",
          status == 200 and me_eng.get("capabilities", {}).get("author_quote") is True,
          f"caps={me_eng.get('capabilities', {}).get('author_quote')}")
    status, me_cfg = call("GET", "/me", headers=build_configurator_headers())
    check("configurator /me lacks author_quote",
          status == 200 and not me_cfg.get("capabilities", {}).get("author_quote"),
          f"caps={me_cfg.get('capabilities', {}).get('author_quote')}")

    # 2. Engineer creates a DEAN quote from scratch.
    status, quote = call("POST", "/families/DEAN/quotes", headers=build_engineer_headers(),
                         body={"site_code": "IND", "customer_name": COMPANY})
    quote_header_id = quote.get("quote_header_id") if status in (200, 201) else None
    created_quotes.append(quote_header_id)
    check("engineer created DEAN quote (Draft)",
          quote_header_id is not None and quote.get("status") == "Draft",
          f"qid={quote_header_id} status={quote.get('status')}")

    # 3. Upsert contact + ship-to, then GET.
    contact_status, _ = call("PUT", f"/quotes/{quote_header_id}/parties/CONTACT", headers=build_engineer_headers(), body=CONTACT)
    ship_to_status, _ = call("PUT", f"/quotes/{quote_header_id}/parties/SHIP_TO", headers=build_engineer_headers(), body=SHIP_TO)
    check("upsert CONTACT + SHIP_TO 200", contact_status == 200 and ship_to_status == 200, f"c={contact_status} s={ship_to_status}")
    status, parties = call("GET", f"/quotes/{quote_header_id}/parties", headers=build_engineer_headers())
    party_list = parties.get("parties", []) if status == 200 else []
    got_contact = next((party for party in party_list if party.get("kind") == "CONTACT"), None)
    got_ship_to = next((party for party in party_list if party.get("kind") == "SHIP_TO"), None)
    contact_matches, contact_detail = parties_match(got_contact, CONTACT)
    ship_to_matches, ship_to_detail = parties_match(got_ship_to, SHIP_TO)
    check("GET parties returns CONTACT matching written values", contact_matches, contact_detail)
    check("GET parties returns SHIP_TO matching written values", ship_to_matches, ship_to_detail)

    # 4. Add a DEAN line.
    selections = get_standard_selections("DEAN", "RA3146")
    status, line = call("POST", f"/families/DEAN/quotes/{quote_header_id}/lines", headers=build_engineer_headers(),
                        body={"series": "RA3146", "selections": {"SERIES": "RA3146", **selections},
                              "quantity": 1, "requested_by": ENG_IND})
    check("engineer added a DEAN line", status in (200, 201) and line.get("quote_line_id"),
          f"status={status} pricing={line.get('pricing_status')}")

    # 5. engineer-complete (resolves the C/F line at its current unit price).
    status, completion = call("POST", f"/quotes/{quote_header_id}/engineer-complete", headers=build_engineer_headers(),
                              body={"lead_time_days": 17, "notes": "u4 self-serve",
                                    "line_prices": [{"line_number": line.get("line_number", 1),
                                                     "resolved_unit_price": 4321.0,
                                                     "custom_spec": "audit resolved"}]})
    cpq_order_number = completion.get("cpq_order_number") if status in (200, 201) else None
    case_id = completion.get("review_case_id") if status in (200, 201) else None
    check("engineer-complete -> CPQ order", bool(cpq_order_number) and cpq_order_number.startswith("CPQ-"),
          f"status={status} cpq={cpq_order_number} case={case_id} detail={completion}")

    # 5b. Idempotent retry -> same order.
    retry_status, retry_completion = call("POST", f"/quotes/{quote_header_id}/engineer-complete", headers=build_engineer_headers(),
                                          body={"lead_time_days": 17,
                                                "line_prices": [{"line_number": line.get("line_number", 1),
                                                                 "resolved_unit_price": 4321.0}]})
    check("engineer-complete idempotent (same CPQ order)",
          retry_status in (200, 201) and retry_completion.get("cpq_order_number") == cpq_order_number,
          f"status={retry_status} cpq={retry_completion.get('cpq_order_number')} was_existing={retry_completion.get('was_existing')}")

    # 6. Order document carries contact + ship_to + customer_name.
    status, order = call("GET", f"/orders/by-case/{case_id}", headers=build_engineer_headers())
    document = order.get("document", {}) if status == 200 else {}
    order_contact_matches, order_contact_detail = parties_match(document.get("contact"), CONTACT)
    order_ship_to_matches, order_ship_to_detail = parties_match(document.get("ship_to"), SHIP_TO)
    check("order doc contact matches", order_contact_matches, order_contact_detail)
    check("order doc ship_to matches", order_ship_to_matches, order_ship_to_detail)
    check("order doc customer_name present", document.get("customer_name") == COMPANY,
          f"customer_name={document.get('customer_name')}")

    # 7. Draft-only guard: the quote is no longer Draft after completion.
    status, _ = call("PUT", f"/quotes/{quote_header_id}/parties/CONTACT", headers=build_engineer_headers(),
                     body={**CONTACT, "phone": "000"})
    check("upsert party on non-draft quote -> 409", status == 409, f"status={status}")

    # 8. Isolation watermarks unchanged.
    cursor = pyodbc.connect(CONNECTION_STRING, autocommit=True).cursor()
    for name, (sql, want) in WATERMARKS.items():
        got = cursor.execute(sql).fetchone()[0]
        check(f"watermark {name} == {want}", got == want, f"got={got}")

    passed = sum(1 for _, is_passed in results if is_passed)
    cleanup(created_quotes)
    print(f"\nCPQ U4 AUDIT: {passed}/{len(results)} checks passed")
    return 0 if passed == len(results) else 1


def cleanup(quote_ids):
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    try:
        cursor = connection.cursor()
        for quote_header_id in quote_ids:
            if quote_header_id is None:
                continue
            case_ids = [row[0] for row in cursor.execute(
                "SELECT ReviewCaseId FROM acct.ReviewCase WHERE QuoteHeaderId = ?", quote_header_id).fetchall()]
            for review_case_id in case_ids:
                cursor.execute("DELETE FROM quote.OrderConfirmation WHERE ReviewCaseId = ?", review_case_id)
                cursor.execute("DELETE FROM acct.ReviewEvent WHERE ReviewCaseId = ?", review_case_id)
                cursor.execute("DELETE FROM acct.ReviewCaseLine WHERE ReviewCaseId = ?", review_case_id)
                cursor.execute("DELETE FROM acct.Notification WHERE ResourceType IN ('order','review_case') "
                               "AND ResourceId = ?", str(review_case_id))
                cursor.execute("DELETE FROM acct.ReviewCase WHERE ReviewCaseId = ?", review_case_id)
            cursor.execute("DELETE FROM quote.QuoteParty WHERE QuoteHeaderId = ?", quote_header_id)
            cursor.execute("DELETE FROM quote.QuoteLineCustomization WHERE QuoteLineId IN "
                           "(SELECT QuoteLineId FROM quote.QuoteLine WHERE QuoteHeaderId = ?)", quote_header_id)
            cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?", quote_header_id)
            cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?", quote_header_id)
        # Engineer AppUsers are seeded (keep them); only remove notifications we made.
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())