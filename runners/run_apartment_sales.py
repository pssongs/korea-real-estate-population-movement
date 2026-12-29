
import logging

from src.individual_apt_sales_pipeline import update_apartment_sales


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)


def main():

    logger.info("Starting apartment sales pipeline")

    update_apartment_sales()

    logger.info("Apartment sales pipeline completed")


if __name__ == "__main__":
    main()
