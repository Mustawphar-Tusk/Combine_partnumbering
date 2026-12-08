"""Audit the CPQ SPA U3 engineering review queue and Dean/Fybroc brand-site isolation.

Purpose: re-runnable, self-cleaning exit audit (handoff section 4). It checks:
  1. A DEAN quote submitted for review lands in the IND/DEAN queue.
  2. A FYBROC quote submitted for review lands in the TEL/FYBROC queue.
  3. Brand is derived server-side from the persisted quote lines (not a client
     param): the case brand/site matches the ordered brand.
  4. ISOLATION: the IND/DEAN engineer canNOT read/claim the Fybroc case by id
     (404), and the TEL/FYBROC engineer canNOT read the Dean case (404).
  5. Flow: the right engineer claims -> resolves a line -> completes with a lead
     time; the submitting distributor is notified (review_completed).
  6. Admin oversight lists cases across BOTH sites.

Source / inputs: the /api/v2 endpoints of a running dev-mock API (default
http://127.0.0.1:8080, override with --base URL), called with X-Dev-* headers
for the seeded dev engineer subjects (sql/28). The database
(PumpConfiguratorDB on localhost, trusted connection) is used only for cleanup.

Outputs / side effects: creates a distributor application, quotes and review
cases through the API, then deletes every row it created (acct.ReviewEvent,
acct.ReviewCaseLine, acct.ReviewCase, quote.QuoteLine, quote.QuoteHeader,
acct.Notification, acct.Address, acct.LoyaltyAssignment, acct.AccountApplication,
acct.AccountMembership, acct.DistributorAccount, acct.AppUser). Prints one
PASS/FAIL line per check and a "CPQ U3 AUDIT: n/m checks passed" summary.

Run (API on 127.0.0.1:8080):
    uv run python scripts/audit_cpq_u3.py [--base URL]

Exit code: 0 iff every check passes, otherwise 1.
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

CONN = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
    "Encrypt=yes;TrustServerCertificate=yes;"
)
RUN = uuid.uuid4().hex[:10]
DIST = f"u3-dist-{RUN}"
IDEM = f"u3-idem-{RUN}"
COMPANY = f"U3 Co {RUN}"

# Seeded dev engineer subjects (sql/28): IND/DEAN and TEL/FYBROC.
ENG_IND = "dev-engineering-ind"
ENG_TEL = "dev-engineering-tel"


def build_distributor_headers():
    return {"X-Dev-Assume-Role": "distributor", "X-Dev-Subject": DIST,
            "X-Dev-Email": DIST + "@dev.local"}


def build_engineer_headers(subject):
    return {"X-Dev-Assume-Role": "engineering", "X-Dev-Subject": subject,
            "X-Dev-Email": subject + "@dev.local"}


def parse_json_or_raw(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return {"_raw": raw}


def call_api(method, path, *, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    for header_name, header_value in (headers or {}).items():
        request.add_header(header_name, header_value)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, parse_json_or_raw(response.read().decode())
    except urllib.error.HTTPError as error:
        return error.code, parse_json_or_raw(error.read().decode())


results = []
def check(name, condition, detail=""):
    results.append((name, bool(condition)))
    print(("PASS" if condition else "FAIL"), name, "-", detail)


def read_standard_selections(family, series):
    _, response = call_api("POST", f"/families/{family}/configurations/resolve-state",
                body={"series": series, "selections": {}})
    return response.get("selections", {})


def create_quote_with_line(family, series, site):
    _, quote = call_api("POST", f"/families/{family}/quotes", headers=build_distributor_headers(),
                body={"site_code": site, "customer_name": COMPANY, "created_by": DIST})
    quote_id = quote.get("quote_header_id")
    selections = read_standard_selections(family, series)
    call_api("POST", f"/families/{family}/quotes/{quote_id}/lines", headers=build_distributor_headers(),
         body={"series": series, "selections": {"SERIES": series, **selections},
               "quantity": 1, "requested_by": DIST})
    return quote_id


def main():
    created_quote_ids = []

    # Approve the distributor so it can create quotes (configure/create_quote).
    call_api("GET", "/me", headers=build_distributor_headers())
    _, application = call_api("POST", "/distributor/applications", headers=build_distributor_headers(),
                  body={"idempotency_key": IDEM, "company_name": COMPANY,
                        "contact": {"address1": "1 A St", "city": "X", "postal_code": "1", "country": "USA"},
                        "ship_to": {"address1": "1 A St", "city": "X", "postal_code": "1", "country": "USA"}})
    app_id = application.get("application_id")
    call_api("POST", f"/admin/applications/{app_id}/review",
         body={"outcome": "APPROVED", "loyalty_tier_code": "standard"})

    # DEAN quote + FYBROC quote.
    dean_q = create_quote_with_line("DEAN", "RA3146", "IND")
    fyb_q = create_quote_with_line("FYBROC", "1500", "TEL")
    created_quote_ids += [dean_q, fyb_q]
    check("dean quote created", dean_q is not None, f"qid={dean_q}")
    check("fybroc quote created", fyb_q is not None, f"qid={fyb_q}")

    # Submit both for review.
    status, dean_case = call_api("POST", f"/quotes/{dean_q}/submit-for-review", headers=build_distributor_headers())
    check("dean submit 201", status == 201, f"status={status}")
    check("dean routed to IND/DEAN",
       dean_case.get("brand") == "DEAN" and dean_case.get("responsible_site_code") == "IND",
       f"brand={dean_case.get('brand')} site={dean_case.get('responsible_site_code')}")
    dean_case_id = dean_case.get("review_case_id")

    status, fybroc_case = call_api("POST", f"/quotes/{fyb_q}/submit-for-review", headers=build_distributor_headers())
    check("fybroc submit 201", status == 201, f"status={status}")
    check("fybroc routed to TEL/FYBROC",
       fybroc_case.get("brand") == "FYBROC" and fybroc_case.get("responsible_site_code") == "TEL",
       f"brand={fybroc_case.get('brand')} site={fybroc_case.get('responsible_site_code')}")
    fyb_case_id = fybroc_case.get("review_case_id")

    # Each engineer sees only their own queue.
    status, ind_list = call_api("GET", "/engineering/cases", headers=build_engineer_headers(ENG_IND))
    ind_ids = [case["ReviewCaseId"] for case in ind_list.get("cases", [])]
    check("IND engineer sees dean case", dean_case_id in ind_ids)
    check("IND engineer does NOT see fybroc case", fyb_case_id not in ind_ids)
    check("IND authorized sites = [IND]", ind_list.get("authorized_sites") == ["IND"],
       str(ind_list.get("authorized_sites")))

    status, tel_list = call_api("GET", "/engineering/cases", headers=build_engineer_headers(ENG_TEL))
    tel_ids = [case["ReviewCaseId"] for case in tel_list.get("cases", [])]
    check("TEL engineer sees fybroc case", fyb_case_id in tel_ids)
    check("TEL engineer does NOT see dean case", dean_case_id not in tel_ids)

    # ISOLATION by direct id: cross-team reads -> 404.
    status, _ = call_api("GET", f"/engineering/cases/{fyb_case_id}", headers=build_engineer_headers(ENG_IND))
    check("IND engineer GET fybroc case -> 404", status == 404, f"status={status}")
    status, _ = call_api("GET", f"/engineering/cases/{dean_case_id}", headers=build_engineer_headers(ENG_TEL))
    check("TEL engineer GET dean case -> 404", status == 404, f"status={status}")

    # ISOLATION on claim: IND cannot claim fybroc case.
    status, _ = call_api("POST", f"/engineering/cases/{fyb_case_id}/claim", headers=build_engineer_headers(ENG_IND))
    check("IND engineer claim fybroc -> 404", status == 404, f"status={status}")

    # Flow: TEL engineer claims the fybroc case, resolves a line, completes.
    status, _ = call_api("POST", f"/engineering/cases/{fyb_case_id}/claim", headers=build_engineer_headers(ENG_TEL))
    check("TEL claim fybroc 200", status == 200, f"status={status}")
    status, detail = call_api("GET", f"/engineering/cases/{fyb_case_id}", headers=build_engineer_headers(ENG_TEL))
    lines = detail.get("lines", [])
    check("fybroc case has line(s)", len(lines) >= 1, f"n={len(lines)}")
    if lines:
        line_id = lines[0]["ReviewCaseLineId"]
        status, _ = call_api("POST", f"/engineering/cases/{fyb_case_id}/lines/{line_id}/resolve",
                     headers=build_engineer_headers(ENG_TEL),
                     body={"resolved_unit_price": 1234.56, "custom_spec": "audit spec",
                           "engineer_note": "ok"})
        check("TEL resolve line 200", status == 200, f"status={status}")
    status, completion = call_api("POST", f"/engineering/cases/{fyb_case_id}/complete",
                    headers=build_engineer_headers(ENG_TEL), body={"lead_time_days": 21, "notes": "done"})
    check("TEL complete 200 + lead time", status == 200 and completion.get("lead_time_days") == 21,
       f"status={status} lt={completion.get('lead_time_days')}")

    # Distributor notified of completion.
    status, notifications_payload = call_api("GET", "/notifications", headers=build_distributor_headers())
    event_types = [notification.get("EventType") for notification in notifications_payload.get("notifications", [])]
    check("distributor notified review_completed", "review_completed" in event_types, str(event_types))

    # Admin oversight sees both.
    status, admin_list = call_api("GET", "/admin/engineering/cases")
    admin_case_ids = [case["ReviewCaseId"] for case in admin_list.get("cases", [])]
    check("admin oversight sees both cases", dean_case_id in admin_case_ids and fyb_case_id in admin_case_ids)

    delete_created_rows(created_quote_ids)
    passed_count = sum(1 for _, is_passed in results if is_passed)
    print(f"\nCPQ U3 AUDIT: {passed_count}/{len(results)} checks passed")
    return 0 if passed_count == len(results) else 1


def delete_created_rows(quote_ids):
    connection = pyodbc.connect(CONN, autocommit=True)
    try:
        cursor = connection.cursor()
        # Review cases for these quotes (events, lines, case).
        for quote_id in quote_ids:
            if quote_id is None:
                continue
            case_ids = [row[0] for row in cursor.execute(
                "SELECT ReviewCaseId FROM acct.ReviewCase WHERE QuoteHeaderId = ?", quote_id).fetchall()]
            for case_id in case_ids:
                cursor.execute("DELETE FROM acct.ReviewEvent WHERE ReviewCaseId = ?", case_id)
                cursor.execute("DELETE FROM acct.ReviewCaseLine WHERE ReviewCaseId = ?", case_id)
                cursor.execute("DELETE FROM acct.ReviewCase WHERE ReviewCaseId = ?", case_id)
            cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?", quote_id)
            cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?", quote_id)
        # Notifications + acct rows for the run's distributor.
        cursor.execute("SELECT AppUserId FROM acct.AppUser WHERE IdpSubject = ?", DIST)
        app_user_ids = [row[0] for row in cursor.fetchall()]
        cursor.execute("SELECT DistributorAccountId FROM acct.DistributorAccount WHERE CompanyName = ?", COMPANY)
        account_ids = [row[0] for row in cursor.fetchall()]
        if app_user_ids:
            user_placeholders = ",".join("?" for _ in app_user_ids)
            cursor.execute(f"DELETE FROM acct.Notification WHERE RecipientAppUserId IN ({user_placeholders})", *app_user_ids)
        # Role-scoped engineering notifications created for the run's cases.
        cursor.execute("DELETE FROM acct.Notification WHERE EventType IN "
                    "('review_submitted','review_completed','review_changes_requested') "
                    "AND ResourceType = 'review_case' AND ResourceId NOT IN "
                    "(SELECT CAST(ReviewCaseId AS VARCHAR(64)) FROM acct.ReviewCase)")
        if account_ids:
            account_placeholders = ",".join("?" for _ in account_ids)
            cursor.execute(f"DELETE FROM acct.Address WHERE ApplicationId IN (SELECT ApplicationId FROM acct.AccountApplication WHERE DistributorAccountId IN ({account_placeholders}))", *account_ids)
            cursor.execute(f"DELETE FROM acct.LoyaltyAssignment WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
            cursor.execute(f"DELETE FROM acct.AccountApplication WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
            cursor.execute(f"DELETE FROM acct.AccountMembership WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
            cursor.execute(f"DELETE FROM acct.DistributorAccount WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
        if app_user_ids:
            user_placeholders = ",".join("?" for _ in app_user_ids)
            cursor.execute(f"DELETE FROM acct.AppUser WHERE AppUserId IN ({user_placeholders})", *app_user_ids)
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
