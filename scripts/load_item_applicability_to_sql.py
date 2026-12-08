"""Load the corrected Fybroc Items applicability model into cfg.ItemApplicability.

Purpose:
  Normalizes the Fybroc items hierarchy model to one row per
  (series, item, applicable field) and loads it, plus one registry row per item
  record, for the active publication + FYBROC family.

Source / inputs:
  - docs/evidence/F120/FYBROC_ITEMS_HIERARCHY_MODEL.json (items.rows, 467 item records)
  - sql/20_Create_Item_Applicability.sql (DDL, run to ensure the tables exist)
  - DB: cfg.MetadataPublication (Status='Active'), cfg.PumpFamily (FYBROC)

Outputs / side effects:
  WRITES to PumpConfiguratorDB. Idempotent: ensures the tables exist, deletes the
  FYBROC rows of the active publication from cfg.ItemApplicability and
  cfg.ItemRegistry, and reloads both in one transaction. Prints row counts
  (expected 467 registry items, 208 of them with zero applicable fields).

Run:
  uv run python scripts/load_item_applicability_to_sql.py
  (needs SQL Server on localhost; no API required)

Exit code: 0 on success; non-zero on an unhandled error. Counts are printed, not asserted.
"""
import json
from pathlib import Path

import pyodbc

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = PROJECT_ROOT / "docs" / "evidence" / "F120" / "FYBROC_ITEMS_HIERARCHY_MODEL.json"
DDL_PATH = PROJECT_ROOT / "sql" / "20_Create_Item_Applicability.sql"

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=localhost;DATABASE=PumpConfiguratorDB;"
    "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
)


def main():
    model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    item_rows = model["items"]["rows"]

    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()

    for statement in DDL_PATH.read_text(encoding="utf-8").split("\nGO"):
        if statement.strip():
            cursor.execute(statement)

    publication_id = cursor.execute(
        "SELECT MetadataPublicationId FROM cfg.MetadataPublication WHERE Status='Active'"
    ).fetchone()[0]
    family_id = cursor.execute(
        "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='FYBROC'"
    ).fetchone()[0]

    cursor.execute(
        "DELETE FROM cfg.ItemApplicability WHERE MetadataPublicationId=? AND PumpFamilyId=?",
        publication_id, family_id,
    )
    cursor.execute(
        "DELETE FROM cfg.ItemRegistry WHERE MetadataPublicationId=? AND PumpFamilyId=?",
        publication_id, family_id,
    )

    applicability_rows = []
    registry_rows = []
    for item_row in item_rows:
        series = str(item_row["series"]).strip()
        item = str(item_row["item"]).strip()
        fields = item_row.get("applicable_fields", []) or []
        # Registry: EVERY item record, incl. zero-field items, so none are lost.
        registry_rows.append((publication_id, family_id, series, item, len(fields)))
        for field in fields:
            applicability_rows.append((publication_id, family_id, series, item, str(field)))

    connection.autocommit = False
    batch_size = 1000
    for i in range(0, len(registry_rows), batch_size):
        cursor.executemany(
            "INSERT INTO cfg.ItemRegistry "
            "(MetadataPublicationId, PumpFamilyId, SeriesCode, ItemCode, ApplicableFieldCount) "
            "VALUES (?,?,?,?,?)",
            registry_rows[i:i + batch_size],
        )
    for i in range(0, len(applicability_rows), batch_size):
        cursor.executemany(
            "INSERT INTO cfg.ItemApplicability "
            "(MetadataPublicationId, PumpFamilyId, SeriesCode, ItemCode, FieldCode) "
            "VALUES (?,?,?,?,?)",
            applicability_rows[i:i + batch_size],
        )
    connection.commit()

    registry_total = cursor.execute(
        "SELECT COUNT(*) FROM cfg.ItemRegistry WHERE MetadataPublicationId=? AND PumpFamilyId=?",
        publication_id, family_id).fetchone()[0]
    applicability_total = cursor.execute(
        "SELECT COUNT(*) FROM cfg.ItemApplicability WHERE MetadataPublicationId=? AND PumpFamilyId=?",
        publication_id, family_id).fetchone()[0]
    zero_field_count = cursor.execute(
        "SELECT COUNT(*) FROM cfg.ItemRegistry WHERE MetadataPublicationId=? AND PumpFamilyId=? AND ApplicableFieldCount=0",
        publication_id, family_id).fetchone()[0]
    print(f"cfg.ItemRegistry item records: {registry_total}  (expected 467)")
    print(f"  of which zero-applicable-field items: {zero_field_count}  (expected 208)")
    print(f"cfg.ItemApplicability (series,item,field) rows: {applicability_total}")

    print("\nBy series (registry items / applicability field-rows):")
    for item_row in cursor.execute(
        "SELECT reg.SeriesCode, COUNT(*) AS items, "
        "       ISNULL(SUM(reg.ApplicableFieldCount),0) AS field_rows "
        "FROM cfg.ItemRegistry reg "
        "WHERE reg.MetadataPublicationId=? AND reg.PumpFamilyId=? "
        "GROUP BY reg.SeriesCode ORDER BY reg.SeriesCode",
        publication_id, family_id).fetchall():
        print(f"  {item_row[0]:<6} items={item_row[1]:<4} field_rows={item_row[2]}")

    connection.close()


if __name__ == "__main__":
    main()
