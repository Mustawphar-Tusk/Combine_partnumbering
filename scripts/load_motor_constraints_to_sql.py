"""Load the corrected Fybroc Motor Constraints model into cfg.MotorConstraint.

Purpose: cfg.MotorConstraint is the authoritative runtime table for motor-attribute
allowed/not-allowed pairs, parallel to load_constraints_to_sql.py. The load is
idempotent: it creates the table if missing and reloads all rows for the active
publication + FYBROC family.

Source / inputs: docs/evidence/F120/FYBROC_MOTOR_CONSTRAINT_MODEL.json (3278 rows
across 19 blocks, key "motor_constraint_blocks"); sql/18_Create_Motor_Constraint.sql
(DDL, split on "GO"); cfg.MetadataPublication (Status='Active') and cfg.PumpFamily
(FamilyCode='FYBROC') in PumpConfiguratorDB.

Outputs / side effects: WRITES to PumpConfiguratorDB: runs the DDL, deletes the
cfg.MotorConstraint rows of the active publication + FYBROC family and inserts the
model rows in batches of 1000 (single commit). Prints the loaded count and a count
per series scope + dimension pair.

Run:
  uv run python scripts/load_motor_constraints_to_sql.py

Exit code: 0 on success; exits with a message if there is no active publication or
no FYBROC family.
"""
import json
from pathlib import Path

import pyodbc

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "docs" / "evidence" / "F120" / "FYBROC_MOTOR_CONSTRAINT_MODEL.json"
DDL = ROOT / "sql" / "18_Create_Motor_Constraint.sql"

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=localhost;DATABASE=PumpConfiguratorDB;"
    "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
)


def read_active_publication_id(cursor):
    row = cursor.execute(
        "SELECT MetadataPublicationId FROM cfg.MetadataPublication WHERE Status='Active'"
    ).fetchone()
    if row is None:
        raise SystemExit("No active MetadataPublication found.")
    return row[0]


def read_fybroc_family_id(cursor):
    row = cursor.execute(
        "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='FYBROC'"
    ).fetchone()
    if row is None:
        raise SystemExit("FYBROC family not found.")
    return row[0]


def main():
    model = json.loads(MODEL.read_text(encoding="utf-8"))
    blocks = model["motor_constraint_blocks"]

    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()

    # Ensure table exists (run DDL batches).
    ddl = DDL.read_text(encoding="utf-8")
    for batch in ddl.split("\nGO"):
        if batch.strip():
            cursor.execute(batch)

    publication_id = read_active_publication_id(cursor)
    family_id = read_fybroc_family_id(cursor)

    cursor.execute(
        "DELETE FROM cfg.MotorConstraint WHERE MetadataPublicationId=? AND PumpFamilyId=?",
        publication_id, family_id,
    )

    rows = []
    for block in blocks:
        scope = block["series_scope"]
        dimension1_field = block["dimension1"]
        dimension2_field = block["dimension2"]
        for entry in block["rows"]:
            # Each row dict keys are the two dimension headers + "Allowed?".
            value1 = entry.get(dimension1_field)
            value2 = entry.get(dimension2_field)
            allowed = entry.get("Allowed?") or entry.get("Allowed") or "Allowed"
            if value1 is None or value2 is None:
                continue
            rows.append((publication_id, family_id, scope, dimension1_field, str(value1), dimension2_field, str(value2), str(allowed)))

    connection.autocommit = False
    batch_size = 1000
    for i in range(0, len(rows), batch_size):
        cursor.executemany(
            "INSERT INTO cfg.MotorConstraint "
            "(MetadataPublicationId, PumpFamilyId, SeriesScope, "
            " Dimension1Field, Dimension1Value, Dimension2Field, Dimension2Value, Allowed) "
            "VALUES (?,?,?,?,?,?,?,?)",
            rows[i:i + batch_size],
        )
    connection.commit()

    total = cursor.execute(
        "SELECT COUNT(*) FROM cfg.MotorConstraint WHERE MetadataPublicationId=? AND PumpFamilyId=?",
        publication_id, family_id,
    ).fetchone()[0]
    print(f"Loaded {total} motor constraint rows into cfg.MotorConstraint")

    print("\nBy series scope + dimension pair:")
    for entry in cursor.execute(
        "SELECT SeriesScope, Dimension1Field, Dimension2Field, COUNT(*) "
        "FROM cfg.MotorConstraint WHERE MetadataPublicationId=? AND PumpFamilyId=? "
        "GROUP BY SeriesScope, Dimension1Field, Dimension2Field "
        "ORDER BY SeriesScope, Dimension1Field, Dimension2Field",
        publication_id, family_id,
    ).fetchall():
        print(f"  {entry[0]:<26} {entry[1]} x {entry[2]:<16} {entry[3]}")

    connection.close()


if __name__ == "__main__":
    main()
