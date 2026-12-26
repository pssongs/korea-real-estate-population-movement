import pandas as pd
import requests, time, logging
import xml.etree.ElementTree as ET
from sqlalchemy import text, create_engine
from config import SERVICE_KEY, APT_SALES_BASE_URL, APT_SALES_COLUMNS, START_DATE, END_DATE, DB_URL
from seoul_population_flow_etl  import read_sql_file

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)

# Returns a dict mapping district name to the first 5 numbers of respective code
def read_district_code_five(df):
    required = {"District","Code"}

    if not required.issubset(df.columns):
        logger.error('seoul_district_codes.csv is missing required columns.')
        raise ValueError("CSV missing required columns.")

    df["District"] = df["District"].str.strip()
    df["Code"] = df["Code"].astype(str).str[:5]

    return dict(zip(df['District'],df['Code']))

# Takes in XML text and returns a DataFrame with the relevant columns
def return_df(root):
    items = root.findall(".//item")
    data = []

    for item in items:
        row = {}

        for child in item:
            if child.tag in APT_SALES_COLUMNS:
                row[child.tag] = child.text.strip() if child.text else None

        data.append(row)

    return pd.DataFrame(data)

def rename_df(df):
    return df.rename(columns={
        "aptNm":"apt_name",
        "sggCd":"district_code",
        "buildYear":"build_year",
        'excluUseAr':'size_m2',
        'dealAmount':'price_manwon',
        'jibun':'unit',
        'umdNm':'dong'
    })

# Creates 6 digit date column yyyymm
def convert_date_column(df):
    df["deal_date"] = (
        df["dealYear"].astype(str)
        + df["dealMonth"].astype(str).str.zfill(2)
    )

    return df.drop(columns=["dealYear","dealMonth"])

def clean(df):
    df['dealAmount'] = df['dealAmount'].str.replace(',','',regex=False).astype(int)
    return df


def fetch_response(param, current_date, district):
    max_retries = 3

    for attempt in range(1, max_retries + 1):
        try:
            response = requests.get(
                APT_SALES_BASE_URL,
                params=param,
                timeout=(10, 30)
            )

            response.raise_for_status()

            root = ET.fromstring(response.content)

            # Check API-level errors returned inside XML
            result_code = root.findtext(
                ".//resultCode"
            )

            result_msg = root.findtext(
                ".//resultMsg"
            )

            if result_code and result_code not in ("00", "000"):
                raise RuntimeError(
                    f"API error {result_code}: {result_msg}"
                )

            total_rows = int(
                root.findtext(".//totalCount", default="0")
            )

            return root, total_rows

        except (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout
        ) as e:

            logger.warning(
                f"Request failed for {district}, "
                f"{current_date}, attempt "
                f"{attempt}/{max_retries}: {e}"
            )

            if attempt == max_retries:
                raise RuntimeError(
                    f"Failed to fetch {district} "
                    f"for {current_date}"
                ) from e

            time.sleep(2 ** attempt)


def load_apartment_sales(start_date, end_date):
    district_info_df = pd.read_csv(
        '/workspaces/korea-real-estate-population-movement/data/seoul_district_codes.csv'
    )
    district_info = read_district_code_five(district_info_df)

    engine = create_engine(DB_URL, pool_pre_ping=True)

    try:
        create_table_sql = read_sql_file(
            '/workspaces/korea-real-estate-population-movement/sql/etl/create_individual_apt_sales_table.sql'
        )

        with engine.begin() as conn:
            conn.execute(text(create_table_sql))

        insert_sql = read_sql_file(
            '/workspaces/korea-real-estate-population-movement/sql/etl/insert_individual_apt_sales.sql'
        )

        delete_sql = text("""
            DELETE FROM individual_apt_sales
            WHERE deal_date = :deal_date
        """)

        cols = [
            'apt_name',
            'build_year',
            'deal_date',
            'floor',
            'district_code',
            'price_manwon',
            'size_m2',
            'unit',
            'dong'
        ]

        page_size = 300

        current_date = pd.Period(start_date, freq='M')
        end_date = pd.Period(end_date, freq='M')

        while current_date <= end_date:
            date = current_date.strftime('%Y%m')
            monthly_data = []

            logger.info(f"Fetching apartment sales for {date}")

            # Fetch all districts before modifying the database.
            for district, district_code in district_info.items():

                param = {
                    'LAWD_CD': district_code,
                    'DEAL_YMD': date,
                    'serviceKey': SERVICE_KEY,
                    'numOfRows': page_size,
                    'pageNo': 1
                }

                root, total_rows = fetch_response(
                    param, current_date, district
                )

                if total_rows == 0:
                    logger.info(
                        f"No records for {district} in {date}"
                    )
                    continue

                total_pages = (
                    total_rows + page_size - 1
                ) // page_size

                district_data = []

                for page in range(1, total_pages + 1):

                    if page > 1:
                        param['pageNo'] = page

                        root, _ = fetch_response(
                            param, current_date, district
                        )

                    df = return_df(root)

                    if not df.empty:
                        df = convert_date_column(
                            rename_df(
                                clean(df)
                            )
                        )

                        district_data.append(df)

                if district_data:
                    district_df = pd.concat(
                        district_data,
                        ignore_index=True
                    )

                    monthly_data.append(district_df)

                logger.info(
                    f"Fetched {district} data for {date}"
                )

            # Do not delete existing data if the entire fetch
            # unexpectedly returned no records.
            if not monthly_data:
                raise RuntimeError(
                    f"No records fetched for any district in {date}. "
                    "Existing database records were preserved."
                )

            result = pd.concat(
                monthly_data,
                ignore_index=True
            )

            result = result.drop_duplicates(subset=cols)

            records = result.to_dict(orient='records')

            # Replace the entire month in one transaction.
            with engine.begin() as conn:

                logger.info(f"Replacing existing records for {date}")

                conn.execute(
                    delete_sql,
                    {'deal_date': date}
                )

                conn.execute(
                    text(insert_sql),
                    records
                )

                logger.info(
                    f"Successfully replaced {date}: "
                    f"{len(records)} records inserted."
                )

            current_date += 1

    finally:
        engine.dispose()


if __name__ == '__main__':
    load_apartment_sales(START_DATE,END_DATE)