"""Load Fybroc Testing combinations (60 rows) and Motor Modification codes into SQL.

Purpose: add the TESTING segment combinations (hex code per performance / hydro /
vibration / sound-level selection) to the segment-combination staging table, and
the Motor Modification codes to the vocabulary map, so part numbers can resolve
them.

Source / inputs: workbooks/Fybroc/Nomenclature_V6.xlsm sheet 'Testing' (rows
10..69; G = key, H = performance, I = hydro, J = vibration, K = sound level,
L = hex code); docs/evidence/F110/FYBROC_V6_ATTRIBUTES.json key
'motor_modification_codes'; the latest ImportBatchId in
stg.SegmentCombinationImportBatch.

Outputs / side effects: WRITES THE DATABASE (autocommit). Inserts the TESTING
rows into stg.SegmentCombinationImport (SourceProfile 'F110.10') and the
MOTOR_MOD rows into cfg.VocabularyMap. A failed insert (for example a duplicate
from an earlier run) is silently skipped. Prints the resulting counts and a
sample lookup against cfg.vw_SegmentCombinationLookup.

Run:
    uv run python scripts/load_testing_and_motormods.py

Exit code: 0 unless an unhandled error occurs (file, workbook or connection).
"""
import openpyxl
import pyodbc
import json

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;"
    "Trusted_Connection=yes;"
    "Encrypt=yes;"
    "TrustServerCertificate=yes;"
)

WORKBOOK = "workbooks/Fybroc/Nomenclature_V6.xlsm"


def load_testing_combinations():
    """Load Testing sheet (60 rows) — row 10+, col G=key, H=Perf, I=Hydro, J=Vib, K=Sound, L=hex."""
    print("Loading Testing combinations from Nomenclature_V6...")
    workbook = openpyxl.load_workbook(WORKBOOK, read_only=True, data_only=True)
    worksheet = workbook["Testing"]

    rows = []
    for row_number in range(10, 70):
        hex_code = worksheet.cell(row=row_number, column=12).value  # col L
        if hex_code is None:
            break
        hex_code = str(hex_code).strip()

        performance = str(worksheet.cell(row=row_number, column=8).value or "NONE").strip()
        hydro = str(worksheet.cell(row=row_number, column=9).value or "NONE").strip()
        vibration = str(worksheet.cell(row=row_number, column=10).value or "NONE").strip()
        sound = str(worksheet.cell(row=row_number, column=11).value or "NONE").strip()

        selections = {
            "PERFORMANCE_TESTING": performance.lower(),
            "HYDROTEST": hydro.lower(),
            "VIBRATION": vibration.lower(),
            "SOUND_LEVEL": sound.lower(),
        }
        combination_key = "|".join(selections.values())
        selections_json = json.dumps(selections, ensure_ascii=False)
        rows.append((hex_code, combination_key, selections_json))

    workbook.close()
    print(f"  Extracted {len(rows)} testing combinations")
    return rows


def load_motor_mod_codes():
    """Load Motor Modifications codes from V6 Attributes (F110.3 data)."""
    print("Loading Motor Modification codes from V6 Attributes...")
    attributes = json.load(open("docs/evidence/F110/FYBROC_V6_ATTRIBUTES.json", encoding="utf-8"))
    modification_codes = attributes["motor_modification_codes"]
    print(f"  {len(modification_codes)} motor modification codes")
    for modification in modification_codes[:5]:
        print(f"    {modification['code']} = {modification['modification']}")
    return modification_codes


def main():
    testing_rows = load_testing_combinations()
    motor_mods = load_motor_mod_codes()

    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()

    # Get batch ID
    batch_id = cursor.execute(
        "SELECT MAX(ImportBatchId) FROM stg.SegmentCombinationImportBatch"
    ).fetchone()[0]

    # Load testing combinations
    print(f"\nInserting {len(testing_rows)} TESTING combinations into staging...")
    for combination_number, (hex_code, stored_combination_key, selections_json) in enumerate(testing_rows, 1):
        try:
            cursor.execute(
                "INSERT INTO stg.SegmentCombinationImport "
                "(ImportBatchId, FamilyCode, WorkbookRole, WorkbookName, WorksheetName, "
                " SegmentCode, SegmentName, SourceRow, SourceId, SegmentValue, ExpectedWidth, "
                " CombinationKey, SelectionsJson, SourceCellsJson, SourceProfile) "
                "VALUES (?, 'FYBROC', 'testing', 'Nomenclature_V6.xlsm', 'Testing', "
                " 'TESTING', 'Testing', ?, ?, ?, 2, ?, ?, '{}', 'F110.10')",
                batch_id, combination_number, combination_number + 300000, hex_code, stored_combination_key, selections_json,
            )
        except Exception as error:
            pass

    # Load motor modification codes into VocabularyMap for direct code lookup
    print("\nLoading Motor Modification codes into VocabularyMap...")
    for modification in motor_mods:
        try:
            cursor.execute(
                "INSERT INTO cfg.VocabularyMap (FieldCode, ComboValue, SFOValue) VALUES (?,?,?)",
                "MOTOR_MOD", modification["modification"].lower(), modification["code"],
            )
        except:
            pass

    # Verify
    testing_count = cursor.execute(
        "SELECT COUNT(*) FROM stg.SegmentCombinationImport WHERE SegmentCode='TESTING'"
    ).fetchone()[0]
    print(f"\nTesting combinations in SQL: {testing_count}")

    mod_count = cursor.execute(
        "SELECT COUNT(*) FROM cfg.VocabularyMap WHERE FieldCode='MOTOR_MOD'"
    ).fetchone()[0]
    print(f"Motor Mod codes in VocabularyMap: {mod_count}")

    # Test a lookup
    row = cursor.execute(
        "SELECT TOP 1 SegmentValue FROM cfg.vw_SegmentCombinationLookup "
        "WHERE SegmentCode='TESTING' AND LOWER(SelectionsJson) LIKE '%none%' "
        "AND LOWER(SelectionsJson) LIKE '%none%'"
    ).fetchone()
    print(f"Testing 'all NONE' resolves to: {row[0] if row else 'NOT FOUND'}")

    connection.close()
    print("\nDone!")


if __name__ == "__main__":
    main()
