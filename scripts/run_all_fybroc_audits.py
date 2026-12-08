"""Run every Fybroc correction audit and report one PASS/FAIL summary (regression gate).

Purpose: consolidated correction-regression runner. It runs every audit that guards a completed correction, in one command, and reports
a single PASS/FAIL summary. This is the alignment gate: run it at every milestone
boundary (and before declaring anything done) to prove that new work has NOT
regressed any prior correction. Exit code is non-zero if ANY audit fails.

Source / inputs: the audit scripts listed below, run as child processes from the
project root with the current Python interpreter (each reads its own sources).

Audits:
  1. audit_selections_vs_db.py   - DB-only. Selections X/STD applicability vs DB,
                                    V6 flange authority, STD defaults.
  2. audit_feasible_constraints.py - API. Feasible-constraint fail-closed
                                    (NOT-ALLOWED / ALLOW-LIST) + valid walks.
  3. audit_motor_constraints.py  - API. All 4 Motor Constraint relationships.
  4. audit_identifier_parity.py  - API. PN/SKU identity + python==sql parity.
  5. audit_bom_engine.py         - API. BOM generation + signature parity.
  6. audit_quote_engine.py       - API. Quote engine line/total integrity.
  7. audit_free_config.py        - API. Free-edit resolve-state: STD seed,
                                    omni-directional allowable, non-destructive
                                    upstream correction, invalidation reporting.
  8. audit_fybroc_pricing.py     - DB + API. Every Rev0.4 '1500 Pricing',
                                    '1500 Motors' and 'All Series Pricing' row is
                                    published as the sheet states (price / 0 STD /
                                    C/F / n/a) and the resolve API shows it.
                                    (The former audit_fybroc_motor_cpq.py was
                                    retired: engineering removed the CPQ
                                    Conversion column from '1500 Motors'.)
  9. audit_fybroc_5500_pricing.py - DB + API. Every Rev0.4 '5500 Pricing' and
                                    '5500 Motors' row (base by size + setting /
                                    length, setting groups, shaft x sleeve,
                                    tailpipe, coupling, flush, testing, flange,
                                    mounting plate, wetted hardware) is published
                                    as the sheet states and the resolve API shows it.

The API-dependent audits need the FastAPI server on 127.0.0.1:8080. This runner
detects whether it is already up; if not, it starts a temporary local instance
for the duration of the run and shuts it down afterward.

Outputs / side effects: writes no files itself. If nothing answers on
127.0.0.1:8080/docs it starts a temporary uvicorn process (PYTHONPATH=".",
CONFIGURATION_TOKEN_SECRET defaulted) and terminates it afterwards. The child audits
may write and clean up database rows (e.g. audit_quote_engine.py). Prints each
audit's output and "--> <audit>: PASS|FAIL (exit N)" lines, then the summary and
"RESULT: ALL CORRECTIONS INTACT" or "RESULT: REGRESSION DETECTED ...".

Run (port 8080 free, or an API already running there):
  uv run python scripts/run_all_fybroc_audits.py

Exit code: 0 iff every audit exits 0 (all corrections intact), otherwise 1.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON_EXECUTABLE = sys.executable
API_HEALTH = "http://127.0.0.1:8080/docs"

DB_ONLY_AUDITS = ["audit_selections_vs_db.py"]
API_AUDITS = ["audit_feasible_constraints.py", "audit_motor_constraints.py",
              "audit_identifier_parity.py", "audit_bom_engine.py",
              "audit_quote_engine.py", "audit_free_config.py",
              "audit_fybroc_pricing.py", "audit_fybroc_5500_pricing.py"]


def is_api_up() -> bool:
    try:
        with urllib.request.urlopen(API_HEALTH, timeout=5) as response:
            return response.status == 200
    except Exception:
        return False


def run_audit(script: str) -> bool:
    print("\n" + "=" * 92)
    print(f"RUNNING: {script}")
    print("=" * 92)
    proc = subprocess.run([PYTHON_EXECUTABLE, str(ROOT / "scripts" / script)], cwd=str(ROOT))
    is_passed = proc.returncode == 0
    print(f"--> {script}: {'PASS' if is_passed else 'FAIL'} (exit {proc.returncode})")
    return is_passed


def main() -> int:
    results: dict[str, bool] = {}

    # 1. DB-only audits (no server needed)
    for audit_script in DB_ONLY_AUDITS:
        results[audit_script] = run_audit(audit_script)

    # 2. API-dependent audits: ensure a server is available
    api_process = None
    if is_api_up():
        print("\n[info] Reusing already-running API on 127.0.0.1:8080")
    else:
        print("\n[info] Starting a temporary local API for the audit run...")
        env = dict(os.environ)
        env.setdefault("CONFIGURATION_TOKEN_SECRET",
                       "local-dev-configuration-token-secret-0123456789")
        env["PYTHONPATH"] = "."
        api_process = subprocess.Popen(
            [PYTHON_EXECUTABLE, "-m", "uvicorn", "src.api.app:app",
             "--host", "127.0.0.1", "--port", "8080"],
            cwd=str(ROOT), env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(40):
            if is_api_up():
                break
            time.sleep(1)
        if not is_api_up():
            print("[error] temporary API failed to start; API audits will fail")

    try:
        for audit_script in API_AUDITS:
            results[audit_script] = run_audit(audit_script)
    finally:
        if api_process is not None:
            api_process.terminate()
            try:
                api_process.wait(timeout=10)
            except Exception:
                api_process.kill()
            print("\n[info] temporary API shut down")

    # Summary
    print("\n" + "=" * 92)
    print("FYBROC CORRECTION-REGRESSION SUMMARY")
    print("=" * 92)
    for audit_script, is_passed in results.items():
        print(f"  [{'PASS' if is_passed else 'FAIL'}] {audit_script}")
    all_passed = all(results.values())
    print("=" * 92)
    print("RESULT: ALL CORRECTIONS INTACT" if all_passed else "RESULT: REGRESSION DETECTED — a prior correction broke")
    print("=" * 92)
    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
