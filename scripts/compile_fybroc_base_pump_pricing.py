"""Compile Fybroc base-pump pricing candidates from the price workbook.

Purpose: extract base-pump price candidates (M021.1) using the base-pump pricing
profile and write the compiler report as JSON.

Source / inputs: workbooks/Fybroc/Price Estimator-Fybroc.xlsm and
config/pricing_profiles/fybroc_base_pump.json.

Outputs / side effects: writes exports/fybroc_base_pump_pricing.json. Prints the
candidate count, issue count and each issue. No database access.

Run: uv run python scripts/compile_fybroc_base_pump_pricing.py

Exit code: 0 unless the compiler raises; reported issues do not change it.
"""
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Make repository-root packages such as "src" importable
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


from src.compiler.pricing_metadata_compiler import (
    compile_base_pump_pricing,
    save_report,
)


workbook_path = (
    PROJECT_ROOT
    / "workbooks"
    / "Fybroc"
    / "Price Estimator-Fybroc.xlsm"
)

profile_path = (
    PROJECT_ROOT
    / "config"
    / "pricing_profiles"
    / "fybroc_base_pump.json"
)

output_path = (
    PROJECT_ROOT
    / "exports"
    / "fybroc_base_pump_pricing.json"
)


report = compile_base_pump_pricing(
    workbook_path,
    profile_path,
)

save_report(
    report,
    output_path,
)


print("=" * 80)
print("M021.1 FYBROC BASE PUMP PRICING COMPILER")
print("=" * 80)
print(f"Candidates : {report.candidate_count}")
print(f"Issues     : {report.issue_count}")
print(f"Output     : {output_path}")

for issue in report.issues:
    print(
        f"{issue.severity}: "
        f"{issue.issue_code}: "
        f"{issue.message}"
    )
