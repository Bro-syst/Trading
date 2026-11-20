from __future__ import annotations

import logging
from io import StringIO
from pathlib import Path

from alembic.config import Config

import app.common.api_errors  # noqa: F401
from alembic import command

PROJECT_ROOT = Path(__file__).resolve().parents[1]
API_ERROR_LOGGER_NAME = "app.common.api_errors"


def test_alembic_configuration_keeps_existing_application_logger_enabled() -> None:
    logger = logging.getLogger(API_ERROR_LOGGER_NAME)
    output = StringIO()
    handler = logging.StreamHandler(output)
    original_disabled = logger.disabled
    original_level = logger.level
    original_propagate = logger.propagate

    logger.disabled = False
    logger.setLevel(logging.ERROR)
    logger.propagate = False
    logger.addHandler(handler)

    try:
        command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "base", sql=True)

        assert logger.disabled is False
        logger.error("application logger remains active after Alembic configuration")
        handler.flush()
        assert "application logger remains active" in output.getvalue()
    finally:
        logger.removeHandler(handler)
        handler.close()
        logger.disabled = original_disabled
        logger.setLevel(original_level)
        logger.propagate = original_propagate
