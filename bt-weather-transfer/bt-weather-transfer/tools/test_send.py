#!/usr/bin/env python3
"""
Manual test sender: send one file with a chosen seq, optionally corrupted or cut off,
to check that the receiver catches each failure.

  python3 test_send.py --tcp 5555 --seq 1 sample.csv            # normal send
  python3 test_send.py --tcp 5555 --seq 1 sample.csv            # same seq -> handled as duplicate
  python3 test_send.py --tcp 5555 --seq 2 --corrupt sample.csv  # 1 byte altered -> NG
  python3 test_send.py --tcp 5555 --seq 5 sample.csv            # skips 3 and 4 -> GAP warning
  python3 test_send.py --tcp 5555 --seq 6 --cut sample.csv      # send half, then disconnect -> .part cleaned up
  python3 test_send.py --bt <Pi MAC> --seq 1 sample.csv         # over real Bluetooth (run on the Jetson)
"""
import argparse
import hashlib
import os
import socket
import struct

p = argparse.ArgumentParser()
p.add_argument("file")
p.add_argument("--seq", type=int, required=True)
p.add_argument("--tcp", type=int, help="localhost TCP port")
p.add_argument("--bt", help="Pi Bluetooth MAC")
p.add_argument("--channel", type=int, default=1)
p.add_argument("--corrupt", action="store_true", help="alter 1 byte of the data before sending")
p.add_argument("--cut", action="store_true", help="send only half the data, then disconnect")
a = p.parse_args()

data = open(a.file, "rb").read()
digest = hashlib.sha256(data).digest()       # checksum is computed on the original
if a.corrupt:
    data = bytes([data[0] ^ 0xFF]) + data[1:]  # only the bytes on the wire are altered

name = os.path.basename(a.file).encode()
header = struct.pack("!Q", a.seq) + struct.pack("!I", len(name)) + name \
         + struct.pack("!Q", len(data)) + digest

if a.bt:
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    s.connect((a.bt, a.channel))
else:
    s = socket.create_connection(("127.0.0.1", a.tcp))
s.settimeout(30)

if a.cut:
    s.sendall(header + data[: len(data) // 2])
    s.close()
    print("Sent half the data and disconnected")
else:
    s.sendall(header + data)
    print("Reply:", s.recv(2).decode())
    s.close()
