"""Load the 5500 series base-pump pricing from the Fybroc Price Estimator Pricebook into SQL.

Purpose: reads the 5500 block of the Pricebook (VR-1 price per size and setting) and
inserts one base_pump price rule per row into the current price book version.

Source / inputs: workbooks/Fybroc/Price Estimator-Fybroc.xlsm, sheet "Pricebook",
rows 6-299 (stops at the first row with an empty size and setting); column 87 =
size, column 88 = setting, column 91 = VR-1 price. Reads price.PriceBookVersion
(IsCurrent=1) from PumpConfiguratorDB.

Outputs / side effects: WRITES to price.PriceRule (autocommit): one row per
size/setting with RuleCode 5500-BASE-<size>-S<setting>-VR1, SeriesCode 5500,
ComponentCode BASE_PUMP, Priority 100, PricingStatus found. Rows that fail to
insert (e.g. duplicates) are silently skipped. Prints the extracted, inserted and
total 5500 rule counts.

Run:
  uv run python scripts/load_5500_pricing.py

Exit code: 0 on completion (no pass/fail checks; it is a loader, not an audit).
"""
import openpyxl
import pyodbc

CONNECTION_STRING = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=localhost;"
    "DATABASE=PumpConfiguratorDB;"
    "Trusted_Connection=yes;"
    "Encrypt=yes;"
    "TrustServerCertificate=yes;"
)

def main():
    # Read 5500 pricing from Pricebook (cols 87-115)
    workbook = openpyxl.load_workbook(
        "workbooks/Fybroc/Price Estimator-Fybroc.xlsm",
        read_only=True, data_only=True,
    )
    worksheet = workbook["Pricebook"]

    # Extract rows: col87=size, col88=setting, col91=VR-1 price
    price_rows = []
    for row_number in range(6, 300):
        size = worksheet.cell(row=row_number, column=87).value
        setting = worksheet.cell(row=row_number, column=88).value
        if size is None and setting is None:
            break
        price_vr1 = worksheet.cell(row=row_number, column=91).value
        if size and price_vr1 is not None:
            try:
                parsed_amount = float(price_vr1)
                price_rows.append((str(size).strip(), str(setting).strip() if setting else "1", parsed_amount))
            except (ValueError, TypeError):
                pass
    workbook.close()
    print(f"Extracted {len(price_rows)} pricing rows from 5500 block")

    # Load into SQL
    connection = pyodbc.connect(CONNECTION_STRING, autocommit=True)
    cursor = connection.cursor()

    price_book_version_id = cursor.execute(
        "SELECT PriceBookVersionId FROM price.PriceBookVersion WHERE IsCurrent=1"
    ).fetchone()[0]

    inserted = 0
    for size, setting, amount in price_rows:
        rule_code = f"5500-BASE-{size}-S{setting}-VR1"
        try:
            cursor.execute(
                "INSERT INTO price.PriceRule "
                "(PriceBookVersionId, RuleCode, RuleName, RuleType, ComponentCode, SeriesCode, "
                " Priority, Amount, PricingStatus, IsActive, SourceSizeValue, SourceOptionValue) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                price_book_version_id,
                rule_code,
                f"5500 Base {size} Setting {setting} VR-1",
                "base_pump",
                "BASE_PUMP",
                "5500",
                100,
                amount,
                "found",
                1,
                size.upper(),
                "VR-1 (Standard)",
            )
            inserted += 1
        except Exception:
            pass  # skip duplicates

    # Verify
    rule_count = cursor.execute(
        "SELECT COUNT(*) FROM price.PriceRule pr "
        "JOIN price.PriceBookVersion pbv ON pbv.PriceBookVersionId=pr.PriceBookVersionId AND pbv.IsCurrent=1 "
        "WHERE pr.SeriesCode='5500' AND pr.IsActive=1"
    ).fetchone()[0]

    print(f"Inserted: {inserted}")
    print(f"Total 5500 price rules: {rule_count}")
    connection.close()


if __name__ == "__main__":
    main()
