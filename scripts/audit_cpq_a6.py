"""CPQ Adjustment A6 audit - Confirm Order + identical doc + retry-safe. Self-cleaning.

Purpose: end-to-end check that a distributor can confirm an order exactly once
(retry-safe) and that distributor and engineer read the same order document.

Source / inputs: the running API on 127.0.0.1:8080 (override with --base <url>),
using dev role headers (X-Dev-Assume-Role). Steps:
  1. Submit Fybroc quote -> TEL engineer claims + completes (lead time).
  2. Distributor confirms order (201) -> CpqOrderNumber minted, was_existing False.
  3. Retry-safe: confirm again -> SAME order number, was_existing True, no duplicate.
  4. Both parties read the SAME document: distributor GET /orders/by-case and the
     responsible TEL engineer GET /orders/by-case return byte-identical document JSON.
  5. Isolation: the IND engineer (wrong site) gets 404 on the order.

Outputs / side effects: WRITES test data through the API and directly in
PumpConfiguratorDB (accounts, quotes, review cases, order confirmation), then
deletes every row it created in cleanup(). Prints PASS/FAIL per check and a
"CPQ A6 AUDIT: n/m checks passed" line.

Run: API on 127.0.0.1:8080; $env:PYTHONPATH="."; uv run python scripts/audit_cpq_a6.py [--base http://127.0.0.1:8080]

Exit code: 0 iff every check passes.
"""
import json, sys, urllib.error, urllib.request, uuid
import pyodbc

_base_url_text = "http://127.0.0.1:8080"
for i, argument in enumerate(sys.argv):
    if argument == "--base" and i + 1 < len(sys.argv):
        _base_url_text = sys.argv[i + 1]
BASE = _base_url_text.rstrip("/") + "/api/v2"
CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
                     "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
RUN_ID = uuid.uuid4().hex[:10]
DISTRIBUTOR_SUBJECT = f"a6-dist-{RUN_ID}"
IDEMPOTENCY_KEY = f"a6-idem-{RUN_ID}"
COMPANY = f"A6 Co {RUN_ID}"
ENG_IND, ENG_TEL = "dev-engineering-ind", "dev-engineering-tel"


def build_distributor_headers(subject=DISTRIBUTOR_SUBJECT):
    return {"X-Dev-Assume-Role": "distributor", "X-Dev-Subject": subject, "X-Dev-Email": subject + "@dev.local"}


def build_engineer_headers(subject):
    return {"X-Dev-Assume-Role": "engineering", "X-Dev-Subject": subject, "X-Dev-Email": subject + "@dev.local"}


