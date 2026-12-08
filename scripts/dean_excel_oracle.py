"""Purpose: D140 Dean numbering-table oracle: reads the authoritative Alphanumeric Code for an option
ComboString live from the real Dean workbook through Excel COM, so SQL-loaded codes can be checked
against an independent path.
Source / inputs: workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm (WORKBOOK_REL),
the numbering sheets listed in SEGMENT_SHEETS, read through Excel COM
(needs Windows, Excel and pywin32).
Outputs / side effects: read-only. Creates a temporary copy of the workbook and
a hidden Excel instance, both removed by DeanNumberingOracle.close(); also
deletes the stale %LOCALAPPDATA%\\Temp\\gen_py cache.
Run: not run directly. Imported by scripts/dean_oracle_compare.py
(`uv run python scripts/dean_oracle_compare.py`, API on 127.0.0.1:8080), which
calls DeanNumberingOracle.open(), .code_for(segment_code, combo_string) and .close().
Exit code: not applicable (library module).


Roadmap D140 gate: "SQL output matches approved Dean workbook output" via
"Dean workbook COM regression parity."

RE-BASE (2026-08-26): the authoritative workbook is now
`workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm`. Unlike the old
`Dean Data Sheet Rev 2.xlsm`, this workbook is NOT an interactive Smart-Number
configurator - it has NO 'Data Sheet' input sheet and NO 'Smart Number' Part
Number output. It is the AUTHORITATIVE numbering + constraint source: each PN
segment has its own numbering sheet enumerating (option-combo -> Alphanumeric
Code) rows (see PCL_V01 structure + Module1/Module2 VBA).

Therefore the D140 oracle here is a NUMBERING-TABLE oracle: it opens the REAL
workbook via Excel COM and reads, LIVE, the authoritative Alphanumeric Code for a
given option ComboString directly from the workbook's own numbering sheet (the
exact value the workbook itself would emit). dean_oracle_compare.py then drives
the SAME ComboString through the API/SQL resolver and requires the codes match.

This is a genuine COM regression parity check: the SQL-loaded codes
(scripts/load_dean_identifier_to_sql.py) are proved to equal the codes read LIVE
from the workbook via an INDEPENDENT path (Excel COM open + WorksheetFunction /
cell scan), not the openpyxl bulk load the loader used.

COM notes (this Excel + pywin32 combo - see D140 task 1):
  - MUST use PURE DYNAMIC dispatch (win32com.client.dynamic.Dispatch); the
    early-bind gen_py wrappers do NOT expose .Range/.Cells here.
  - Clear the stale gen_py cache once before running (ensure_clean_gen_py()).
  - Workbooks.Open + every cell touch is wrapped in com_retry.

Safety: dedicated hidden Excel instance, DISPOSABLE temp copy only, source
workbook NEVER modified, NO macros run (pure read). Cleaned up in finally.
"""
from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

WORKBOOK_REL = "workbooks/Dean/PumpConfiguration_Logic_0.1.xlsm"

_COM_BUSY = (-2147418111, -2147417846, -2147418110)

# Per-segment numbering-sheet layout (mirrors scripts/load_dean_identifier_to_sql
# SEGMENTS): sheet name, the header row that carries 'Permutation'+'Alphanumeric
# Code', and the segment code. The oracle finds the option columns dynamically
# (strictly between Permutation and Alphanumeric Code) exactly like the loader.
SEGMENT_SHEETS = {
    "WET_END_OPTIONS": {"sheet": "Wet End Numbering", "scan_max": 20},
    "IMPELLER_OPTIONS": {"sheet": "Impeller Numbering", "scan_max": 20},
    "POWER_FRAME_OPTIONS": {"sheet": "Power Frame Numbering", "scan_max": 20},
    "BASEPLATE_OPTIONS": {"sheet": "Baseplate Numbering", "scan_max": 20},
    "FLUSH_PLAN": {"sheet": "Flush Plan Numbering", "scan_max": 40},
    # Motor Frame-Size sub-table: Permutation=S, value=T (Frame Size), code=U.
    "MOTOR_FRAME": {"sheet": "Motor Numbering", "subtable": (18, 19, 20),
                    "header_row": 16},
}


def format_a1_reference(row, col):
    # Converts (row, col) to an A1 cell reference.
    column_letters = ""
    column_number = col
    while column_number > 0:
        column_number, letter_offset = divmod(column_number - 1, 26)
        column_letters = chr(65 + letter_offset) + column_letters
    return f"{column_letters}{row}"


def com_retry(com_call, tries=25, delay=0.4):
    import pythoncom
    last_error = None
    for _ in range(tries):
        try:
            return com_call()
        except pythoncom.com_error as error:  # type: ignore
            code = error.args[0] if error.args else None
            if code in _COM_BUSY:
                last_error = error
                time.sleep(delay)
                continue
            raise
    raise last_error


def cell_str(cell_value):
    if cell_value is None:
        return ""
    if isinstance(cell_value, float) and cell_value.is_integer():
        return str(int(cell_value))
    return str(cell_value).strip()


def ensure_clean_gen_py():
    """Remove the stale win32com early-bind cache so dynamic dispatch is used."""
    import os
    gen_py_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "Temp" / "gen_py"
    if gen_py_dir.exists():
        shutil.rmtree(gen_py_dir, ignore_errors=True)


