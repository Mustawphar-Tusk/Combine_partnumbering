"""Exhaustive free-edit batch audit for ANY Fybroc series.

Purpose: drive the exact two calls the configurator UI makes, for EVERY option of
EVERY field of the given series (very large option lists are sampled up to a
per-field cap):
  1. POST /configurations/resolve-state (set the option from the STD seed)
  2. POST /configured-products/resolve   (resolve + price the settled config)

Also runs a cumulative pass (carrying each pick forward) to catch failures that
only appear in combination, and prints a per-component C/F (Contact Factory)
pricing-gap summary. If this audit is green, any UI "error to fetch" for the
series is client-side, not server-side.

Source / inputs: the FYBROC v2 API on 127.0.0.1:8080; command-line arguments
SERIES (default 1500) and an optional per-field option cap (default 40,
0 = test every option). No database or workbook is read directly.

Outputs / side effects: prints the audit report. The resolve calls register
configured products through the API (requested_by "audit_series_batch"); no
files are written.

Run (API on 127.0.0.1:8080):
    uv run python scripts/audit_series_batch.py [SERIES] [CAP]

Exit code: 0 if no errors; 2 if any resolve-state, invalid-state, resolve or
cumulative error was found; 1 if the API is unreachable or the STD seed fails.
"""
import json
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8080/api/v2/families/FYBROC"


def post(path, payload, timeout=300):
    # Generous timeout: the 5500 (vertical) resolve/pricing path can take several
    # seconds per call, and under a back-to-back batch the single dev API worker
    # serializes requests - a short client timeout would report a spurious error
    # for a call the server is still (correctly) processing.
    request = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as http_response:
            return http_response.status, json.loads(http_response.read()), None
    except urllib.error.HTTPError as error:
        return error.code, None, error.read().decode()[:600]
    except Exception as error:
        return -1, None, f"{type(error).__name__}: {error}"


def wait_for_api(series):
    for _ in range(60):
        status, _, _ = post("/configurations/resolve-state",
                        {"series": series, "selections": {}})
        if status == 200:
            return True
        time.sleep(1)
    return False


def sample_options(options, cap):
    """For very large option lists (e.g. LENGTH has 183 options), test a
    representative subset so the exhaustive matrix stays bounded: keep the
    first, last, and an evenly-spaced sample in between, up to `cap`. Fields
    at or under the cap are tested in full. Returns (subset, sampled?)."""
    count = len(options)
    if cap <= 0 or count <= cap:
        return options, False
    indexes = sorted(set([0, count - 1] +
                      [round(i * (count - 1) / (cap - 1)) for i in range(cap)]))
    return [options[i] for i in indexes], True


