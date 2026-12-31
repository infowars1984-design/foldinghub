#!/usr/bin/env bash
# One-step server start for Linux and macOS. First run: sets everything up and makes an admin token.
set -e
cd "$(dirname "$0")/../source"
command -v python3 >/dev/null || { echo "Install Python 3 first."; exit 1; }
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r server/requirements.txt
if [ ! -f .env ]; then
  printf 'ADMIN_TOKEN=%s\nREPLICAS=2\n' "$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))')" > .env
  chmod 600 .env
  echo "Created .env with a new admin token. Keep this file private."
fi
set -a; . ./.env; set +a
if [ -n "${DATA_DIR:-}" ]; then
  mkdir -p "$DATA_DIR/downloads"
  export DB="$DATA_DIR/jobs.db" RESULTS="$DATA_DIR/results" DOWNLOADS_DIR="$DATA_DIR/downloads"
  echo "Data folder: $DATA_DIR"
fi
echo "Site: http://localhost:8000   (admin token is in .env)"
echo "Set PUBLIC_URL=https://your-site in .env once it is reachable from outside, so downloads carry the right address."
cd server
echo "Log file: $(pwd)/../server.log"
exec ../.venv/bin/python run_logged.py
