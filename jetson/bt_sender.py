#!/usr/bin/env python3
"""
Bluetooth sender (runs on the Jetson / weather-station machine)

Folders (under --base, default ~/bt_out):
  outbox/  new CSVs land here (written by fake_weather.py or the real sensor)
  queue/   claimed files, renamed with their seq: 00000007_weather_....csv
  sent/    files the Pi confirmed with OK
  sent_log.csv   one line per send attempt result
  next_seq.txt   next sequence number (survives reboots)

Loop:
  1. Move new files from outbox/ to queue/, giving each a seq number.
     A file keeps the same seq on every retry, so the Pi can spot duplicates.
  2. If the queue is not empty, try to connect to the Pi.
     Pi out of range -> wait and try again later; nothing is lost.
  3. Send queued files oldest first. OK -> move to sent/. NG -> resend (max 3).
     Connection lost mid-file -> the file stays queued for the next attempt.

Protocol (same as bt_receiver.py):
  [seq 8B][name length 4B][name][size 8B][sha256 32B][data] -> reply OK / NG

Normally run by systemd (see install.sh). Manual usage:
  python3 bt_sender.py --pi 2C:CF:67:25:54:C8
  python3 bt_sender.py --tcp 5555            # test mode, no Bluetooth
"""
import argparse
import hashlib
import logging
import os
import socket
import struct
import time
from datetime import datetime

MAX_NG_RETRIES = 3
CONNECT_TIMEOUT = 10   # seconds; Bluetooth connect fails slowly when the Pi is out of range
REPLY_TIMEOUT = 30

log = logging.getLogger("bt_sender")


# ---------- Persistent sequence counter ----------

def read_next_seq(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (FileNotFoundError, ValueError):
        return 1


def write_next_seq(path, n):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(str(n))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# ---------- Folder handling ----------

def claim_new_files(dirs, seq_path):
    """Move finished files from outbox/ into queue/ with a seq prefix. Returns how many."""
    names = sorted(n for n in os.listdir(dirs["outbox"])
                   if not n.startswith(".") and not n.endswith(".tmp")
                   and os.path.isfile(os.path.join(dirs["outbox"], n)))
    seq = read_next_seq(seq_path)
    for n in names:
        os.replace(os.path.join(dirs["outbox"], n), os.path.join(dirs["queue"], f"{seq:08d}_{n}"))
        seq += 1
        write_next_seq(seq_path, seq)  # saved after every file, so a crash never reuses a number
        log.info("QUEUED seq=%d %s", seq - 1, n)
    return len(names)


def queued_files(dirs):
    return sorted(n for n in os.listdir(dirs["queue"]) if n[:8].isdigit() and n[8:9] == "_")


def append_sent_log(path, seq, name, size, digest, result):
    new = not os.path.exists(path)
    with open(path, "a") as f:
        if new:
            f.write("time,seq,name,bytes,sha256,result\n")
        f.write(f"{datetime.now().isoformat(timespec='seconds')},{seq},{name},{size},{digest},{result}\n")


# ---------- Sending ----------

def connect(args):
    if args.tcp:
        s = socket.create_connection(("127.0.0.1", args.tcp), timeout=CONNECT_TIMEOUT)
    else:
        s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        s.settimeout(CONNECT_TIMEOUT)
        s.connect((args.pi, args.channel))
    s.settimeout(REPLY_TIMEOUT)
    return s


def recv_reply(s):
    reply = b""
    while len(reply) < 2:
        chunk = s.recv(2 - len(reply))
        if not chunk:
            raise ConnectionError("Pi closed the connection before replying")
        reply += chunk
    return reply


def send_one(s, dirs, fname, sent_log):
    """Send one queued file. Returns True if the Pi confirmed it (OK)."""
    seq = int(fname[:8])
    name = fname[9:]
    path = os.path.join(dirs["queue"], fname)
    with open(path, "rb") as f:
        data = f.read()
    digest = hashlib.sha256(data)
    name_b = name.encode()
    header = struct.pack("!QI", seq, len(name_b)) + name_b + struct.pack("!Q", len(data)) + digest.digest()

    for attempt in range(1, MAX_NG_RETRIES + 1):
        s.sendall(header + data)
        reply = recv_reply(s)
        if reply == b"OK":
            os.replace(path, os.path.join(dirs["sent"], fname))
            append_sent_log(sent_log, seq, name, len(data), digest.hexdigest(), "OK")
            log.info("SENT   seq=%d %s (%d bytes) sha256=%s...", seq, name, len(data), digest.hexdigest()[:12])
            return True
        append_sent_log(sent_log, seq, name, len(data), digest.hexdigest(), "NG")
        log.warning("NG     seq=%d %s, attempt %d/%d", seq, name, attempt, MAX_NG_RETRIES)
    log.error("GIVE UP seq=%d %s after %d NG replies; will retry next connection", seq, name, MAX_NG_RETRIES)
    return False


def main():
    p = argparse.ArgumentParser(description="Jetson Bluetooth sender")
    p.add_argument("--pi", help="Pi Bluetooth MAC")
    p.add_argument("--channel", type=int, default=1)
    p.add_argument("--base", default=os.path.expanduser("~/bt_out"))
    p.add_argument("--interval", type=float, default=10, help="Seconds between attempts (default 10)")
    p.add_argument("--tcp", type=int, help="For testing: localhost TCP port instead of Bluetooth")
    args = p.parse_args()
    if not args.tcp and not args.pi:
        p.error("give the Pi MAC with --pi (or --tcp PORT for testing)")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    dirs = {k: os.path.join(args.base, k) for k in ("outbox", "queue", "sent")}
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
    seq_path = os.path.join(args.base, "next_seq.txt")
    sent_log = os.path.join(args.base, "sent_log.csv")

    target = f"TCP 127.0.0.1:{args.tcp}" if args.tcp else f"Pi {args.pi} ch {args.channel}"
    log.info("Sender started -> %s, watching %s every %ss", target, dirs["outbox"], args.interval)

    pi_reachable = None  # log only when this changes, so an absent Pi doesn't flood the log
    while True:
        claim_new_files(dirs, seq_path)
        pending = queued_files(dirs)
        if pending:
            try:
                s = connect(args)
            except OSError as e:
                if pi_reachable is not False:
                    log.info("Pi not reachable (%s); %d file(s) waiting, will keep trying", e, len(pending))
                pi_reachable = False
            else:
                if pi_reachable is not True:
                    log.info("Pi in range, sending %d file(s)", len(pending))
                pi_reachable = True
                try:
                    for fname in pending:
                        if not send_one(s, dirs, fname, sent_log):
                            break
                except OSError as e:
                    log.warning("Connection lost mid-transfer (%s); remaining files stay queued", e)
                    pi_reachable = False
                finally:
                    s.close()
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
