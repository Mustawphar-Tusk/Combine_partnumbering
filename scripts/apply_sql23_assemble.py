"""Re-apply sql/23 (cfg.usp_AssembleConfiguredProduct, CREATE OR ALTER).

Purpose: redeploy the stored procedure cfg.usp_AssembleConfiguredProduct after
the SQL file has been edited.

Source / inputs: sql/23_Create_Assemble_Configured_Product.sql (relative to the
working directory, so run from the repository root), split into batches on
lines that contain only GO.

Outputs / side effects: executes each batch against localhost / PumpConfiguratorDB
(autocommit), which creates or alters cfg.usp_AssembleConfiguredProduct. Prints
"sql/23 applied" at the end.

Run: uv run python scripts/apply_sql23_assemble.py

Exit code: 0 on success; an unhandled pyodbc error exits non-zero.
"""
import re
import sys
from pathlib import Path

import pyodbc

CONNECTION_STRING = ('DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost;DATABASE=PumpConfiguratorDB;'
                     'Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;')
sql_text = Path("sql/23_Create_Assemble_Configured_Product.sql").read_text(encoding="utf-8-sig")
connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
cursor = connection.cursor()
for batch in re.split(r"(?im)^\s*GO\s*$", sql_text):
    if batch.strip():
        cursor.execute(batch)
        while cursor.nextset():
            pass
print("sql/23 applied")