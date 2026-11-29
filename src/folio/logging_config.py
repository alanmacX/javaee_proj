import logging
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler

from folio.config import Settings


@contextmanager
def business_logging(settings: Settings):
    """Route Folio logs for the lifetime of the API server."""
    log_dir = settings.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(threadName)s] %(message)s")
    terminal = logging.StreamHandler()
    log_file = RotatingFileHandler(
        log_dir / "folio.log",
        maxBytes=settings.log_max_bytes,
        backupCount=settings.log_backup_count,
        encoding="utf-8",
    )

    logger = logging.getLogger("folio")
    previous_level, previous_propagate = logger.level, logger.propagate
    logger.setLevel(settings.log_level)
    logger.propagate = False
    handlers = (terminal, log_file)
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    try:
        yield
    finally:
        for handler in handlers:
            logger.removeHandler(handler)
            handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate
