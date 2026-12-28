
import logging
import pandas as pd

from sqlalchemy import text, create_engine

from config import DB_URL, APT_SALES_LOOKBACK_MONTHS
from individual_apt_sales_etl import load_apartment_sales


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)


def get_latest_loaded_month():
    """Return the latest transaction month currently in PostgreSQL."""

    engine = create_engine(DB_URL, pool_pre_ping=True)

    try:
        query = text("""
            SELECT MAX(deal_date)
            FROM individual_apt_sales
        """)

        with engine.connect() as conn:
            return conn.execute(query).scalar()

    finally:
        engine.dispose()


def get_latest_available_month():
    """Return the last completed calendar month."""

    today = pd.Timestamp.now(tz="Asia/Seoul")

    return today.to_period("M") - 1


def normalize_month(value):
    """Convert database date values into a monthly Period."""

    value = str(value)

    # Handle YYYYMM values.
    if len(value) == 6 and value.isdigit():
        value = f"{value[:4]}-{value[4:]}"

    return pd.Period(value, freq="M")


def get_refresh_months():
    """
    Return the current month and configured number
    of previous months for daily refresh.
    """

    current_month = pd.Timestamp.now(
        tz="Asia/Seoul"
    ).to_period("M")

    months = [
        current_month - i
        for i in range(APT_SALES_LOOKBACK_MONTHS + 1)
    ]

    return sorted(months)


def get_months_to_process(latest_loaded):
    """
    Combine missing historical months with the
    rolling refresh window.
    """

    latest_loaded = normalize_month(latest_loaded)

    latest_available = get_latest_available_month()

    months_to_process = set()

    # Fill missing months up to the last completed month.
    next_month = latest_loaded + 1

    while next_month <= latest_available:
        months_to_process.add(next_month)
        next_month += 1

    # Add current month and rolling lookback months.
    months_to_process.update(get_refresh_months())

    return sorted(months_to_process)


def update_apartment_sales():

    logger.info("Starting apartment sales pipeline.")

    latest_loaded = get_latest_loaded_month()

    if latest_loaded is None:
        raise RuntimeError(
            "No existing apartment sales data found. "
            "Historical backfill is required."
        )

    logger.info(
        f"Latest month currently loaded: {latest_loaded}"
    )

    months_to_process = get_months_to_process(latest_loaded)

    if not months_to_process:
        logger.info("No months available for processing.")
        return

    logger.info(
        f"Months scheduled for processing: "
        f"{[str(month) for month in months_to_process]}"
    )

    for month_period in months_to_process:

        month = month_period.strftime("%Y%m")

        logger.info(f"Starting apartment sales refresh: {month}")

        try:
            load_apartment_sales(month, month)

            logger.info(
                f"Successfully completed apartment sales refresh: {month}"
            )

        except Exception:
            logger.exception(
                f"Apartment sales refresh failed: {month}"
            )
            raise

    logger.info("Apartment sales pipeline completed successfully.")


if __name__ == "__main__":
    update_apartment_sales()
