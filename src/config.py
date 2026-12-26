from dotenv import load_dotenv
import os

load_dotenv(override=True)

DB_URL = os.getenv('DB_URL')

START_DATE = 202301
END_DATE = 202606
BATCH_MONTHS = 3

from urllib.parse import unquote

SERVICE_KEY = unquote(os.getenv("SERVICE_KEY"))
POP_FLOW_BASE_URL="https://apis.data.go.kr/1741000/ppltnDataStus/selectPpltnDataStus"
POP_FLOW_COLUMNS = ["statsYm",   
        "mvinCtpvNm",
        "mvinSggNm",
        "mvtCtpvNm",
        "mvtSggNm",
        "totNmprCnt",
        "maleNmprCnt",
        "femlNmprCnt",        
    ]

APT_SALES_BASE_URL="https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade"
APT_SALES_COLUMNS = [
    "aptNm",
    "buildYear",
    "dealAmount",
    "dealYear",
    "dealMonth",
    "floor",
    "sggCd",
    "dealAmount",
    "excluUseAr",
    "jibun",
    "umdNm"
]
