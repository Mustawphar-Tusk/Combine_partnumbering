"""Publish the combined FYBROC configuration pricing compilation into the database.

Purpose: load a compiled pricing JSON (M022.5) into PumpConfiguratorDB as a new
price book version via src.pricing_engine.publisher.publish_compiled_pricing.

Source / inputs: --input (default exports/fybroc_configuration_pricing.json,
relative to the repository root), --version-code and --effective-from
(YYYY-MM-DD), both required.

Outputs / side effects: writes to the pricing tables of PumpConfiguratorDB (load
batch, price book version, published rules and conditions, as performed by the
publisher). Prints the batch/version IDs and found / call-for-price counts.

Run: $env:PYTHONPATH="."; uv run python scripts/publish_fybroc_combined_pricing.py --version-code <code> --effective-from <YYYY-MM-DD>

Exit code: 0 unless argument parsing or the publisher raises.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
import argparse
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(
        0,
        str(PROJECT_ROOT),
    )


from src.pricing_engine.publisher import (
    publish_compiled_pricing,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Publish the combined FYBROC configuration "
            "pricing compilation into PumpConfiguratorDB."
        )
    )

    parser.add_argument(
        "--version-code",
        required=True,
    )

    parser.add_argument(
        "--effective-from",
        required=True,
        help="YYYY-MM-DD",
    )

    parser.add_argument(
        "--input",
        default=(
            "exports/"
            "fybroc_configuration_pricing.json"
        ),
    )

    arguments = parser.parse_args()

    compilation_path = (
        PROJECT_ROOT
        / arguments.input
    )

    effective_from = (
        date.fromisoformat(
            arguments.effective_from
        )
    )

    publication = publish_compiled_pricing(
        compilation_path,
        version_code=(
            arguments.version_code
        ),
        effective_from=(
            effective_from
        ),
    )

    print("=" * 80)
    print(
        "M022.5 FYBROC COMBINED PRICING PUBLICATION"
    )
    print("=" * 80)

    print(
        f"Load Batch ID        : "
        f"{publication.load_batch_id}"
    )
    print(
        f"Price Book ID        : "
        f"{publication.price_book_id}"
    )
    print(
        f"Price Book Version ID: "
        f"{publication.price_book_version_id}"
    )
    print(
        f"Version Code         : "
        f"{publication.version_code}"
    )
    print(
        f"Family               : "
        f"{publication.family_code}"
    )
    print(
        f"Currency             : "
        f"{publication.currency_code}"
    )
    print(
        f"Staged               : "
        f"{publication.staged_count}"
    )
    print(
        f"Published Rules      : "
        f"{publication.published_rule_count}"
    )
    print(
        f"Published Conditions : "
        f"{publication.published_condition_count}"
    )
    print(
        f"Found                : "
        f"{publication.found_count}"
    )
    print(
        f"Call For Price       : "
        f"{publication.call_for_price_count}"
    )


if __name__ == "__main__":
    main()
