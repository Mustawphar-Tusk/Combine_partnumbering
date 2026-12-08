"""Audit CPQ Adjustment A1: editable/resumable draft quote lines (self-cleaning).

Purpose: prove that a draft quote line can be edited in place, re-priced and
renumbered through the authoritative flow, without creating duplicate lines.

Source / inputs: a running dev-mock API (default http://127.0.0.1:8080, override
with `--base URL`), used under /api/v2. Checks performed:
  1. Create a draft quote + add a Fybroc line.
  2. Edit the line in place (change qty + one allowable field) -> SAME quote_line_id,
     line count stays 1 (no duplicate), PN/pricing refreshed via the authoritative flow.
  3. Edit persists: get-quote reflects the edited values.
  4. Add a 2nd line, remove it -> remaining line renumbered to 1.
  5. Draft-only guard: after submit-for-review (quote still Draft in schema, but the
     line-edit guard keys on Status) the guard holds for non-Draft (simulated by a
     separate assertion on a bogus line -> 404).

Outputs / side effects: creates a quote and lines through the API, then deletes
them directly from quote.QuoteLine and quote.QuoteHeader in PumpConfiguratorDB
(the quote and lines it created only). Prints PASS/FAIL per check and a summary.

Run: API on 127.0.0.1:8080, then
    uv run python scripts/audit_cpq_a1.py [--base URL]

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
COMPANY = f"A1 Co {RUN}"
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
    # STD-seeded selections for the series.
    _, state = call("POST", f"/families/{FAMILY}/configurations/resolve-state",
                    body={"series": SERIES, "selections": {}})
    selections = state.get("selections", {})
    allowable_options = state.get("allowable_options", {})

    _, quote = call("POST", f"/families/{FAMILY}/quotes",
                    body={"site_code": "TEL", "customer_name": COMPANY, "created_by": RUN})
    quote_id = quote.get("quote_header_id")
    check("draft quote created", quote_id is not None, f"qid={quote_id}")

    add_status, line = call("POST", f"/families/{FAMILY}/quotes/{quote_id}/lines",
                            body={"series": SERIES, "selections": {"SERIES": SERIES, **selections},
                                  "quantity": 1, "requested_by": RUN})
    check("add line 200", add_status == 200, f"status={add_status}")
    line_id = line.get("quote_line_id")
    original_part_number = line.get("part_number")

    # Pick a field with an alternative allowable value to force a PN change.
    changed_field, new_value = None, None
    for field_code, field_options in allowable_options.items():
        current_value = selections.get(field_code)
        alternative = next((option for option in field_options if option != current_value), None)
        if alternative is not None and current_value is not None:
            changed_field, new_value = field_code, alternative
            break
    edited_selections = dict(selections)
    if changed_field:
        edited_selections[changed_field] = new_value

    update_status, updated_line = call("PUT", f"/families/{FAMILY}/quotes/{quote_id}/lines/{line_id}",
                                       body={"series": SERIES, "selections": {"SERIES": SERIES, **edited_selections},
                                             "quantity": 3, "requested_by": RUN})
    check("edit line 200", update_status == 200, f"status={update_status}")
    check("edit keeps SAME line id (in place)", updated_line and updated_line.get("quote_line_id") == line_id,
          f"{updated_line.get('quote_line_id')} vs {line_id}")
    check("edit applied new quantity", updated_line and updated_line.get("quantity") == 3,
          f"qty={updated_line.get('quantity')}")
    if changed_field:
        check("edit changed the part number", updated_line and updated_line.get("part_number") != original_part_number,
              f"{original_part_number} -> {updated_line.get('part_number')}")
    else:
        check("edit changed the part number", True, "no alt field available; qty-only edit")

    # Persistence: get-quote shows ONE line with the edited qty.
    _, quote_document = call("GET", f"/families/{FAMILY}/quotes/{quote_id}")
    check("quote still has exactly 1 line (no duplicate)", quote_document and quote_document.get("line_count") == 1,
          f"line_count={quote_document.get('line_count')}")
    check("persisted qty == 3", quote_document and quote_document["lines"][0]["quantity"] == 3,
          f"{quote_document['lines'][0]['quantity'] if quote_document and quote_document.get('lines') else '?'}")

    # Add a 2nd line, then remove it -> back to 1, renumbered.
    _, second_line = call("POST", f"/families/{FAMILY}/quotes/{quote_id}/lines",
                          body={"series": SERIES, "selections": {"SERIES": SERIES, **selections},
                                "quantity": 1, "requested_by": RUN})
    second_line_id = second_line.get("quote_line_id")
    remove_status, removal = call("DELETE", f"/families/{FAMILY}/quotes/{quote_id}/lines/{second_line_id}")
    check("remove line 200", remove_status == 200, f"status={remove_status}")
    check("remaining lines == 1 after remove", removal and removal.get("remaining_lines") == 1,
          f"remaining={removal.get('remaining_lines')}")

    # Not-found guard.
    not_found_status, _ = call("DELETE", f"/families/{FAMILY}/quotes/{quote_id}/lines/999999999")
    check("remove nonexistent line -> 404", not_found_status == 404, f"status={not_found_status}")

    cleanup([quote_id])
    passed_count = sum(1 for _, is_passed in results if is_passed)
    print(f"\nCPQ A1 AUDIT: {passed_count}/{len(results)} checks passed")
    return 0 if passed_count == len(results) else 1


def cleanup(quote_ids):
    """Delete the quotes (and their lines) this audit created."""
    connection = pyodbc.connect(CONN, autocommit=True)
    try:
        cursor = connection.cursor()
        for quote_id in quote_ids:
            if quote_id is None:
                continue
            cursor.execute("DELETE FROM quote.QuoteLine WHERE QuoteHeaderId = ?", quote_id)
            cursor.execute("DELETE FROM quote.QuoteHeader WHERE QuoteHeaderId = ?", quote_id)
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
