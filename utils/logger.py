"""Central logging setup (loguru)."""
from __future__ import annotations

import sys
from pathlib import Path

from loguru import logger

from config.settings import settings

logger.remove()
logger.add(
    sys.stderr,
    level=settings.LOG_LEVEL,
    colorize=True,
    format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | "
           "<cyan>{name}</cyan>:<cyan>{function}</cyan> - <level>{message}</level>",
)
Path(settings.LOG_FILE).parent.mkdir(parents=True, exist_ok=True)
logger.add(
    settings.LOG_FILE,
    level=settings.LOG_LEVEL,
    rotation="100 MB",
    retention="14 days",
    compression="zip",
    enqueue=False,
    diagnose=False,
    delay=True,
)

__all__ = ["logger"]
