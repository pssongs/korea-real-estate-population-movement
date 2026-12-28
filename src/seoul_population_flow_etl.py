
import logging
import time
from pathlib import Path
import xml.etree.ElementTree as ET

import pandas as pd
import requests

from sqlalchemy import create_engine, text

from config import (
    POP_FLOW_BASE_URL,
    SERVICE_KEY,
    POP_FLOW_COLUMNS,
    BATCH_MONTHS,
    API_PAGE_SIZE,
    DB_URL
)


# --------------------------------------------------
# Configuration
# --------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DISTRICT_CSV_PATH = (
    PROJECT_ROOT / "data" / "seoul_district_codes.csv"
)

CREATE_TABLE_SQL_PATH = (
    PROJECT_ROOT / "sql" / "etl"
    / "create_seoul_population_flow_table.sql"
)

INSERT_SQL_PATH = (
    PROJECT_ROOT / "sql" / "etl"
    / "insert_seoul_population_flow.sql"
)

REQUIRED_COLUMNS = [
    "date",
    "from_province",
    "to_province",
    "from_district",
    "to_district",
    "total_people",
    "male",
    "female"
]

NUMERIC_COLUMNS = [
    "date",
    "total_people",
    "male",
    "female"
]


# --------------------------------------------------
# Database connection
# --------------------------------------------------

def create_db_engine():
    """Create SQLAlchemy database engine."""

    return create_engine(
        DB_URL,
        pool_pre_ping=True
    )


def read_sql_file(path):
    """Read SQL query from file."""

    with open(path, "r", encoding="utf-8") as file:
        return file.read()


def create_population_flow_table(engine):
    """Create destination table if it does not exist."""

    create_query = read_sql_file(CREATE_TABLE_SQL_PATH)

    with engine.begin() as conn:
        conn.execute(text(create_query))


# --------------------------------------------------
# District configuration
# --------------------------------------------------

def read_districts_csv():
    """Read Seoul district names and administrative codes."""

    df = pd.read_csv(DISTRICT_CSV_PATH)

    required = {"District", "Code"}

    if not required.issubset(df.columns):
        raise ValueError(
            "seoul_district_codes.csv is missing required columns."
        )

    df["District"] = df["District"].str.strip()

    df["Code"] = pd.to_numeric(
        df["Code"],
        errors="raise"
    )

    districts = dict(
        zip(df["District"], df["Code"])
    )

    if len(districts) != 25:
        raise ValueError(
            f"Expected 25 Seoul districts, found {len(districts)}."
        )

    return districts


# --------------------------------------------------
# API response transformation
# --------------------------------------------------

def return_df(root):
    """Convert XML item elements into a DataFrame."""

    items = root.findall(".//item")

    data = []

    for item in items:

        row = {}

        for child in item:

            if child.tag in POP_FLOW_COLUMNS:

                row[child.tag] = (
                    child.text.strip()
                    if child.text
                    else None
                )

        data.append(row)

    return pd.DataFrame(
        data,
        columns=POP_FLOW_COLUMNS
    )


def rename_columns(df):
    """Rename API fields to database column names."""

    return df.rename(columns={
        "statsYm": "date",
        "mvinCtpvNm": "from_province",
        "mvtCtpvNm": "to_province",
        "mvinSggNm": "from_district",
        "mvtSggNm": "to_district",
        "totNmprCnt": "total_people",
        "maleNmprCnt": "male",
        "femlNmprCnt": "female"
    })


def validate_and_convert_dataframe(df):
    """Validate required fields and convert numeric columns."""

    missing_columns = [
        col for col in REQUIRED_COLUMNS
        if col not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing required columns: {missing_columns}"
        )

    df = df.copy()

    for column in NUMERIC_COLUMNS:

        df[column] = pd.to_numeric(
            df[column],
            errors="raise"
        )

        if df[column].isna().any():
            raise ValueError(
                f"Null values found in numeric column: {column}"
            )

        df[column] = df[column].astype("int64")

    if (df[["total_people", "male", "female"]] < 0).any().any():
        raise ValueError(
            "Negative population values detected."
        )

    if not (
        df["total_people"] == df["male"] + df["female"]
    ).all():

        raise ValueError(
            "Population totals do not match male + female."
        )

    return df[REQUIRED_COLUMNS]


