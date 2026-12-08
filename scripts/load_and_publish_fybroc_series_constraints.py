"""Load Fybroc series-constraint candidates into staging and publish them to cfg.

Purpose: load the compiled Fybroc series / field / option candidates and publish
them as the cfg.SeriesFieldOption rows of an existing metadata publication,
replacing any Fybroc rows already published under it.

Source / inputs: CSV exports/fybroc_series_constraint_candidates.csv (override
with --file); required --publication-id of an existing cfg.MetadataPublication;
database connection from --server / --database / --driver (defaults from
DB_SERVER, DB_DATABASE, DB_DRIVER, then localhost / PumpConfiguratorDB /
ODBC Driver 18 for SQL Server). Reads cfg.PumpFamily and cfg.MetadataPublication.

Outputs / side effects: WRITES THE DATABASE. Inserts a batch row into
stg.SeriesFieldOptionImportBatch and the rows into stg.SeriesFieldOptionImport,
then deletes this family's rows for the publication from cfg.SeriesFieldOption
and re-inserts them from the staged batch. Rolls back on any error. Prints the
batch id and row count.

Run:
    uv run python scripts/load_and_publish_fybroc_series_constraints.py --publication-id <ID> [--file PATH]

Exit code: 0 on success; non-zero if the file is missing or has no rows, the
publication or the FYBROC family is not found, or any database error occurs.
"""
from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path

import pyodbc


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--file",
        type=Path,
        default=Path(
            "exports/fybroc_series_constraint_candidates.csv"
        ),
    )
    parser.add_argument(
        "--publication-id",
        type=int,
        required=True,
    )
    parser.add_argument(
        "--server",
        default=os.getenv("DB_SERVER", "localhost"),
    )
    parser.add_argument(
        "--database",
        default=os.getenv(
            "DB_DATABASE",
            "PumpConfiguratorDB",
        ),
    )
    parser.add_argument(
        "--driver",
        default=os.getenv(
            "DB_DRIVER",
            "ODBC Driver 18 for SQL Server",
        ),
    )
    return parser.parse_args()


def main() -> None:
    cli_arguments = parse_args()
    source_file = cli_arguments.file.resolve()

    if not source_file.exists():
        raise SystemExit(
            f"Candidate file not found: {source_file}"
        )

    with source_file.open(
        "r",
        newline="",
        encoding="utf-8-sig",
    ) as csv_file:
        candidate_rows = list(csv.DictReader(csv_file))

    if not candidate_rows:
        raise SystemExit(
            "Constraint candidate file has no rows."
        )

    connection_string = (
        f"DRIVER={{{cli_arguments.driver}}};"
        f"SERVER={cli_arguments.server};"
        f"DATABASE={cli_arguments.database};"
        "Trusted_Connection=yes;"
        "Encrypt=yes;"
        "TrustServerCertificate=yes;"
    )

    connection = pyodbc.connect(
        connection_string,
        autocommit=False,
    )

    try:
        cursor = connection.cursor()

        publication = cursor.execute(
            """
            SELECT Status
            FROM cfg.MetadataPublication
            WHERE MetadataPublicationId = ?;
            """,
            cli_arguments.publication_id,
        ).fetchone()

        if publication is None:
            raise RuntimeError(
                "Metadata publication was not found."
            )

        family = cursor.execute(
            """
            SELECT PumpFamilyId
            FROM cfg.PumpFamily
            WHERE FamilyCode = 'FYBROC';
            """
        ).fetchone()

        if family is None:
            raise RuntimeError(
                "FYBROC pump family was not found."
            )

        pump_family_id = int(family[0])

        batch_id = int(
            cursor.execute(
                """
                INSERT INTO stg.SeriesFieldOptionImportBatch
                (
                    FamilyCode,
                    SourceFile,
                    ExpectedRowCount,
                    Status
                )
                OUTPUT INSERTED.SeriesFieldOptionImportBatchId
                VALUES ('FYBROC', ?, ?, 'Loading');
                """,
                str(source_file),
                len(candidate_rows),
            ).fetchone()[0]
        )
        connection.commit()

        stage_insert_sql = """
        INSERT INTO stg.SeriesFieldOptionImport
        (
            SeriesFieldOptionImportBatchId,
            FamilyCode,
            SourceFieldCode,
            FieldCode,
            OptionValue,
            SeriesCode,
            WorkbookName,
            WorksheetName,
            SourceRow,
            SourceFieldCell,
            SourceValueCell,
            SourceSeriesCell,
            SourceProfile
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """

        stage_rows = [
            (
                batch_id,
                row["family_code"],
                row["source_field_code"],
                row["field_code"],
                row["option_value"],
                row["series_code"],
                row["workbook_name"],
                row["worksheet_name"],
                int(row["source_row"]),
                row["source_field_cell"],
                row["source_value_cell"],
                row["source_series_cell"],
                row["source_profile"],
            )
            for row in candidate_rows
        ]

        cursor.fast_executemany = True
        cursor.executemany(
            stage_insert_sql,
            stage_rows,
        )

        cursor.execute(
            """
            UPDATE stg.SeriesFieldOptionImportBatch
            SET LoadedRowCount = ?,
                Status = 'Loaded',
                CompletedAt = SYSUTCDATETIME()
            WHERE SeriesFieldOptionImportBatchId = ?;
            """,
            len(stage_rows),
            batch_id,
        )

        cursor.execute(
            """
            DELETE FROM cfg.SeriesFieldOption
            WHERE MetadataPublicationId = ?
              AND PumpFamilyId = ?;
            """,
            cli_arguments.publication_id,
            pump_family_id,
        )

        cursor.execute(
            """
            INSERT INTO cfg.SeriesFieldOption
            (
                MetadataPublicationId,
                PumpFamilyId,
                SourceFieldCode,
                FieldCode,
                OptionValue,
                SeriesCode,
                WorkbookName,
                WorksheetName,
                SourceRow,
                SourceFieldCell,
                SourceValueCell,
                SourceSeriesCell
            )
            SELECT
                ?,
                ?,
                SourceFieldCode,
                FieldCode,
                OptionValue,
                SeriesCode,
                WorkbookName,
                WorksheetName,
                SourceRow,
                SourceFieldCell,
                SourceValueCell,
                SourceSeriesCell
            FROM stg.SeriesFieldOptionImport
            WHERE SeriesFieldOptionImportBatchId = ?;
            """,
            cli_arguments.publication_id,
            pump_family_id,
            batch_id,
        )

        connection.commit()

        print(f"Import batch: {batch_id}")
        print(f"Relations loaded: {len(stage_rows)}")
        print(
            f"Published to metadata publication: "
            f"{cli_arguments.publication_id}"
        )

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


if __name__ == "__main__":
    main()
