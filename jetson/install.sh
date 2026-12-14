#!/usr/bin/env bash
# Install the Bluetooth sender (and optionally the fake weather generator)
# on the Jetson / weather-station machine as systemd services.
#
#   ./install.sh --pi 2C:CF:67:25:54:C8                  # sender only (real sensor writes CSVs)
#   ./install.sh --pi 2C:CF:67:25:54:C8 --fake           # sender + fake CSV every 60 s
#   ./install.sh --pi 2C:.. --fake --fake-interval 10    # fake CSV every 10 s
#   ./install.sh --pi 2C:.. --base ~/bt_out              # custom working folder
#   ./install.sh --pi 2C:.. --dry-run                    # show what would be installed
#   ./install.sh --uninstall                             # stop and remove both services
#
# Run as your normal user (not with sudo); the script asks for sudo only
# for the systemd steps. To send a file, put it in <base>/outbox/.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_USER="$(id -un)"
BASE="$HOME/bt_out"
CHANNEL=1
INTERVAL=10
PI_MAC=""
FAKE=0
FAKE_INTERVAL=60
FAKE_ROWS=10
DRY_RUN=0

usage() { sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --pi)            PI_MAC="${2^^}"; shift 2 ;;
    --base)          BASE="$(realpath -m "$2")"; shift 2 ;;
    --channel)       CHANNEL="$2"; shift 2 ;;
    --interval)      INTERVAL="$2"; shift 2 ;;
    --fake)          FAKE=1; shift ;;
    --fake-interval) FAKE_INTERVAL="$2"; shift 2 ;;
    --fake-rows)     FAKE_ROWS="$2"; shift 2 ;;
    --dry-run)       DRY_RUN=1; shift ;;
    --uninstall)
      for s in bt-sender fake-weather; do
        sudo systemctl disable --now "$s" 2>/dev/null || true
        sudo rm -f "/etc/systemd/system/$s.service"
      done
      sudo systemctl daemon-reload
      echo "Removed bt-sender and fake-weather. Files in your working folder were left untouched."
      exit 0 ;;
    -h|--help)       usage 0 ;;
    *) echo "Unknown option: $1" >&2; usage 1 ;;
  esac
done

if [[ $EUID -eq 0 ]]; then
  echo "Run this as your normal user, not with sudo (it will ask for sudo when needed)." >&2
  exit 1
fi
[[ "$PI_MAC" =~ ^([0-9A-F]{2}:){5}[0-9A-F]{2}$ ]] \
  || { echo "Give the Pi's Bluetooth MAC with --pi (run 'bluetoothctl show' on the Pi)." >&2; exit 1; }

PYTHON="$(command -v python3 || true)"
[[ -n "$PYTHON" ]] || { echo "python3 not found" >&2; exit 1; }
if ! "$PYTHON" -c "import socket; socket.AF_BLUETOOTH" 2>/dev/null; then
  echo "This python3 has no Bluetooth socket support. Run: sudo apt install bluez libbluetooth-dev" >&2
  [[ $DRY_RUN -eq 1 ]] || exit 1
fi

SENDER_UNIT="[Unit]
Description=Bluetooth CSV sender (bt-weather-transfer)
After=bluetooth.service
Wants=bluetooth.service

[Service]
User=$RUN_USER
Environment=PYTHONUNBUFFERED=1
ExecStart=$PYTHON $REPO_DIR/bt_sender.py --pi $PI_MAC --channel $CHANNEL --base $BASE --interval $INTERVAL
Restart=always
# Wait between restarts so a persistent failure cannot flood the system log
RestartSec=30

[Install]
WantedBy=multi-user.target
"

FAKE_UNIT="[Unit]
Description=Fake weather CSV generator (bt-weather-transfer)

[Service]
User=$RUN_USER
Environment=PYTHONUNBUFFERED=1
ExecStart=$PYTHON $REPO_DIR/fake_weather.py --outbox $BASE/outbox --interval $FAKE_INTERVAL --rows $FAKE_ROWS
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
"

if [[ $DRY_RUN -eq 1 ]]; then
  echo "Would write /etc/systemd/system/bt-sender.service:"; echo "----"; echo "$SENDER_UNIT"; echo "----"
  if [[ $FAKE -eq 1 ]]; then
    echo "Would write /etc/systemd/system/fake-weather.service:"; echo "----"; echo "$FAKE_UNIT"; echo "----"
  fi
  echo "Would create $BASE/outbox and enable the service(s)."
  exit 0
fi

mkdir -p "$BASE/outbox"
sudo systemctl enable --now bluetooth >/dev/null 2>&1 || true

install_unit() {  # name, text
  echo "$2" | sudo tee "/etc/systemd/system/$1.service" >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable "$1" >/dev/null
  sudo systemctl restart "$1"
}

install_unit bt-sender "$SENDER_UNIT"
if [[ $FAKE -eq 1 ]]; then
  install_unit fake-weather "$FAKE_UNIT"
else
  # Re-running without --fake turns a previously installed generator off
  if [[ -f /etc/systemd/system/fake-weather.service ]]; then
    sudo systemctl disable --now fake-weather 2>/dev/null || true
    sudo rm -f /etc/systemd/system/fake-weather.service
    sudo systemctl daemon-reload
    echo "Removed the fake weather generator (not requested this time)."
  fi
fi
sleep 2

STATUS=0
for s in bt-sender $([[ $FAKE -eq 1 ]] && echo fake-weather); do
  if systemctl is-active --quiet "$s"; then
    echo "OK: $s is running and will start at every boot."
  else
    echo "WARNING: $s did not start. Recent log:" >&2
    sudo journalctl -u "$s" -n 20 --no-pager >&2
    STATUS=1
  fi
done
cat <<EOF

Put files to send in:  $BASE/outbox/
Confirmed by the Pi:   $BASE/sent/
Transfer record:       $BASE/sent_log.csv
Live log:              journalctl -u bt-sender -f
After 'git pull':      sudo systemctl restart bt-sender$([[ $FAKE -eq 1 ]] && echo " fake-weather")
EOF
exit $STATUS
