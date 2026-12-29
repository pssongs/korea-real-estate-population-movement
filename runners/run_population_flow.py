
import argparse
import logging
import time

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from src.seoul_population_flow_etl import (
    create_db_engine,
    read_sql_file,
    read_districts_csv,
    generate_date_batches,
    get_population_flow,
    load_seoul_population_flow
)

from pathlib import Path


# Project root directory
PROJECT_ROOT = Path(__file__).resolve().parents[2]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)


def main(start_month, end_month):

    # Generate monthly processing batches
    date_batches = generate_date_batches(
        start_month,
        end_month
    )

    districts = read_districts_csv()
    engine = create_db_engine()

    try:
        # Create table if it does not exist
        create_table_query = read_sql_file(
            PROJECT_ROOT
            / "sql"
            / "etl"
            / "create_seoul_population_flow_table.sql"
        )

        with engine.begin() as conn:
            conn.execute(text(create_table_query))

        # Process each date batch
        for start, end in date_batches:

            start_time = time.time()

            logger.info(f"Starting batch: {start} -> {end}")

            result = get_population_flow(
                districts,
                start,
                end
            )

            extraction_time = time.time() - start_time
            load_start_time = time.time()

            # Retry database loading
            for attempt in range(3):

                try:
                    with engine.begin() as conn:
                        load_seoul_population_flow(conn, result)

                    break

                except OperationalError:

                    logger.warning(
                        f"DB connection failed. Retry {attempt + 1}/3"
                    )

                    if attempt < 2:
                        time.sleep(2 ** (attempt + 1))

            else:
                raise RuntimeError(
                    f"Database load failed: {start} -> {end}"
                )

            elapsed = time.time() - start_time
            load_time = time.time() - load_start_time

            logger.info(
                f"Completed batch: {start} -> {end}\n"
                f"Extraction: {extraction_time:.2f} seconds\n"
                f"Database Load: {load_time:.2f} seconds\n"
                f"Total: {elapsed:.2f} seconds"
            )

    finally:
        engine.dispose()


if __name__ == "__main__":

    parser = argparse.ArgumentParser(
        description="Run Seoul population flow ETL"
    )

    parser.add_argument(
        "--start-month",
        required=True,
        help="Starting month in YYYYMM format"
    )

    parser.add_argument(
        "--end-month",
        required=True,
        help="Ending month in YYYYMM format"
    )

    args = parser.parse_args()

    main(
        args.start_month,
        args.end_month
    )
