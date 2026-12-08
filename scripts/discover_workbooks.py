"""Discover the workbooks declared in each family's manifest and report their status.

Purpose: confirm that every workbook role listed in the family manifests exists on
disk, and record what was found.
Source / inputs: config/workbook_manifests/*.json (all families), and the workbook
files those manifests point to under the project root (current working directory).
Outputs / side effects: writes exports/workbook_discovery.json; prints one line per
workbook record. No database access.
Run: uv run python scripts/discover_workbooks.py   (from the project root; needs
$env:PYTHONPATH="." so `src` imports resolve)
Exit code: non-zero (SystemExit with message) if any record is "missing" or "error";
0 otherwise.
"""
from pathlib import Path
from src.compiler.manifest_loader import load_all_manifests
from src.compiler.workbook_discovery import discover_all, save_report

project_root = Path.cwd()
manifests = load_all_manifests(project_root / "config" / "workbook_manifests")
report = discover_all(project_root, manifests)
output = project_root / "exports" / "workbook_discovery.json"
save_report(report, output)

print(f"Families discovered: {report.family_count}")
print(f"Workbooks discovered: {report.workbook_count}")
print(f"Report written to: {output}")

errors = [record for record in report.records if record.discovery_status in {"missing", "error"}]
for record in report.records:
    print(f"[{record.discovery_status.upper()}] {record.family_code} | {record.role} | {record.file_name or '<missing>'}")

if errors:
    raise SystemExit(f"Discovery completed with {len(errors)} error/missing record(s).")
