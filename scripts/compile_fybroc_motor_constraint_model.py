"""Purpose: F120.4 - compile the Fybroc Motor Constraints (series-group blocks) and Combine Variables
lookup tables from the Rev0.4 workbook into an evidence model.
Source / inputs: workbooks/Fybroc/Fybroc Configuration Rev0.4.xlsx, opened read-only; git state of
--repo-root for the commit stamp.
Outputs / side effects: writes FYBROC_MOTOR_CONSTRAINT_MODEL.{json,txt} to docs/evidence/F120 (or
--evidence-dir) and prints a JSON summary of block and table counts. No database access; the
workbook is never written.
Run: uv run python scripts/compile_fybroc_motor_constraint_model.py [--repo-root <path>] [--evidence-dir <path>]
Exit code: 0 on completion; SystemExit with a message if the workbook or an expected structure is missing.

Roadmap anchor
--------------
docs/PROJECT_MASTER_ROADMAP.md, Section 6, Milestone F120
("Fybroc Rev0.3 Configuration Model") - the last two of the eight
required sources: Motor Constraints, Combine Variables.

Verified structure (not assumed):

  Motor Constraints - NOT built with real Excel Table objects (unlike
      Feasible Constraints' 29 named tables). Instead: 6 series-group
      blocks laid out side by side (columns 2, 20, 34, 48, 62, 76),
      scoped to "1500 and 1600", "1530 and 1630", "2530", "3000",
      "5500", "5530" respectively - the same 8-of-10-series coverage
      gap already found in the Constraints sheet (7500/8500 have no
      motor constraint rules defined). Each block has the same 4
      mini-tables: Alt_Size x Frame_Size, Alt_Size x MotorHpRpm,
      Frame_Size x MotorHpRpm, MotorHpRpm x Motor_Type - each with an
      "Allowed?" column. Each mini-table's row extent is read
      dynamically (scanned until blank), not assumed fixed, since nothing
      about this workbook so far has had uniform row counts.

  Combine Variables - not a constraint source; its own header states
      "This table is to make the pricing tables easier to figure out
      and is a good reference." Four combination-key lookup tables:
      F_MotorHpRPM -> (MotorHp, MotorRPM), MotorType -> (5 decomposed
      motor spec fields), Motor Mfg -> Motor Option (sourcing/supply
      arrangement per manufacturer), Wetted Hardware -> Shaft Material.

No workbook is opened in write mode. Nothing is written back.

  (Rev0.4 SUPERSEDES Rev0.3 — 2026-08-26. Motor Constraints is byte-identical
   between revisions. Combine Variables kept the SAME MotorHpRpm mapping VALUES
   but RESHUFFLED its columns (Rev0.3 key=E,vals=F/G; Rev0.4 key=F,vals=D/E), so
   the Combine-Variables extraction below is HEADER-SEARCH based to be
   revision-robust. Verified: docs/evidence/REV04_CONSTRAINTS/.)
"""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import openpyxl
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "openpyxl is required (it's already a pinned project dependency - "
        "run this with the project's own .venv interpreter)."
    ) from exc

STEP = "F120.4"
ROADMAP_VERSION = "1.0"
MILESTONE = "F120"
WORKBOOK_REL = "workbooks/Fybroc/Fybroc Configuration Rev0.4.xlsx"

MOTOR_GROUP_ROW = 2
MOTOR_HEADER_ROW = 5
MOTOR_DATA_START_ROW = 6
# Blocks have DIFFERENT lengths (the Alt_Size x F_MotorHpRpm blocks extend to
# ~row 530, far past the Alt_Size x F_Frame_Size blocks). A fixed cap here
# previously truncated the longer blocks and dropped real motor constraints.
# We now stop dynamically at the first blank in each block's key column, with a
# generous safety bound only to avoid runaway scans.
MOTOR_MAX_SCAN_ROW = 1000  # safety bound; real blocks end at a blank key cell well before this
# Verified group starting columns and their scope labels.
MOTOR_GROUPS = [(2, "1500 and 1600"), (20, "1530 and 1630"), (34, "2530"),
                (48, "3000"), (62, "5500"), (76, "5530")]
# Each group has 4 mini-tables at a fixed +0/+4/+8/+12 column offset from
# the group's start column, each spanning 3 columns (dim1, dim2, Allowed?).
MINI_TABLE_OFFSETS = [0, 4, 8, 12]

CV_HEADER_ROW = 3
CV_DATA_START_ROW = 4
CV_MAX_SCAN_ROW = 130  # safety bound; real columns end at a blank cell before this

