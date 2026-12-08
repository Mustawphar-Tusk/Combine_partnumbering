"""Profile the option sources (named ranges, validations, option tables) of the workbooks.

Purpose: classify where each workbook's selectable options come from, so later
compilers know which source feeds which field, and record any issues found.

Source / inputs: exports/workbook_discovery.json and
config/option_source_profile.json, processed by
src.compiler.option_source_profiler.

Outputs / side effects: writes exports/option_source_profile.json plus
exports/option_source_named_ranges.csv, option_source_validations.csv,
option_source_table_candidates.csv and option_source_profile_issues.csv. No
database access. The script adds the repository root to sys.path itself.

Run:
    uv run python scripts/profile_option_sources.py

Exit code: 0 unless the report contains an issue with severity "Error", in
which case it exits non-zero with a message giving the error count.
"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.compiler.option_source_profiler import (
    profile_option_sources,
    save_csv,
    save_json,
)


def main() -> None:
    report = profile_option_sources(
        project_root=PROJECT_ROOT,
        discovery_path=PROJECT_ROOT
        / "exports"
        / "workbook_discovery.json",
        profile_path=PROJECT_ROOT
        / "config"
        / "option_source_profile.json",
    )

    report_path = PROJECT_ROOT / "exports" / "option_source_profile.json"
    save_json(report, report_path)
    save_csv(report, PROJECT_ROOT / "exports")

    print(f"Named ranges found: {report.named_range_count}")
    print(f"Validations found: {report.validation_count}")
    print(f"Option table candidates found: {report.option_table_count}")
    print(f"Issues recorded: {report.issue_count}")
    print(f"Report written to: {report_path}")

    error_issues = [
        issue for issue in report.issues
        if issue.severity == "Error"
    ]
    if error_issues:
        raise SystemExit(
            f"Profiling completed with {len(error_issues)} error(s)."
        )


if __name__ == "__main__":
    main()
