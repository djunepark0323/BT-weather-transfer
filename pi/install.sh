#!/usr/bin/env bash
# Install the Bluetooth receiver on the Raspberry Pi as a systemd service.
#
#   ./install.sh --allow 58:02:05:BD:D7:F8            # install and start
#   ./install.sh --allow AA:.. --allow BB:..          # several senders
#   ./install.sh --allow AA:.. --base ~/bt_data       # custom storage folder
#   ./install.sh --allow AA:.. --dry-run              # show what would be installed
#   ./install.sh --uninstall                          # stop and remove the service
#
# Run as your normal user (not with sudo); the script asks for sudo only
# for the systemd steps. The service runs as that same user, so received
# files belong to you, not root.
set -euo pipefail

SERVICE=bt-receiver
UNIT=/etc/systemd/system/$SERVICE.service
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_USER="$(id -un)"
BASE="$HOME/bt_data"
CHANNEL=1
ALLOW=()
DRY_RUN=0

usage() { sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --allow)     ALLOW+=("${2^^}"); shift 2 ;;
    --base)      BASE="$(realpath -m "$2")"; shift 2 ;;
    --channel)   CHANNEL="$2"; shift 2 ;;
    --dry-run)   DRY_RUN=1; shift ;;
    --uninstall)
      sudo systemctl disable --now "$SERVICE" 2>/dev/null || true
      sudo rm -f "$UNIT"
      sudo systemctl daemon-reload
      echo "Removed $SERVICE. Received data in your storage folder was left untouched."
      exit 0 ;;
    -h|--help)   usage 0 ;;
    *) echo "Unknown option: $1" >&2; usage 1 ;;
  esac
done

if [[ $EUID -eq 0 ]]; then
  echo "Run this as your normal user, not with sudo (it will ask for sudo when needed)." >&2
  exit 1
fi
if [[ ${#ALLOW[@]} -eq 0 ]]; then
  echo "Give the sender's Bluetooth MAC with --allow (run 'bluetoothctl show' on the sender)." >&2
  exit 1
fi
for mac in "${ALLOW[@]}"; do
  [[ "$mac" =~ ^([0-9A-F]{2}:){5}[0-9A-F]{2}$ ]] || { echo "Not a MAC address: $mac" >&2; exit 1; }
done

PYTHON="$(command -v python3 || true)"
[[ -n "$PYTHON" ]] || { echo "python3 not found" >&2; exit 1; }
if ! "$PYTHON" -c "import socket; socket.AF_BLUETOOTH" 2>/dev/null; then
  echo "This python3 has no Bluetooth socket support. Run: sudo apt install bluez libbluetooth-dev" >&2
  [[ $DRY_RUN -eq 1 ]] || exit 1
fi

ALLOW_ARGS=""
for mac in "${ALLOW[@]}"; do ALLOW_ARGS+=" --allow $mac"; done

UNIT_TEXT="[Unit]
Description=Bluetooth CSV receiver (bt-weather-transfer)
After=bluetooth.service
Wants=bluetooth.service

[Service]
User=$RUN_USER
Environment=PYTHONUNBUFFERED=1
ExecStart=$PYTHON $REPO_DIR/bt_receiver.py$ALLOW_ARGS --channel $CHANNEL --base $BASE
Restart=always
# Wait between restarts so a persistent failure cannot flood the system log
RestartSec=30

[Install]
WantedBy=multi-user.target
"

if [[ $DRY_RUN -eq 1 ]]; then
  echo "Would write $UNIT:"; echo "----"; echo "$UNIT_TEXT"; echo "----"
  echo "Would create $BASE and run: systemctl enable --now $SERVICE"
  exit 0
fi

mkdir -p "$BASE"
sudo systemctl enable --now bluetooth >/dev/null 2>&1 || true
echo "$UNIT_TEXT" | sudo tee "$UNIT" >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE" >/dev/null
sudo systemctl restart "$SERVICE"
sleep 2

if systemctl is-active --quiet "$SERVICE"; then
  echo "OK: $SERVICE is running and will start at every boot."
else
  echo "WARNING: $SERVICE did not start. Recent log:" >&2
  sudo journalctl -u "$SERVICE" -n 20 --no-pager >&2
  exit 1
fi
cat <<EOF

Received files:   $BASE/raw/
Transfer record:  $BASE/received_log.csv
Live log:         journalctl -u $SERVICE -f
After 'git pull': sudo systemctl restart $SERVICE
EOF
