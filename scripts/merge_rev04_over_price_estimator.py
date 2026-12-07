"""Build the Fybroc publication set: Rev0.4 pricing + the retained Price-Estimator
rows for series Rev0.4 does not price.

Engineering direction (2026-12): the Price Estimator is retired for series 1500.
Base price and every adder for 1500 come from `Fybroc Configuration Rev0.4.xlsx`
only ('1500 Pricing', '1500 Motors', 'All Series Pricing'). 5500 was already
Rev0.4-only.

Merge rules:
  1. Price-Estimator baseline (FYBROC-CONFIG-20260807-V3, non-current) rows are
     kept ONLY for series Rev0.4 does not price (1530, 1550, 1600, 1630, 1650,
     2530, 2580, 2630, 3000). Every V3 row for an adopted series (1500, 5500) is
     dropped: Rev0.4 is the sole source there.
  2. Every Rev0.4 row is added: priced ('found'), 'C/F' (call_for_price, no
     amount) and 'n/a' (call_for_price with source value 'n/a' = cannot be
     combined). Zero-priced rows are STD / no-charge options.
  3. Series-less Rev0.4 blocks are stamped to series per the profile's
     `series_less_scope` (first matching rule wins). 'All Series Pricing' Pump
     Elastomers applies to every Fybroc series (engineering); the other
     All-Series adders stay on 1500 + 5500.

Writes exports/fybroc_merged_pricing.json (publisher-ready) and
exports/fybroc_merge_classification.json (per-row origin, for review).

Read-only against the DB (SELECT). Does not publish; run
scripts/publish_fybroc_combined_pricing.py afterwards.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import pyodbc

ROOT = Path(__file__).resolve().parents[1]
CONN = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;"
        "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")
BASELINE_VERSION = "FYBROC-CONFIG-20260807-V3"   # Price Estimator (preserved non-current)
ADOPT_SERIES = {"1500", "5500"}                   # Rev0.4 is the only source for these
WORKBOOK_NAME = "Fybroc Configuration Rev0.4.xlsx + Price Estimator-Fybroc.xlsm (merged)"


def norm_series(v: str | None) -> str:
    if not v:
        return ""
    return v.split(" (", 1)[0].strip()      # '1530 (ANSI)' -> '1530'


def read_db():
    """(V3 baseline rows, all active Fybroc series codes)."""
    conn = pyodbc.connect(CONN, autocommit=True)
    cur = conn.cursor()
    vid = cur.execute(
        """SELECT pbv.PriceBookVersionId FROM price.PriceBookVersion pbv
           JOIN price.PriceBook pb ON pb.PriceBookId=pbv.PriceBookId
           JOIN cfg.PumpFamily pf ON pf.PumpFamilyId=pb.PumpFamilyId
           WHERE pf.FamilyCode='FYBROC' AND pbv.VersionCode=?""", BASELINE_VERSION).fetchone()[0]
    rows = cur.execute(
        """SELECT pr.ComponentCode, pr.SeriesCode, pr.SourceSizeValue, pr.SourceOptionValue,
                  pr.Amount, pr.PricingStatus, pr.SourceWorksheet, pr.SourceTable, pr.SourceCell
           FROM price.PriceRule pr WHERE pr.PriceBookVersionId=?""", vid).fetchall()
    series = sorted({r[0] for r in cur.execute(
        """SELECT DISTINCT sfo.SeriesCode FROM cfg.SeriesFieldOption sfo
           JOIN cfg.PumpFamily pf ON pf.PumpFamilyId=sfo.PumpFamilyId
           WHERE pf.FamilyCode='FYBROC' AND sfo.IsActive=1""").fetchall()})
    conn.close()
    baseline = [{
        "component_code": r[0], "series_code": r[1], "source_size_value": r[2],
        "source_option_value": r[3],
        "amount": float(r[4]) if r[4] is not None else None,
        "pricing_status": r[5],
        "source_worksheet": r[6], "source_table": r[7], "source_cell": r[8],
    } for r in rows]
    return baseline, series


def baseline_to_candidate(b: dict) -> dict:
    """Turn a V3 baseline row into a publisher candidate (retain as-is)."""
    fld = "PUMP_MATERIAL" if b["component_code"] == "BASE_PUMP" else "SEAL"
    conds = []
    if b["source_size_value"] is not None:
        conds.append({"sequence_no": 1, "field_code": "SIZE", "comparison_operator": "EQ",
                      "comparison_value": b["source_size_value"]})
    if b["source_option_value"] is not None:
        conds.append({"sequence_no": len(conds) + 1, "field_code": fld,
                      "comparison_operator": "EQ", "comparison_value": b["source_option_value"]})
    status = b["pricing_status"]
    amount = None if status == "call_for_price" else b["amount"]
    return {
        "family_code": "FYBROC", "component_code": b["component_code"],
        "series_code": b["series_code"], "source_series_code": b["series_code"],
        "size_value": b["source_size_value"], "source_size_value": b["source_size_value"],
        "option_field_code": fld,
        "option_value": b["source_option_value"], "source_option_value": b["source_option_value"],
        "amount": amount, "pricing_status": status,
        "source_price_value": amount, "currency_code": "USD",
        "workbook_name": WORKBOOK_NAME, "worksheet_name": b.get("source_worksheet") or "PriceEstimator",
        "table_name": b.get("source_table") or "PriceEstimator", "source_cell": b.get("source_cell") or "",
        "conditions": conds,
        "_origin": "price_estimator",
    }


def series_targets(c: dict, scope_rules: list[dict], all_series: list[str]) -> list[str]:
    """Series a Rev0.4 candidate is published under."""
    if c.get("series_code"):
        return [str(c["series_code"])]
    for rule in scope_rules:
        if rule["sheet"] != c.get("worksheet_name"):
            continue
        if rule.get("component_code") and rule["component_code"] != c["component_code"]:
            continue
        return list(all_series) if rule["series"] == "ALL" else list(rule["series"])
    raise SystemExit(f"No series_less_scope rule for {c.get('worksheet_name')!r} / "
                     f"{c['component_code']}")


def main():
    profile = json.loads((ROOT / "config" / "pricing_profiles" / "fybroc_rev04.json")
                         .read_text(encoding="utf-8"))
    scope_rules = profile["series_less_scope"]
    baseline, all_series = read_db()
    rev04 = json.loads((ROOT / "exports" / "fybroc_rev04_pricing.json")
                       .read_text(encoding="utf-8"))["candidates"]

    merged: list[dict] = []
    classification: list[dict] = []

    # 1) Price-Estimator rows only for series Rev0.4 does not price.
    for b in baseline:
        if norm_series(b["series_code"]) in ADOPT_SERIES:
            classification.append({
                "component": b["component_code"], "series": b["series_code"],
                "size": b["source_size_value"], "option": b["source_option_value"],
                "class": "superseded_by_rev04", "old_amount": b["amount"]})
            continue
        merged.append(baseline_to_candidate(b))
        classification.append({
            "component": b["component_code"], "series": b["series_code"],
            "size": b["source_size_value"], "option": b["source_option_value"],
            "class": "retained_price_estimator", "old_amount": b["amount"]})

    # 2) Every Rev0.4 row (found, C/F, n/a), stamped to its series.
    for c in rev04:
        for tgt in series_targets(c, scope_rules, all_series):
            cc = dict(c)
            cc["series_code"] = tgt
            cc["source_series_code"] = tgt
            cc["workbook_name"] = WORKBOOK_NAME
            cc["_origin"] = "rev04"
            merged.append(cc)
            classification.append({
                "component": c["component_code"], "series": tgt,
                "size": c.get("source_size_value"), "option": c.get("option_value"),
                "class": "rev04_" + ("na" if str(c.get("source_price_value") or "").strip().lower()
                                     in ("n/a", "na") else c["pricing_status"]),
                "new_amount": c["amount"], "cell": f"{c['worksheet_name']}!{c['source_cell']}"})

    # De-dup with the publisher's exact staging key so SQL's 51005 check
    # (GROUP BY ComponentCode,SeriesCode,SizeValue,OptionFieldCode,OptionValue)
    # cannot fire.
    from src.pricing_engine.publisher import (
        _normalized_conditions, _legacy_transport_values,
    )

    def _sqlnorm(v):
        # SQL Server default collation is case- and trailing-space-insensitive.
        return None if v is None else str(v).rstrip().casefold()

    def staging_key(c):
        cj = json.dumps(_normalized_conditions(c), ensure_ascii=False,
                        separators=(",", ":"), sort_keys=True)
        size_v, _ss, of, ov, _sov = _legacy_transport_values(c, cj)
        return (_sqlnorm(c["component_code"]), _sqlnorm(c.get("series_code")),
                _sqlnorm(size_v), _sqlnorm(of), _sqlnorm(ov))

    uniq: dict = {}
    dupes = []
    for c in merged:
        k = staging_key(c)
        if k in uniq:
            dupes.append(k)
            continue
        uniq[k] = c
    merged = list(uniq.values())

    origins = defaultdict(int)
    for c in merged:
        origins[c.pop("_origin", "?")] += 1

    out = {"artifact": "FYBROC_MERGED_PRICING", "issue_count": 0,
           "candidate_count": len(merged), "candidates": merged}
    (ROOT / "exports" / "fybroc_merged_pricing.json").write_text(
        json.dumps(out, indent=2, default=str), encoding="utf-8")
    (ROOT / "exports" / "fybroc_merge_classification.json").write_text(
        json.dumps({"classification": classification}, indent=2, default=str), encoding="utf-8")

    by_comp = defaultdict(int)
    for c in merged:
        by_comp[(c["series_code"], c["component_code"], c["pricing_status"])] += 1
    print(f"merged candidates: {len(merged)}  dupes_removed: {len(dupes)}")
    for k in dupes[:10]:
        print("  dupe:", k)
    print(f"origins: {dict(origins)}")
    print(f"series (all Fybroc): {all_series}")
    for k in sorted(by_comp, key=str):
        print(f"  {k}: {by_comp[k]}")


if __name__ == "__main__":
    raise SystemExit(main())
