
import pandas as pd
import logging
from sqlalchemy import text, create_engine
from config import DB_URL
from individual_apt_sales_etl import load_apartment_sales

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)


def get_latest_loaded_month():
    engine = create_engine(DB_URL, pool_pre_ping=True)

    try:
        query = text("""
            SELECT MAX(deal_date)
            FROM individual_apt_sales
            WHERE deal_date < '202611'
        """)

        with engine.connect() as conn:
            return conn.execute(query).scalar()

    finally:
        engine.dispose()


def get_latest_available_month():
    # Last completed calendar month.
    return pd.Timestamp.today().to_period("M") - 1


def update_apartment_sales():
    latest_loaded = get_latest_loaded_month()

    if latest_loaded is None:
        raise RuntimeError(
            "No existing apartment sales data found. "
            "Historical backfill is required."
        )

    start_date = (
        pd.Period(str(latest_loaded), freq="M") + 1
    )

    end_date = get_latest_available_month()

    if start_date > end_date:
        logger.info("No new months available for processing.")
        return

    current_month = start_date

    while current_month <= end_date:
        month = current_month.strftime("%Y%m")

        logger.info(f"Starting monthly update: {month}")

        try:
            load_apartment_sales(month, month)

            logger.info(
                f"Successfully completed monthly update: {month}"
            )

        except Exception:
            logger.exception(
                f"Monthly update failed: {month}"
            )
            raise

        current_month += 1


if __name__ == "__main__":
    update_apartment_sales()
