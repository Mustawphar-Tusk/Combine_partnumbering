"""Replace DEAN seal selection options with the SealNumbering.xlsx 'Master' sheet.

Purpose: make Master (row 2 headers, columns B..V) the authority for seal
selection options. Each field's options are the contiguous non-blank block
starting at row 3; notes, price labels and stray values below that block (the
"junk" cells) are excluded. Seal Chamber Config is NOT replaced (it is a wet-end
numbered field) and Seal Option is not on Master. 'C/F' is a populated
placeholder value, not an option, so it is dropped from the replaced fields.

Scope: for every DEAN (series, size) that carries a replaced field, that field's
rows are replaced by the Master options (marker X, no STD seed). Which of those
options APPLY to a series is decided at runtime by src/api/dean_seal.py from the
series' Seal Reference sheet and the selected Seal Type. Gland Gasket (new field) is
added only for series whose Seal Reference sheet is 'Misc.'. Fybroc rows are never
touched.

Source / inputs: workbooks/Dean/SealNumbering.xlsx sheet 'Master' (rows 1..70,
columns A..V, read from a temporary copy); the Pump Constraints models parsed by
d110_load_dean_config_v01.read_pump_constraints (offer and STD per model); DB
tables cfg.PumpFamily, cfg.MetadataPublication (latest Active publication) and
cfg.DeanSealReference.

Outputs / side effects: with --dry-run it is read-only and prints the Master
vocabulary plus the Pump Constraints values that are not on Master. Otherwise it
WRITES THE DATABASE (autocommit): deletes the DEAN rows of the replaced fields
from cfg.SeriesFieldOption and re-inserts them from Master, then asserts the
non-DEAN row count is unchanged.

Called by d110_load_dean_config_v01.py after the Pump Constraints load (so a
re-ingest keeps Master as the authority) and runnable alone:
    uv run python scripts/load_dean_seal_master.py [--dry-run]

Exit code: 0 on success (the unchanged-row-count assertion raises otherwise).
"""
from __future__ import annotations

import argparse
import re
import sys
import shutil
import tempfile
from pathlib import Path
from collections import Counter

import pyodbc
from openpyxl import load_workbook

CS = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;'
      'DATABASE=PumpConfiguratorDB;Trusted_Connection=yes;Encrypt=yes;'
      'TrustServerCertificate=yes;')
SRC = Path("workbooks/Dean/SealNumbering.xlsx")

MASTER_HEADER_TO_FIELD = {
    "seal configuration": "SEAL_CONFIGURATION",
    "seal type": "SEAL_TYPE",
    "seal manufacturer": "SEAL_MANUFACTURER",
    "inboard rotating face": "INBOARD_ROTATING_FACE_MATERIAL",
    "inboard stationary face": "INBOARD_STATIONARY_FACE_MATERIAL",
    "inboard elastomers": "INBOARD_ELASTOMER",
    "outboard rotating face": "OUTBOARD_ROTATING_FACE_MATERIAL",
    "outboard stationary face": "OUTBOARD_STATIONARY_FACE_MATERIAL",
    "outboard elastomers": "OUTBOARD_ELASTOMERS",
    "hydropads": "HYDROPADS",
    "pumping ring": "PUMPING_RING",
    "throttle bushing": "THROTTLE_BUSHING",
    "min flo bushing": "MIN_FLO_BUSHING",
    "lantern ring": "LANTERN_RING",
    "inboard seal hardware": "INBOARD_HARDWARE_MATERIAL",
    "outboard seal hardware": "OUTBOARD_HARDWARE_MATERIAL",
    "gland style": "GLAND_TYPE",
    "gland gasket": "GLAND_GASKET",
    "sleeve material": "SHAFT_SLEEVE_MATERIAL",
    # intentionally NOT replaced: 'seal chamber config' (wet-end numbered field)
}


def _n(text):
    return re.sub(r"\s+", " ", str(text or "").strip()).lower()


