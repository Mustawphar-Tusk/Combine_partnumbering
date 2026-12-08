"""CPQ SPA U1 exit audit - re-runnable, SELF-CLEANING.

Purpose:
  Verifies the U1 acceptance slice end-to-end against a running dev-mock API
  (default http://127.0.0.1:8080), then deletes every acct.* row it created so
  the database returns to its pre-run baseline.

  Acceptance (handoff ss18 subset / U1 design ss6):
    1. /me resolves identity + capabilities for admin and distributor.
    2. A pending distributor is denied configure/create_quote (server entitlement).
    3. Distributor submits an application with BOTH address sets; a duplicate
       submit (same idempotency key) collapses to ONE application.
    4. Admin lists the application and sees both address snapshots.
    5. Admin approves with loyalty15 -> account APPROVED, applicant notified,
       configure/create_quote unlocked.
    6. Account A cannot read account B's notification by id (API ownership).
    7. A second review of an approved application is rejected (409).

  The script uses a unique run tag so repeated runs never collide, and cleans up
  by run tag whether or not the checks pass.

Source / inputs:
  - HTTP calls to the API under <base>/api/v2 (/me, /distributor/applications,
    /admin/applications, /notifications) using dev-mock identity headers.
  - DB (PumpConfiguratorDB) acct.* tables, for cleanup and the residue check.

Outputs / side effects:
  The API calls create acct.* rows (AppUser, DistributorAccount, AccountMembership,
  AccountApplication, Address, LoyaltyAssignment, Notification); cleanup() then
  DELETES them by run tag. With --keep the cleanup is skipped (debugging only).
  Prints PASS/FAIL per check and a summary line.

Run:
  uv run python scripts/audit_cpq_u1.py [--base URL] [--keep]
  (API on 127.0.0.1:8080 in dev-mock mode; --base overrides the URL)

Exit code: 0 iff every check passes and cleanup leaves no residue; 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid

import pyodbc

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;"
    "Encrypt=yes;TrustServerCertificate=yes;"
)

# Unique tag per run so repeated runs never collide and cleanup can find its rows.
RUN_TAG = uuid.uuid4().hex[:10]
DISTRIBUTOR_A_SUBJECT = f"audit-distA-{RUN_TAG}"
DISTRIBUTOR_B_SUBJECT = f"audit-distB-{RUN_TAG}"
IDEMPOTENCY_KEY = f"audit-idem-{RUN_TAG}"
COMPANY_NAME = f"Audit Co {RUN_TAG}"


def build_distributor_headers(subject: str) -> dict[str, str]:
    """Dev-mock headers that make the API treat the caller as this distributor."""
    return {
        "X-Dev-Assume-Role": "distributor",
        "X-Dev-Subject": subject,
        "X-Dev-Email": f"{subject}@dev.local",
    }


class Client:
    """Minimal JSON client for the /api/v2 endpoints."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/") + "/api/v2"

    def call(self, method, path, *, headers=None, body=None):
        """Return (http_status, parsed_json_body); HTTP errors are returned, not raised."""
        url = self.base + path
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        for header_name, header_value in (headers or {}).items():
            request.add_header(header_name, header_value)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read().decode() or "null")
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode() or "null")


class Audit:
    """Collects (name, passed, detail) results and prints each as PASS/FAIL."""

    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name, condition, detail=""):
        self.results.append((name, bool(condition), str(detail)))
        print(("PASS" if condition else "FAIL"), name, "-", detail)

    @property
    def passed(self) -> int:
        return sum(1 for _, is_passed, _ in self.results if is_passed)

    @property
    def total(self) -> int:
        return len(self.results)


