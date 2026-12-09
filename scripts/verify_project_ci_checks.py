"""Purpose: the two non-test checks the CI workflow runs: every sql/*.sql file is a
non-empty UTF-8 file, and the API application modules import. Kept in a script because
quoting a multi-line `python -c` through the CI shell (PowerShell) breaks.
Source / inputs: sql/*.sql; the modules src.api.app, src.api.v2_routes, src.api.auth.
Outputs / side effects: read-only. Prints one line per SQL file and "All imports OK".
Run: $env:PYTHONPATH="."; uv run python scripts/verify_project_ci_checks.py
Exit code: 0 iff every check passes.
"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SQL_FOLDER = PROJECT_ROOT / "sql"


def check_sql_files() -> int:
    sql_files = sorted(SQL_FOLDER.glob("*.sql"))
    failed_count = 0
    for sql_file in sql_files:
        try:
            content = sql_file.read_text(encoding="utf-8-sig")  # some files carry a BOM
        except UnicodeDecodeError as error:
            print(f"  FAIL: {sql_file.name} is not valid UTF-8 ({error})")
            failed_count += 1
            continue
        if not content.strip():
            print(f"  FAIL: {sql_file.name} is empty")
            failed_count += 1
            continue
        print(f"  OK: {sql_file.name} ({len(content)} chars)")
    print(f"{len(sql_files) - failed_count} of {len(sql_files)} SQL files valid.")
    return failed_count


def check_imports() -> int:
    sys.path.insert(0, str(PROJECT_ROOT))
    try:
        from src.api.app import create_app  # noqa: F401
        from src.api.auth import get_current_user  # noqa: F401
        from src.api.v2_routes import router_v2  # noqa: F401
    except Exception as error:  # report any import-time failure as a failed check
        print(f"  FAIL: application import failed: {error!r}")
        return 1
    print("All imports OK")
    return 0


def main() -> int:
    failed_count = check_sql_files() + check_imports()
    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