# Two kinds of tables live on the Combine Variables sheet:
#
#  (a) key_value tables: a composite key column parsed into component columns,
#      genuinely ROW-ALIGNED (e.g. "1-1200" -> Hp 1, RPM 1200). Verified against
#      V6 and the workbook. ONLY MotorHpRpm is a real row-aligned mapping - its
#      key column (E) is a composite that formulas split via TEXTBEFORE/TEXTAFTER
#      (F4=TEXTBEFORE(E4,"-"), G4=TEXTAFTER(E4,"-")).
#
#  (b) value_domains: regions where each column is an INDEPENDENT list of valid
#      values for one attribute (the attribute's domain), NOT a row-aligned
#      mapping. This includes:
#        - the "MotorType" region (cols 10-17), mirroring the V6 ' Motor Assy'
#          display of the same motor attributes as independent domain columns;
#        - Motor Mfg (col 19/S) and Motor Option (col 20/T);
#        - Wetted Hardware (col 24/X) and Shaft Material (col 25/Y).
#      Motor Mfg/Option and Wetted Hardware/Shaft Material were PREVIOUSLY
#      mislabeled as key->value mappings (MotorMfg_to_MotorOption,
#      WettedHardware_to_ShaftMaterial). Verified against the workbook they are
#      NOT paired: each is an ArrayFormula spill from the QATable
#      (=CHOOSECOLS(FILTER(QATable[],QATable[Question]=<hdr>),2)), the paired
#      columns have DIFFERENT lengths (Mfg=4 vs Option=3; Wetted=2 vs Shaft=12),
#      and both members are separate QATable Questions. The false pairing had
#      produced a phantom "Toshiba -> (blank)" and would have wrongly filtered
#      Motor Option to empty. See docs/evidence/F120/
#      FYBROC_CONSTRAINT_EXTRACTION_ALIGNMENT.md.
# The MotorHpRpm composite-key table is resolved by HEADER NAME (revision-robust):
# Rev0.3 had key F_MotorHpRPM=E, MotorHp=F, MotorRPM=G; Rev0.4 moved them to
# F/D/E. `key_header` is the composite key column; `value_headers` are its
# decomposed components (emitted in the fixed order Hp, RPM to preserve the prior
# JSON shape). Verified against both workbooks (docs/evidence/REV04_CONSTRAINTS/).
COMBINE_KEY_VALUE_TABLES = [
    {"name": "MotorHpRpm_to_HpAndRpm",
     "key_header": "F_MotorHpRPM", "value_headers": ["MotorHp", "MotorRPM"]},
]
# The value-domain columns did NOT move between Rev0.3 and Rev0.4 (verified:
# MotorType=J, F_MotorEnclosure=L .. F_MotorRPM=Q, Motor Mfg=S, Motor Option=T,
# Wetted Hardware=X, Shaft Material=Y), so they stay fixed-column. Only the J10
# header text changed (Rev0.4: "PREVIOUS MotorType OPTIONS") - immaterial since
# we key domains by column, and this region is a pricing/reference helper.
COMBINE_VALUE_DOMAIN_TABLES = [
    {"name": "MotorType_domains",
     "domain_cols": [10, 12, 13, 14, 15, 16, 17]},
    {"name": "MotorMfgOption_domains",
     "domain_cols": [19, 20]},
    {"name": "WettedHardwareShaft_domains",
     "domain_cols": [24, 25]},
]


def read_git_info(repo_root: Path) -> tuple[str, bool]:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True,
            text=True, check=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=repo_root, capture_output=True,
            text=True, check=True,
        ).stdout
        return commit, (status.strip() == "")
    except Exception:
        return "unknown", False


