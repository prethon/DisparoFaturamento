#!/usr/bin/env bash
set -euo pipefail

# Diretório raiz do projeto (portátil, baseado na localização do script)
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$BASE_DIR"

# Mantém os navegadores do Playwright dentro da pasta do projeto
export PLAYWRIGHT_BROWSERS_PATH="$BASE_DIR/.pw-browsers"

VENV_DIR="$BASE_DIR/.venv"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Erro: $PYTHON_BIN não encontrado no PATH."
  exit 1
fi

# Cria ambiente virtual local se não existir
if [ ! -d "$VENV_DIR" ]; then
  echo "[run.sh] Criando ambiente virtual em $VENV_DIR..."
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

# Ativa o ambiente virtual
source "$VENV_DIR/bin/activate"

# Instala/atualiza dependências caso necessário
if ! python -c "import playwright, yaml, dotenv, pypdf" >/dev/null 2>&1; then
  echo "[run.sh] Instalando dependências de requirements.txt..."
  python -m pip install --upgrade pip
  pip install -r "$BASE_DIR/requirements.txt"
fi

# Garante que o Chromium compatível com o Playwright atual esteja instalado
mkdir -p "$PLAYWRIGHT_BROWSERS_PATH"
if ! python -c "import os, sys; from playwright.sync_api import sync_playwright; p = sync_playwright().start(); exe = p.chromium.executable_path; p.stop(); sys.exit(0 if os.path.exists(exe) else 1)" >/dev/null 2>&1; then
  echo "[run.sh] Baixando Chromium do Playwright em $PLAYWRIGHT_BROWSERS_PATH..."
  python -m playwright install chromium
fi

# Executa o orquestrador repassando todos os argumentos recebidos
exec python "$BASE_DIR/main.py" "$@"
