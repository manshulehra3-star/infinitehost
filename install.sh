#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="infinite-core-bot"
VENV_DIR="$APP_DIR/.venv"
ENV_FILE="$APP_DIR/.env"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this installer as root: sudo bash install.sh"
  exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
  echo "This installer currently supports Ubuntu/Debian (apt-get)."
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
echo "[1/6] Installing system packages..."
apt-get update
apt-get install -y python3 python3-venv python3-pip ffmpeg git ca-certificates

if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 installation failed."
  exit 1
fi

if [[ ! -f "$APP_DIR/requirements.txt" || ! -f "$APP_DIR/bot.py" ]]; then
  echo "bot.py or requirements.txt missing. Put install.sh in the project root."
  exit 1
fi

echo "[2/6] Creating Python virtual environment..."
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/python" -m pip install --upgrade pip wheel

echo "[3/6] Installing Python dependencies..."
"$VENV_DIR/bin/pip" install -r "$APP_DIR/requirements.txt"

if [[ ! -f "$ENV_FILE" ]]; then
  if [[ ! -f "$APP_DIR/.env.example" ]]; then
    echo ".env.example is missing; cannot create .env safely."
    exit 1
  fi
  cp "$APP_DIR/.env.example" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo "[4/6] Created .env from .env.example."
else
  chmod 600 "$ENV_FILE"
  echo "[4/6] Existing .env preserved."
fi

read -r -p "Discord Bot Token: " BOT_TOKEN_INPUT
if [[ -z "$BOT_TOKEN_INPUT" ]]; then
  echo "BOT_TOKEN is required. Re-run install.sh and enter the token."
  exit 1
fi
read -r -p "Discord Owner User ID: " OWNER_ID_INPUT
if [[ ! "$OWNER_ID_INPUT" =~ ^[0-9]+$ ]] || [[ "$OWNER_ID_INPUT" == "0" ]]; then
  echo "A valid numeric Discord Owner ID is required."
  exit 1
fi

# Safely replace only these two assignments; preserve every other setting.
if grep -q '^BOT_TOKEN=' "$ENV_FILE"; then
  sed -i "s|^BOT_TOKEN=.*|BOT_TOKEN=$BOT_TOKEN_INPUT|" "$ENV_FILE"
else
  printf '\nBOT_TOKEN=%s\n' "$BOT_TOKEN_INPUT" >> "$ENV_FILE"
fi
if grep -q '^OWNER_ID=' "$ENV_FILE"; then
  sed -i "s|^OWNER_ID=.*|OWNER_ID=$OWNER_ID_INPUT|" "$ENV_FILE"
else
  printf 'OWNER_ID=%s\n' "$OWNER_ID_INPUT" >> "$ENV_FILE"
fi
chmod 600 "$ENV_FILE"

mkdir -p "$APP_DIR/data/assets"
chown -R root:root "$APP_DIR"
chmod 750 "$APP_DIR"

echo "[5/6] Checking Python syntax..."
cd "$APP_DIR"
"$VENV_DIR/bin/python" -m py_compile bot.py config.py database.py ai_manager.py hosting.py incident.py workflows.py

echo "[6/6] Installing systemd service..."
cat > "/etc/systemd/system/${SERVICE_NAME}.service" <<UNIT
[Unit]
Description=INFINITE CORE Discord Bot
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$VENV_DIR/bin/python $APP_DIR/bot.py
Restart=always
RestartSec=5
TimeoutStopSec=30
UMask=0077

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME"

echo
echo "INFINITE CORE installation finished."
echo "Service status: systemctl status $SERVICE_NAME"
echo "Live logs:      journalctl -u $SERVICE_NAME -f"
echo "Stop service:   systemctl stop $SERVICE_NAME"
echo "Edit config:    nano $ENV_FILE"
echo "After changing .env, restart: systemctl restart $SERVICE_NAME"
echo "Reminder: enable Message Content Intent and Server Members Intent in Discord Developer Portal."
