"""
DealBot Configuration
"""

from pathlib import Path


class Config:
    """Centrale configuratie voor DealBot."""

    # -------------------------------------------------
    # Algemene informatie
    # -------------------------------------------------

    APP_NAME = "DealBot"
    VERSION = "1.2.0"

    # -------------------------------------------------
    # Project
    # -------------------------------------------------

    ROOT = Path(__file__).resolve().parent

    DATA_DIR = ROOT / "data"
    CACHE_DIR = ROOT / "cache"
    LOG_DIR = ROOT / "logs"
    OUTPUT_DIR = ROOT / "output"

    DATABASE = DATA_DIR / "dealbot.db"
    LOGFILE = LOG_DIR / "dealbot.log"

    # -------------------------------------------------
    # HTTP
    # -------------------------------------------------

    USER_AGENT = (
        "Mozilla/5.0 "
        "(Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 "
        "(KHTML, like Gecko) "
        "Chrome/137.0 Safari/537.36"
    )

    REQUEST_TIMEOUT = 20
    REQUEST_RETRIES = 3

    # -------------------------------------------------
    # Zoekopdrachten
    # -------------------------------------------------

    SEARCHES = [

        {
            "query": "runner 180",
            "min_price": 200,
            "max_price": 1500,
        },

        {
            "query": "hexagon 125",
            "min_price": 100,
            "max_price": 1500,
        },

    ]

    # -------------------------------------------------
    # Initialisatie
    # -------------------------------------------------

    @classmethod
    def initialize(cls):

        cls.DATA_DIR.mkdir(exist_ok=True)
        cls.CACHE_DIR.mkdir(exist_ok=True)
        cls.LOG_DIR.mkdir(exist_ok=True)
        cls.OUTPUT_DIR.mkdir(exist_ok=True)
