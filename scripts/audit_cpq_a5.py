"""Purpose: Audit CPQ Adjustment A5: the engineering completion gate, the reviewed-revision return to
the distributor, Request Further Review, and the C/F gate on Dean cases. Self-cleaning.
Source / inputs: the live v2 API (/api/v2 quotes and review cases, default http://127.0.0.1:8080,
override with --base) using X-Dev-* dev identities and the seeded dev engineers from sql/28
(IND/DEAN, TEL/FYBROC); SQL Server PumpConfiguratorDB (acct.*, quote.*) for cleanup.
Outputs / side effects: creates quotes, review cases, notifications and a dev distributor account
through the API, then deletes them directly in PumpConfiguratorDB. Prints one line per check and
"CPQ A5 AUDIT: N/M checks passed".
Run: (API on 127.0.0.1:8080) uv run python scripts/audit_cpq_a5.py [--base URL]
Exit code: 0 iff every check passes, otherwise 1.

Self-cleaning. Uses the seeded dev engineers (sql/28): IND/DEAN, TEL/FYBROC.

  1. Submit a Fybroc quote (priced 'found' line) for review; TEL engineer claims.
  2. Completion GATE: complete with NO lead time -> 409 (lead time required).
  3. Complete with lead time -> 200 (the found line needs no resolved price).
  4. Distributor views the reviewed revision (owner-scoped); non-owner -> 404.
  5. Request Further Review -> case back to CHANGES_REQUESTED, revision bumped,
     engineering re-notified; non-owner cannot.
  6. C/F gate: a Dean (partial) case cannot be completed until the C/F line has a
     resolved price (even with lead time).
"""
import json, sys, urllib.error, urllib.request, uuid
import pyodbc

base_url_argument = "http://127.0.0.1:8080"
for i, argument in enumerate(sys.argv):
    if argument == "--base" and i + 1 < len(sys.argv):
        base_url_argument = sys.argv[i + 1]
API_BASE_URL = base_url_argument.rstrip("/") + "/api/v2"
CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
RUN_ID = uuid.uuid4().hex[:10]
DISTRIBUTOR_SUBJECT = f"a5-dist-{RUN_ID}"
IDEMPOTENCY_KEY = f"a5-idem-{RUN_ID}"
COMPANY_NAME = f"A5 Co {RUN_ID}"
ENGINEER_IND_SUBJECT, ENGINEER_TEL_SUBJECT = "dev-engineering-ind", "dev-engineering-tel"


def build_distributor_headers(subject=DISTRIBUTOR_SUBJECT):
    return {"X-Dev-Assume-Role": "distributor", "X-Dev-Subject": subject, "X-Dev-Email": subject + "@dev.local"}


def build_engineer_headers(subject):
    return {"X-Dev-Assume-Role": "engineering", "X-Dev-Subject": subject, "X-Dev-Email": subject + "@dev.local"}


