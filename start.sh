#!/usr/bin/env bash
# llama.cpp Mission Control — tek komutla başlatma
#
#   ./start.sh            # backend + üretim derlemesi (tek port: 8001)
#   ./start.sh --dev      # backend + Vite dev sunucusu (5173, HMR)
#   ./start.sh --build    # yalnızca frontend derle
#
# Ctrl+C backend'i kapatır. systemd varsa Runner Control modelleri ayrı birimde
# (llama-runner-<port>) çalışır ve açık kalır; yoksa onlar da sonlanır.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
PY="$BACKEND/venv/bin/python"
PORT="${PORT:-8001}"

mode="prod"
case "${1:-}" in
  --dev) mode="dev" ;;
  --build) mode="build" ;;
  "") ;;
  *) echo "Bilinmeyen argüman: $1"; exit 1 ;;
esac

if [ ! -x "$PY" ]; then
  echo "→ Python venv yok, oluşturuluyor..."
  python3 -m venv "$BACKEND/venv"
  "$BACKEND/venv/bin/pip" install --quiet --upgrade pip
  "$BACKEND/venv/bin/pip" install --quiet -r "$BACKEND/requirements.txt"
fi

if [ ! -d "$FRONTEND/node_modules" ]; then
  echo "→ Node bağımlılıkları kuruluyor..."
  ( cd "$FRONTEND" && npm install )
fi

build_frontend() {
  echo "→ Frontend derleniyor..."
  ( cd "$FRONTEND" && npm run build )
}

if [ "$mode" = "build" ]; then
  build_frontend
  exit 0
fi

if [ "$mode" = "dev" ]; then
  export CORS_ORIGINS="${CORS_ORIGINS:-[\"http://localhost:5173\",\"http://127.0.0.1:5173\"]}"
  echo "→ Vite dev sunucusu: http://127.0.0.1:5173"
  ( cd "$FRONTEND" && npm run dev -- --host 127.0.0.1 --port 5173 ) &
  DEV_PID=$!
  trap 'kill $DEV_PID 2>/dev/null || true' EXIT
else
  # dist yoksa ya da kaynaklardan eskiyse derle
  if [ ! -f "$FRONTEND/dist/index.html" ] || \
     [ -n "$(find "$FRONTEND/src" -newer "$FRONTEND/dist/index.html" -type f -print -quit)" ]; then
    build_frontend
  fi
fi

echo "→ Backend: http://127.0.0.1:$PORT  (API: /api, WS: /ws)"
cd "$BACKEND"
exec "$PY" -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
