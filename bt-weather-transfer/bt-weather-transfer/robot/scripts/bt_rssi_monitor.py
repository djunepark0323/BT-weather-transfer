#!/usr/bin/env python3
"""
bt_rssi_monitor.py  (Pi 5 HOST side, outside Docker)

Watches ONE saved Bluetooth device (by MAC) and reports its connection state
and signal strength once per interval. Each report is sent as a one-line JSON
UDP message to 127.0.0.1:<port>, where bt_pose_logger.py (inside the
create3-slam container, which runs with --net=host) stamps it with the robot's
map coordinates.

This script only READS Bluetooth state. It does not connect, pair, scan or
send files, so the existing auto-transfer service keeps working as before.

RSSI sources:
  - while connected : `hcitool rssi <MAC>`  (fallback: `btmgmt conn-info <MAC>`)
                      For classic Bluetooth this value is RELATIVE to the
                      "golden range": 0 = good, more negative = weaker.
                      Fine for comparing places within one run.
  - not connected   : the RSSI field of `bluetoothctl info <MAC>`, which only
                      exists while some discovery/scan is running. Usually empty.

Usage (needs sudo for hcitool/btmgmt):
    sudo python3 bt_rssi_monitor.py --mac AA:BB:CC:DD:EE:FF
    sudo python3 bt_rssi_monitor.py --mac AA:BB:CC:DD:EE:FF --interval 0.5 --port 5005

Stop with Ctrl+C.
"""

import argparse
import json
import re
import shutil
import socket
import subprocess
import time
from datetime import datetime


def run(cmd, timeout=3.0):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout + r.stderr
    except Exception:
        return ""


def read_info(mac):
    """Return (connected: bool, rssi_from_info: int|None, name: str|None)."""
    out = run(["bluetoothctl", "info", mac])
    connected = re.search(r"Connected:\s*yes", out) is not None
    # formats seen: "RSSI: -60"  or  "RSSI: 0xffffffc4 (-60)"
    m = re.search(r"RSSI:\s*(?:0x[0-9a-fA-F]+\s*\()?\s*(-?\d+)", out)
    rssi = int(m.group(1)) if m else None
    n = re.search(r"Name:\s*(.+)", out)
    name = n.group(1).strip() if n else None
    return connected, rssi, name


def read_conn_rssi(mac):
    """RSSI of an active connection. Returns (rssi|None, source|None)."""
    if shutil.which("hcitool"):
        out = run(["hcitool", "rssi", mac])
        m = re.search(r"RSSI return value:\s*(-?\d+)", out)
        if m:
            return int(m.group(1)), "hcitool"
    if shutil.which("btmgmt"):
        out = run(["btmgmt", "conn-info", mac])
        m = re.search(r"RSSI\s+(-?\d+)", out)
        if m:
            return int(m.group(1)), "btmgmt"
    return None, None


def main():
    ap = argparse.ArgumentParser(description="Report Bluetooth RSSI/connection to bt_pose_logger via UDP")
    ap.add_argument("--mac", required=True, help="MAC of the saved device, e.g. AA:BB:CC:DD:EE:FF")
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between reports (default 1.0)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5005)
    args = ap.parse_args()

    mac = args.mac.upper()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    target = (args.host, args.port)

    if not shutil.which("hcitool") and not shutil.which("btmgmt"):
        print("WARNING: neither hcitool nor btmgmt found; RSSI while connected will be empty.")

    print(f"Watching {mac}, sending to {target[0]}:{target[1]} every {args.interval}s. Ctrl+C to stop.")
    prev_connected = None

    try:
        while True:
            connected, info_rssi, name = read_info(mac)

            if connected:
                rssi, src = read_conn_rssi(mac)
                if rssi is None and info_rssi is not None:
                    rssi, src = info_rssi, "bluetoothctl"
            else:
                rssi, src = info_rssi, ("bluetoothctl" if info_rssi is not None else None)

            if prev_connected is None:
                event = "start"
            elif connected and not prev_connected:
                event = "connected"
            elif prev_connected and not connected:
                event = "disconnected"
            else:
                event = "sample"
            prev_connected = connected

            msg = {
                "mac": mac,
                "name": name,
                "event": event,
                "connected": connected,
                "rssi": rssi,
                "rssi_src": src,
                "host_time": datetime.now().isoformat(timespec="milliseconds"),
            }
            sock.sendto(json.dumps(msg).encode(), target)

            if event != "sample":
                print(f"[{msg['host_time']}] {event.upper()}  connected={connected}  rssi={rssi} ({src})")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
