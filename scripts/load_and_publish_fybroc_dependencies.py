"""Load Fybroc dependency candidates into staging and publish them to cfg.

Purpose: load the compiled Fybroc field-option dependency candidates and
publish them as the dependency rows of an existing metadata publication,
replacing any Fybroc dependencies already published under it.

Source / inputs: CSV exports/fybroc_dependency_candidates.csv (override with
--file); required --publication-id of an existing cfg.MetadataPublication;
database connection from --server / --database / --driver (defaults from
DB_SERVER, DB_DATABASE, DB_DRIVER, then localhost / PumpConfiguratorDB /
ODBC Driver 18 for SQL Server). Reads cfg.PumpFamily and cfg.MetadataPublication.

Outputs / side effects: WRITES THE DATABASE. Inserts a batch row into
stg.FieldOptionDependencyImportBatch and the rows into
stg.FieldOptionDependencyImport, then deletes this family's rows for the
publication from cfg.FieldOptionDependency and re-inserts them from the staged
batch. Rolls back on any error. Prints the batch id and row count.

Run:
    uv run python scripts/load_and_publish_fybroc_dependencies.py --publication-id <ID> [--file PATH]

Exit code: 0 on success; non-zero if the file has no rows, the FYBROC family or
the publication is not found, or any database error occurs.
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
            "exports/fybroc_dependency_candidates.csv"
        ),
    )
    parser.add_argument("--publication-id", type=int, required=True)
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

    with source_file.open(
        "r",
        newline="",
        encoding="utf-8-sig",
    ) as csv_file:
        candidate_rows = list(csv.DictReader(csv_file))

    if not candidate_rows:
        raise SystemExit("Dependency candidate file has no rows.")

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

        family_row = cursor.execute(
            """
            SELECT PumpFamilyId
            FROM cfg.PumpFamily
            WHERE FamilyCode = 'FYBROC';
            """
        ).fetchone()

        if family_row is None:
            raise RuntimeError("FYBROC pump family was not found.")

        family_id = int(family_row[0])

        publication = cursor.execute(
            """
            SELECT MetadataPublicationId
            FROM cfg.MetadataPublication
            WHERE MetadataPublicationId = ?;
            """,
            cli_arguments.publication_id,
        ).fetchone()

        if publication is None:
            raise RuntimeError("Metadata publication was not found.")

        batch_id = int(
            cursor.execute(
                """
                INSERT INTO stg.FieldOptionDependencyImportBatch
                (
                    FamilyCode,
                    SourceFile,
                    ExpectedRowCount,
                    Status
                )
                OUTPUT INSERTED.FieldOptionDependencyImportBatchId
                VALUES ('FYBROC', ?, ?, 'Loading');
                """,
                str(source_file),
                len(candidate_rows),
            ).fetchone()[0]
        )
        connection.commit()

        insert_sql = """
        INSERT INTO stg.FieldOptionDependencyImport
        (
            FieldOptionDependencyImportBatchId,
            FamilyCode,
            DependencyCode,
            TargetFieldCode,
            TargetDisplayValue,
            TargetIdentifierCode,
            SeriesCode,
            ContextJson,
            SourceWorkbook,
            SourceWorksheet,
            SourceReference
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """

        insert_rows = [
            (
                batch_id,
                row["family_code"],
                row["dependency_code"],
                row["target_field_code"],
                row["target_display_value"],
                row["target_identifier_code"] or None,
                row["series_code"] or None,
                row["context_json"],
                row["source_workbook"],
                row["source_worksheet"],
                row["source_reference"],
            )
            for row in candidate_rows
        ]

        cursor.fast_executemany = True
        cursor.executemany(insert_sql, insert_rows)

        cursor.execute(
            """
            UPDATE stg.FieldOptionDependencyImportBatch
            SET LoadedRowCount = ?,
                Status = 'Loaded',
                CompletedAt = SYSUTCDATETIME()
            WHERE FieldOptionDependencyImportBatchId = ?;
            """,
            len(insert_rows),
            batch_id,
        )

        cursor.execute(
            """
            DELETE FROM cfg.FieldOptionDependency
            WHERE MetadataPublicationId = ?
              AND PumpFamilyId = ?;
            """,
            cli_arguments.publication_id,
            family_id,
        )

        cursor.execute(
            """
            INSERT INTO cfg.FieldOptionDependency
            (
                MetadataPublicationId,
                PumpFamilyId,
                DependencyCode,
                TargetFieldCode,
                TargetDisplayValue,
                TargetIdentifierCode,
                SeriesCode,
                ContextJson,
                SourceWorkbook,
                SourceWorksheet,
                SourceReference
            )
            SELECT
                ?, ?,
                DependencyCode,
                TargetFieldCode,
                TargetDisplayValue,
                TargetIdentifierCode,
                SeriesCode,
                ContextJson,
                SourceWorkbook,
                SourceWorksheet,
                SourceReference
            FROM stg.FieldOptionDependencyImport
            WHERE FieldOptionDependencyImportBatchId = ?;
            """,
            cli_arguments.publication_id,
            family_id,
            batch_id,
        )

        connection.commit()

        print(f"Dependency batch: {batch_id}")
        print(f"Relations loaded: {len(insert_rows):,}")
        print(
            "Published to metadata publication: "
            f"{cli_arguments.publication_id}"
        )

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


if __name__ == "__main__":
    main()
