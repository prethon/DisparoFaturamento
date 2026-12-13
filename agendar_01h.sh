#!/usr/bin/env bash
set -euo pipefail

# Agenda execução diária no horário informado (padrão 01:00) via cron (macOS/Linux)
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HORARIO="${1:-01:00}"

if [[ ! "$HORARIO" =~ ^([01][0-9]|2[0-3]):([0-5][0-9])$ ]]; then
  echo "Erro: horário inválido '$HORARIO'. Use HH:MM (ex.: 01:00)."
  exit 1
fi

HORA="${BASH_REMATCH[1]}"
MINUTO="${BASH_REMATCH[2]}"
# Remove zero à esquerda para compatibilidade padrão do cron
HORA_CRON=$((10#$HORA))
MINUTO_CRON=$((10#$MINUTO))

mkdir -p "$BASE_DIR/logs"
CRON_CMD="$BASE_DIR/run.sh --headless >> $BASE_DIR/logs/cron.log 2>&1"
CRON_LINE="$MINUTO_CRON $HORA_CRON * * * $CRON_CMD"

# Remove entrada anterior do mesmo projeto e adiciona a atualizada
(crontab -l 2>/dev/null | grep -v -F "$BASE_DIR/run.sh" || true; echo "$CRON_LINE") | crontab -

echo "Agendamento diário configurado para $HORARIO:"
echo "  $CRON_LINE"
