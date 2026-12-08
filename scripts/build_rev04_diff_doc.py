"""Build the Rev0.4-vs-Price-Estimator difference document.

Purpose: render the merge classification of FYBROC Rev0.4 prices against the
Price-Estimator baseline as a Markdown evidence document.

Source / inputs: exports/fybroc_merge_classification.json (key "classification";
each row has class, size, option, component, old_amount, new_amount).

Classes:
  changed             - BASE_PUMP 1500: had a V3 price, Rev0.4 'found' differs
  unchanged           - BASE_PUMP 1500: Rev0.4 'found' equals V3
  retained_v3         - BASE_PUMP 1500: no Rev0.4 'found' match, kept V3 price
  superseded_by_rev04 - 1500 SEAL: V3 price dropped in favour of Rev0.4 seal table
  new_rev04           - priced only in Rev0.4 (5500, other 1500 components,
                        series-stamped seal/adders)

Outputs / side effects: writes
docs/evidence/REV04_PRICING/REV04_vs_PriceEstimator_DIFF.md and prints the class
counts. No database access.

Run: `uv run python scripts/build_rev04_diff_doc.py`
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    classification_rows = json.loads(
        (ROOT / "exports" / "fybroc_merge_classification.json").read_text(encoding="utf-8")
    )["classification"]

    by_class = Counter(row["class"] for row in classification_rows)
    changed = [row for row in classification_rows if row["class"] == "changed"]
    unchanged = [row for row in classification_rows if row["class"] == "unchanged"]
    retained = [row for row in classification_rows if row["class"] == "retained_v3"]
    superseded = [row for row in classification_rows if row["class"] == "superseded_by_rev04"]
    new_rows = [row for row in classification_rows if row["class"] == "new_rev04"]

    new_count_by_component = Counter(row["component"] for row in new_rows)

    output_lines = []
    append_line = output_lines.append
    append_line("# Rev0.4 vs Price-Estimator — pricing difference\n")
    append_line(f"_Generated {datetime.now(timezone.utc).isoformat()}_\n")
    append_line("## Adoption model (option 2b)\n")
    append_line("- Rev0.4 pricing is adopted **only for series 1500 and 5500** (both largely "
      "complete per engineering). All other series keep their Price-Estimator prices.\n")
    append_line("- Within 1500/5500: a Rev0.4 **determined** price (`found`) updates the price; "
      "a Rev0.4 **C/F (Contact Factory)** does not overwrite — the existing "
      "Price-Estimator price is retained where one exists; otherwise the "
      "configuration is Contact-Factory (no priced row; runtime default).\n")
    append_line("- The Price-Estimator baseline (`FYBROC-CONFIG-20260807-V3`) contained only "
      "BASE_PUMP + SEAL and only horizontal series (1500, 1530, 1550, 1600, 1630, "
      "1650, 2530, 2580, 2630, 3000) — no 5500 and no other components. So 5500 and "
      "every non-BASE/SEAL component are **new** from Rev0.4; 1500 BASE_PUMP is a "
      "true overlay; 1500 SEAL is superseded by the Rev0.4 seal table (decision a).\n")

    append_line("\n## Summary\n")
    append_line("| Class | Meaning | Rows |")
    append_line("|-------|---------|------|")
    append_line(f"| changed | 1500 BASE_PUMP: Rev0.4 price differs from Price-Estimator | {by_class.get('changed',0)} |")
    append_line(f"| unchanged | 1500 BASE_PUMP: Rev0.4 price equals Price-Estimator | {by_class.get('unchanged',0)} |")
    append_line(f"| retained_v3 | 1500 BASE_PUMP: no Rev0.4 determined price, kept Price-Estimator | {by_class.get('retained_v3',0)} |")
    append_line(f"| superseded_by_rev04 | 1500 SEAL: V3 price replaced by Rev0.4 seal table | {by_class.get('superseded_by_rev04',0)} |")
    append_line(f"| new_rev04 | priced only in Rev0.4 (5500 + new components) | {by_class.get('new_rev04',0)} |")

    append_line("\n### CHANGED — 1500 BASE_PUMP (Price-Estimator → Rev0.4)\n")
    if changed:
        append_line("| Size | Material | Old (PE) | New (Rev0.4) | Δ | Δ% |")
        append_line("|------|----------|---------:|-------------:|---:|----:|")
        for row in sorted(changed, key=lambda item: (str(item["size"]), str(item["option"]))):
            old = row["old_amount"]; new = row["new_amount"]
            pct = (f"{(new-old)/old*100:+.1f}%" if old else "n/a")
            append_line(f"| {row['size']} | {row['option']} | {old:,.0f} | {new:,.0f} | {new-old:+,.0f} | {pct} |")
    else:
        append_line("_(none — all matched 1500 base prices were unchanged)_")

    append_line("\n### RETAINED — 1500 BASE_PUMP kept at Price-Estimator (no Rev0.4 determined price)\n")
    if retained:
        append_line("| Size | Material | Retained price |")
        append_line("|------|----------|---------------:|")
        for row in sorted(retained, key=lambda item: (str(item["size"]), str(item["option"]))):
            append_line(f"| {row['size']} | {row['option']} | {row['old_amount']:,.0f} |")
    else:
        append_line("_(none)_")

    append_line(f"\n### UNCHANGED — 1500 BASE_PUMP identical in both ({len(unchanged)} rows)\n")
    append_line("_Listed in the machine-readable classification; omitted here for brevity._")

    append_line(f"\n### SUPERSEDED — 1500 SEAL V3 prices replaced by Rev0.4 seal table ({len(superseded)} rows)\n")
    append_line("Per decision (a), the Rev0.4 mechanical-seal pricing table (series-independent, "
      "keyed by size + seal mfg/option/type/materials/elastomers) supersedes the "
      "Price-Estimator 1500 seal prices. The old V3 1500 seal rows are not carried "
      "into the new publication.")

    append_line("\n### NEW — priced only in Rev0.4 (by component)\n")
    append_line("| Component | New priced rows |")
    append_line("|-----------|----------------:|")
    for component, row_count in sorted(new_count_by_component.items(), key=lambda item: -item[1]):
        append_line(f"| {component} | {row_count} |")

    append_line("\n## Notes\n")
    append_line("- `new_rev04` rows include both series 1500 and 5500. Series-independent "
      "Rev0.4 tables (SEAL, and family-wide adders: pump elastomers, hydrotest, "
      "impeller balance) were stamped to **both** adopted series so they only apply "
      "to 1500/5500.\n")
    append_line("- Contact-Factory (C/F) configurations are NOT stored as priced rows: an "
      "unpriced configuration resolves to call-for-price at runtime by default. "
      "Only Rev0.4 `found` prices were merged.\n")
    append_line("- Full machine-readable classification: `exports/fybroc_merge_classification.json`.\n")

    document = "\n".join(output_lines) + "\n"
    output_path = ROOT / "docs" / "evidence" / "REV04_PRICING" / "REV04_vs_PriceEstimator_DIFF.md"
    output_path.write_text(document, encoding="utf-8")
    print(f"Wrote {output_path}")
    print(f"  classes: {dict(by_class)}")
    print(f"  new by component: {dict(new_count_by_component)}")


if __name__ == "__main__":
    raise SystemExit(main())
