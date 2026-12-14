#!/usr/bin/env python3
"""
Reconcile the sender's and receiver's transfer records.

Compares sent_log.csv (Jetson) with received_log.csv (Pi) by sequence number
and SHA-256, and optionally re-hashes the files in the Pi's raw/ folder to
confirm nothing changed on disk after it was received.

Copy one log next to the other first, e.g. on the Pi:
  scp <user>@<jetson-ip>:~/bt_out/sent_log.csv /tmp/

Usage:
  python3 verify_transfer.py /tmp/sent_log.csv ~/bt_data/received_log.csv
  python3 verify_transfer.py /tmp/sent_log.csv ~/bt_data/received_log.csv --raw ~/bt_data/raw

Exit code 0 = everything matches, 1 = at least one problem was found.
"""
import argparse
import csv
import hashlib
import os
import sys
from collections import Counter


def load(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def main():
    p = argparse.ArgumentParser(description="Compare sent_log.csv and received_log.csv")
    p.add_argument("sent_log")
    p.add_argument("received_log")
    p.add_argument("--raw", help="Pi raw/ folder: also re-hash every stored file")
    a = p.parse_args()

    sent_rows = load(a.sent_log)
    recv_rows = load(a.received_log)

    # Final state per seq on each side
    sent_ok = {int(r["seq"]): r for r in sent_rows if r["result"] == "OK"}
    recv_ok = {int(r["seq"]): r for r in recv_rows if r["result"] == "OK"}
    sent_ng = Counter(r["result"] for r in sent_rows)["NG"]
    recv_counts = Counter(r["result"] for r in recv_rows)

    problems = []

    hash_match = 0
    for seq, s in sorted(sent_ok.items()):
        r = recv_ok.get(seq)
        if r is None:
            # A DUP or SEQ_RESET on the Pi still means the data arrived; check those too
            other = [x for x in recv_rows if int(x["seq"]) == seq and x["sha256"] == s["sha256"]]
            if other:
                hash_match += 1
            else:
                problems.append(f"seq {seq} ({s['name']}): Jetson got OK, but the Pi has no record of it")
        elif r["sha256"] != s["sha256"]:
            problems.append(f"seq {seq} ({s['name']}): SHA-256 differs (sent {s['sha256'][:12]}..., "
                            f"received {r['sha256'][:12]}...)")
        else:
            hash_match += 1

    for seq in sorted(set(recv_ok) - set(sent_ok)):
        problems.append(f"seq {seq} ({recv_ok[seq]['name']}): on the Pi but not confirmed in sent_log.csv "
                        f"(OK reply lost? check the sender's queue/)")

    if recv_ok:
        expected = set(range(min(recv_ok), max(recv_ok) + 1))
        gaps = sorted(expected - set(recv_ok))
        # A gap is only a problem if the sender never confirmed that seq either
        unexplained = [g for g in gaps if g not in sent_ok]
        if unexplained:
            problems.append(f"missing seq on the Pi: {unexplained}")

    raw_checked = raw_bad = 0
    if a.raw:
        for seq, r in sorted(recv_ok.items()):
            path = os.path.join(a.raw, f"{seq:08d}_{r['name']}")
            if not os.path.exists(path):
                problems.append(f"seq {seq}: {path} is missing from raw/")
                continue
            with open(path, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
            raw_checked += 1
            if digest != r["sha256"]:
                raw_bad += 1
                problems.append(f"seq {seq}: file in raw/ no longer matches its logged SHA-256")

    print("Transfer verification report")
    print("----------------------------")
    print(f"Files confirmed by the Jetson (OK):  {len(sent_ok)}")
    print(f"Files stored on the Pi (OK):         {len(recv_ok)}")
    print(f"SHA-256 match:                       {hash_match} / {len(sent_ok)}")
    print(f"Resent after NG:                     {sent_ng}")
    print(f"Duplicates discarded by the Pi:      {recv_counts['DUP']}")
    if recv_counts["SEQ_RESET"]:
        print(f"SEQ_RESET (kept separately):         {recv_counts['SEQ_RESET']}")
    if a.raw:
        print(f"raw/ files re-hashed:                {raw_checked} ({raw_bad} changed)")
    print()
    if problems:
        print(f"PROBLEMS ({len(problems)}):")
        for x in problems:
            print("  - " + x)
        sys.exit(1)
    print("ALL MATCH: every file the Jetson sent arrived on the Pi with an identical SHA-256.")


if __name__ == "__main__":
    main()