def run_checks(client: Client, audit: Audit) -> None:
    # 1. admin /me
    status, me_admin = client.call("GET", "/me")
    audit.check("admin /me 200", status == 200, f"status={status}")
    audit.check("admin is_admin", me_admin and me_admin["capabilities"]["is_admin"] is True)

    # 2. distributor /me before application
    status, me_distributor = client.call("GET", "/me", headers=build_distributor_headers(DISTRIBUTOR_A_SUBJECT))
    capabilities = (me_distributor or {}).get("capabilities", {})
    audit.check("distA /me 200", status == 200, f"status={status}")
    audit.check("distA is_distributor", capabilities.get("is_distributor") is True)
    audit.check("distA denied configure pre-approval", capabilities.get("configure") is False)
    audit.check("distA denied create_quote pre-approval", capabilities.get("create_quote") is False)
    audit.check("distA has no account yet", (me_distributor or {}).get("account") is None)

    # 3. submit + idempotent duplicate
    body = {
        "idempotency_key": IDEMPOTENCY_KEY,
        "company_name": COMPANY_NAME,
        "contact": {"first_name": "Ava", "last_name": "Contact", "address1": "1 Main St",
                    "city": "Houston", "state": "TX", "postal_code": "77001",
                    "country": "USA", "phone": "713-555-0100"},
        "ship_to": {"first_name": "Sam", "last_name": "Ship", "address1": "99 Dock Rd",
                    "city": "Houston", "state": "TX", "postal_code": "77002",
                    "country": "USA", "phone": "713-555-0199"},
    }
    status, submission = client.call("POST", "/distributor/applications", headers=build_distributor_headers(DISTRIBUTOR_A_SUBJECT), body=body)
    audit.check("submit 201", status == 201, f"status={status} body={submission}")
    application_id = (submission or {}).get("application_id")
    audit.check("submit not duplicate", submission and submission.get("was_duplicate") is False)
    status, duplicate_submission = client.call("POST", "/distributor/applications", headers=build_distributor_headers(DISTRIBUTOR_A_SUBJECT), body=body)
    audit.check("duplicate -> same application id", duplicate_submission and duplicate_submission.get("application_id") == application_id)
    audit.check("duplicate flagged", duplicate_submission and duplicate_submission.get("was_duplicate") is True)

    # 4. admin queue + detail
    status, application_list = client.call("GET", "/admin/applications?status=PENDING_APPROVAL")
    application_ids = [entry["ApplicationId"] for entry in (application_list or {}).get("applications", [])]
    audit.check("admin sees application", application_id in application_ids)
    status, application_detail = client.call("GET", f"/admin/applications/{application_id}")
    kinds = {entry["Kind"] for entry in (application_detail or {}).get("addresses", [])}
    audit.check("detail has both addresses", kinds == {"CONTACT", "SHIP_TO"}, str(kinds))

    # 5. approve loyalty15 -> unlock + notify
    status, review_response = client.call("POST", f"/admin/applications/{application_id}/review",
                     body={"outcome": "APPROVED", "reason": "audit", "loyalty_tier_code": "loyalty15"})
    audit.check("approve 200", status == 200, f"status={status}")
    audit.check("approved tier loyalty15", review_response and review_response.get("loyalty_tier_code") == "loyalty15")
    status, me_distributor_after_review = client.call("GET", "/me", headers=build_distributor_headers(DISTRIBUTOR_A_SUBJECT))
    capabilities_after_review = (me_distributor_after_review or {}).get("capabilities", {})
    audit.check("account APPROVED after review", (me_distributor_after_review.get("account") or {}).get("Status") == "APPROVED")
    audit.check("configure unlocked after approval", capabilities_after_review.get("configure") is True)
    audit.check("create_quote unlocked after approval", capabilities_after_review.get("create_quote") is True)
    status, notifications = client.call("GET", "/notifications", headers=build_distributor_headers(DISTRIBUTOR_A_SUBJECT))
    notification_list = (notifications or {}).get("notifications", [])
    audit.check("applicant notified of approval",
            any("approved" in (notification.get("EventType") or "") for notification in notification_list))

    # 6. ownership: B cannot read A's notification
    notification_id = notification_list[0]["NotificationId"] if notification_list else None
    client.call("GET", "/me", headers=build_distributor_headers(DISTRIBUTOR_B_SUBJECT))  # materialize B
    status_for_b, _ = client.call("POST", f"/notifications/{notification_id}/read", headers=build_distributor_headers(DISTRIBUTOR_B_SUBJECT))
    audit.check("B cannot read A notification (404)", status_for_b == 404, f"status={status_for_b}")

    # 7. re-review blocked
    status, _ = client.call("POST", f"/admin/applications/{application_id}/review",
                   body={"outcome": "APPROVED", "loyalty_tier_code": "loyalty30"})
    audit.check("re-approve blocked (409)", status == 409, f"status={status}")


