#!/usr/bin/env python3
"""
Fake weather sensor (stand-in for the real weather-station machine)

Every --interval seconds, writes one CSV of fake readings into the outbox.
bt_sender.py picks the files up from there. When the real sensor machine is
ready, replace this script with whatever writes its CSVs into the same outbox.

Files are written as *.tmp first and then renamed, so the sender never sees
a half-written file.

Usage:
  python3 fake_weather.py                         # one file every 60 s, 10 rows each
  python3 fake_weather.py --interval 10 --rows 5  # faster, for testing
  python3 fake_weather.py --once                  # write a single file and exit
"""
import argparse
import math
import os
import random
import time
from datetime import datetime, timedelta

p = argparse.ArgumentParser(description="Fake weather CSV generator")
p.add_argument("--outbox", default=os.path.expanduser("~/bt_out/outbox"), help="Where to write CSVs")
p.add_argument("--interval", type=float, default=60, help="Seconds between files (default 60)")
p.add_argument("--rows", type=int, default=10, help="Readings per file (default 10)")
p.add_argument("--once", action="store_true", help="Write one file and exit")
a = p.parse_args()

os.makedirs(a.outbox, exist_ok=True)


def reading(t):
    """A plausible reading: daily temperature cycle plus noise."""
    hour = t.hour + t.minute / 60
    temp = 12 + 6 * math.sin((hour - 9) / 24 * 2 * math.pi) + random.gauss(0, 0.3)
    humidity = min(100, max(0, 60 - (temp - 12) * 2 + random.gauss(0, 2)))
    pressure = 1013 + random.gauss(0, 1.5)
    wind = max(0, random.gauss(3, 1.2))
    return f"{t.isoformat(timespec='seconds')},{temp:.2f},{humidity:.1f},{pressure:.1f},{wind:.2f}\n"


while True:
    now = datetime.now()
    name = f"weather_{now:%Y%m%d_%H%M%S}.csv"
    tmp = os.path.join(a.outbox, name + ".tmp")
    with open(tmp, "w") as f:
        f.write("timestamp,temp_c,humidity_pct,pressure_hpa,wind_mps\n")
        step = a.interval / max(a.rows, 1)
        for i in range(a.rows):
            f.write(reading(now - timedelta(seconds=step * (a.rows - 1 - i))))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(a.outbox, name))  # atomic: appears complete or not at all
    print(f"{now:%H:%M:%S} wrote {name} ({a.rows} rows)", flush=True)
    if a.once:
        break
    time.sleep(a.interval)
