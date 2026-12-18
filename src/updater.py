"""Atualizador automático via GitHub (sem exigir Git instalado na máquina cliente)."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from src.config import ProjectPaths

DEFAULT_GITHUB_REPO = "prethon/DisparoFaturamento"

_PROTECTED_PREFIXES = (
    ".env",
    "config/settings.yaml",
    ".pw-session-wpp/",
    ".pw-browsers/",
    ".venv/",
    "downloads/",
    "logs/",
    "data/",
    ".git/",
)


def get_local_version(paths: ProjectPaths) -> str:
    """Lê a versão local do arquivo VERSION na raiz do projeto."""
    version_file = paths.root / "VERSION"
    if not version_file.exists():
        return "0.0.0"
    return version_file.read_text(encoding="utf-8").strip() or "0.0.0"


def _parse_version_tuple(version_str: str) -> tuple[int, ...] | None:
    """Converte '1.2.3' em tupla numérica para comparação."""
    cleaned = version_str.strip().lstrip("vV")
    if not re.match(r"^\d+(?:\.\d+)*$", cleaned):
        return None
    return tuple(int(part) for part in cleaned.split("."))


def _is_newer_version(remote_ver: str, local_ver: str) -> bool:
    """Retorna True se a versão remota for mais recente que a local."""
    r_tuple = _parse_version_tuple(remote_ver)
    l_tuple = _parse_version_tuple(local_ver)
    if r_tuple is not None and l_tuple is not None:
        return r_tuple > l_tuple
    return remote_ver.strip() != local_ver.strip()


def _normalize_repo(repo_value: str) -> str:
    """Normaliza URL ou 'usuario/repo' para 'usuario/repo'."""
    text = repo_value.strip().rstrip("/")
    if text.endswith(".git"):
        text = text[:-4]
    match = re.search(r"github\.com[:/]([^/]+/[^/]+)$", text)
    if match:
        return match.group(1)
    if re.match(r"^[^/\s]+/[^/\s]+$", text):
        return text
    raise ValueError(f"Repositório GitHub inválido: '{repo_value}'. Use 'usuario/DisparoFaturamento'.")


def _http_get_bytes(url: str, token: str | None = None, accept: str | None = None, timeout: int = 20) -> bytes:
    """Realiza GET HTTP/HTTPS simples com cabeçalhos opcionais do GitHub."""
    headers = {
        "User-Agent": "DisparoFaturamento-Updater/1.0",
        "Cache-Control": "no-cache",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if accept:
        headers["Accept"] = accept
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _fetch_remote_version(repo_slug: str, branch: str, token: str | None) -> str:
    """Busca o conteúdo do arquivo VERSION no repositório remoto sem cache."""
    cache_bust = int(time.time())
    if token:
        url = f"https://api.github.com/repos/{repo_slug}/contents/VERSION?ref={branch}&t={cache_bust}"
        data = _http_get_bytes(url, token=token, accept="application/vnd.github.raw")
    else:
        url = f"https://raw.githubusercontent.com/{repo_slug}/{branch}/VERSION?t={cache_bust}"
        data = _http_get_bytes(url)
    return data.decode("utf-8").strip()


def _is_protected_path(rel_posix: str) -> bool:
    """Verifica se o caminho relativo pertence a dados/configurações locais que não podem ser sobrescritos."""
    if rel_posix.lower().endswith(".zip"):
        return True
    for prefix in _PROTECTED_PREFIXES:
        if prefix.endswith("/"):
            if rel_posix.startswith(prefix):
                return True
        elif rel_posix == prefix:
            return True
    return False


def _download_and_apply_zip(paths: ProjectPaths, repo_slug: str, branch: str, token: str | None, logger: logging.Logger) -> int:
    """Baixa o ZIP da branch no GitHub e atualiza apenas os arquivos de código."""
    if token:
        zip_url = f"https://api.github.com/repos/{repo_slug}/zipball/{branch}"
    else:
        zip_url = f"https://codeload.github.com/{repo_slug}/zip/refs/heads/{branch}"

    logger.info("Baixando atualização de %s (%s)...", repo_slug, branch)
    zip_bytes = _http_get_bytes(zip_url, token=token, timeout=60)

    updated_count = 0
    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        zip_path = tmp_dir / "update.zip"
        zip_path.write_bytes(zip_bytes)

        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(tmp_dir / "extracted")

        extracted_root_candidates = [p for p in (tmp_dir / "extracted").iterdir() if p.is_dir()]
        if not extracted_root_candidates:
            raise RuntimeError("Pacote de atualização vazio ou inválido.")
        source_root = extracted_root_candidates[0]

        for src_file in source_root.rglob("*"):
            if not src_file.is_file():
                continue
            rel_path = src_file.relative_to(source_root)
            rel_posix = rel_path.as_posix()
            if _is_protected_path(rel_posix):
                continue

            dest_file = paths.root / rel_path
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dest_file)
            updated_count += 1

    return updated_count


def check_and_update(
    paths: ProjectPaths,
    settings: dict[str, Any],
    logger: logging.Logger,
    force: bool = False,
) -> bool:
    """Verifica se há nova versão no GitHub e aplica a atualização preservando dados locais."""
    updater_cfg = settings.get("updater", {})
    raw_repo = str(updater_cfg.get("repo", "")).strip() or DEFAULT_GITHUB_REPO

    branch = str(updater_cfg.get("branch", "main")).strip() or "main"
    load_dotenv(dotenv_path=paths.env_file, override=False)
    token = os.getenv("GITHUB_TOKEN", "").strip() or None

    repo_slug = _normalize_repo(raw_repo)
    local_ver = get_local_version(paths)
    remote_ver = _fetch_remote_version(repo_slug, branch, token)

    if not force and not _is_newer_version(remote_ver, local_ver):
        logger.info("Sistema já está na versão mais recente (%s).", local_ver)
        return False

    logger.info("Nova versão disponível: %s -> %s. Aplicando atualização...", local_ver, remote_ver)
    req_file = paths.root / "requirements.txt"
    old_req = req_file.read_text(encoding="utf-8") if req_file.exists() else ""

    updated_count = _download_and_apply_zip(paths, repo_slug, branch, token, logger)
    new_req = req_file.read_text(encoding="utf-8") if req_file.exists() else ""

    env = os.environ.copy()
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(paths.browsers_dir)

    if new_req != old_req and req_file.exists():
        logger.info("requirements.txt atualizado. Instalando dependências...")
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "-r", str(req_file)],
            cwd=str(paths.root),
            env=env,
            check=False,
        )

    # Garante que o Chromium compatível com o Playwright atual esteja instalado
    check_browser = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import os, sys; from playwright.sync_api import sync_playwright; "
                "p = sync_playwright().start(); exe = p.chromium.executable_path; p.stop(); "
                "sys.exit(0 if os.path.exists(exe) else 1)"
            ),
        ],
        cwd=str(paths.root),
        env=env,
        check=False,
    )
    if check_browser.returncode != 0:
        logger.info("Baixando versão compatível do Chromium para o Playwright...")
        subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            cwd=str(paths.root),
            env=env,
            check=False,
        )

    logger.info("Atualização para v%s concluída (%d arquivos atualizados).", remote_ver, updated_count)
    return True