def call_api(method, path, *, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(API_BASE_URL + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    for header_name, header_value in (headers or {}).items():
        request.add_header(header_name, header_value)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode()
            return response.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as error:
        raw = error.read().decode()
        return error.code, (json.loads(raw) if raw.strip() else None)


results = []
def check(name, condition, detail=""):
    results.append((name, bool(condition)))
    print(("PASS" if condition else "FAIL"), name, "-", detail)


def read_standard_selections(family, series):
    _, response = call_api("POST", f"/families/{family}/configurations/resolve-state",
                body={"series": series, "selections": {}})
    return response.get("selections", {})


def make_case(family, series, site, engineer_subject):
    _, quote = call_api("POST", f"/families/{family}/quotes", headers=build_distributor_headers(),
                body={"site_code": site, "customer_name": COMPANY_NAME, "created_by": DISTRIBUTOR_SUBJECT})
    quote_id = quote["quote_header_id"]
    selections = read_standard_selections(family, series)
    call_api("POST", f"/families/{family}/quotes/{quote_id}/lines", headers=build_distributor_headers(),
         body={"series": series, "selections": {"SERIES": series, **selections}, "quantity": 1, "requested_by": DISTRIBUTOR_SUBJECT})
    _, case = call_api("POST", f"/quotes/{quote_id}/submit-for-review", headers=build_distributor_headers())
    case_id = case["review_case_id"]
    call_api("POST", f"/engineering/cases/{case_id}/claim", headers=build_engineer_headers(engineer_subject))
    return quote_id, case_id


def main():
    # Approve the distributor so it can create quotes.
    call_api("GET", "/me", headers=build_distributor_headers())
    _, application = call_api("POST", "/distributor/applications", headers=build_distributor_headers(),
                  body={"idempotency_key": IDEMPOTENCY_KEY, "company_name": COMPANY_NAME,
                        "contact": {"address1": "1", "city": "X", "postal_code": "1", "country": "USA"},
                        "ship_to": {"address1": "1", "city": "X", "postal_code": "1", "country": "USA"}})
    call_api("POST", f"/admin/applications/{application['application_id']}/review",
         body={"outcome": "APPROVED", "loyalty_tier_code": "standard"})

    # Fybroc found-line case, claimed by TEL.
    fybroc_quote_id, fybroc_case_id = make_case("FYBROC", "1500", "TEL", ENGINEER_TEL_SUBJECT)

    # 2. Gate: complete without lead time -> 409.
    st_nolt, _ = call_api("POST", f"/engineering/cases/{fybroc_case_id}/complete", headers=build_engineer_headers(ENGINEER_TEL_SUBJECT), body={})
    check("complete without lead time -> 409", st_nolt == 409, f"status={st_nolt}")

    # 3. Complete with lead time -> 200.
    st_c, completion = call_api("POST", f"/engineering/cases/{fybroc_case_id}/complete", headers=build_engineer_headers(ENGINEER_TEL_SUBJECT),
                      body={"lead_time_days": 14})
    check("complete with lead time -> 200", st_c == 200 and completion.get("status") == "COMPLETED",
       f"status={st_c}")

    # 4. Distributor views the reviewed revision; non-owner 404.
    st_v, view = call_api("GET", f"/distributor/review-cases/{fybroc_case_id}", headers=build_distributor_headers())
    check("owner views reviewed revision", st_v == 200 and view["case"]["Status"] == "COMPLETED",
       f"status={st_v}")
    check("reviewed revision shows lead time", view and view["case"].get("LeadTimeDays") == 14,
       f"lt={view['case'].get('LeadTimeDays') if view else '?'}")
    st_no, _ = call_api("GET", f"/distributor/review-cases/{fybroc_case_id}", headers=build_distributor_headers("a5-other-" + RUN_ID))
    check("non-owner cannot view case -> 404", st_no == 404, f"status={st_no}")

    # 5. Request Further Review -> back to CHANGES_REQUESTED, rev bumped.
    st_fr, further_review = call_api("POST", f"/distributor/review-cases/{fybroc_case_id}/request-further-review",
                     headers=build_distributor_headers(), body={"notes": "please add witnessed test"})
    check("request further review -> 200", st_fr == 200, f"status={st_fr}")
    check("status back to CHANGES_REQUESTED", further_review and further_review.get("status") == "CHANGES_REQUESTED", str(further_review))
    check("revision bumped to 2", further_review and further_review.get("revision_no") == 2, f"rev={further_review.get('revision_no')}")
    st_nono, _ = call_api("POST", f"/distributor/review-cases/{fybroc_case_id}/request-further-review",
                      headers=build_distributor_headers("a5-other-" + RUN_ID), body={"notes": "x"})
    check("non-owner cannot request further review -> 404", st_nono == 404, f"status={st_nono}")

    # 6. C/F gate: Dean partial case can't complete until C/F line resolved.
    dean_quote_id, dean_case_id = make_case("DEAN", "RA3146", "IND", ENGINEER_IND_SUBJECT)
    st_cf, _ = call_api("POST", f"/engineering/cases/{dean_case_id}/complete", headers=build_engineer_headers(ENGINEER_IND_SUBJECT),
                    body={"lead_time_days": 30})
    check("complete with unresolved C/F line -> 409", st_cf == 409, f"status={st_cf}")
    # Resolve the C/F line, then completion succeeds.
    _, case_detail = call_api("GET", f"/engineering/cases/{dean_case_id}", headers=build_engineer_headers(ENGINEER_IND_SUBJECT))
    lines = case_detail.get("lines", [])
    for line in lines:
        if (line.get("PricingStatus") or "") != "found":
            call_api("POST", f"/engineering/cases/{dean_case_id}/lines/{line['ReviewCaseLineId']}/resolve",
                 headers=build_engineer_headers(ENGINEER_IND_SUBJECT), body={"resolved_unit_price": 5000.0, "custom_spec": "resolved"})
    st_ok, _ = call_api("POST", f"/engineering/cases/{dean_case_id}/complete", headers=build_engineer_headers(ENGINEER_IND_SUBJECT),
                    body={"lead_time_days": 30})
    check("complete after resolving C/F -> 200", st_ok == 200, f"status={st_ok}")

    cleanup([fybroc_quote_id, dean_quote_id])
    passed_count = sum(1 for _, is_passed in results if is_passed)
    print(f"\nCPQ A5 AUDIT: {passed_count}/{len(results)} checks passed")
    return 0 if passed_count == len(results) else 1


def cleanup(quote_ids):
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    try:
        cursor = connection.cursor()
        for quote_id in quote_ids:
            if quote_id is None:
                continue
            case_ids = [row[0] for row in cursor.execute("SELECT ReviewCaseId FROM acct.ReviewCase WHERE QuoteHeaderId = ?", quote_id).fetchall()]
            for case_id in case_ids:
                cursor.execute("DELETE FROM acct.ReviewEvent WHERE ReviewCaseId = ?", case_id)
                cursor.execute("DELETE FROM acct.ReviewCaseLine WHERE ReviewCaseId = ?", case_id)
                cursor.execute("DELETE FROM acct.ReviewCase WHERE ReviewCaseId = ?", case_id)
            cursor.execute("DELETE FROM quote.QuoteLineCustomization WHERE QuoteLineId IN (SELECT QuoteLineId FROM quote.QuoteLine WHERE QuoteHeaderId = ?)", quote_id)
            cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?", quote_id)
            cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?", quote_id)
        # acct rows for the run distributor + notifications.
        user_ids = [row[0] for row in cursor.execute("SELECT AppUserId FROM acct.AppUser WHERE IdpSubject LIKE ?", f"a5-%{RUN_ID}%").fetchall()]
        cursor.execute("SELECT AppUserId FROM acct.AppUser WHERE IdpSubject = ?", DISTRIBUTOR_SUBJECT)
        user_ids += [row[0] for row in cursor.fetchall()]
        account_ids = [row[0] for row in cursor.execute("SELECT DistributorAccountId FROM acct.DistributorAccount WHERE CompanyName = ?", COMPANY_NAME).fetchall()]
        if user_ids:
            user_placeholders = ",".join("?" for _ in user_ids)
            cursor.execute(f"DELETE FROM acct.Notification WHERE RecipientAppUserId IN ({user_placeholders})", *user_ids)
        cursor.execute("DELETE FROM acct.Notification WHERE ResourceType='review_case' AND ResourceId NOT IN (SELECT CAST(ReviewCaseId AS VARCHAR(64)) FROM acct.ReviewCase)")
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
