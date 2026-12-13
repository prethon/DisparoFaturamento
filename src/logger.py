"""Configuração de logging unificado para console e arquivo rotativo."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup_logger(log_file: Path, level: int = logging.INFO) -> logging.Logger:
    """Inicializa e retorna o logger principal da automação."""
    log_file.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("disparo_faturamento")
    logger.setLevel(level)

    # Evita duplicação de handlers caso setup_logger seja chamado mais de uma vez
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        filename=log_file,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)

    logger.addHandler(console_handler)
    logger.addHandler(file_handler)

    return logger
