"""Compile Fybroc series/field/option constraint candidates.


Purpose: build the series-option constraint candidates (fields, unique options,
series-option relations, STD defaults) from the workbook discovery output and
the constraint profile, then save the report.


Source / inputs: exports/workbook_discovery.json and
config/constraint_profiles/fybroc_series_field_options.json.


Outputs / side effects: writes the candidate JSON/CSV files into exports/ via
src.compiler.series_constraint_compiler.save_report (including
fybroc_series_constraint_candidates.json). Prints the summary counts. No
database access.

Run: $env:PYTHONPATH="."; uv run python scripts/compile_fybroc_series_constraints.py
(the script imports `src`, so run from the repository root.)


Exit code: 0 unless the report contains Error-severity issues, in which case it
exits with a message naming the error count.
"""

from __future__ import annotations

from pathlib import Path

from src.compiler.series_constraint_compiler import (
    compile_series_constraints,
    save_report,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    report = compile_series_constraints(
        project_root=PROJECT_ROOT,
        discovery_path=(
            PROJECT_ROOT
            / "exports"
            / "workbook_discovery.json"
        ),
        profile_path=(
            PROJECT_ROOT
            / "config"
            / "constraint_profiles"
            / "fybroc_series_field_options.json"
        ),
    )

    save_report(
        report,
        PROJECT_ROOT / "exports",
    )

    print(f"Fields compiled: {report.field_count}")
    print(f"Unique field options: {report.option_count}")
    print(f"Series-option relations: {report.relation_count}")
    print(f"Standard (STD) defaults: {report.standard_count}")
    print(f"Issues recorded: {report.issue_count}")

    errors = [
        issue
        for issue in report.issues
        if issue.severity == "Error"
    ]

    if errors:
        raise SystemExit(
            f"Compilation completed with {len(errors)} error(s)."
        )


if __name__ == "__main__":
    main()