def run_series(series, cap=40):
    status, seed_state, error_text = post("/configurations/resolve-state",
                         {"series": series, "selections": {}})
    if status != 200 or not seed_state:
        print(f"FAIL: {series} STD seed failed ({status}) {error_text}")
        return 1
    if not seed_state.get("valid"):
        print(f"FAIL: {series} seed valid=False errors={seed_state.get('errors')}")
        return 1

    base_selections = dict(seed_state["selections"])
    allowed_options_by_field = seed_state["allowable_options"]
    ordered_fields = seed_state["ordered_fields"]

    state_errors = []    # (field, value, status, err)
    invalid = []         # (field, value, errors)
    resolve_errors = []  # (field, value, status, err)
    cf_by_field = {}     # field -> {option: [C/F components]}

    resolve_state_call_count = 0
    resolve_call_count = 0
    sampled_fields = []

    # PASS 1 - every option in isolation from the STD seed (large fields sampled).
    for field_code in ordered_fields:
        all_options = allowed_options_by_field.get(field_code, [])
        options, was_sampled = sample_options(all_options, cap)
        if was_sampled:
            sampled_fields.append((field_code, len(all_options), len(options)))
        for option_value in options:
            resolve_state_call_count += 1
            selections = dict(base_selections)
            selections[field_code] = option_value
            status, state_response, error_text = post(
                "/configurations/resolve-state",
                {"series": series, "selections": selections, "changed_field": field_code})
            if status != 200:
                state_errors.append((field_code, option_value, status, error_text)); continue
            if not state_response.get("valid"):
                invalid.append((field_code, option_value, state_response.get("errors"))); continue

            resolved_selections = dict(state_response["selections"])
            segment_codes = {segment_name: segment_value for segment_name, segment_value in state_response.get("resolved_codes", {}).items() if segment_value}
            resolve_call_count += 1
            resolve_status, resolve_response, resolve_error_text = post(
                "/configured-products/resolve",
                {"series": series, "selections": {"SERIES": series, **resolved_selections},
                 "segment_codes": segment_codes, "requested_by": "audit_series_batch"})
            if resolve_status != 200 or resolve_response is None:
                resolve_errors.append((field_code, option_value, resolve_status, resolve_error_text)); continue
            call_factory_components = [component["component"] for component in resolve_response.get("component_pricing", [])
                   if component.get("status") == "C/F"]
            if call_factory_components:
                cf_by_field.setdefault(field_code, {})[option_value] = call_factory_components

    # PASS 2 - cumulative (carry each pick forward).
    cumulative_selections = dict(base_selections)
    cumulative_errors = []
    for field_code in ordered_fields:
        options = allowed_options_by_field.get(field_code, [])
        if not options:
            continue
        cumulative_selections[field_code] = options[0]
        status, state_response, error_text = post(
            "/configurations/resolve-state",
            {"series": series, "selections": cumulative_selections, "changed_field": field_code})
        if status != 200:
            cumulative_errors.append((field_code, options[0], status, error_text)); continue
        if not state_response.get("valid"):
            cumulative_errors.append((field_code, options[0], "invalid", state_response.get("errors"))); continue
        cumulative_selections = dict(state_response["selections"])

    print("=" * 74)
    print(f"{series} EXHAUSTIVE BATCH AUDIT")
    print("=" * 74)
    print(f"fields={len(ordered_fields)}  resolve-state calls={resolve_state_call_count}  "
          f"resolve calls={resolve_call_count}  (option cap={cap})")
    if sampled_fields:
        print("large fields sampled (tested subset, not every option):")
        for field_code, total, taken_count in sampled_fields:
            print(f"   {field_code}: {taken_count} of {total} options")

    def print_rows(title, rows):
        print(f"\n{title}: {len(rows)}")
        for row in rows[:60]:
            print("   ", row)

    print_rows("resolve-state ERRORS (non-200)", state_errors)
    print_rows("invalid=True states", invalid)
    print_rows("resolve (pricing) ERRORS (non-200)", resolve_errors)
    print_rows("cumulative-pass ERRORS", cumulative_errors)

    component_cf_counts = {}
    for _field_code, per_option in cf_by_field.items():
        for _option, components in per_option.items():
            for component in components:
                component_cf_counts[component] = component_cf_counts.get(component, 0) + 1
    print(f"\nComponent C/F frequency across {series} option tests (informational):")
    for component_name, count in sorted(component_cf_counts.items(), key=lambda key_value_pair: -key_value_pair[1]):
        print(f"   {component_name:<28} C/F in {count} tested configs")

    total_error_count = (len(state_errors) + len(invalid)
                 + len(resolve_errors) + len(cumulative_errors))
    print("\n" + "=" * 74)
    print(f"RESULT ({series}): {total_error_count} ERRORS")
    print("=" * 74)
    return 0 if total_error_count == 0 else 2


def main():
    series = sys.argv[1] if len(sys.argv) > 1 else "1500"
    # Optional 2nd arg = per-field option cap (0 = no cap, test every option).
    cap = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    if not wait_for_api(series):
        print("FAIL: API server not reachable on 127.0.0.1:8080")
        return 1
    return run_series(series, cap=cap)


if __name__ == "__main__":
    sys.exit(main())
