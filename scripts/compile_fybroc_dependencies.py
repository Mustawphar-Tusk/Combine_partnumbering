"""Compile the Fybroc dependency candidates and report issues.

Purpose: runs the Fybroc dependency compiler (src.compiler.fybroc_dependency_compiler)
and fails the run when it records any issue with severity "Error".

Source / inputs: config/dependency_profiles/fybroc_dependency_compiler.json (the
profile names the workbook sources the compiler reads).

Outputs / side effects: writes exports/fybroc_dependency_candidates.json,
exports/fybroc_dependency_candidates.csv and exports/fybroc_dependency_issues.csv.
Prints candidate, Series/Size/Trim relation, Motor/Modification relation and issue
counts. No database access.

Run:
  uv run python scripts/compile_fybroc_dependencies.py

Exit code: 0 when no Error-severity issue is recorded; otherwise exits with the
message "Compilation produced N error(s)." (non-zero).
"""
from __future__ import annotations

from pathlib import Path

from src.compiler.fybroc_dependency_compiler import (
    compile_dependencies,
    save_report,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    report = compile_dependencies(
        project_root=PROJECT_ROOT,
        profile_path=(
            PROJECT_ROOT
            / "config"
            / "dependency_profiles"
            / "fybroc_dependency_compiler.json"
        ),
    )

    save_report(report, PROJECT_ROOT / "exports")

    print(f"Dependency candidates: {report.candidate_count:,}")
    print(
        "Series/Size/Trim relations: "
        f"{report.trim_relation_count:,}"
    )
    print(
        "Motor/Modification relations: "
        f"{report.motor_modification_relation_count:,}"
    )
    print(f"Issues recorded: {report.issue_count:,}")

    error_issues = [
        issue
        for issue in report.issues
        if issue.severity == "Error"
    ]

    if error_issues:
        raise SystemExit(
            f"Compilation produced {len(error_issues)} error(s)."
        )


if __name__ == "__main__":
    main()