def cleanup() -> int:
    """Delete everything created by this run (by run tag). Returns residue count."""
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    try:
        cursor = connection.cursor()
        # Resolve the two app users + their account(s) by the run-tagged subjects.
        cursor.execute(
            "SELECT AppUserId FROM acct.AppUser WHERE IdpSubject IN (?, ?)",
            DISTRIBUTOR_A_SUBJECT, DISTRIBUTOR_B_SUBJECT,
        )
        user_ids = [row[0] for row in cursor.fetchall()]
        account_ids = []
        if user_ids:
            placeholders = ",".join("?" for _ in user_ids)
            cursor.execute(
                f"SELECT DISTINCT DistributorAccountId FROM acct.AccountMembership "
                f"WHERE AppUserId IN ({placeholders})",
                *user_ids,
            )
            account_ids = [row[0] for row in cursor.fetchall()]

        # Delete children first (FK order), scoped by run tag / resolved ids.
        # Notifications: by recipient user OR the run-tagged company message.
        if user_ids:
            user_placeholders = ",".join("?" for _ in user_ids)
            cursor.execute(f"DELETE FROM acct.Notification WHERE RecipientAppUserId IN ({user_placeholders})", *user_ids)
        cursor.execute("DELETE FROM acct.Notification WHERE Message LIKE ?", f"%{RUN_TAG}%")

        if account_ids:
            account_placeholders = ",".join("?" for _ in account_ids)
            cursor.execute(
                f"DELETE FROM acct.Address WHERE ApplicationId IN "
                f"(SELECT ApplicationId FROM acct.AccountApplication WHERE DistributorAccountId IN ({account_placeholders}))",
                *account_ids,
            )
            cursor.execute(f"DELETE FROM acct.LoyaltyAssignment WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
            cursor.execute(f"DELETE FROM acct.AccountApplication WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
            cursor.execute(f"DELETE FROM acct.AccountMembership WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)
            cursor.execute(f"DELETE FROM acct.DistributorAccount WHERE DistributorAccountId IN ({account_placeholders})", *account_ids)

        if user_ids:
            user_placeholders = ",".join("?" for _ in user_ids)
            cursor.execute(f"DELETE FROM acct.AppUser WHERE AppUserId IN ({user_placeholders})", *user_ids)

        # Residue check
        residue = cursor.execute(
            "SELECT "
            "(SELECT COUNT(*) FROM acct.AppUser WHERE IdpSubject IN (?,?)) + "
            "(SELECT COUNT(*) FROM acct.DistributorAccount WHERE CompanyName = ?) + "
            "(SELECT COUNT(*) FROM acct.Notification WHERE Message LIKE ?)",
            DISTRIBUTOR_A_SUBJECT, DISTRIBUTOR_B_SUBJECT, COMPANY_NAME, f"%{RUN_TAG}%",
        ).fetchval()
        return int(residue)
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8080")
    parser.add_argument("--keep", action="store_true", help="skip cleanup (debug)")
    arguments = parser.parse_args()

    client = Client(arguments.base)
    audit = Audit()

    # Wait briefly for server readiness.
    for _ in range(10):
        status, _ = client.call("GET", "/me")
        if status == 200:
            break
        time.sleep(1)

    print(f"=== CPQ U1 AUDIT (run {RUN_TAG}) ===")
    try:
        run_checks(client, audit)
    finally:
        if not arguments.keep:
            residue = cleanup()
            audit.check("self-clean: no residue", residue == 0, f"residue={residue}")
        else:
            print("(--keep) cleanup skipped")

    print(f"\nCPQ U1 AUDIT: {audit.passed}/{audit.total} checks passed")
    return 0 if audit.passed == audit.total else 1


if __name__ == "__main__":
    sys.exit(main())
