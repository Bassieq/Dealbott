"""
DealBot Logger
"""

import logging
from logging.handlers import RotatingFileHandler

from config import Config


class Logger:

    _logger = None

    @classmethod
    def get(cls):

        if cls._logger is not None:
            return cls._logger

        Config.initialize()

        logger = logging.getLogger(Config.APP_NAME)
        logger.setLevel(logging.INFO)

        if not logger.handlers:

            formatter = logging.Formatter(
                "%(asctime)s | %(levelname)s | %(message)s",
                "%Y-%m-%d %H:%M:%S"
            )

            file_handler = RotatingFileHandler(
                Config.LOGFILE,
                maxBytes=5 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8"
            )

            console_handler = logging.StreamHandler()

            file_handler.setFormatter(formatter)
            console_handler.setFormatter(formatter)

            logger.addHandler(file_handler)
            logger.addHandler(console_handler)

        cls._logger = logger

        return logger

