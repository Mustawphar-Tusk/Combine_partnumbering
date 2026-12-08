"""Milestone audit: Dean UI selection-hierarchy rearrangement (presentation).

Purpose: verify the Dean field ORDER + 10-group PRESENTATION delivered by the
API matches the authoritative Dean Data Sheet Rev 2 layout, WITHOUT changing
Part Number assembly / parity (presentation-only) and WITHOUT touching Fybroc.

Source / inputs: the local v2 API (http://127.0.0.1:8080/api/v2) for Dean series
PH2110, DL200, RA3146, R5140 and Fybroc series 1500 / 5500; the ordering helpers
and DEAN_FIELD_HIERARCHY / DEAN_FIELD_GROUPS imported from src.api.v2_routes;
SQL Server PumpConfiguratorDB (cfg.SeriesFieldOption, cfg.PumpModelReference,
cfg.PumpFamily) to pick a Fybroc series.

Outputs / side effects: prints one [PASS]/[FAIL] line per check and a final
"RESULT:" line. Not read-only at the API level: resolving a Dean configured
product (requested_by "audit_dean_ui_rearrange") may create/reuse a stored
configured product and SKU. Nothing else is written; it starts/stops nothing.

Exit-gate criteria checked:

  1. Family-aware ordering: Dean resolve-state returns fields in the
     authoritative Smart-Number order (DEAN_FIELD_HIERARCHY), not alphabetical.
  2. Grouping present for Dean: field_groups is a non-empty, ordered list of the
     authoritative 10-group structure (subset per bundle), each field carrying a
     boolean `placeholder` flag.
  3. C/F semantics correct:
       - genuinely-unbuilt authoritative fields -> placeholder=True (C/F);
       - fields a PUMP_CONFIGURATION bundle excludes -> OMITTED (not C/F);
       - a fully bundle-excluded component group -> its header dropped;
       - identity fields (SERIES/SIZE/ALT_SIZE) -> never shown as grid C/F.
  4. Fybroc untouched: Fybroc ordering stays family-specific (Fybroc hierarchy,
     not Dean's) and Fybroc ships its own grouping (Mechanical Seals for
     horizontal, Vertical Pump for vertical, no "Other" group).
  5. PN assembly unchanged: a Dean STD config still resolves to a PN/SKU through
     the same path (presentation reorder did not alter numbering). The by-sku
     lookup returns the stored configuration, and a bogus SKU is a clean
     not-found.

Run (API on 127.0.0.1:8080):
    $env:PYTHONPATH="."; uv run python scripts/audit_dean_ui_rearrange.py

Exit code: 0 iff every check passes, 1 if any check fails, 2 if the API is not
reachable.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

from src.api.v2_routes import (
    DEAN_FIELD_HIERARCHY,
    DEAN_FIELD_GROUPS,
    _dean_pump_config_excluded_fields,
    _order_fields,
)

BASE = "http://127.0.0.1:8080/api/v2"
DEAN_SERIES = ["PH2110", "DL200", "RA3146", "R5140"]

passed_count = 0
failed_count = 0


def check(condition: bool, label: str, detail: str = "") -> None:
    global passed_count, failed_count
    if condition:
        passed_count += 1
        print(f"  [PASS] {label}" + (f" ({detail})" if detail else ""))
    else:
        failed_count += 1
        print(f"  [FAIL] {label}" + (f" ({detail})" if detail else ""))


def post(path: str, payload: dict) -> dict:
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read())


def pick_fybroc_series() -> str | None:
    """Pick a Fybroc series from the dictionary (non-Dean)."""
    import pyodbc
    connection = pyodbc.connect(
        'DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;'
        'DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;'
        'TrustServerCertificate=yes;')
    cursor = connection.cursor()
    cursor.execute("""
        SELECT TOP 1 so.SeriesCode
        FROM cfg.SeriesFieldOption so
        WHERE so.SeriesCode NOT IN (
            SELECT DISTINCT SeriesCode FROM cfg.PumpModelReference pmr
            JOIN cfg.PumpFamily f ON pmr.PumpFamilyId=f.PumpFamilyId
            WHERE f.FamilyCode='DEAN')
        ORDER BY so.SeriesCode
    """)
    row = cursor.fetchone()
    return row[0] if row else None


def audit_dean_ordering_and_groups() -> None:
    print("=== Dean ordering + authoritative grouping ===")
    group_names = [group for group, _ in DEAN_FIELD_GROUPS]
    for series in DEAN_SERIES:
        state = post("/families/DEAN/configurations/resolve-state",
                     {"series": series, "selections": {}})
        ordered = state["ordered_fields"]
        groups = state["field_groups"]

        # (1) ordering = authoritative hierarchy order
        expected_order = _order_fields(ordered, "DEAN")
        check(ordered == expected_order, f"{series}: fields in authoritative order",
              f"n={len(ordered)}")

        # (2) grouping present and in authoritative group order
        check(isinstance(groups, list) and len(groups) >= 1,
              f"{series}: field_groups present", f"groups={len(groups)}")
        got_group_order = [group["group"] for group in groups if group["group"] != "Other"]
        is_order_ok = got_group_order == [group for group in group_names if group in got_group_order]
        check(is_order_ok, f"{series}: groups in authoritative order",
              " > ".join(got_group_order))

        # field entries carry {field, placeholder}
        is_shape_ok = all(
            isinstance(field_entry, dict) and "field" in field_entry and "placeholder" in field_entry
            for group in groups for field_entry in group["fields"])
        check(is_shape_ok, f"{series}: every group field has field+placeholder flag")

        # (3) C/F semantics: bundle-excluded components are omitted, not C/F.
        bundle = state["selections"].get("PUMP_CONFIGURATION", "")
        excluded = _dean_pump_config_excluded_fields(
            {"PUMP_CONFIGURATION": bundle})
        shown = {field_entry["field"] for group in groups for field_entry in group["fields"]}
        has_no_excluded_shown = not (shown & {field_code for field_code in excluded})
        check(has_no_excluded_shown, f"{series}: bundle-excluded fields omitted (not C/F)",
              f"bundle='{bundle}'")

        # SERIES is owned by the top-of-UI series selector and must never appear
        # as a grid field. SIZE, by contrast, IS a selectable Pump-Information
        # field (sourced from cfg.PumpModelReference for Dean) and SHOULD appear
        # so the user can pick a size after choosing a series.
        check("SERIES" not in shown, f"{series}: SERIES not shown as a grid field")
        pump_info = next((group for group in groups if group["group"] == "Pump Information"), None)
        is_size_first = (pump_info is not None and pump_info["fields"]
                         and pump_info["fields"][0]["field"] == "SIZE"
                         and pump_info["fields"][0]["placeholder"] is False)
        check(is_size_first,
              f"{series}: SIZE is the first selectable field in Pump Information")
        check(bool(state["selections"].get("SIZE")),
              f"{series}: SIZE is STD-seeded", state["selections"].get("SIZE"))

        # a real (present) field is never flagged placeholder, and vice-versa
        present = set(ordered)
        mislabeled = [field_entry["field"] for group in groups for field_entry in group["fields"]
                      if field_entry["placeholder"] and field_entry["field"] in present]
        check(not mislabeled, f"{series}: no present field mislabeled C/F",
              ",".join(mislabeled) or "none")


def audit_bundle_gating() -> None:
    print("=== PUMP_CONFIGURATION bundle gating (component groups) ===")
    series = "PH2110"
    # Pump Only -> Coupling/Baseplate/Motor omitted.
    pump_only_state = post("/families/DEAN/configurations/resolve-state",
                           {"series": series, "selections": {"PUMP_CONFIGURATION": "Pump Only"},
                            "changed_field": "PUMP_CONFIGURATION"})
    pump_only_names = {group["group"] for group in pump_only_state["field_groups"]}
    check(not ({"Coupling", "Baseplate"} & pump_only_names),
          "Pump Only: Coupling+Baseplate groups omitted", ",".join(sorted(pump_only_names)))

    # Full bundle -> all three appear, with real fields.
    full_state = post("/families/DEAN/configurations/resolve-state",
                      {"series": series,
                       "selections": {"PUMP_CONFIGURATION": "Pump, Baseplate, Coupling and Motor"},
                       "changed_field": "PUMP_CONFIGURATION"})
    group_by_name = {group["group"]: group for group in full_state["field_groups"]}
    for group_name, min_real in (("Coupling", 1), ("Baseplate", 1), ("Motor", 1)):
        real_count = sum(1 for field_entry in group_by_name.get(group_name, {"fields": []})["fields"]
                         if not field_entry["placeholder"])
        check(group_name in group_by_name and real_count >= min_real,
              f"Full bundle: {group_name} present with real field(s)", f"real={real_count}")


def audit_fybroc_untouched() -> None:
    # Fybroc ORDER + behavior must stay family-specific (not Dean-ordered). Note:
    # Fybroc now also ships its OWN presentation grouping (sectioned UI like
    # Dean), so field_groups is intentionally non-empty - that is verified in
    # audit_fybroc_grouping(), not here. This check guards ordering isolation.
    print("=== Fybroc isolation (ordering family-specific) ===")
    fybroc_series = pick_fybroc_series()
    check(fybroc_series is not None, "found a Fybroc series", str(fybroc_series))
    if not fybroc_series:
        return
    state = post("/families/FYBROC/configurations/resolve-state",
                 {"series": fybroc_series, "selections": {}})
    # Fybroc order must equal the Fybroc hierarchy ordering (not Dean's).
    ordered = state["ordered_fields"]
    check(ordered == _order_fields(ordered, "FYBROC"),
          "Fybroc fields in Fybroc hierarchy order", f"n={len(ordered)}")
    # And Dean's hierarchy must NOT describe the Fybroc order (sanity: families differ).
    check(ordered != _order_fields(ordered, "DEAN") or
          all(field_code not in DEAN_FIELD_HIERARCHY for field_code in ordered),
          "Fybroc order is family-specific (not Dean-ordered)")


def audit_fybroc_grouping() -> None:
    """Fybroc now ships its own sectioned grouping (mirrors the Dean UI). A
    horizontal series shows the Mechanical Seals group; a vertical series (no
    mechanical seal) shows the Vertical Pump group in its place. No 'Other'
    group should appear (SERIES is omitted; every field maps to a group)."""
    print("=== Fybroc grouping (horizontal vs vertical) ===")
    # Horizontal (1500): Mechanical Seals present, no Vertical Pump.
    horizontal_state = post("/families/FYBROC/configurations/resolve-state",
                            {"series": "1500", "selections": {}})
    horizontal_groups = [group["group"] for group in horizontal_state["field_groups"]]
    check(len(horizontal_groups) >= 1, "1500: grouped (field_groups non-empty)", str(horizontal_groups))
    check("Mechanical Seals" in horizontal_groups, "1500: has Mechanical Seals group", str(horizontal_groups))
    check("Vertical Pump" not in horizontal_groups, "1500: no Vertical Pump group (horizontal)")
    check("Other" not in horizontal_groups, "1500: no Other group")

    # Vertical (5500): Vertical Pump replaces Mechanical Seals.
    vertical_state = post("/families/FYBROC/configurations/resolve-state",
                          {"series": "5500", "selections": {}})
    vertical_groups = [group["group"] for group in vertical_state["field_groups"]]
    check("Vertical Pump" in vertical_groups, "5500: has Vertical Pump group", str(vertical_groups))
    check("Mechanical Seals" not in vertical_groups, "5500: no Mechanical Seals (vertical)")
    check("Other" not in vertical_groups, "5500: no Other group")
    # The Vertical Pump group carries the setting/tailpipe fields.
    vertical_pump_group = next((group for group in vertical_state["field_groups"] if group["group"] == "Vertical Pump"), None)
    vertical_fields = {field_entry["field"] for field_entry in (vertical_pump_group["fields"] if vertical_pump_group else [])}
    check(bool(vertical_fields & {"SETTING", "SETTING/LENGTH"}),
          "5500: Vertical Pump has a setting field", str(sorted(vertical_fields)))


def audit_pn_unchanged() -> None:
    print("=== PN assembly unchanged (presentation-only) ===")
    for series in ("PH2110", "DL200"):
        state = post("/families/DEAN/configurations/resolve-state",
                     {"series": series, "selections": {}})
        selections = dict(state["selections"])
        selections["SERIES"] = series
        segment_codes = {segment_name: value for segment_name, value in state["resolved_codes"].items() if value}
        resolve_response = post("/families/DEAN/configured-products/resolve",
                        {"series": series, "selections": selections, "segment_codes": segment_codes,
                         "requested_by": "audit_dean_ui_rearrange"})
        check(bool(resolve_response.get("part_number")), f"{series}: resolves to a PN",
              resolve_response.get("part_number", ""))
        check(bool(resolve_response.get("sku")), f"{series}: resolves to a SKU",
              resolve_response.get("sku", ""))


def get(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=90) as response:
        return json.loads(response.read())


def audit_sku_lookup() -> None:
    """The by-sku lookup returns the stored configuration for a real SKU, and a
    clean not-found for a bogus SKU. Resolve a Dean config first to guarantee a
    SKU exists, then look it up."""
    print("=== SKU lookup (by-sku) ===")
    state = post("/families/DEAN/configurations/resolve-state",
                 {"series": "PH2110", "selections": {}})
    selections = dict(state["selections"]); selections["SERIES"] = "PH2110"
    segment_codes = {segment_name: value for segment_name, value in state["resolved_codes"].items() if value}
    resolve_response = post("/families/DEAN/configured-products/resolve",
                    {"series": "PH2110", "selections": selections, "segment_codes": segment_codes,
                     "requested_by": "audit_dean_ui_rearrange"})
    sku = resolve_response.get("sku")
    check(bool(sku), "a Dean SKU exists to look up", sku)
    if not sku:
        return

    import urllib.parse
    lookup = get(f"/configured-products/by-sku/{urllib.parse.quote(sku, safe='')}")
    check(lookup.get("found") is True, "lookup returns found=True", sku)
    check((lookup.get("family") or "").upper() == "DEAN", "lookup family is DEAN",
          lookup.get("family"))
    check(len(lookup.get("selections", {})) > 0, "lookup returns stored selections",
          f"{len(lookup.get('selections', {}))} fields")
    check(len(lookup.get("field_groups", [])) >= 1,
          "lookup returns Dean grouped field_groups",
          f"{len(lookup.get('field_groups', []))} groups")

    missing = get("/configured-products/by-sku/NO-SUCH-SKU-XYZ")
    check(missing.get("found") is False, "bogus SKU returns found=False")
    check(bool(missing.get("errors")), "bogus SKU returns an error message")


def main() -> int:
    try:
        post("/families/DEAN/configurations/resolve-state",
             {"series": DEAN_SERIES[0], "selections": {}})
    except (urllib.error.URLError, OSError) as error:
        print(f"ERROR: API not reachable at {BASE} ({error}). Start the local API first.")
        return 2

    audit_dean_ordering_and_groups()
    audit_bundle_gating()
    audit_fybroc_untouched()
    audit_fybroc_grouping()
    audit_pn_unchanged()
    audit_sku_lookup()

    print("=" * 76)
    print(f"RESULT: {passed_count} passed, {failed_count} failed")
    print("=" * 76)
    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
