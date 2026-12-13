#!/usr/bin/env bash
set -euo pipefail

# Envia uma nova atualização do projeto para o GitHub (Mac -> GitHub -> Windows)
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$BASE_DIR"

if ! git remote get-url origin >/dev/null 2>&1; then
  echo "Erro: remoto 'origin' ainda não configurado."
  echo "Crie o repositório no GitHub e rode:"
  echo "  git remote add origin https://github.com/SEU_USUARIO/DisparoFaturamento.git"
  exit 1
fi

CURRENT_VER="$(cat VERSION | tr -d '[:space:]')"
echo "Versão atual em VERSION: $CURRENT_VER"
read -r -p "Nova versão (ou Enter para manter $CURRENT_VER): " NEW_VER
if [ -n "$NEW_VER" ]; then
  echo "$NEW_VER" > VERSION
  CURRENT_VER="$NEW_VER"
fi

read -r -p "Mensagem do commit (ex: Melhoria no resumo): " COMMIT_MSG
COMMIT_MSG="${COMMIT_MSG:-Atualizacao v$CURRENT_VER}"

git add .
git status --short
git commit -m "$COMMIT_MSG" || echo "Nada novo para commitar."
git push -u origin main

echo "Publicado v$CURRENT_VER no GitHub com sucesso!"
