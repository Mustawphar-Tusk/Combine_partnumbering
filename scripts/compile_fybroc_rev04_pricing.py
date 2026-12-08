"""Compile Fybroc Rev0.4 pricing into a publisher-ready compilation JSON.

Purpose: extracts the pricing blocks defined by the Rev0.4 pricing profile into
candidate price rules in the shape src/pricing_engine/publisher.py consumes
({issue_count, candidates:[...]}). By default it compiles the PHASE A block set
(BASE_PUMP + SEAL). --phase b (or --all) also compiles the full component set
(Phase B), which adds the remaining blocks + motor tables via the profile's
phase_b_blocks / phase_b_motor_tables. C/F rows are kept for every block (the UI
shows them explicitly), except the motor tables, where only priced rows are kept
(see the motor loop). 'n/a' cells are never published.

Source / inputs: config/pricing_profiles/fybroc_rev04.json (profile) and the
workbook it names in "source_workbook" (Fybroc Configuration Rev0.4.xlsx). The
workbook is read only, through a disposable temporary copy, so the authoritative
file is never touched or locked.

Outputs / side effects: writes exports/fybroc_rev04_pricing.json. The temporary
workbook copy is deleted afterwards. No database access. Prints per-block candidate
counts and totals.

Run:
  uv run python scripts/compile_fybroc_rev04_pricing.py                 # phase A
  uv run python scripts/compile_fybroc_rev04_pricing.py --all           # phase A + B

Exit code: 0 on success; exits with a message if a profile block is not found on its
sheet.
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

from src.compiler.fybroc_rev04_pricing_compiler import (
    detect_blocks,
    extract_block_candidates,
    extract_motor_candidates,
    find_block,
)

ROOT = Path(__file__).resolve().parents[1]


class _Cell:
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class _Grid:
    """In-memory worksheet slice that supports worksheet.cell(row, column).value,
    worksheet.title, worksheet.max_row, worksheet.max_column. Populated by ONE sequential read in
    read-only mode (fast), so the block extractor's random cell access is O(1)
    dict lookups instead of slow openpyxl read-only random access."""

    def __init__(self, title: str, rows: list[tuple], max_col: int):
        self.title = title
        # store as dict[(r,c)] -> value ; rows is 1-based list of row tuples
        self._data: dict[tuple[int, int], object] = {}
        self.max_row = len(rows)
        self.max_column = max_col
        for row_index, row in enumerate(rows, start=1):
            for column_index, cell_value in enumerate(row, start=1):
                if cell_value is not None:
                    self._data[(row_index, column_index)] = cell_value

    def cell(self, row: int, column: int) -> _Cell:
        return _Cell(self._data.get((row, column)))


def materialize(worksheet, max_rows: int, max_col: int) -> _Grid:
    """Read the first `max_rows` rows x `max_col` cols of a read-only worksheet
    in a single sequential pass."""
    rows: list[tuple] = []
    for i, row in enumerate(worksheet.iter_rows(min_row=1, max_row=max_rows,
                                         max_col=max_col, values_only=True)):
        rows.append(row)
    return _Grid(worksheet.title, rows, max_col)


def _load_profile() -> dict:
    return json.loads(
        (ROOT / "config" / "pricing_profiles" / "fybroc_rev04.json").read_text(encoding="utf-8")
    )


# Per-sheet read caps (rows, cols). Pricing blocks live in the first few thousand
# rows; the Motor tables (Phase B) are read separately with their own streaming.
SHEET_CAPS = {
    "1500 Pricing": (7000, 126),
    "5500 Pricing": (52500, 77),
    "All Series Pricing": (70, 12),
    "1500 Motors": (145000, 14),
    "5500 Motors": (151000, 14),
}


def compile_blocks(workbook, profile: dict, block_specs: list[dict]) -> list[dict]:
    workbook_name = profile["workbook_name"]
    candidates: list[dict] = []
    seen_blocks: set[tuple[str, str]] = set()
    grids: dict[str, _Grid] = {}
    for spec in block_specs:
        sheet = spec["sheet"]
        if sheet not in grids:
            row_cap, column_cap = SHEET_CAPS.get(sheet, (7000, 60))
            print(f"  [materialize] {sheet} ({row_cap}x{column_cap}) ...")
            grids[sheet] = materialize(workbook[sheet], row_cap, column_cap)
        worksheet = grids[sheet]
        blocks = detect_blocks(worksheet, max_col=worksheet.max_column)
        block = find_block(blocks, spec["description_contains"])
        if block is None:
            raise SystemExit(
                f"Block {spec['description_contains']!r} not found on {sheet!r}"
            )
        # Guard against accidentally compiling the same block + key shape twice.
        # One block may legitimately feed several specs with different keys
        # (5500 base: by Length and by Setting).
        key = (sheet, block.description or "", tuple(spec["condition_fields"]))
        if (key, spec["component_code"]) in seen_blocks:
            continue
        seen_blocks.add((key, spec["component_code"]))

        rows = extract_block_candidates(
            worksheet, block,
            component_code=spec["component_code"],
            condition_fields=spec["condition_fields"],
            workbook_name=workbook_name,
            row_filter=spec.get("row_filter"),
            price_header=spec.get("price_header", "Price"),
            required_fields=spec.get("required_fields"),
            field_aliases=spec.get("field_aliases"),
            lookup_value_header=spec.get("lookup_value_header"),
        )
        print(f"  {sheet} :: {block.description!r} -> {spec['component_code']}: "
              f"{len(rows)} candidates")
        candidates.extend(rows)
    return candidates


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=["a", "b"], default="a")
    parser.add_argument("--all", action="store_true", help="phase A + B")
    args = parser.parse_args()

    profile = _load_profile()
    source_path = ROOT / profile["source_workbook"]
    temp_dir = Path(tempfile.mkdtemp(prefix="rev04pub_"))
    temp_workbook_path = temp_dir / source_path.name
    shutil.copy2(source_path, temp_workbook_path)

    try:
        # read_only=True is fast for the SINGLE sequential pass materialize()
        # does; the block extractor then works against the in-memory _Grid.
        workbook = openpyxl.load_workbook(str(temp_workbook_path), read_only=True, data_only=True)
        specs = list(profile["phase_a_blocks"])
        if args.phase == "b" or args.all:
            specs += list(profile.get("phase_b_blocks", []))
        print(f"Compiling {len(specs)} block spec(s) from {source_path.name} ...")
        candidates = compile_blocks(workbook, profile, specs)

        # Motor flat tables (Phase B only) - large; materialize sequentially.
        if args.phase == "b" or args.all:
            for motor_table in profile.get("phase_b_motor_tables", []):
                sheet = motor_table["sheet"]
                row_cap, column_cap = SHEET_CAPS.get(sheet, (151000, 14))
                print(f"  [materialize motor] {sheet} ({row_cap}x{column_cap}) ...")
                grid = materialize(workbook[sheet], row_cap, column_cap)
                rows = extract_motor_candidates(
                    grid, series=motor_table["series"],
                    workbook_name=profile["workbook_name"],
                    component_code=motor_table["component_code"],
                )
                # Motor tables are a full cross-product (~144k rows) and ~99.9% C/F.
                # An unmatched motor already resolves to C/F at runtime, so only
                # the priced motor rows are kept. Every other block keeps its C/F
                # rows so the UI shows them explicitly.
                priced = [candidate for candidate in rows if candidate["pricing_status"] == "found"]
                print(f"  {sheet} -> {motor_table['component_code']} ({motor_table['series']}): "
                      f"{len(priced)} priced of {len(rows)} rows (C/F rows not kept)")
                candidates.extend(priced)
        workbook.close()
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    # De-duplicate exact duplicate candidates (same component + conditions).
    # Series-less blocks are scoped by their worksheet later (merge step), so
    # the worksheet is part of the key: identical rows on the 1500 and 5500
    # sheets are both kept.
    def build_candidate_key(candidate):
        conditions = tuple((condition["field_code"], condition["comparison_value"]) for condition in candidate["conditions"])
        sheet = candidate["worksheet_name"] if not candidate.get("series_code") else None
        return (candidate["component_code"], candidate.get("series_code"), sheet, conditions)
    unique = {}
    duplicate_count = 0
    for candidate in candidates:
        candidate_key = build_candidate_key(candidate)
        if candidate_key in unique:
            duplicate_count += 1
            continue
        unique[candidate_key] = candidate
    candidates = list(unique.values())

    compilation = {
        "artifact": "FYBROC_REV04_PRICING",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "source_workbook": profile["source_workbook"],
        "issue_count": 0,
        "candidate_count": len(candidates),
        "duplicates_removed": duplicate_count,
        "candidates": candidates,
    }
    exports = ROOT / "exports"
    exports.mkdir(exist_ok=True)
    out_path = exports / "fybroc_rev04_pricing.json"
    out_path.write_text(json.dumps(compilation, indent=2, default=str), encoding="utf-8")

    counts_by_component: dict[str, int] = {}
    for candidate in candidates:
        counts_by_component[candidate["component_code"]] = counts_by_component.get(candidate["component_code"], 0) + 1
    print(f"\nWrote {out_path}")
    print(f"  candidates: {len(candidates)}  duplicates_removed: {duplicate_count}")
    print(f"  by component: {counts_by_component}")


if __name__ == "__main__":
    raise SystemExit(main())