def read_master(path=SRC):
    temp_path = Path(tempfile.mkdtemp()) / path.name
    shutil.copy(path, temp_path)
    workbook = load_workbook(temp_path, data_only=True, read_only=True)
    rows = list(workbook["Master"].iter_rows(min_row=1, max_row=70, max_col=22, values_only=True))
    workbook.close()
    header_row = rows[1]
    domains = {}
    for column_index in range(1, 22):
        field_name = MASTER_HEADER_TO_FIELD.get(_n(header_row[column_index]))
        if not field_name:
            continue
        option_values = []
        for row in range(2, len(rows)):
            option_value = rows[row][column_index]
            if option_value is None or str(option_value).strip() == "":
                break
            option_values.append(re.sub(r"\s+", " ", str(option_value).strip()))
        domains[field_name] = list(dict.fromkeys(option_values))
    return domains


# Pump Constraints spelling -> Master spelling (same option, different label).
PC_TO_MASTER = {
    ("OUTBOARD_HARDWARE_MATERIAL", "hastelloy c"): "Hastelloy",
    ("SHAFT_SLEEVE_MATERIAL", "420 ss"): "420",
    ("SHAFT_SLEEVE_MATERIAL", "420 ss hardened"): "420 Hardened",
}


def to_master(field_code, option_value, canonical_by_field):
    """Master spelling of a Pump Constraints value, or None if Master has no such option."""
    result = PC_TO_MASTER.get((field_code, _n(option_value)))
    return result if result is not None else canonical_by_field[field_code].get(_n(option_value))