# --------------------------------------------------
# API extraction and retry handling
# --------------------------------------------------

def fetch_population_flow_page(
    params,
    origin,
    destination,
    page_number
):
    """Fetch one API page with retries and response validation."""

    max_retries = 4

    for attempt in range(max_retries):

        try:

            response = requests.get(
                POP_FLOW_BASE_URL,
                params=params,
                timeout=30
            )

            response.raise_for_status()

            root = ET.fromstring(response.text)

            head = root.find("head")

            if head is None:
                raise ValueError(
                    "API response is missing the head element."
                )

            result_code = head.findtext("resultCode")
            result_message = head.findtext("resultMsg")

            if result_code != "0":
                raise RuntimeError(
                    f"API error {result_code}: {result_message}"
                )

            total_count = int(
                head.findtext("totalCount")
            )

            current_page = int(
                head.findtext("pageNo")
            )

            if current_page != page_number:
                raise ValueError(
                    f"Expected page {page_number}, "
                    f"received page {current_page}."
                )

            if total_count < 0:
                raise ValueError(
                    f"Invalid totalCount: {total_count}"
                )

            return root, total_count

        except (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout
        ) as error:

            logger.warning(
                f"Request failed: {origin} -> {destination}, "
                f"page {page_number}: {error} "
                f"(attempt {attempt + 1}/{max_retries})"
            )

        except requests.exceptions.HTTPError as error:

            status = (
                error.response.status_code
                if error.response is not None
                else None
            )

            if status not in (429, 500, 502, 503, 504):
                logger.exception(
                    f"Permanent HTTP error {status}: "
                    f"{origin} -> {destination}"
                )
                raise

            logger.warning(
                f"Temporary HTTP error {status}: "
                f"{origin} -> {destination}, "
                f"page {page_number} "
                f"(attempt {attempt + 1}/{max_retries})"
            )

        except ET.ParseError:
            logger.exception(
                f"Invalid XML response: "
                f"{origin} -> {destination}"
            )
            raise

        if attempt < max_retries - 1:
            time.sleep(2 ** (attempt + 1))

    raise RuntimeError(
        f"Failed after {max_retries} attempts: "
        f"{origin} -> {destination}, page {page_number}"
    )


# --------------------------------------------------
# Population flow extraction
# --------------------------------------------------

def get_population_flow(districts, start_date, end_date):
    """Extract population flow for all origin/destination pairs."""

    if API_PAGE_SIZE < 1:
        raise ValueError("API_PAGE_SIZE must be at least 1.")

    dfs = []

    completed = 0
    total = len(districts) ** 2

    for origin in districts:

        for destination in districts:

            params = {
                "serviceKey": SERVICE_KEY,
                "mvinAdmmCd": districts[origin],
                "mvtAdmmCd": districts[destination],
                "srchFrYm": start_date,
                "srchToYm": end_date,
                "lv": 2,
                "type": "XML",
                "numOfRows": API_PAGE_SIZE,
                "pageNo": 1
            }

            # Fetch first page.
            root, total_count = fetch_population_flow_page(
                params,
                origin,
                destination,
                1
            )

            total_pages = (
                total_count + API_PAGE_SIZE - 1
            ) // API_PAGE_SIZE

            pair_dfs = []

            first_page_df = rename_columns(
                return_df(root)
            )

            if not first_page_df.empty:
                pair_dfs.append(first_page_df)

            # Retrieve remaining pages.
            for page_number in range(2, total_pages + 1):

                page_params = params.copy()
                page_params["pageNo"] = page_number

                root, page_total_count = fetch_population_flow_page(
                    page_params,
                    origin,
                    destination,
                    page_number
                )

                if page_total_count != total_count:
                    raise ValueError(
                        f"totalCount changed during extraction: "
                        f"{origin} -> {destination}, "
                        f"page {page_number}"
                    )

                page_df = rename_columns(
                    return_df(root)
                )

                if not page_df.empty:
                    pair_dfs.append(page_df)

            # Combine all pages for this district pair.
            if pair_dfs:

                pair_df = pd.concat(
                    pair_dfs,
                    ignore_index=True
                )

            else:
                pair_df = pd.DataFrame(
                    columns=REQUIRED_COLUMNS
                )

            extracted_count = len(pair_df)

            if extracted_count != total_count:
                raise ValueError(
                    f"Record count mismatch: "
                    f"{origin} -> {destination}. "
                    f"API expected {total_count}, "
                    f"ETL extracted {extracted_count}"
                )

            if not pair_df.empty:

                missing_columns = [
                    col for col in REQUIRED_COLUMNS
                    if col not in pair_df.columns
                ]

                if missing_columns:
                    raise ValueError(
                        f"Missing required columns: {missing_columns}"
                    )

                dfs.append(pair_df)

            else:

                logger.info(
                    f"No records returned: "
                    f"{origin} -> {destination}"
                )

            completed += 1

            logger.info(
                f"{completed}/{total}: "
                f"Fetched {origin} -> {destination} "
                f"({extracted_count}/{total_count} records, "
                f"{total_pages} pages)"
            )

    logger.info(
        f"Extraction complete: {completed}/{total} "
        f"district combinations"
    )

    if not dfs:

        logger.warning(
            f"No population flow records found for "
            f"{start_date} -> {end_date}"
        )

        return pd.DataFrame(
            columns=REQUIRED_COLUMNS
        )

    result = pd.concat(
        dfs,
        ignore_index=True
    )

    return validate_and_convert_dataframe(result)


