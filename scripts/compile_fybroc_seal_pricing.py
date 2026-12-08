"""Purpose: Compile the complete Fybroc seal-component price candidates (M022.4B) into a JSON report.
Source / inputs: workbooks/Fybroc/Price Estimator-Fybroc.xlsm,
workbooks/Fybroc/Nomenclature_V6.xlsm, exports/fybroc_base_pump_pricing.json
(base-pump compilation output) and config/pricing_profiles/fybroc_seal.json,
processed by src.compiler.fybroc_seal_pricing_compiler.compile_fybroc_seal_pricing.
Outputs / side effects: writes exports/fybroc_seal_pricing.json. No database
access. Prints candidate/issue counts, found vs call_for_price counts, counts by
runtime series, seal option and seal elastomer, and any issues.
Run: uv run python scripts/compile_fybroc_seal_pricing.py
Exit code: always 0 on completion; issues are reported but do not change it.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(
        0,
        str(PROJECT_ROOT),
    )


from src.compiler.fybroc_seal_pricing_compiler import (
    compile_fybroc_seal_pricing,
)
from src.compiler.pricing_metadata_compiler import (
    save_report,
)


PRICE_WORKBOOK_PATH = (
    PROJECT_ROOT
    / "workbooks"
    / "Fybroc"
    / "Price Estimator-Fybroc.xlsm"
)

NOMENCLATURE_WORKBOOK_PATH = (
    PROJECT_ROOT
    / "workbooks"
    / "Fybroc"
    / "Nomenclature_V6.xlsm"
)

BASE_PUMP_COMPILATION_PATH = (
    PROJECT_ROOT
    / "exports"
    / "fybroc_base_pump_pricing.json"
)

PROFILE_PATH = (
    PROJECT_ROOT
    / "config"
    / "pricing_profiles"
    / "fybroc_seal.json"
)

OUTPUT_PATH = (
    PROJECT_ROOT
    / "exports"
    / "fybroc_seal_pricing.json"
)


report = compile_fybroc_seal_pricing(
    PRICE_WORKBOOK_PATH,
    NOMENCLATURE_WORKBOOK_PATH,
    BASE_PUMP_COMPILATION_PATH,
    PROFILE_PATH,
)

save_report(
    report,
    OUTPUT_PATH,
)


status_counts = Counter(
    candidate.pricing_status
    for candidate
    in report.candidates
)

series_counts = Counter(
    candidate.series_code
    for candidate
    in report.candidates
)

option_counts = Counter(
    next(
        condition.comparison_value
        for condition
        in candidate.conditions
        if (
            condition.field_code
            == "SEAL_OPTION"
        )
    )
    for candidate
    in report.candidates
)

elastomer_counts = Counter(
    next(
        condition.comparison_value
        for condition
        in candidate.conditions
        if (
            condition.field_code
            == "SEAL_ELASTOMERS"
        )
    )
    for candidate
    in report.candidates
)


print("=" * 80)
print(
    "M022.4B FYBROC COMPLETE SEAL COMPONENT COMPILER"
)
print("=" * 80)
print(
    f"Candidates       : "
    f"{report.candidate_count}"
)
print(
    f"Issues           : "
    f"{report.issue_count}"
)
print(
    f"Found            : "
    f"{status_counts.get('found', 0)}"
)
print(
    f"Call for price   : "
    f"{status_counts.get('call_for_price', 0)}"
)
print(
    f"Output           : "
    f"{OUTPUT_PATH}"
)

print()
print("By runtime series:")
for label in sorted(
    series_counts
):
    print(
        f"  {label:<40} "
        f"{series_counts[label]}"
    )

print()
print("By seal option:")
for label in sorted(
    option_counts
):
    print(
        f"  {label:<40} "
        f"{option_counts[label]}"
    )

print()
print("By seal elastomer:")
for label in sorted(
    elastomer_counts
):
    print(
        f"  {label:<40} "
        f"{elastomer_counts[label]}"
    )

if report.issues:
    print()
    print("Issues:")

    for issue in report.issues:
        print(
            f"  {issue.severity}: "
            f"{issue.issue_code}: "
            f"{issue.message}"
        )