def read_pc_models():
    """Pump Constraints models (series, size, cells) via the d110 parser."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import d110_load_dean_config_v01 as dean_config_loader
    temp_path = Path(tempfile.mkdtemp()) / dean_config_loader.WB_PATH.name
    shutil.copy(dean_config_loader.WB_PATH, temp_path)
    workbook = load_workbook(temp_path, data_only=True, read_only=True)
    models, _field_domains, _unmapped = dean_config_loader.read_pump_constraints(workbook)
    workbook.close()
    return models


def apply_master_options(cursor, dean_family_id, publication_id, domains=None, models=None):
    """Rebuild DEAN seal options.

    Vocabulary authority = SealNumbering 'Master'. Which options a (series, size)
    OFFERS, and which one is STD, come from Pump Constraints (per model): an option
    is offered iff Pump Constraints offers it for that model AND Master lists it
    (Pump Constraints spellings are matched to the Master spelling). STD = the Pump
    Constraints STD value when it is a Master value. Gland Gasket (not in Pump
    Constraints) gets the Master options for Misc. series only, no STD. Which
    permutations are actually buildable is decided at runtime by the series' Seal
    Reference sheet (src/api/dean_seal.py). Caller owns the connection.
    """
    domains = domains or read_master()
    models = models if models is not None else read_pc_models()
    fields = tuple(domains)
    placeholders = ",".join("?" * len(fields))
    misc_series = {row[0] for row in cursor.execute(
        "SELECT SeriesCode FROM cfg.DeanSealReference WHERE SealRefKey = 'Misc.'")}
    canonical_by_field = {field_name: {_n(option_value): option_value for option_value in option_values} for field_name, option_values in domains.items()}
    cursor.execute(f"DELETE FROM cfg.SeriesFieldOption WHERE PumpFamilyId=? AND FieldCode IN ({placeholders})",
                dean_family_id, *fields)
    insert_sql = ("INSERT INTO cfg.SeriesFieldOption (MetadataPublicationId, PumpFamilyId, "
           "SourceFieldCode, FieldCode, OptionValue, SeriesCode, SizeCode, WorkbookName, "
           "WorksheetName, SourceRow, SourceFieldCell, SourceValueCell, SourceSeriesCell, "
           "IsActive, CreatedAt, SelectionMarker, IsStandard) "
           "VALUES (?,?,?,?,?,?,?,?,?,0,'','','',1,SYSUTCDATETIME(),?,?)")
    insert_rows = []
    statistics = {"models": 0, "std": 0, "pc_values_dropped": Counter(), "std_dropped": Counter(),
          "models_with_std": 0}
    for model in models:
        series_code, size = model["series"], model["size"]
        statistics["models"] += 1
        has_std = False
        for field_code in fields:
            if field_code == "GLAND_GASKET":
                if series_code in misc_series:
                    for option_value in domains[field_code]:
                        insert_rows.append((publication_id, dean_family_id, field_code, field_code, option_value, series_code, size, SRC.name, "Master", "X", 0))
                continue
            marker_by_master_value = {}
            for option_value, marker in (model["cells"].get(field_code) or {}).items():
                master_value = to_master(field_code, option_value, canonical_by_field)
                if master_value is None:
                    statistics["pc_values_dropped"][(field_code, option_value)] += 1
                    if marker == "STD":
                        statistics["std_dropped"][(field_code, option_value)] += 1
                    continue
                marker_by_master_value[master_value] = "STD" if (marker == "STD" or marker_by_master_value.get(master_value) == "STD") else "X"
            for master_value in domains[field_code]:          # Master order
                if master_value in marker_by_master_value:
                    is_std = marker_by_master_value[master_value] == "STD"
                    statistics["std"] += is_std
                    has_std |= is_std
                    insert_rows.append((publication_id, dean_family_id, field_code, field_code, master_value, series_code, size, "PumpConfiguration_Logic_0.1.xlsm + "
                                  + SRC.name, "Pump Constraints", marker_by_master_value[master_value], 1 if is_std else 0))
        statistics["models_with_std"] += has_std
    cursor.fast_executemany = True
    cursor.executemany(insert_sql, insert_rows)
    return {"models": statistics["models"], "rows": len(insert_rows), "std_cells": statistics["std"],
            "models_with_std": statistics["models_with_std"], "fields": len(domains),
            "misc_series": len(misc_series),
            "pc_values_dropped": dict(statistics["pc_values_dropped"]),
            "std_dropped": dict(statistics["std_dropped"])}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    result = parser.parse_args()
    domains = read_master()
    for field_name, option_value in domains.items():
        print(f"  {field_name}: {len(option_value)} {option_value if len(option_value) < 10 else option_value[:5] + ['...']}")
    if result.dry_run:
        models = read_pc_models()
        canonical_by_field = {field_name: {_n(option_value): option_value for option_value in option_values} for field_name, option_values in domains.items()}
        missing_value_counts = Counter((field_name, option_value) for model in models for field_name in domains for option_value in (model["cells"].get(field_name) or {})
                       if to_master(field_name, option_value, canonical_by_field) is None)
        print("Pump Constraints values not on Master (field, value): models", dict(missing_value_counts))
        return 0
    connection = pyodbc.connect(CS, autocommit=True)
    cursor = connection.cursor()
    dean_family_id = cursor.execute("SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='DEAN'").fetchone()[0]
    publication_id = cursor.execute("SELECT TOP 1 MetadataPublicationId FROM cfg.MetadataPublication "
                      "WHERE Status='Active' ORDER BY ActivatedAt DESC").fetchone()[0]
    other_family_count_before = cursor.execute("SELECT COUNT(*) FROM cfg.SeriesFieldOption WHERE PumpFamilyId<>?", dean_family_id).fetchone()[0]
    print(apply_master_options(cursor, dean_family_id, publication_id, domains))
    other_family_count_after = cursor.execute("SELECT COUNT(*) FROM cfg.SeriesFieldOption WHERE PumpFamilyId<>?", dean_family_id).fetchone()[0]
    assert other_family_count_before == other_family_count_after, "non-DEAN SFO changed!"
    print("non-DEAN SFO unchanged:", other_family_count_after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