# --------------------------------------------------
# Date batching
# --------------------------------------------------

def generate_date_batches(start_date, end_date):
    """Split a date range into batches of BATCH_MONTHS."""

    if BATCH_MONTHS < 1:
        raise ValueError(
            "BATCH_MONTHS must be at least 1."
        )

    current = pd.to_datetime(
        start_date,
        format="%Y%m"
    )

    end = pd.to_datetime(
        end_date,
        format="%Y%m"
    )

    if current > end:
        return []

    date_batches = []

    while current <= end:

        batch_end = min(
            current + pd.DateOffset(
                months=BATCH_MONTHS - 1
            ),
            end
        )

        date_batches.append((
            current.strftime("%Y%m"),
            batch_end.strftime("%Y%m")
        ))

        current = (
            batch_end + pd.DateOffset(months=1)
        )

    return date_batches


# --------------------------------------------------
# Database loading
# --------------------------------------------------

def load_seoul_population_flow(
    conn,
    df,
    replace_existing=False
):
    """
    Load population flow records into PostgreSQL.

    replace_existing=False:
        Insert new records and ignore existing primary keys.

    replace_existing=True:
        Delete the months represented in the DataFrame,
        then insert the refreshed records.

    The caller must use a database transaction.
    """

    if df.empty:
        logger.info(
            "No records to insert for this batch."
        )
        return

    df = validate_and_convert_dataframe(df)

    if replace_existing:

        months = sorted(
            df["date"].unique().tolist()
        )

        logger.info(
            f"Replacing existing records for months: {months}"
        )

        delete_query = text("""
            DELETE FROM seoul_population_flow
            WHERE date = :date
        """)

        for month in months:

            conn.execute(
                delete_query,
                {"date": int(month)}
            )

    records = df.to_dict(
        orient="records"
    )

    insert_query = read_sql_file(
        INSERT_SQL_PATH
    )

    batch_size = 100

    for i in range(0, len(records), batch_size):

        batch = records[i:i + batch_size]

        conn.execute(
            text(insert_query),
            batch
        )

        logger.info(
            f"{min(i + batch_size, len(records))}/"
            f"{len(records)} records processed"
        )

    logger.info(
        f"Successfully loaded {len(records)} "
        f"population flow records."
    )

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    engine = create_engine(DB_URL, pool_pre_ping=True)

    try:
        create_population_flow_table(engine)

        districts = read_districts_csv()

        batches = generate_date_batches(
            "202608",
            "202611"
        )

        for start_date, end_date in batches:
            logging.info(
                f"Starting ingestion: {start_date} to {end_date}"
            )

            df = get_population_flow(
                districts=districts,
                start_date=start_date,
                end_date=end_date
            )

            logging.info(
                f"Extraction completed: {len(df)} records"
            )

            with engine.begin() as conn:
                load_seoul_population_flow(
                    conn,
                    df,
                    replace_existing=False
                )

            logging.info(
                f"Successfully loaded {start_date} to {end_date}"
            )

    finally:
        engine.dispose()