def compile_motor_constraints(worksheet) -> list[dict[str, Any]]:
    blocks = []
    for group_start_col, series_label in MOTOR_GROUPS:
        for offset in MINI_TABLE_OFFSETS:
            dimension1_column, dimension2_column, allowed_column = group_start_col + offset, group_start_col + offset + 1, group_start_col + offset + 2
            dimension1_header = worksheet.cell(row=MOTOR_HEADER_ROW, column=dimension1_column).value
            dimension2_header = worksheet.cell(row=MOTOR_HEADER_ROW, column=dimension2_column).value
            allowed_header = worksheet.cell(row=MOTOR_HEADER_ROW, column=allowed_column).value
            if dimension1_header is None:
                continue  # defensive: skip if a mini-table isn't where expected
            rows = []
            for row in range(MOTOR_DATA_START_ROW, MOTOR_MAX_SCAN_ROW + 1):
                dimension1_value = worksheet.cell(row=row, column=dimension1_column).value
                if dimension1_value is None:
                    break  # dynamic extent: stop at first blank, not a fixed count
                rows.append({
                    str(dimension1_header): dimension1_value,
                    str(dimension2_header): worksheet.cell(row=row, column=dimension2_column).value,
                    str(allowed_header): worksheet.cell(row=row, column=allowed_column).value,
                })
            blocks.append({
                "series_scope": series_label,
                "dimension1": dimension1_header, "dimension2": dimension2_header,
                "row_count": len(rows), "rows": rows,
            })
    return blocks


def compile_combine_variables(worksheet) -> dict[str, Any]:
    """Compile the Combine Variables sheet into two model kinds.

    key_value_tables : row-aligned composite-key -> component-value mappings.
    value_domain_tables : independent per-attribute value-domain lists (the
        MotorType region), each column read top-to-first-blank independently.
    """
    # Resolve the CV_HEADER_ROW header text -> column index once, so key/value
    # columns can be found by NAME (revision-robust against column reshuffles).
    column_by_header: dict[str, int] = {}
    for column_number in range(1, 40):
        header_value = worksheet.cell(row=CV_HEADER_ROW, column=column_number).value
        if header_value is not None and str(header_value).strip():
            column_by_header.setdefault(str(header_value).strip(), column_number)

    key_value_tables = []
    for spec in COMBINE_KEY_VALUE_TABLES:
        key_col = column_by_header.get(spec["key_header"])
        value_cols = [column_by_header.get(header_value) for header_value in spec["value_headers"]]
        if key_col is None or any(value_column is None for value_column in value_cols):
            raise SystemExit(
                f"Combine Variables: could not locate headers for "
                f"{spec['name']} (key={spec['key_header']!r} -> {key_col}, "
                f"values={spec['value_headers']} -> {value_cols}). "
                f"Available headers: {sorted(column_by_header)}"
            )
        key_header = worksheet.cell(row=CV_HEADER_ROW, column=key_col).value
        value_headers = [worksheet.cell(row=CV_HEADER_ROW, column=column_number).value for column_number in value_cols]
        rows = []
        for row in range(CV_DATA_START_ROW, CV_MAX_SCAN_ROW + 1):
            key_value = worksheet.cell(row=row, column=key_col).value
            if key_value is None:
                break
            entry = {"key": key_value}
            for header, column_number in zip(value_headers, value_cols):
                entry[str(header)] = worksheet.cell(row=row, column=column_number).value
            rows.append(entry)
        key_value_tables.append({
            "table": spec["name"], "key_field": key_header,
            "value_fields": value_headers, "row_count": len(rows), "rows": rows,
        })

    # Canonical attribute-name normalization: Rev0.4 renamed the J10 domain header
    # from "MotorType" to "PREVIOUS MotorType OPTIONS" (same 5 values). Preserve
    # the canonical "MotorType" attribute name so the loaded CombineValueDomain
    # content is unchanged by the supersession (the values are identical; this is
    # a workbook label change only).
    DOMAIN_HEADER_CANONICAL = {
        "PREVIOUS MotorType OPTIONS": "MotorType",
    }

    value_domain_tables = []
    for spec in COMBINE_VALUE_DOMAIN_TABLES:
        domains = []
        for column_number in spec["domain_cols"]:
            header = worksheet.cell(row=CV_HEADER_ROW, column=column_number).value
            if header is None:
                continue
            header = DOMAIN_HEADER_CANONICAL.get(str(header).strip(), header)
            values = []
            for row in range(CV_DATA_START_ROW, CV_MAX_SCAN_ROW + 1):
                domain_value = worksheet.cell(row=row, column=column_number).value
                if domain_value is None:
                    break  # each attribute domain ends at its first blank
                values.append(domain_value)
            domains.append({
                "attribute": str(header),
                "value_count": len(values),
                "values": values,
            })
        value_domain_tables.append({
            "table": spec["name"],
            "attribute_count": len(domains),
            "domains": domains,
        })

    return {
        "key_value_tables": key_value_tables,
        "value_domain_tables": value_domain_tables,
    }


