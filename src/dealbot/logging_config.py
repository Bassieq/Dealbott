from .utils.logging import Logger


def get_logger(name: str, level: str = "INFO", log_file: str | None = None):
    return Logger(name=name, level=level, log_file=log_file).get_logger()
