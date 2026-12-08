"""Audit CPQ Adjustment A2: per-grouping customization requests (self-cleaning).

Purpose: prove that a draft quote line can hold several customization requests
(more than one per grouping), and that they can be listed, edited and removed.

Source / inputs: a running dev-mock API (default http://127.0.0.1:8080, override
with `--base URL`), used under /api/v2. Checks performed:
  1. Add multiple customization requests to a draft line (>1 per grouping allowed).
  2. List by line and by quote returns them.
  3. Edit a request; remove a request (count drops); draft-only.
  4. Each request retains grouping/field/current value/requested change/notes.

Outputs / side effects: creates a quote, a line and customizations through the
API, then deletes them directly from quote.QuoteLineCustomization,
quote.QuoteLine and quote.QuoteHeader in PumpConfiguratorDB (only the rows it
created). Prints PASS/FAIL per check and a summary.

Run: API on 127.0.0.1:8080, then
    uv run python scripts/audit_cpq_a2.py [--base URL]

Exit code: 0 iff every check passes, otherwise 1.
"""
import json, sys, urllib.error, urllib.request, uuid
import pyodbc

# Base URL of the API; `--base URL` on the command line overrides the default.
_base = "http://127.0.0.1:8080"
for i, argument in enumerate(sys.argv):
    if argument == "--base" and i + 1 < len(sys.argv):
        _base = sys.argv[i + 1]
BASE = _base.rstrip("/") + "/api/v2"
CONN = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;"
        "DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
# Unique suffix so concurrent/repeated runs do not collide on customer name.
RUN = uuid.uuid4().hex[:10]
COMPANY = f"A2 Co {RUN}"
FAMILY, SERIES = "FYBROC", "1500"


def call(method, path, *, body=None):
    """Send a JSON request to the API; return (http_status, parsed_json_or_None)."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read().decode()
            return response.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as error:
        raw = error.read().decode()
        return error.code, (json.loads(raw) if raw.strip() else None)


results = []
def check(name, condition, detail=""):
    """Record and print one PASS/FAIL check result."""
    results.append((name, bool(condition)))
    print(("PASS" if condition else "FAIL"), name, "-", detail)


def main():
    _, state = call("POST", f"/families/{FAMILY}/configurations/resolve-state",
                    body={"series": SERIES, "selections": {}})
    selections = state.get("selections", {})
    _, quote = call("POST", f"/families/{FAMILY}/quotes",
                    body={"site_code": "TEL", "customer_name": COMPANY, "created_by": RUN})
    quote_id = quote.get("quote_header_id")
    _, line = call("POST", f"/families/{FAMILY}/quotes/{quote_id}/lines",
                   body={"series": SERIES, "selections": {"SERIES": SERIES, **selections},
                         "quantity": 1, "requested_by": RUN})
    line_id = line.get("quote_line_id")
    check("draft line created", line_id is not None, f"line={line_id}")

    customizations_path = f"/families/{FAMILY}/quotes/{quote_id}/lines/{line_id}/customizations"
    # Two requests in the SAME grouping (WET_END) + one in MOTOR.
    status_1, customization_1 = call("POST", customizations_path, body={"grouping": "WET_END", "field_code": "CASING_MATERIAL",
                   "current_value": "VR-1", "requested_change": "Hastelloy C casing", "notes": "spec 44-2"})
    status_2, customization_2 = call("POST", customizations_path, body={"grouping": "WET_END", "field_code": "IMPELLER_MATERIAL",
                   "current_value": "VR-1", "requested_change": "Titanium impeller"})
    status_3, customization_3 = call("POST", customizations_path, body={"grouping": "MOTOR", "requested_change": "575V premium efficiency"})
    check("add req 1 (201)", status_1 == 201, f"status={status_1}")
    check("add req 2 same grouping (201)", status_2 == 201, f"status={status_2}")
    check("add req 3 other grouping (201)", status_3 == 201, f"status={status_3}")
    check("req retains grouping/field/current/change/notes",
          customization_1 and customization_1.get("grouping") == "WET_END" and customization_1.get("field_code") == "CASING_MATERIAL"
          and customization_1.get("current_value") == "VR-1" and "Hastelloy" in (customization_1.get("requested_change") or "")
          and customization_1.get("notes") == "spec 44-2", str(customization_1))

    # List by line: 3.
    _, by_line = call("GET", customizations_path)
    check("list by line == 3 (multiple per grouping)", by_line and len(by_line["customizations"]) == 3,
          f"n={len(by_line['customizations']) if by_line else '?'}")
    wet_end_customizations = [customization for customization in by_line["customizations"] if customization["grouping"] == "WET_END"]
    check("two requests in WET_END grouping", len(wet_end_customizations) == 2, f"n={len(wet_end_customizations)}")

    # List by quote.
    _, by_quote = call("GET", f"/families/{FAMILY}/quotes/{quote_id}/customizations")
    check("list by quote == 3", by_quote and len(by_quote["customizations"]) == 3,
          f"n={len(by_quote['customizations']) if by_quote else '?'}")

    # Edit req 2.
    customization_id_2 = customization_2["customization_id"]
    edit_status, edited_customization = call("PUT", f"/families/{FAMILY}/quotes/{quote_id}/customizations/{customization_id_2}",
                    body={"grouping": "WET_END", "field_code": "IMPELLER_MATERIAL",
                          "current_value": "VR-1", "requested_change": "Titanium impeller (balanced)"})
    check("edit req 2 (200)", edit_status == 200 and "balanced" in (edited_customization.get("requested_change") or ""),
          f"status={edit_status}")

    # Remove req 3 -> 2 remain.
    customization_id_3 = customization_3["customization_id"]
    remove_status, removed_customization = call("DELETE", f"/families/{FAMILY}/quotes/{quote_id}/customizations/{customization_id_3}")
    check("remove req 3 (200)", remove_status == 200, f"status={remove_status}")
    _, after_removal = call("GET", customizations_path)
    check("2 remain after remove", after_removal and len(after_removal["customizations"]) == 2,
          f"n={len(after_removal['customizations']) if after_removal else '?'}")

    cleanup([quote_id], [line_id])
    passed_count = sum(1 for _, is_passed in results if is_passed)
    print(f"\nCPQ A2 AUDIT: {passed_count}/{len(results)} checks passed")
    return 0 if passed_count == len(results) else 1


def cleanup(quote_ids, line_ids):
    """Delete the customizations, lines and quotes this audit created."""
    connection = pyodbc.connect(CONN, autocommit=True)
    try:
        cursor = connection.cursor()
        for line_id in line_ids:
            if line_id is not None:
                cursor.execute("DELETE FROM quote.QuoteLineCustomization WHERE QuoteLineId = ?", line_id)
        for quote_id in quote_ids:
            if quote_id is None:
                continue
            cursor.execute("DELETE FROM quote.QuoteLineCustomization WHERE QuoteLineId IN "
                           "(SELECT QuoteLineId FROM quote.QuoteLine WHERE QuoteHeaderId = ?)", quote_id)
            cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?", quote_id)
            cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?", quote_id)
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
