"""Load vertical series data: Pump Options Vertical combinations + pricing for 5530/7500.

Purpose: stage the vertical Pump Options combination table and publish the base
pump prices of the vertical series (5530, 7500, 7530) so the vertical models
can be configured and priced.

Source / inputs:
  - workbooks/Fybroc/Nomenclature_V6.xlsm, sheet "Pump Options - Vertical",
    rows 14-23053, columns C-N (combination fields + hex code).
  - workbooks/Fybroc/Price Estimator-Fybroc.xlsm, sheet "Pricebook", rows 6-49:
    5530 block (size col 126, price col 127), 7500 block (size col 133, price
    col 137), 7530 block (size col 157, price col 159).
  - DB: MAX(ImportBatchId) of stg.SegmentCombinationImportBatch and the current
    price.PriceBookVersion (IsCurrent=1).

Outputs / side effects: WRITES to the database (PumpConfiguratorDB on localhost):
  - INSERTs the vertical combinations into stg.SegmentCombinationImport
    (SegmentCode 'PUMP_OPTIONS_VERTICAL') under the latest import batch, in
    batches of 1000.
  - INSERTs 'base_pump' rules into price.PriceRule for the current price book
    version (rows that fail, e.g. duplicates, are skipped silently).
  - CREATE OR ALTER VIEW cfg.vw_SegmentCombinationLookup (loaded FYBROC batches).
  Prints extraction/insert counts and a verification count per series.

Run: $env:PYTHONPATH="."; uv run python scripts/load_vertical_data.py   (no API needed)

Exit code: 0 on completion; non-zero if an unhandled error is raised.
"""
import openpyxl
import pyodbc
import json
import hashlib

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;"
    "Trusted_Connection=yes;"
    "Encrypt=yes;"
    "TrustServerCertificate=yes;"
)

WORKBOOK = "workbooks/Fybroc/Nomenclature_V6.xlsm"


def load_vertical_pump_options():
    """Load the 23,040-row vertical Pump Options combination table."""
    print("Loading Vertical Pump Options from Nomenclature_V6...")
    workbook = openpyxl.load_workbook(WORKBOOK, read_only=True, data_only=True)
    worksheet = workbook["Pump Options - Vertical"]

    # Data: rows 14-23053, cols C-Q
    # Col C=key, D=Shaft Material, E=Impeller Sleeve, F=Wetted Hardware,
    # G=Pump Elastomers, H=Flush, I=Flush Options, J=Impeller Balance,
    # K=Vapor Protection, L=Strainer, M=Hex-Code, N=ID
    FIELDS = [
        (4, "SHAFT_MATERIAL"),
        (5, "IMPELLER_SLEEVE"),
        (6, "WETTED_HARDWARE"),
        (7, "PUMP_ELASTOMERS"),
        (8, "FLUSH"),
        (9, "FLUSH_OPTIONS"),
        (10, "IMPELLER_BALANCE"),
        (11, "VAPOR_PROTECTION"),
        (12, "STRAINER"),
    ]

    rows = []
    for row_tuple in worksheet.iter_rows(min_row=14, max_row=23053, min_col=3, max_col=14, values_only=True):
        hex_code = row_tuple[10]  # col M (index 10 from col C=0)
        if hex_code is None:
            break
        hex_code = str(hex_code).strip()

        selections = {}
        for col_offset, field_name in FIELDS:
            cell_value = row_tuple[col_offset - 3]  # adjust for min_col=3
            selections[field_name] = str(cell_value).strip() if cell_value else ""

        combination_key = "|".join(selections.values())
        selections_json = json.dumps(selections, ensure_ascii=False)

        rows.append((hex_code, combination_key, selections_json))

    workbook.close()
    print(f"  Extracted {len(rows)} vertical pump options rows")
    return rows


def load_vertical_pricing():
    """Load 5530 and 7500 pricing from Pricebook."""
    print("Loading vertical pricing from Pricebook...")
    workbook = openpyxl.load_workbook(
        "workbooks/Fybroc/Price Estimator-Fybroc.xlsm",
        read_only=True, data_only=True,
    )
    worksheet = workbook["Pricebook"]

    pricing_rows = []

    # 5530 block: col 126-130, row 5 headers, row 6+ data
    print("  5530 pricing...")
    for row_number in range(6, 50):
        size = worksheet.cell(row=row_number, column=126).value
        price = worksheet.cell(row=row_number, column=127).value
        if size is None:
            break
        if price is not None:
            try:
                pricing_rows.append(("5530", str(size).strip(), float(price)))
            except (ValueError, TypeError):
                pass

    # 7500 block: col 133+, row 5 headers, row 6+ data
    print("  7500 pricing...")
    for row_number in range(6, 50):
        size = worksheet.cell(row=row_number, column=133).value
        price = worksheet.cell(row=row_number, column=137).value  # first price col
        if size is None:
            break
        if price is not None:
            try:
                pricing_rows.append(("7500", str(size).strip(), float(price)))
            except (ValueError, TypeError):
                pass

    # 7530 block: col 157+
    print("  7530 pricing...")
    for row_number in range(6, 50):
        size = worksheet.cell(row=row_number, column=157).value
        price = worksheet.cell(row=row_number, column=159).value
        if size is None:
            break
        if price is not None:
            try:
                pricing_rows.append(("7530", str(size).strip(), float(price)))
            except (ValueError, TypeError):
                pass

    workbook.close()
    print(f"  Total vertical pricing rows: {len(pricing_rows)}")
    return pricing_rows


