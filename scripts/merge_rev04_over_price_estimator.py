"""Build the Fybroc publication set: Rev0.4 pricing + the retained Price-Estimator
rows for series Rev0.4 does not price.

Purpose: merge the Rev0.4 compiled pricing over the Price Estimator baseline so
one publisher-ready file covers every Fybroc series.

Engineering direction (2026-12): the Price Estimator is retired for series 1500.
Base price and every adder for 1500 come from `Fybroc Configuration Rev0.4.xlsx`
only ('1500 Pricing', '1500 Motors', 'All Series Pricing'). 5500 was already
Rev0.4-only.

Merge rules:
  1. Price-Estimator baseline (FYBROC-CONFIG-20260807-V3, non-current) rows are
     kept ONLY for series Rev0.4 does not price (1530, 1550, 1600, 1630, 1650,
     2530, 2580, 2630, 3000). Every V3 row for an adopted series (1500, 5500) is
     dropped: Rev0.4 is the sole source there.
  2. Every Rev0.4 row is added: priced ('found') and 'C/F' (call_for_price, no
     amount). Zero-priced rows are STD / no-charge options. 'n/a' cells are not
     in the compile output (they are not prices).
  3. Series-less Rev0.4 blocks are stamped to series per the profile's
     `series_less_scope` (first matching rule wins). 'All Series Pricing' Pump
     Elastomers applies to every Fybroc series (engineering); the other
     All-Series adders stay on 1500 + 5500.

Source / inputs: config/pricing_profiles/fybroc_rev04.json (series_less_scope),
exports/fybroc_rev04_pricing.json (Rev0.4 candidates, produced by
scripts/compile_fybroc_rev04_pricing.py), and the price.PriceRule rows of price
book version FYBROC-CONFIG-20260807-V3 plus the active Fybroc series in
cfg.SeriesFieldOption (SELECT only, PumpConfiguratorDB). Rows are de-duplicated
on the publisher's staging key (src.pricing_engine.publisher).

Outputs / side effects: writes exports/fybroc_merged_pricing.json (publisher-ready)
and exports/fybroc_merge_classification.json (per-row origin, for review), and
prints the merged / duplicate counts per origin and per series+component.
Read-only against the DB (SELECT). Does not publish; run
scripts/publish_fybroc_combined_pricing.py afterwards.

Run: $env:PYTHONPATH="."; uv run python scripts/merge_rev04_over_price_estimator.py

Exit code: 0 on success; raises SystemExit with a message if a series-less
Rev0.4 candidate matches no series_less_scope rule.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pyodbc

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;"
                     "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
BASELINE_VERSION = "FYBROC-CONFIG-20260807-V3"   # Price Estimator (preserved non-current)
ADOPT_SERIES = {"1500", "5500"}                   # Rev0.4 is the only source for these
WORKBOOK_NAME = "Fybroc Configuration Rev0.4.xlsx + Price Estimator-Fybroc.xlsm (merged)"


def norm_series(value: str | None) -> str:
    if not value:
        return ""
    return value.split(" (", 1)[0].strip()      # '1530 (ANSI)' -> '1530'


def read_db():
    """(V3 baseline rows, all active Fybroc series codes)."""
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()
    price_book_version_id = cursor.execute(
        """SELECT pbv.PriceBookVersionId FROM price.PriceBookVersion pbv
           JOIN price.PriceBook pb ON pb.PriceBookId=pbv.PriceBookId
           JOIN cfg.PumpFamily pf ON pf.PumpFamilyId=pb.PumpFamilyId
           WHERE pf.FamilyCode='FYBROC' AND pbv.VersionCode=?""", BASELINE_VERSION).fetchone()[0]
    rows = cursor.execute(
        """SELECT pr.ComponentCode, pr.SeriesCode, pr.SourceSizeValue, pr.SourceOptionValue,
                  pr.Amount, pr.PricingStatus, pr.SourceWorksheet, pr.SourceTable, pr.SourceCell
           FROM price.PriceRule pr WHERE pr.PriceBookVersionId=?""", price_book_version_id).fetchall()
    series = sorted({row[0] for row in cursor.execute(
        """SELECT DISTINCT sfo.SeriesCode FROM cfg.SeriesFieldOption sfo
           JOIN cfg.PumpFamily pf ON pf.PumpFamilyId=sfo.PumpFamilyId
           WHERE pf.FamilyCode='FYBROC' AND sfo.IsActive=1""").fetchall()})
    connection.close()
    baseline = [{
        "component_code": row[0], "series_code": row[1], "source_size_value": row[2],
        "source_option_value": row[3],
        "amount": float(row[4]) if row[4] is not None else None,
        "pricing_status": row[5],
        "source_worksheet": row[6], "source_table": row[7], "source_cell": row[8],
    } for row in rows]
    return baseline, series


def baseline_to_candidate(baseline_row: dict) -> dict:
    """Turn a V3 baseline row into a publisher candidate (retain as-is)."""
    option_field_code = "PUMP_MATERIAL" if baseline_row["component_code"] == "BASE_PUMP" else "SEAL"
    condition_list = []
    if baseline_row["source_size_value"] is not None:
        condition_list.append({"sequence_no": 1, "field_code": "SIZE", "comparison_operator": "EQ",
                               "comparison_value": baseline_row["source_size_value"]})
    if baseline_row["source_option_value"] is not None:
        condition_list.append({"sequence_no": len(condition_list) + 1, "field_code": option_field_code,
                               "comparison_operator": "EQ", "comparison_value": baseline_row["source_option_value"]})
    status = baseline_row["pricing_status"]
    amount = None if status == "call_for_price" else baseline_row["amount"]
    return {
        "family_code": "FYBROC", "component_code": baseline_row["component_code"],
        "series_code": baseline_row["series_code"], "source_series_code": baseline_row["series_code"],
        "size_value": baseline_row["source_size_value"], "source_size_value": baseline_row["source_size_value"],
        "option_field_code": option_field_code,
        "option_value": baseline_row["source_option_value"], "source_option_value": baseline_row["source_option_value"],
        "amount": amount, "pricing_status": status,
        "source_price_value": amount, "currency_code": "USD",
        "workbook_name": WORKBOOK_NAME, "worksheet_name": baseline_row.get("source_worksheet") or "PriceEstimator",
        "table_name": baseline_row.get("source_table") or "PriceEstimator", "source_cell": baseline_row.get("source_cell") or "",
        "conditions": condition_list,
        "_origin": "price_estimator",
    }


def series_targets(candidate: dict, scope_rules: list[dict], all_series: list[str]) -> list[str]:
    """Series a Rev0.4 candidate is published under."""
    if candidate.get("series_code"):
        return [str(candidate["series_code"])]
    for rule in scope_rules:
        if rule["sheet"] != candidate.get("worksheet_name"):
            continue
        if rule.get("component_code") and rule["component_code"] != candidate["component_code"]:
            continue
        return list(all_series) if rule["series"] == "ALL" else list(rule["series"])
    raise SystemExit(f"No series_less_scope rule for {candidate.get('worksheet_name')!r} / "
                     f"{candidate['component_code']}")


def main():
    profile = json.loads((PROJECT_ROOT / "config" / "pricing_profiles" / "fybroc_rev04.json")
                         .read_text(encoding="utf-8"))
    scope_rules = profile["series_less_scope"]
    baseline, all_series = read_db()
    rev04 = json.loads((PROJECT_ROOT / "exports" / "fybroc_rev04_pricing.json")
                       .read_text(encoding="utf-8"))["candidates"]

    merged: list[dict] = []
    classification: list[dict] = []

    # 1) Price-Estimator rows only for series Rev0.4 does not price.
    for baseline_row in baseline:
        if norm_series(baseline_row["series_code"]) in ADOPT_SERIES:
            classification.append({
                "component": baseline_row["component_code"], "series": baseline_row["series_code"],
                "size": baseline_row["source_size_value"], "option": baseline_row["source_option_value"],
                "class": "superseded_by_rev04", "old_amount": baseline_row["amount"]})
            continue
        merged.append(baseline_to_candidate(baseline_row))
        classification.append({
            "component": baseline_row["component_code"], "series": baseline_row["series_code"],
            "size": baseline_row["source_size_value"], "option": baseline_row["source_option_value"],
            "class": "retained_price_estimator", "old_amount": baseline_row["amount"]})

    # 2) Every Rev0.4 row (found, C/F, n/a), stamped to its series.
    for candidate in rev04:
        for target_series in series_targets(candidate, scope_rules, all_series):
            stamped_candidate = dict(candidate)
            stamped_candidate["series_code"] = target_series
            stamped_candidate["source_series_code"] = target_series
            stamped_candidate["workbook_name"] = WORKBOOK_NAME
            stamped_candidate["_origin"] = "rev04"
            merged.append(stamped_candidate)
            classification.append({
                "component": candidate["component_code"], "series": target_series,
                "size": candidate.get("source_size_value"), "option": candidate.get("option_value"),
                "class": "rev04_" + candidate["pricing_status"],
                "new_amount": candidate["amount"], "cell": f"{candidate['worksheet_name']}!{candidate['source_cell']}"})

    # De-dup with the publisher's exact staging key so SQL's 51005 check
    # (GROUP BY ComponentCode,SeriesCode,SizeValue,OptionFieldCode,OptionValue)
    # cannot fire.
    from src.pricing_engine.publisher import (
        _normalized_conditions, _legacy_transport_values,
    )

    def _normalize_for_sql(value):
        # SQL Server default collation is case- and trailing-space-insensitive.
        return None if value is None else str(value).rstrip().casefold()

    def staging_key(candidate):
        conditions_json = json.dumps(_normalized_conditions(candidate), ensure_ascii=False,
                                     separators=(",", ":"), sort_keys=True)
        size_value, _source_size, option_field, option_value, _source_option_value = _legacy_transport_values(candidate, conditions_json)
        return (_normalize_for_sql(candidate["component_code"]), _normalize_for_sql(candidate.get("series_code")),
                _normalize_for_sql(size_value), _normalize_for_sql(option_field), _normalize_for_sql(option_value))

    candidate_by_staging_key: dict = {}
    duplicate_keys = []
    for candidate in merged:
        dedupe_key = staging_key(candidate)
        if dedupe_key in candidate_by_staging_key:
            duplicate_keys.append(dedupe_key)
            continue
        candidate_by_staging_key[dedupe_key] = candidate
    merged = list(candidate_by_staging_key.values())

    count_by_origin = defaultdict(int)
    for candidate in merged:
        count_by_origin[candidate.pop("_origin", "?")] += 1

    output_payload = {"artifact": "FYBROC_MERGED_PRICING", "issue_count": 0,
                      "candidate_count": len(merged), "candidates": merged}
    (PROJECT_ROOT / "exports" / "fybroc_merged_pricing.json").write_text(
        json.dumps(output_payload, indent=2, default=str), encoding="utf-8")
    (PROJECT_ROOT / "exports" / "fybroc_merge_classification.json").write_text(
        json.dumps({"classification": classification}, indent=2, default=str), encoding="utf-8")

    count_by_component = defaultdict(int)
    for candidate in merged:
        count_by_component[(candidate["series_code"], candidate["component_code"], candidate["pricing_status"])] += 1
    print(f"merged candidates: {len(merged)}  dupes_removed: {len(duplicate_keys)}")
    for dedupe_key in duplicate_keys[:10]:
        print("  dupe:", dedupe_key)
    print(f"origins: {dict(count_by_origin)}")
    print(f"series (all Fybroc): {all_series}")
    for dedupe_key in sorted(count_by_component, key=str):
        print(f"  {dedupe_key}: {count_by_component[dedupe_key]}")


if __name__ == "__main__":
    raise SystemExit(main())