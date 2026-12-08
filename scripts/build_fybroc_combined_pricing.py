"""Merge the compiled Fybroc base-pump and seal pricing into one compilation.

Purpose: combine the two separately compiled pricing JSON files into the single
Fybroc configuration pricing compilation that the publishers consume, then print
a summary (candidate / condition / issue counts, by component, by status).

Source / inputs: exports/fybroc_base_pump_pricing.json and
exports/fybroc_seal_pricing.json (merged by
src.pricing_engine.compilation_merge.merge_compiled_pricing).

Outputs / side effects: writes exports/fybroc_configuration_pricing.json. No
database access. The script adds the repository root to sys.path itself.

Run:
    uv run python scripts/build_fybroc_combined_pricing.py

Exit code: 0 on success; any exception (for example a missing input file) ends
the script with a traceback and a non-zero code.
"""
from __future__ import annotations

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]

if str(ROOT) not in sys.path:
    sys.path.insert(
        0,
        str(ROOT),
    )


from src.pricing_engine.compilation_merge import (
    merge_compiled_pricing,
    save_combined_compilation,
)


input_paths = (
    ROOT
    / "exports"
    / "fybroc_base_pump_pricing.json",
    ROOT
    / "exports"
    / "fybroc_seal_pricing.json",
)

output_path = (
    ROOT
    / "exports"
    / "fybroc_configuration_pricing.json"
)


combined_compilation = merge_compiled_pricing(
    input_paths
)

save_combined_compilation(
    combined_compilation,
    output_path,
)


print("=" * 80)
print(
    "M022.5 FYBROC COMBINED PRICING COMPILATION"
)
print("=" * 80)

print(
    f"Candidates         : "
    f"{combined_compilation['candidate_count']}"
)
print(
    f"Conditions         : "
    f"{combined_compilation['condition_count']}"
)
print(
    f"Issues             : "
    f"{combined_compilation['issue_count']}"
)
print(
    f"Family             : "
    f"{combined_compilation['family_code']}"
)
print(
    f"Currency           : "
    f"{combined_compilation['currency_code']}"
)
print(
    f"Source workbook    : "
    f"{combined_compilation['source_workbook']}"
)

print()
print("By component:")
for (
    component,
    count,
) in combined_compilation[
    "component_counts"
].items():
    print(
        f"  {component:<20} "
        f"{count}"
    )

print()
print("By status:")
for (
    status,
    count,
) in combined_compilation[
    "status_counts"
].items():
    print(
        f"  {status:<20} "
        f"{count}"
    )

print()
print(
    f"Output             : "
    f"{output_path}"
)
