#!/bin/bash
# Agenda a rodada semanal no Mac (domingo às 10h).
# Para tirar o agendamento: bash agendar.sh remover
set -euo pipefail
PASTA="$(cd "$(dirname "$0")" && pwd)"
DESTINO="$HOME/Library/LaunchAgents/com.lipe.garimpo-cds.plist"

if [ "${1:-}" = "remover" ]; then
    launchctl bootout "gui/$(id -u)" "$DESTINO" 2>/dev/null || true
    rm -f "$DESTINO"
    echo "Agendamento removido."
    exit 0
fi

if [ ! -x "$PASTA/.venv/bin/python" ]; then
    echo "Falta o ambiente: rode antes o passo 2 do README."
    exit 1
fi
mkdir -p "$PASTA/logs" "$HOME/Library/LaunchAgents"
sed "s#PASTA#$PASTA#g" "$PASTA/launchd/com.lipe.garimpo-cds.plist.modelo" > "$DESTINO"
launchctl bootout "gui/$(id -u)" "$DESTINO" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$DESTINO"
echo "Agendado: todo domingo às 10h. Log em $PASTA/logs/rodada.log"
