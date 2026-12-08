"""Compile the Fybroc defined-name option sets into report files.

Purpose: run the defined-name option compiler for Fybroc so each defined-name
field and its options are listed with any issues found.

Source / inputs: exports/workbook_discovery.json (workbook discovery output) and
config/option_profiles/fybroc_defined_names.json (option profile), processed by
src.compiler.defined_name_option_compiler.compile_defined_name_options.

Outputs / side effects: writes exports/fybroc_defined_name_options.json and the
CSV exports (via save_csv) into exports/. Prints field, option and issue counts.
No database access.

Run: uv run python scripts/compile_fybroc_defined_name_options.py

Exit code: non-zero (SystemExit with a message) if any recorded issue has
severity "Error"; otherwise 0.
"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.compiler.defined_name_option_compiler import (
    compile_defined_name_options,
    save_csv,
    save_json,
)


def main() -> None:
    report = compile_defined_name_options(
        project_root=PROJECT_ROOT,
        discovery_path=PROJECT_ROOT
        / "exports"
        / "workbook_discovery.json",
        profile_path=PROJECT_ROOT
        / "config"
        / "option_profiles"
        / "fybroc_defined_names.json",
    )

    output = (
        PROJECT_ROOT
        / "exports"
        / "fybroc_defined_name_options.json"
    )

    save_json(report, output)
    save_csv(report, PROJECT_ROOT / "exports")

    print(f"Fields compiled: {report.field_count}")
    print(f"Options compiled: {report.option_count}")
    print(f"Issues recorded: {report.issue_count}")
    print(f"Report written to: {output}")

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
