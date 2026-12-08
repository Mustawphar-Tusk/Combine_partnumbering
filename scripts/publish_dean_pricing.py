"""Purpose: D120 - publish the compiled Dean pricing (exports/dean_pricing_matrix.json) into
PumpConfiguratorDB for the DEAN family.
Source / inputs: compiled pricing JSON (default exports/dean_pricing_matrix.json,
override with --input); requires --version-code and --effective-from.

Outputs / side effects: WRITES to PumpConfiguratorDB (DEAN_STANDARD PriceBook, new
current PriceBookVersion, price rules/conditions); prints a publication summary.

Run:
  uv run python scripts/publish_dean_pricing.py --version-code DEAN-MATRIX-20260826-V1 \
         --effective-from 2026-08-26

Exit code: 0 on success; non-zero if publishing raises.


Reuses the existing pricing publisher (src/pricing_engine/publisher.py). Publishing
@FamilyCode='DEAN' creates/uses the DEAN_STANDARD PriceBook (PumpFamilyId=1) and a
new PriceBookVersion set IsCurrent=1, superseding the empty DEV1 seed. Fybroc's
FYBROC_STANDARD pricebook/version is untouched (family-scoped at PriceBook level).
"""
from pathlib import Path
from datetime import date
import argparse
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.pricing_engine.publisher import publish_compiled_pricing


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish Dean pricing into PumpConfiguratorDB.")
    parser.add_argument("--version-code", required=True)
    parser.add_argument("--effective-from", required=True, help="YYYY-MM-DD")
    parser.add_argument("--input", default="exports/dean_pricing_matrix.json")
    arguments = parser.parse_args()

    publication_result = publish_compiled_pricing(
        PROJECT_ROOT / arguments.input,
        version_code=arguments.version_code,
        effective_from=date.fromisoformat(arguments.effective_from),
    )

    print("=" * 80)
    print("D120 DEAN PRICING PUBLICATION")
    print("=" * 80)
    print(f"Load Batch ID         : {publication_result.load_batch_id}")
    print(f"Price Book ID         : {publication_result.price_book_id}")
    print(f"Price Book Version ID : {publication_result.price_book_version_id}")
    print(f"Version Code          : {publication_result.version_code}")
    print(f"Family                : {publication_result.family_code}")
    print(f"Currency              : {publication_result.currency_code}")
    print(f"Published rule count  : {publication_result.published_rule_count}")
    print(f"Published condition ct: {publication_result.published_condition_count}")
    print(f"Found                 : {publication_result.found_count}")
    print(f"Call-for-price        : {publication_result.call_for_price_count}")


if __name__ == "__main__":
    main()