def build_model(repo_root: Path) -> dict[str, Any]:
    commit, clean = read_git_info(repo_root)
    workbook = openpyxl.load_workbook(str(repo_root / WORKBOOK_REL), read_only=True, data_only=True)
    motor_blocks = compile_motor_constraints(workbook["Motor Constraints"])
    combine = compile_combine_variables(workbook["Combine Variables"])
    workbook.close()

    return {
        "step": STEP, "roadmap_version": ROADMAP_VERSION, "milestone": MILESTONE,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": commit, "git_working_tree_clean": clean,
        "motor_constraint_block_count": len(motor_blocks),
        "motor_constraint_blocks": motor_blocks,
        "combine_variable_table_count": len(combine["key_value_tables"]),
        "combine_variable_tables": combine["key_value_tables"],
        "combine_value_domain_table_count": len(combine["value_domain_tables"]),
        "combine_value_domain_tables": combine["value_domain_tables"],
    }


def build_banner(title: str) -> str:
    line = "=" * 140
    return f"{line}\r\n{title}\r\n{line}\r\n\r\n"


def write_outputs(evidence_dir: Path, result: dict[str, Any]) -> None:
    payload = {"artifact": "FYBROC_MOTOR_CONSTRAINT_MODEL", **result}
    (evidence_dir / "FYBROC_MOTOR_CONSTRAINT_MODEL.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )

    lines = [build_banner("F120.4 - FYBROC MOTOR CONSTRAINT + COMBINE VARIABLES MODEL")]
    lines.append(
        f"Git commit  : {result['git_commit']}\r\nGit clean   : {result['git_working_tree_clean']}\r\n\r\n"
        f"Motor constraint blocks : {result['motor_constraint_block_count']}\r\n"
        f"Combine variable tables : {result['combine_variable_table_count']}\r\n\r\n"
    )

    lines.append(build_banner("MOTOR CONSTRAINTS"))
    for block in result["motor_constraint_blocks"]:
        lines.append(f"[{block['series_scope']}] {block['dimension1']} x {block['dimension2']} ({block['row_count']} rows)\r\n")
        for row_entry in block["rows"][:8]:
            lines.append(f"    {row_entry}\r\n")
        if block["row_count"] > 8:
            lines.append(f"    ... ({block['row_count'] - 8} more rows, see JSON)\r\n")
        lines.append("\r\n")

    lines.append(build_banner("COMBINE VARIABLES - key->value lookups (composite key decomposition)"))
    for table in result["combine_variable_tables"]:
        lines.append(f"[{table['table']}] {table['key_field']} -> {table['value_fields']} ({table['row_count']} rows)\r\n")
        for row_entry in table["rows"][:8]:
            lines.append(f"    {row_entry}\r\n")
        if table["row_count"] > 8:
            lines.append(f"    ... ({table['row_count'] - 8} more rows, see JSON)\r\n")
        lines.append("\r\n")

    lines.append(build_banner("COMBINE VARIABLES - value domains (independent per-attribute value lists)"))
    for table in result.get("combine_value_domain_tables", []):
        lines.append(f"[{table['table']}] {table['attribute_count']} attribute domains\r\n")
        for domain in table["domains"]:
            preview = ", ".join(str(domain_value) for domain_value in domain["values"][:10])
            more = "" if domain["value_count"] <= 10 else f" ... (+{domain['value_count'] - 10} more)"
            lines.append(f"    {domain['attribute']} ({domain['value_count']}): {preview}{more}\r\n")
        lines.append("\r\n")

    (evidence_dir / "FYBROC_MOTOR_CONSTRAINT_MODEL.txt").write_text("".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="F120.4 Fybroc motor constraint + combine variables compiler")
    default_root = Path(__file__).resolve().parent.parent
    parser.add_argument("--repo-root", type=Path, default=default_root)
    parser.add_argument("--evidence-dir", type=Path, default=None)
    args = parser.parse_args()

    repo_root: Path = args.repo_root.resolve()
    evidence_dir: Path = (args.evidence_dir or (repo_root / "docs" / "evidence" / "F120")).resolve()
    evidence_dir.mkdir(parents=True, exist_ok=True)

    result = build_model(repo_root)
    write_outputs(evidence_dir, result)

    print(json.dumps({
        "step": STEP, "output_dir": str(evidence_dir),
        "motor_constraint_block_count": result["motor_constraint_block_count"],
        "combine_variable_table_count": result["combine_variable_table_count"],
        "combine_value_domain_table_count": result.get("combine_value_domain_table_count", 0),
        "total_motor_constraint_rows": sum(block["row_count"] for block in result["motor_constraint_blocks"]),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())