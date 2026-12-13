"""Gerenciamento centralizado de caminhos portáteis, variáveis de ambiente e configurações."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


@dataclass(frozen=True)
class ProjectPaths:
    """Caminhos relativos dinâmicos baseados na raiz do projeto."""

    root: Path
    config_dir: Path
    settings_file: Path
    settings_example_file: Path
    env_file: Path
    downloads_dir: Path
    logs_dir: Path
    log_file: Path
    wpp_session_dir: Path
    browsers_dir: Path


@dataclass(frozen=True)
class ErpCredentials:
    """Credenciais de acesso ao ERP carregadas do arquivo .env."""

    username: str
    password: str


def build_project_paths(base_dir: Path | None = None) -> ProjectPaths:
    """Constrói e garante a existência das pastas locais do projeto."""
    root = (base_dir or Path(__file__).resolve().parent.parent).resolve()

    paths = ProjectPaths(
        root=root,
        config_dir=root / "config",
        settings_file=root / "config" / "settings.yaml",
        settings_example_file=root / "config" / "settings.example.yaml",
        env_file=root / ".env",
        downloads_dir=root / "downloads",
        logs_dir=root / "logs",
        log_file=root / "logs" / "automacao.log",
        wpp_session_dir=root / ".pw-session-wpp",
        browsers_dir=root / ".pw-browsers",
    )

    # Cria diretórios operacionais automaticamente caso ainda não existam
    for directory in (
        paths.config_dir,
        paths.downloads_dir,
        paths.logs_dir,
        paths.wpp_session_dir,
        paths.browsers_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    # Garante que o Playwright utilize os navegadores locais mesmo fora dos scripts run.sh/run.bat
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(paths.browsers_dir))

    return paths


def load_settings(paths: ProjectPaths) -> dict[str, Any]:
    """Carrega o arquivo config/settings.yaml com validação básica."""
    if not paths.settings_file.exists():
        raise FileNotFoundError(
            f"Arquivo de configuração não encontrado: {paths.settings_file}. "
            f"Copie {paths.settings_example_file.name} para settings.yaml e ajuste os valores."
        )

    with paths.settings_file.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file) or {}

    if not isinstance(data, dict):
        raise ValueError("O arquivo config/settings.yaml deve conter um objeto YAML válido na raiz.")

    return data


def load_erp_credentials(paths: ProjectPaths) -> ErpCredentials:
    """Carrega credenciais do ERP a partir do arquivo .env na raiz do projeto."""
    load_dotenv(dotenv_path=paths.env_file, override=False)

    username = os.getenv("ERP_USERNAME", "").strip()
    password = os.getenv("ERP_PASSWORD", "").strip()

    if not username or not password:
        raise ValueError(
            "Credenciais do ERP ausentes. Defina ERP_USERNAME e ERP_PASSWORD no arquivo .env."
        )

    return ErpCredentials(username=username, password=password)
