"""Apply a targeted PERCENT price adjustment to the CURRENT published pricing.

Purpose: thin CLI over the stored procedure price.usp_ApplyPriceAdjustment.

Source / inputs: command-line options (--scope, --percent, --family, --series,
--component, --reason, --by, --apply) and the current price book rows in
price.PriceRule (read by the stored procedure) on localhost / PumpConfiguratorDB.

Outputs / side effects: read-only unless --apply is given. With --apply the
procedure updates price.PriceRule.Amount and writes price.PriceAdjustment and
price.PriceAdjustmentRow. Result sets are printed to stdout.

Run: uv run python scripts/apply_price_adjustment.py --scope FAMILY --family FYBROC --percent 5
(add --apply to commit; see the examples below).

Exit code: 0 on success (preview or apply), 1 if the stored procedure raises a
pyodbc error.

Details: By default it PREVIEWS (dry-run) and
writes nothing; pass --apply to actually change prices. Every real apply is audited
in price.PriceAdjustment + price.PriceAdjustmentRow (per-rule old/new amount), so a
change is traceable and reversible.

Scope / targeting (a pump SERIES is the "parent"; its priced COMPONENTS are the
"children"):
  --scope ALL_FAMILIES                     every family's current price book
  --scope FAMILY   --family FYBROC         one family (all its series + components)
  --scope SERIES   --family FYBROC --series 1500   one family + one series
  [--component SHAFT_MATERIAL]             optional child narrowing (NULL = all components)

Only the CURRENT (IsCurrent) price book version of each in-scope family is touched.
FAMILY / SERIES scopes NEVER cross families; ALL_FAMILIES is the only cross-family scope.

Examples:
  # preview a 5% rise on all Fybroc shaft-material prices
  python scripts/apply_price_adjustment.py --scope FAMILY --family FYBROC --component SHAFT_MATERIAL --percent 5

  # actually apply a 3% rise to every component on Fybroc 1500
  python scripts/apply_price_adjustment.py --scope SERIES --family FYBROC --series 1500 --percent 3 --apply --reason "2026 list adj" --by jdoe

  # preview a 2.5% rise across ALL pumps
  python scripts/apply_price_adjustment.py --scope ALL_FAMILIES --percent 2.5

Component codes (children) include: BASE_PUMP, SEAL, SHAFT_MATERIAL, PUMP_MATERIAL_ADDER,
FLANGE_TYPE, CASING_DRAINS, SUCTION_DISCHARGE_TAPS, GLAND_HARDWARE, CASING_HARDWARE,
POWER_FRAME_HARDWARE, BEARING_OPTION, COUPLING_GUARD, BASEPLATE, BASEPLATE_HARDWARE,
SLEEVE, CYCLONE_SEPARATOR, FLUSH, SEAL_GUARD, PERFORMANCE_TESTING, VIBRATION_TESTING,
SOUND_LEVEL_TESTING, C_FACE_ADAPTOR, COUPLING, MOTOR, TAILPIPE, ... (see price.PriceRule).

Price rows live in price.PriceRule (Amount column); this proc is the supported way to
update them in bulk.
"""
from __future__ import annotations

import argparse
import sys

import pyodbc

CONNECTION_STRING = ("DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;"
                     "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;")


def _print_resultsets(cursor) -> None:
    is_first_resultset = True
    while True:
        if cursor.description is not None:
            column_names = [column_info[0] for column_info in cursor.description]
            rows = cursor.fetchall()
            if is_first_resultset:
                print("\n--- SUMMARY ---")
            else:
                print("\n--- PER-COMPONENT BREAKDOWN ---")
            if rows:
                print(" | ".join(column_names))
                for row in rows:
                    print(" | ".join("" if value is None else str(value) for value in row))
            is_first_resultset = False
        if not cursor.nextset():
            break


def main() -> int:
    argument_parser = argparse.ArgumentParser(description="Apply a targeted percent price adjustment.")
    argument_parser.add_argument("--scope", required=True,
                                 choices=["ALL_FAMILIES", "FAMILY", "SERIES"])
    argument_parser.add_argument("--percent", required=True, type=float,
                                 help="Percent change: 5 => +5%%, -2.5 => -2.5%%.")
    argument_parser.add_argument("--family", default=None, help="Required for FAMILY/SERIES scope.")
    argument_parser.add_argument("--series", default=None, help="Required for SERIES scope.")
    argument_parser.add_argument("--component", default=None,
                                 help="Optional child component code (NULL = all components).")
    argument_parser.add_argument("--reason", default=None)
    argument_parser.add_argument("--by", dest="applied_by", default=None, help="Who applied it.")
    argument_parser.add_argument("--apply", action="store_true",
                                 help="Actually apply. Omit for a dry-run PREVIEW (default).")
    arguments = argument_parser.parse_args()

    dry_run = 0 if arguments.apply else 1
    mode = "APPLY" if arguments.apply else "DRY-RUN (preview only; nothing written)"
    print("=" * 78)
    print(f"PRICE ADJUSTMENT — {mode}")
    print(f"  scope={arguments.scope} family={arguments.family} series={arguments.series} "
          f"component={arguments.component} percent={arguments.percent}")
    print("=" * 78)

    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "EXEC price.usp_ApplyPriceAdjustment "
                "@ScopeType=?, @PercentChange=?, @FamilyCode=?, @SeriesCode=?, "
                "@ComponentCode=?, @Reason=?, @AppliedBy=?, @DryRun=?",
                arguments.scope, arguments.percent, arguments.family, arguments.series, arguments.component,
                arguments.reason, arguments.applied_by, dry_run,
            )
            _print_resultsets(cursor)
        except pyodbc.Error as error:
            print(f"\nERROR: {error.args[1] if len(error.args) > 1 else error}")
            return 1
    finally:
        connection.close()

    if dry_run:
        print("\n(No changes written. Re-run with --apply to commit.)")
    else:
        print("\nApplied. Audit: price.PriceAdjustment / price.PriceAdjustmentRow.")
    return 0


if __name__ == "__main__":
    sys.exit(main())