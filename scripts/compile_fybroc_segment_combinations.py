"""Compile the Fybroc segment-combination report from the workbook discovery.

Purpose: turn the discovered workbook structure into the Fybroc segment
combinations (candidate part-number segment value combinations) and record any
issues found while compiling.

Source / inputs: exports/workbook_discovery.json and
config/segment_profiles/fybroc_segment_combinations.json, processed by
src.compiler.segment_combination_compiler.

Outputs / side effects: writes exports/fybroc_segment_combinations.json plus
exports/segment_combination_candidates.csv and
exports/segment_combination_issues.csv. No database access. The script adds the
repository root to sys.path itself.

Run:
    uv run python scripts/compile_fybroc_segment_combinations.py

Exit code: 0 unless the report contains an issue with severity "Error", in
which case it exits non-zero with a message giving the error count.
"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.compiler.segment_combination_compiler import (
    compile_segment_combinations,
    save_csv,
    save_json,
)


def main() -> None:
    report = compile_segment_combinations(
        project_root=PROJECT_ROOT,
        discovery_path=PROJECT_ROOT
        / "exports"
        / "workbook_discovery.json",
        profile_path=PROJECT_ROOT
        / "config"
        / "segment_profiles"
        / "fybroc_segment_combinations.json",
    )

    report_path = (
        PROJECT_ROOT
        / "exports"
        / "fybroc_segment_combinations.json"
    )

    save_json(report, report_path)
    save_csv(report, PROJECT_ROOT / "exports")

    print(f"Segments compiled: {report.segment_count}")
    print(f"Combinations compiled: {report.combination_count}")
    print(f"Issues recorded: {report.issue_count}")
    print(f"Report written to: {report_path}")

    error_issues = [
        issue
        for issue in report.issues
        if issue.severity == "Error"
    ]
    if error_issues:
        raise SystemExit(
            f"Compilation completed with {len(error_issues)} error(s)."
        )


if __name__ == "__main__":
    main()
