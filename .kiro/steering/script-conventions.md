# Script conventions

**Status:** always-on. Applies to every Python script in `scripts/` that is
created or edited (loaders, compilers, publishers, audits, tools). The goal is
that any script can be read top to bottom without decoding names.

## File names
- Keep existing file names (the gate, docs and restore commands depend on them).
- A NEW script is named `<verb>_<family>_<subject>.py`, e.g.
  `load_dean_motor_numbering.py`, `audit_fybroc_pricing.py`. Verbs in use:
  `load`, `compile`, `publish`, `audit`, `verify`, `build`, `export`, `install`.
  No milestone codes (`d110_`, `m022_`) or version suffixes (`_v01`) in new names.

## Module header (every script)
The first statement is a docstring that states, in this order:
1. **Purpose** - one or two sentences: what the script does and why.
2. **Source / inputs** - workbook + sheet + cell range, JSON file, or DB tables read.
3. **Outputs / side effects** - files written, DB tables written, or "read-only".
4. **Run** - the exact command, e.g. `uv run python scripts/<name>.py` (plus
   `$env:PYTHONPATH="."` and "API on 127.0.0.1:8080" when needed).
5. **Exit code** - for audits: "0 iff every check passes".

## Names
- Say what the thing is. No one- or two-letter names except `i`/`j` loop
  indexes and `_` for an ignored value. Write out common shorthand:

  | Avoid | Use |
  |---|---|
  | `c`, `cur`, `cn`, `conn` (ambiguous) | `cursor`, `connection` |
  | `r`, `row_` | `row`, `price_row`, `rule_row` |
  | `ws`, `wb` | `worksheet`, `workbook` |
  | `d`, `j`, `res` | `response`, `payload`, `model` |
  | `sel`, `opts`, `cf` | `selections`, `options_by_field`, `current_field` |
  | `P`, `F`, `ok()` counters | `passed_count`, `failed_count`, `check()` |
  | `n()`, `_s()`, `ci()` | `normalize_value()`, `clean_text()`, `column_index()` |
- Functions are verbs: `read_price_rules()`, `load_seal_options()`,
  `check_base_price()`. Booleans read as questions: `is_vertical`,
  `has_seal`. Collections are plural, maps are `<value>_by_<key>`
  (`price_by_size`).
- Constants are UPPER_SNAKE at the top of the file (paths, connection string,
  sheet names, row/column ranges), each with a short comment if not obvious.
- Use the project's domain terms consistently: `series`, `size`, `option`,
  `field_code`, `price_rule`, `price_book_version`, `configured_product`,
  `part_number`, `sku`, `family` (DEAN / FYBROC).

## Structure
- Order: docstring, imports, constants, helper functions, `main()`,
  `if __name__ == "__main__": raise SystemExit(main())`.
- One job per function; keep functions short enough to read on one screen.
- Comments explain *why* (source rule, engineering decision), not *what*.

## Behaviour-preserving edits
- When renaming for readability only, do not change logic, SQL text, printed
  result lines that other scripts parse (e.g. `RESULT:`, `ALL CORRECTIONS
  INTACT`), command-line options, or names other modules import.
- Verify with `py_compile` + `pyflakes`, and run the read-only audits that cover
  the script. Scripts that write to the database are not re-run just to test a
  rename.