def main():
    # 1. Load vertical pump options
    vertical_pump_options = load_vertical_pump_options()

    connection = pyodbc.connect(CONNECTION_STRING, autocommit=False)
    cursor = connection.cursor()

    # Get the latest batch ID
    batch_id = cursor.execute(
        "SELECT MAX(ImportBatchId) FROM stg.SegmentCombinationImportBatch"
    ).fetchone()[0]

    # Insert vertical pump options into staging
    print(f"Inserting {len(vertical_pump_options)} vertical PUMP_OPTIONS into staging (batch {batch_id})...")
    batch_size = 1000
    inserted_count = 0
    for i in range(0, len(vertical_pump_options), batch_size):
        batch = vertical_pump_options[i:i + batch_size]
        cursor.executemany(
            "INSERT INTO stg.SegmentCombinationImport "
            "(ImportBatchId, FamilyCode, WorkbookRole, WorkbookName, WorksheetName, "
            " SegmentCode, SegmentName, SourceRow, SourceId, SegmentValue, ExpectedWidth, "
            " CombinationKey, SelectionsJson, SourceCellsJson, SourceProfile) "
            "VALUES (?, 'FYBROC', 'vertical_pump_options', 'Nomenclature_V6.xlsm', "
            " 'Pump Options - Vertical', 'PUMP_OPTIONS_VERTICAL', 'Pump Options Vertical', "
            " ?, ?, ?, 4, ?, ?, '{}', 'F110.5b')",
            [(batch_id, index + i, index + i, hex_code, combination_key, selections_json)
             for index, (hex_code, combination_key, selections_json) in enumerate(batch, i + 1)],
        )
        inserted_count += len(batch)
    connection.commit()
    print(f"  Inserted {inserted_count} rows")

    # 2. Load vertical pricing
    pricing_rows = load_vertical_pricing()

    price_book_version_id = cursor.execute(
        "SELECT PriceBookVersionId FROM price.PriceBookVersion WHERE IsCurrent=1"
    ).fetchone()[0]

    print(f"Inserting vertical pricing into price.PriceRule...")
    for series, size, amount in pricing_rows:
        try:
            cursor.execute(
                "INSERT INTO price.PriceRule "
                "(PriceBookVersionId, RuleCode, RuleName, RuleType, ComponentCode, SeriesCode, "
                " Priority, Amount, PricingStatus, IsActive, SourceSizeValue, SourceOptionValue) "
                "VALUES (?, ?, ?, 'base_pump', 'BASE_PUMP', ?, 100, ?, 'found', 1, ?, 'VR-1 (Standard)')",
                price_book_version_id, f"{series}-BASE-{size}-VR1", f"{series} Base {size}",
                series, amount, size.upper(),
            )
        except Exception:
            pass  # skip duplicates
    connection.commit()

    # 3. Update the view to include vertical pump options
    cursor.execute("""
    CREATE OR ALTER VIEW cfg.vw_SegmentCombinationLookup AS
    SELECT SegmentCode, CombinationKey, CombinationKeyHash, SegmentValue, SelectionsJson, FamilyCode
    FROM stg.SegmentCombinationImport
    WHERE ImportBatchId IN (
        SELECT ImportBatchId FROM stg.SegmentCombinationImportBatch
        WHERE FamilyCode = 'FYBROC' AND Status = 'Loaded'
    );
    """)
    connection.commit()

    # Verify
    view_row_count = cursor.execute(
        "SELECT COUNT(*) FROM cfg.vw_SegmentCombinationLookup WHERE SegmentCode='PUMP_OPTIONS_VERTICAL'"
    ).fetchone()[0]
    print(f"\nVertical PUMP_OPTIONS in lookup view: {view_row_count}")

    pricing_counts = cursor.execute("""
        SELECT SeriesCode, COUNT(*) FROM price.PriceRule pr
        JOIN price.PriceBookVersion pbv ON pbv.PriceBookVersionId=pr.PriceBookVersionId AND pbv.IsCurrent=1
        WHERE pr.SeriesCode IN ('5530','7500','7530') AND pr.IsActive=1
        GROUP BY pr.SeriesCode
    """).fetchall()
    print("Vertical pricing loaded:")
    for count_row in pricing_counts:
        print(f"  {count_row[0]}: {count_row[1]} rules")

    connection.close()
    print("\nDone!")


if __name__ == "__main__":
    main()