def call(method, path, *, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    for header_name, header_value in (headers or {}).items():
        request.add_header(header_name, header_value)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw_body = response.read().decode()
            return response.status, (json.loads(raw_body) if raw_body.strip() else None)
    except urllib.error.HTTPError as http_error:
        raw_body = http_error.read().decode()
        return http_error.code, (json.loads(raw_body) if raw_body.strip() else None)


results = []
def check(name, condition, detail=""):
    results.append((name, bool(condition)))
    print(("PASS" if condition else "FAIL"), name, "-", detail)


def main():
    call("GET", "/me", headers=build_distributor_headers())
    _, application = call("POST", "/distributor/applications", headers=build_distributor_headers(),
                         body={"idempotency_key": IDEMPOTENCY_KEY, "company_name": COMPANY,
                               "contact": {"address1": "1", "city": "X", "postal_code": "1", "country": "USA"},
                               "ship_to": {"address1": "1", "city": "X", "postal_code": "1", "country": "USA"}})
    call("POST", f"/admin/applications/{application['application_id']}/review",
         body={"outcome": "APPROVED", "loyalty_tier_code": "loyalty15"})

    _, resolved_state = call("POST", "/families/FYBROC/configurations/resolve-state",
                             body={"series": "1500", "selections": {}})
    selections = resolved_state.get("selections", {})
    _, quote = call("POST", "/families/FYBROC/quotes", headers=build_distributor_headers(),
                    body={"site_code": "TEL", "customer_name": COMPANY, "created_by": DISTRIBUTOR_SUBJECT})
    quote_header_id = quote["quote_header_id"]
    call("POST", f"/families/FYBROC/quotes/{quote_header_id}/lines", headers=build_distributor_headers(),
         body={"series": "1500", "selections": {"SERIES": "1500", **selections}, "quantity": 2, "requested_by": DISTRIBUTOR_SUBJECT})
    _, review_case = call("POST", f"/quotes/{quote_header_id}/submit-for-review", headers=build_distributor_headers())
    review_case_id = review_case["review_case_id"]
    call("POST", f"/engineering/cases/{review_case_id}/claim", headers=build_engineer_headers(ENG_TEL))
    call("POST", f"/engineering/cases/{review_case_id}/complete", headers=build_engineer_headers(ENG_TEL), body={"lead_time_days": 28})

    # Confirm.
    confirm_status, confirmation = call("POST", f"/distributor/review-cases/{review_case_id}/confirm-order", headers=build_distributor_headers())
    check("confirm order 201", confirm_status == 201, f"status={confirm_status}")
    check("cpq order number minted", bool(confirmation and confirmation.get("cpq_order_number")), str(confirmation and confirmation.get("cpq_order_number")))
    check("first confirm not existing", confirmation and confirmation.get("was_existing") is False)
    order_number = confirmation.get("cpq_order_number")

    # Retry-safe.
    retry_status, retry_confirmation = call("POST", f"/distributor/review-cases/{review_case_id}/confirm-order", headers=build_distributor_headers())
    check("retry confirm same order number", retry_confirmation and retry_confirmation.get("cpq_order_number") == order_number,
          f"{retry_confirmation.get('cpq_order_number')}")
    check("retry flagged existing", retry_confirmation and retry_confirmation.get("was_existing") is True)

    # Both parties read the SAME document.
    distributor_status, distributor_order = call("GET", f"/orders/by-case/{review_case_id}", headers=build_distributor_headers())
    engineer_status, engineer_order = call("GET", f"/orders/by-case/{review_case_id}", headers=build_engineer_headers(ENG_TEL))
    check("distributor reads order 200", distributor_status == 200, f"status={distributor_status}")
    check("responsible engineer reads order 200", engineer_status == 200, f"status={engineer_status}")
    check("both documents identical",
          distributor_order and engineer_order and json.dumps(distributor_order["document"], sort_keys=True) ==
          json.dumps(engineer_order["document"], sort_keys=True))
    check("order carries loyalty15 discount",
          distributor_order and distributor_order["document"]["discount_rate_bp"] == 1500,
          f"bp={distributor_order['document']['discount_rate_bp'] if distributor_order else '?'}")
    check("order carries lead time 28",
          distributor_order and distributor_order["document"]["lead_time_days"] == 28)

    # Wrong-site engineer -> 404.
    wrong_site_status, _ = call("GET", f"/orders/by-case/{review_case_id}", headers=build_engineer_headers(ENG_IND))
    check("wrong-site engineer -> 404", wrong_site_status == 404, f"status={wrong_site_status}")

    cleanup([quote_header_id])
    passed = sum(1 for _, is_passed in results if is_passed)
    print(f"\nCPQ A6 AUDIT: {passed}/{len(results)} checks passed")
    return 0 if passed == len(results) else 1


def cleanup(quote_header_ids):
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    try:
        cursor = connection.cursor()
        for quote_header_id in quote_header_ids:
            if quote_header_id is None:
                continue
            cursor.execute("DELETE FROM quote.OrderConfirmation WHERE QuoteHeaderId = ?", quote_header_id)
            review_case_ids = [row[0] for row in cursor.execute("SELECT ReviewCaseId FROM acct.ReviewCase WHERE QuoteHeaderId = ?", quote_header_id).fetchall()]
            for review_case_id in review_case_ids:
                cursor.execute("DELETE FROM acct.ReviewEvent WHERE ReviewCaseId = ?", review_case_id)
                cursor.execute("DELETE FROM acct.ReviewCaseLine WHERE ReviewCaseId = ?", review_case_id)
                cursor.execute("DELETE FROM acct.ReviewCase WHERE ReviewCaseId = ?", review_case_id)
            cursor.execute("DELETE FROM quote.QuoteLineCustomization WHERE QuoteLineId IN (SELECT QuoteLineId FROM quote.QuoteLine WHERE QuoteHeaderId = ?)", quote_header_id)
            cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?", quote_header_id)
            cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?", quote_header_id)
        user_ids = [row[0] for row in cursor.execute("SELECT AppUserId FROM acct.AppUser WHERE IdpSubject = ?", DISTRIBUTOR_SUBJECT).fetchall()]
        account_ids = [row[0] for row in cursor.execute("SELECT DistributorAccountId FROM acct.DistributorAccount WHERE CompanyName = ?", COMPANY).fetchall()]
        if user_ids:
            user_placeholders = ",".join("?" for _ in user_ids)
            cursor.execute(f"DELETE FROM acct.Notification WHERE RecipientAppUserId IN ({user_placeholders})", *user_ids)
        cursor.execute("DELETE FROM acct.Notification WHERE ResourceType IN ('order','review_case') AND ResourceId NOT IN "
                       "(SELECT CAST(ReviewCaseId AS VARCHAR(64)) FROM acct.ReviewCase)")
        if account_ids:
            account_placeholders = ",".join("?" for _ in account_ids)
            cursor.execute(f"DELETE FROM acct.Address WHERE ApplicationId IN (SELECT ApplicationId FROM acct.AccountApplication WHERE DistributorAccountId IN ({account_placeholders}))", *account_ids)
            cursor.execute(f"DELETE FROM acct.LoyaltyAssignment WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
            cursor.execute(f"DELETE FROM acct.AccountApplication WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
            cursor.execute(f"DELETE FROM acct.AccountMembership WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
            cursor.execute(f"DELETE FROM acct.DistributorAccount WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
        if user_ids:
            user_placeholders = ",".join("?" for _ in user_ids)
            cursor.execute(f"DELETE FROM acct.AppUser WHERE AppUserId IN ({user_placeholders})", *user_ids)
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())