class DeanNumberingOracle:
    """Opens the real workbook via COM and reads segment codes LIVE by matching a
    ComboString against the workbook's numbering-sheet rows. One instance per run;
    it builds an in-memory {segment: {combo: code}} map by scanning each sheet's
    materialized table once (via COM), so per-combo lookups are O(1) and no macro
    executes."""

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self._maps = {}          # segment -> {combo_string: code}
        self._xl = None
        self._wb = None
        self._temp_dir = None
        self._pythoncom = None

    # -- COM lifecycle ------------------------------------------------------
    def open(self):
        ensure_clean_gen_py()
        import win32com.client.dynamic
        import pythoncom
        self._pythoncom = pythoncom
        pythoncom.CoInitialize()
        source = self.repo_root / WORKBOOK_REL
        self._temp_dir = Path(tempfile.mkdtemp(prefix="dean_oracle_v01_"))
        temp_workbook_path = self._temp_dir / source.name
        shutil.copy2(source, temp_workbook_path)
        excel = win32com.client.dynamic.Dispatch("Excel.Application")
        excel.Visible = False
        excel.DisplayAlerts = False
        excel.EnableEvents = False
        excel.ScreenUpdating = False
        self._xl = excel
        self._wb = com_retry(
            lambda: excel.Workbooks.Open(str(temp_workbook_path), UpdateLinks=0, ReadOnly=True))
        if self._wb is None:
            self._wb = excel.ActiveWorkbook
        time.sleep(1.0)

    def close(self):
        try:
            if self._wb:
                com_retry(lambda: self._wb.Close(SaveChanges=False))
        except Exception:
            pass
        try:
            if self._xl:
                self._xl.Quit()
        except Exception:
            pass
        if self._temp_dir:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
        if self._pythoncom:
            self._pythoncom.CoUninitialize()

    # -- table scan ---------------------------------------------------------
    def _ws(self, name):
        return com_retry(lambda: self._wb.Worksheets.Item(name))

    @staticmethod
    def _as_grid(value):
        """Normalize a Range.Value COM result to a list-of-rows (list of tuples).
        A single cell returns a scalar; a single row/col returns a 1-D tuple."""
        if value is None:
            return []
        if not isinstance(value, tuple):
            return [(value,)]
        if len(value) == 0:
            return []
        if not isinstance(value[0], tuple):    # single row
            return [value]
        return list(value)

    def _find_table(self, worksheet, scan_max):
        """Return (header_row1, perm_col0, code_col0) via header search, reading
        each candidate header row as ONE bulk Range array (A..AC)."""
        for row_number in range(1, scan_max + 1):
            range_values = com_retry(lambda row_number=row_number: worksheet.Range(f"A{row_number}:AC{row_number}").Value)
            grid = self._as_grid(range_values)
            if not grid:
                continue
            row = grid[0]
            permutation_column = code_column = None
            for column_index, cell_value in enumerate(row):
                cell_text = cell_str(cell_value).lower()
                if cell_text == "permutation":
                    permutation_column = column_index
                elif cell_text == "alphanumeric code":
                    code_column = column_index
            if permutation_column is not None and code_column is not None:
                return row_number, permutation_column, code_column
        return None, None, None

    def _load_segment(self, segment_code):
        segment_config = SEGMENT_SHEETS[segment_code]
        worksheet = self._ws(segment_config["sheet"])
        used_range = com_retry(lambda: worksheet.UsedRange)
        last_row = com_retry(lambda: used_range.Row + used_range.Rows.Count - 1)
        code_by_combo = {}

        if "subtable" in segment_config:
            # Motor Frame-Size sub-table: value col (T) -> code col (U), keyed by
            # value. Bulk-read T:U in one array.
            subtable_permutation_column, subtable_value_column, subtable_code_column = segment_config["subtable"]  # 0-based S/T/U
            header_row = segment_config["header_row"]
            range_values = com_retry(lambda: worksheet.Range(
                f"{format_a1_reference(header_row + 1, subtable_value_column + 1)}:{format_a1_reference(last_row, subtable_code_column + 1)}").Value)
            for row in self._as_grid(range_values):
                value = cell_str(row[0]) if len(row) > 0 else ""
                subtable_code = cell_str(row[subtable_code_column - subtable_value_column]) if len(row) > (subtable_code_column - subtable_value_column) else ""
                if subtable_code and value and value.lower() not in ("frame size", "alphanumeric code"):
                    code_by_combo.setdefault(value, subtable_code)
            self._maps[segment_code] = code_by_combo
            return

        header_row, permutation_column, code_column = self._find_table(worksheet, segment_config["scan_max"])
        if header_row is None or code_column is None:
            self._maps[segment_code] = code_by_combo
            return
        option_columns = list(range(permutation_column + 1, code_column))
        # Bulk-read the whole materialized table (Permutation..Alphanumeric Code)
        # in ONE Range array - one COM round-trip for the entire sheet.
        range_values = com_retry(lambda: worksheet.Range(
            f"{format_a1_reference(header_row + 1, permutation_column + 1)}:{format_a1_reference(last_row, code_column + 1)}").Value)
        block_start_column = permutation_column  # first column of the read block (0-based sheet col)
        for row in self._as_grid(range_values):
            code = cell_str(row[code_column - block_start_column]) if len(row) > (code_column - block_start_column) else ""
            if not code or code.lower() in ("alphanumeric code", "code"):
                continue
            parts = []
            for column_number in option_columns:
                block_index = column_number - block_start_column
                parts.append(cell_str(row[block_index]) if 0 <= block_index < len(row) else "")
            combo = "*".join(parts)
            while combo.endswith("*"):
                combo = combo[:-1]
            if combo:
                code_by_combo.setdefault(combo, code)
        self._maps[segment_code] = code_by_combo

    def code_for(self, segment_code, combo_string):
        """Return the workbook's Alphanumeric Code for a ComboString, read LIVE
        from the numbering sheet (scanning the sheet on first access)."""
        if segment_code not in self._maps:
            self._load_segment(segment_code)
        return self._maps[segment_code].get(combo_string)
