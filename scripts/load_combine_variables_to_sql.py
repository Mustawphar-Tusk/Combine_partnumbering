"""Load the Fybroc Combine Variables model into SQL.

Source: docs/evidence/F120/FYBROC_MOTOR_CONSTRAINT_MODEL.json
  combine_variable_tables      -> cfg.CombineVariable      (key -> value)
  combine_value_domain_tables  -> cfg.CombineValueDomain   (attribute value lists)

Idempotent: ensures tables exist (sql/19_...) and reloads for the active
publication + FYBROC family.

Purpose: publish the compiled Combine Variables model (key/value tables and
attribute value domains) to SQL so the runtime can read it.
Source / inputs: docs/evidence/F120/FYBROC_MOTOR_CONSTRAINT_MODEL.json,
sql/19_Create_Combine_Variables.sql, cfg.MetadataPublication (Status='Active'),
cfg.PumpFamily (FamilyCode='FYBROC').
Outputs / side effects: runs the DDL batches, DELETEs then INSERTs rows in
cfg.CombineVariable and cfg.CombineValueDomain for the active publication and
FYBROC; prints per-table row counts. WRITES TO THE DATABASE.
Run: uv run python scripts/load_combine_variables_to_sql.py
Exit code: 0 on success; an unhandled exception gives non-zero. Not an audit.
"""
import json
from pathlib import Path

import pyodbc

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = PROJECT_ROOT / "docs" / "evidence" / "F120" / "FYBROC_MOTOR_CONSTRAINT_MODEL.json"
DDL_PATH = PROJECT_ROOT / "sql" / "19_Create_Combine_Variables.sql"

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=localhost;DATABASE=PumpConfiguratorDB;"
    "Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;"
)


def main():
    model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
    kv_tables = model.get("combine_variable_tables", [])
    domain_tables = model.get("combine_value_domain_tables", [])

    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()

    for batch in DDL_PATH.read_text(encoding="utf-8").split("\nGO"):
        if batch.strip():
            cursor.execute(batch)

    publication_id = cursor.execute(
        "SELECT MetadataPublicationId FROM cfg.MetadataPublication WHERE Status='Active'"
    ).fetchone()[0]
    family_id = cursor.execute(
        "SELECT PumpFamilyId FROM cfg.PumpFamily WHERE FamilyCode='FYBROC'"
    ).fetchone()[0]

    cursor.execute("DELETE FROM cfg.CombineVariable WHERE MetadataPublicationId=? AND PumpFamilyId=?", publication_id, family_id)
    cursor.execute("DELETE FROM cfg.CombineValueDomain WHERE MetadataPublicationId=? AND PumpFamilyId=?", publication_id, family_id)

    # (a) key -> value tables: one row per (key, value-field)
    kv_rows = []
    for table_model in kv_tables:
        table_name = table_model["table"]
        key_field = table_model["key_field"]
        value_fields = table_model["value_fields"]
        for row in table_model["rows"]:
            key_value = row.get("key")
            for value_field in value_fields:
                kv_rows.append((publication_id, family_id, table_name, str(key_field), str(key_value),
                                str(value_field), None if row.get(value_field) is None else str(row.get(value_field))))

    # (b) value domains: one row per (attribute, value) with sort order
    domain_rows = []
    for table_model in domain_tables:
        table_name = table_model["table"]
        for domain in table_model["domains"]:
            attribute_name = domain["attribute"]
            for i, value in enumerate(domain["values"]):
                domain_rows.append((publication_id, family_id, table_name, str(attribute_name), str(value), i))

    connection.autocommit = False
    if kv_rows:
        cursor.executemany(
            "INSERT INTO cfg.CombineVariable "
            "(MetadataPublicationId, PumpFamilyId, TableName, KeyField, KeyValue, ValueField, ValueValue) "
            "VALUES (?,?,?,?,?,?,?)",
            kv_rows,
        )
    if domain_rows:
        cursor.executemany(
            "INSERT INTO cfg.CombineValueDomain "
            "(MetadataPublicationId, PumpFamilyId, TableName, AttributeName, AttributeValue, SortOrder) "
            "VALUES (?,?,?,?,?,?)",
            domain_rows,
        )
    connection.commit()

    kv_total = cursor.execute(
        "SELECT COUNT(*) FROM cfg.CombineVariable WHERE MetadataPublicationId=? AND PumpFamilyId=?",
        publication_id, family_id).fetchone()[0]
    dom_total = cursor.execute(
        "SELECT COUNT(*) FROM cfg.CombineValueDomain WHERE MetadataPublicationId=? AND PumpFamilyId=?",
        publication_id, family_id).fetchone()[0]
    print(f"cfg.CombineVariable rows: {kv_total}")
    for row in cursor.execute(
        "SELECT TableName, COUNT(*) FROM cfg.CombineVariable "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? GROUP BY TableName ORDER BY TableName",
        publication_id, family_id).fetchall():
        print(f"  {row[0]}: {row[1]}")
    print(f"\ncfg.CombineValueDomain rows: {dom_total}")
    for row in cursor.execute(
        "SELECT AttributeName, COUNT(*) FROM cfg.CombineValueDomain "
        "WHERE MetadataPublicationId=? AND PumpFamilyId=? GROUP BY AttributeName ORDER BY AttributeName",
        publication_id, family_id).fetchall():
        print(f"  {row[0]}: {row[1]}")

    connection.close()


if __name__ == "__main__":
    main()
