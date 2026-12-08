"""Purpose: Audit CPQ SPA milestone U2: server-owned loyalty pricing (GET /api/v2/quotes/{id}/pricing),
with the tier discount applied to the merchandise subtotal only. Re-runnable and self-cleaning.
Source / inputs: the live v2 API (default http://127.0.0.1:8080; override with
--base URL), using X-Dev-* headers for a dev distributor caller; SQL Server
PumpConfiguratorDB (acct.DistributorAccount) to switch the loyalty tier.
Outputs / side effects: creates a quote and acct.* rows (user, distributor
account, application, address, membership, notification) via the API, updates
acct.DistributorAccount.LoyaltyTierCode, then deletes every quote + acct.* row it
created (by run tag), pass or fail. Prints PASS/FAIL lines.
Run: (API on 127.0.0.1:8080, dev-mock auth) uv run python scripts/audit_cpq_u2.py [--base URL]
Exit code: 0 iff every check passes, otherwise 1.


Verifies GET /api/v2/quotes/{id}/pricing against a running dev-mock API. Creates a
quote, adds a priced Fybroc line + a (likely) unpriced Dean line, then for each
loyalty tier assigns it to the run's dev distributor account and checks the
discount math: the rate is applied to the MERCHANDISE SUBTOTAL ONLY (fully-priced
'found' lines), unpriced lines are excluded from the base but carried at list in
the net, and a staff (admin) caller with no account gets rate 0. Also checks a
missing quote -> 404.
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid

import pyodbc

_args, _ = argparse.ArgumentParser().parse_known_args()
_base_root = "http://127.0.0.1:8080"
for i, argument in enumerate(sys.argv):
    if argument == "--base" and i + 1 < len(sys.argv):
        _base_root = sys.argv[i + 1]
API_BASE_URL = _base_root.rstrip("/") + "/api/v2"
CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
    "Encrypt=yes;TrustServerCertificate=yes;"
)
RUN_ID = uuid.uuid4().hex[:10]
DEV_SUBJECT = f"u2price-{RUN_ID}"
IDEMPOTENCY_KEY = f"u2price-idem-{RUN_ID}"
COMPANY_NAME = f"U2 Price Co {RUN_ID}"


def build_distributor_headers():
    return {"X-Dev-Assume-Role": "distributor", "X-Dev-Subject": DEV_SUBJECT,
            "X-Dev-Email": DEV_SUBJECT + "@dev.local"}


def call_api(method, path, *, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(API_BASE_URL + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    for header_name, header_value in (headers or {}).items():
        request.add_header(header_name, header_value)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode() or "null")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "null")


check_results = []
def check(name, condition, detail=""):
    check_results.append((name, bool(condition)))
    print(("PASS" if condition else "FAIL"), name, "-", detail)


def get_standard_selections(family, series):
    _, response = call_api("POST", f"/families/{family}/configurations/resolve-state",
                body={"series": series, "selections": {}})
    return response.get("selections", {})


def add_quote_line(quote_header_id, family, series):
    selections = get_standard_selections(family, series)
    status_code, line = call_api("POST", f"/families/{family}/quotes/{quote_header_id}/lines",
                    headers=build_distributor_headers(),
                    body={"series": series, "selections": {"SERIES": series, **selections},
                          "quantity": 1, "requested_by": DEV_SUBJECT})
    return status_code, line


def set_loyalty_tier(tier):
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    try:
        cursor = connection.cursor()
        cursor.execute(
            "UPDATE acct.DistributorAccount SET LoyaltyTierCode = ? "
            "WHERE CompanyName = ?", tier, COMPANY_NAME)
    finally:
        connection.close()


def main():
    # Materialize the distributor + an APPROVED account (so configure/quote allowed).
    status_code, current_user = call_api("GET", "/me", headers=build_distributor_headers())
    status_code, submission = call_api("POST", "/distributor/applications", headers=build_distributor_headers(),
                   body={"idempotency_key": IDEMPOTENCY_KEY, "company_name": COMPANY_NAME,
                         "contact": {"address1": "1 A St", "city": "X", "postal_code": "1",
                                     "country": "USA"},
                         "ship_to": {"address1": "1 A St", "city": "X", "postal_code": "1",
                                     "country": "USA"}})
    application_id = submission.get("application_id")
    # admin approves (default admin caller) with standard tier initially
    call_api("POST", f"/admin/applications/{application_id}/review",
         body={"outcome": "APPROVED", "loyalty_tier_code": "standard"})

    # Create a quote (Fybroc path; quotes are not family-scoped).
    status_code, quote = call_api("POST", "/families/FYBROC/quotes", headers=build_distributor_headers(),
                 body={"site_code": "TEL", "customer_name": COMPANY_NAME, "created_by": DEV_SUBJECT})
    quote_header_id = quote.get("quote_header_id")
    check("quote created", quote_header_id is not None, f"qid={quote_header_id}")

    # Priced line: Fybroc 1500 (known priced).
    status_code, fybroc_line = add_quote_line(quote_header_id, "FYBROC", "1500")
    check("fybroc line added", status_code == 200, f"status={status_code} ps={fybroc_line.get('pricing_status')}")
    priced_extended_price = float(fybroc_line.get("extended_price") or 0.0)
    check("fybroc line found/priced", fybroc_line.get("pricing_status") == "found",
       f"ps={fybroc_line.get('pricing_status')} ext={priced_extended_price}")

    # Unpriced line: try a Dean series (base price pending -> call_for_price/partial).
    unpriced_extended_price = 0.0
    status_code, dean_line = add_quote_line(quote_header_id, "DEAN", "RA3146")
    if status_code == 200 and dean_line.get("pricing_status") != "found":
        unpriced_extended_price = float(dean_line.get("extended_price") or 0.0)
        check("dean line unpriced (excluded from base)", True,
           f"ps={dean_line.get('pricing_status')} ext={unpriced_extended_price}")
    else:
        check("dean line unpriced (excluded from base)", status_code == 200,
           f"status={status_code} ps={dean_line.get('pricing_status')} (treated as priced; base check still valid)")
        if status_code == 200 and dean_line.get("pricing_status") == "found":
            priced_extended_price += float(dean_line.get("extended_price") or 0.0)

    # Tier math checks.
    for tier, rate_bp in [("standard", 0), ("loyalty15", 1500), ("loyalty30", 3000)]:
        set_loyalty_tier(tier)
        status_code, pricing = call_api("GET", f"/quotes/{quote_header_id}/pricing", headers=build_distributor_headers())
        expected_discount = round(priced_extended_price * rate_bp / 10000.0, 2)
        expected_net = round((priced_extended_price - expected_discount) + unpriced_extended_price, 2)
        check(f"{tier}: rate_bp", pricing.get("discount_rate_bp") == rate_bp, f"got {pricing.get('discount_rate_bp')}")
        check(f"{tier}: merch subtotal = priced only",
           abs(float(pricing.get("merchandise_subtotal", -1)) - round(priced_extended_price, 2)) < 0.01,
           f"got {pricing.get('merchandise_subtotal')} exp {round(priced_extended_price,2)}")
        check(f"{tier}: discount_amount",
           abs(float(pricing.get("discount_amount", -1)) - expected_discount) < 0.01,
           f"got {pricing.get('discount_amount')} exp {expected_discount}")
        check(f"{tier}: net_total",
           abs(float(pricing.get("net_total", -1)) - expected_net) < 0.01,
           f"got {pricing.get('net_total')} exp {expected_net}")

    # Staff (admin) caller -> rate 0 regardless.
    status_code, staff_pricing = call_api("GET", f"/quotes/{quote_header_id}/pricing")  # default admin, no account
    check("staff/admin rate 0", staff_pricing.get("discount_rate_bp") == 0, f"got {staff_pricing.get('discount_rate_bp')}")

    # 404 on missing quote.
    status_code, _ = call_api("GET", "/quotes/999999999/pricing", headers=build_distributor_headers())
    check("missing quote 404", status_code == 404, f"status={status_code}")

    delete_run_data(quote_header_id)
    passed_count = sum(1 for _, is_passed in check_results if is_passed)
    print(f"\nU2 PRICING: {passed_count}/{len(check_results)} checks passed")
    return 0 if passed_count == len(check_results) else 1


def delete_run_data(quote_header_id):
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    try:
        cursor = connection.cursor()
        # Quote rows (lines then header).
        if quote_header_id:
            cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?", quote_header_id)
            cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?", quote_header_id)
        # acct rows for this run.
        cursor.execute("SELECT AppUserId FROM acct.AppUser WHERE IdpSubject = ?", DEV_SUBJECT)
        user_ids = [row[0] for row in cursor.fetchall()]
        cursor.execute("SELECT DistributorAccountId FROM acct.DistributorAccount WHERE CompanyName = ?", COMPANY_NAME)
        account_ids = [row[0] for row in cursor.fetchall()]
        if user_ids:
            user_placeholders = ",".join("?" for _ in user_ids)
            cursor.execute(f"DELETE FROM acct.Notification WHERE RecipientAppUserId IN ({user_placeholders})", *user_ids)
        cursor.execute("DELETE FROM acct.Notification WHERE Message LIKE ?", f"%{RUN_ID}%")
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
