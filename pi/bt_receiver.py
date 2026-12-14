#!/usr/bin/env python3
"""
Raspberry Pi Bluetooth receiver

Protocol (all integers big-endian):
  [seq 8B][name length 4B][name UTF-8][size 8B][sha256 32B][data]
Reply (2 bytes):
  OK = verified (or an already-received duplicate)
  NG = checksum mismatch -> the sender must resend

Output (under --base):
  raw/                verified files, read-only, named <seq>_<name>
  received_log.csv    one line per file: time, peer, seq, name, bytes, sha256, result

Normally run by systemd (see install.sh). Manual usage:
  python3 bt_receiver.py --allow AA:BB:CC:DD:EE:FF               # Bluetooth mode
  python3 bt_receiver.py --tcp 5555 --base /tmp/bt_test           # Test mode (no Bluetooth)
"""
import argparse
import hashlib
import json
import logging
import os
import socket
import struct
import time
from datetime import datetime

CHUNK = 4096
MAX_NAME = 255
RECV_TIMEOUT = 60  # If nothing arrives for this many seconds, treat the connection as dead

log = logging.getLogger("bt_receiver")


# ---------- Transfer events for other programs (e.g. the robot's bt_pose_logger) ----------

class Notifier:
    """Sends one-line JSON events over UDP to 127.0.0.1:<port>.

    Events: connected, file (result OK/DUP/NG/SEQ_RESET), closed (files, normal).
    UDP to localhost never blocks or fails the transfer; with nobody listening
    the packets are simply dropped. Port 0 turns this off.
    """

    def __init__(self, port):
        self.port = port
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if port else None

    def send(self, event, **fields):
        if not self.sock:
            return
        msg = {"event": event, "time": datetime.now().isoformat(timespec="milliseconds"), **fields}
        try:
            self.sock.sendto(json.dumps(msg).encode(), ("127.0.0.1", self.port))
        except OSError:
            pass


notify = Notifier(0)


# ---------- Last received seq (rebuilt from received_log.csv) ----------

class SeqState:
    """Last accepted seq per device (MAC).

    There is no separate state file: on startup the highest OK seq per peer is
    read back from received_log.csv, so the log is the single source of truth
    and checks continue across reboots.
    """

    def __init__(self, log_path, legacy_json=None):
        self.data = {}
        try:
            with open(log_path) as f:
                next(f, None)  # header
                for line in f:
                    parts = line.rstrip("\n").split(",")
                    if len(parts) >= 7 and parts[6] == "OK" and parts[2].isdigit():
                        peer, seq = parts[1], int(parts[2])
                        self.data[peer] = max(self.data.get(peer, 0), seq)
        except FileNotFoundError:
            pass
        # One-time migration from older versions that kept seq_state.json
        if legacy_json and os.path.exists(legacy_json):
            try:
                with open(legacy_json) as f:
                    for peer, seq in json.load(f).items():
                        self.data[peer] = max(self.data.get(peer, 0), int(seq))
                log.info("Read old %s; it is no longer used and can be deleted", legacy_json)
            except (ValueError, json.JSONDecodeError):
                pass

    def last(self, peer):
        return self.data.get(peer, 0)

    def update(self, peer, seq):
        self.data[peer] = seq  # already persisted by the OK line in received_log.csv


# ---------- Receive helpers ----------

def recv_exact(conn, n):
    """Block until exactly n bytes are received. Raises ConnectionError if the peer disconnects."""
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("peer closed the connection")
        buf += chunk
    return bytes(buf)


def safe_name(raw_bytes):
    """Keep only the file name, blocking path tricks such as ../"""
    name = os.path.basename(raw_bytes.decode("utf-8", errors="replace")).strip()
    if not name or name in (".", ".."):
        raise ValueError("invalid file name")
    return name


# ---------- Handle one file ----------

def handle_one_file(conn, peer, dirs, state, max_size):
    """Receive and verify one file. Returns True on success; raises ConnectionError when the connection ends."""
    try:
        first = conn.recv(8)
    except socket.timeout:
        raise ConnectionError("timed out waiting for data")
    except OSError as e:
        # Between files. Over RFCOMM a sender that hangs up after its last OK shows up
        # as "Connection reset by peer" instead of a clean EOF; it is still a normal close.
        raise ConnectionError(f"no more files (normal close: {e.strerror or e})")
    if not first:
        raise ConnectionError("no more files (normal close)")
    seq_bytes = first + recv_exact(conn, 8 - len(first))
    seq = struct.unpack("!Q", seq_bytes)[0]

    name_len = struct.unpack("!I", recv_exact(conn, 4))[0]
    if name_len == 0 or name_len > MAX_NAME:
        raise ConnectionError(f"bad name length: {name_len}")
    name = safe_name(recv_exact(conn, name_len))

    size = struct.unpack("!Q", recv_exact(conn, 8))[0]
    if size > max_size:
        raise ConnectionError(f"file too large: {size} bytes")
    expected = recv_exact(conn, 32)

    # Write data to a .part file first, hashing it as it arrives
    part = os.path.join(dirs["incoming"], f"{seq:08d}_{name}.part")
    h = hashlib.sha256()
    try:
        with open(part, "wb") as f:
            remaining = size
            while remaining:
                data = conn.recv(min(CHUNK, remaining))
                if not data:
                    raise ConnectionError("connection lost while receiving data")
                h.update(data)
                f.write(data)
                remaining -= len(data)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        # A half-received file never reaches the final folder
        if os.path.exists(part):
            os.remove(part)
        raise

    hexd = h.hexdigest()
    rlog = dirs["log"]

    # 1) Verify the checksum
    if h.digest() != expected:
        os.remove(part)
        append_received_log(rlog, peer, seq, name, size, hexd, "NG")
        notify.send("file", peer=peer, seq=seq, name=name, bytes=size, result="NG")
        log.warning("NG  seq=%d %s: SHA-256 mismatch", seq, name)
        conn.sendall(b"NG")
        return True

    # 2) Check the sequence number
    last = state.last(peer)
    if seq <= last:
        if already_have(dirs["raw"], seq, hexd):
            # True duplicate (our OK reply was lost and the sender resent it)
            os.remove(part)
            append_received_log(rlog, peer, seq, name, size, hexd, "DUP")
            notify.send("file", peer=peer, seq=seq, name=name, bytes=size, result="DUP")
            log.info("DUP seq=%d %s: already received, discarded, replying OK", seq, name)
            conn.sendall(b"OK")
            return True
        # Same seq but different content: the sender's counter was probably reset.
        # Never throw this data away; keep it under a distinct name and flag it loudly.
        final = os.path.join(dirs["raw"], f"{seq:08d}_reset{int(time.time())}_{name}")
        os.replace(part, final)
        os.chmod(final, 0o444)
        append_received_log(rlog, peer, seq, name, size, hexd, "SEQ_RESET")
        notify.send("file", peer=peer, seq=seq, name=name, bytes=size, result="SEQ_RESET")
        log.warning("SEQ_RESET seq=%d %s: seq already used (last=%d) but content differs; "
                    "kept as %s. Was the sender's next_seq.txt reset?", seq, name, last, final)
        conn.sendall(b"OK")
        return True
    if seq > last + 1 and last != 0:
        log.warning("GAP seq=%d: missing %d to %d", seq, last + 1, seq - 1)

    # 3) Commit as a final file (seq prefix so files with the same name never overwrite each other)
    final = os.path.join(dirs["raw"], f"{seq:08d}_{name}")
    os.replace(part, final)
    os.chmod(final, 0o444)  # Preserve the original: read-only
    append_received_log(rlog, peer, seq, name, size, hexd, "OK")  # written to disk before we reply OK
    state.update(peer, seq)
    notify.send("file", peer=peer, seq=seq, name=name, bytes=size, result="OK")
    log.info("OK  seq=%d %s (%d bytes) sha256=%s... -> %s", seq, name, size, hexd[:12], final)
    conn.sendall(b"OK")
    return True


def already_have(raw_dir, seq, hexd):
    """True if raw/ already holds a file with this seq and this exact content."""
    prefix = f"{seq:08d}_"
    for n in os.listdir(raw_dir):
        if n.startswith(prefix):
            with open(os.path.join(raw_dir, n), "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() == hexd:
                    return True
    return False


def append_received_log(path, peer, seq, name, size, hexd, result):
    """One CSV line per received file, so transfers can be audited and compared with sent_log.csv."""
    new = not os.path.exists(path)
    with open(path, "a") as f:
        if new:
            f.write("time,peer,seq,name,bytes,sha256,result\n")
        f.write(f"{datetime.now().isoformat(timespec='seconds')},{peer},{seq},{name},{size},{hexd},{result}\n")
        f.flush()
        os.fsync(f.fileno())  # the log doubles as the seq record, so it must survive a power cut


# ---------- Server ----------

def make_server(args):
    if args.tcp:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", args.tcp))
        log.info("Test mode: listening on TCP 127.0.0.1:%d", args.tcp)
    else:
        s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        s.bind(("00:00:00:00:00:00", args.channel))
        log.info("Listening on Bluetooth RFCOMM channel %d, allowed: %s", args.channel, ", ".join(args.allow))
    s.listen(1)
    return s


def main():
    p = argparse.ArgumentParser(description="Pi Bluetooth receiver server")
    p.add_argument("--allow", action="append", default=[],
                   help="Allowed Jetson MAC (repeat for several). Can also be set via the BT_ALLOW env var")
    p.add_argument("--channel", type=int, default=1, help="RFCOMM channel (default 1)")
    p.add_argument("--base", default=os.path.expanduser("~/bt_data"), help="Storage folder (default ~/bt_data)")
    p.add_argument("--max-size", type=int, default=2 * 1024**3, help="Max file size in bytes (default 2GB)")
    p.add_argument("--tcp", type=int, help="For testing: use a localhost TCP port instead of Bluetooth")
    p.add_argument("--notify-port", type=int, default=5006,
                   help="Send transfer events as UDP JSON to 127.0.0.1:PORT (default 5006, 0 = off)")
    args = p.parse_args()
    global notify
    notify = Notifier(args.notify_port)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if os.environ.get("BT_ALLOW"):
        args.allow += [m.strip() for m in os.environ["BT_ALLOW"].split(",") if m.strip()]
    allowed = {m.upper() for m in args.allow}
    if not args.tcp and not allowed:
        p.error("specify at least one Jetson MAC with --allow")

    dirs = {"raw": os.path.join(args.base, "raw"),
            "incoming": os.path.join(args.base, "incoming")}
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
    dirs["log"] = os.path.join(args.base, "received_log.csv")
    # Clean up half-received files left over from a previous run
    for f in os.listdir(dirs["incoming"]):
        if f.endswith(".part"):
            os.remove(os.path.join(dirs["incoming"], f))
    state = SeqState(dirs["log"], legacy_json=os.path.join(args.base, "seq_state.json"))
    if state.data:
        log.info("Resuming: last seq per device %s", state.data)

    srv = make_server(args)
    while True:
        conn, addr = srv.accept()
        peer = addr[0].upper() if not args.tcp else "TCP-TEST"
        if not args.tcp and peer not in allowed:
            log.warning("Rejected connection from unauthorized device %s", peer)
            conn.close()
            continue
        log.info("Connected: %s", peer)
        notify.send("connected", peer=peer)
        conn.settimeout(RECV_TIMEOUT)
        files = 0
        normal = False
        try:
            while handle_one_file(conn, peer, dirs, state, args.max_size):
                files += 1
        except (ConnectionError, ValueError, OSError) as e:
            # "no more files" = the sender finished its queue and hung up on purpose
            normal = "normal close" in str(e)
            log.info("Connection closed (%s): %s", peer, e)
        finally:
            conn.close()
            notify.send("closed", peer=peer, files=files, normal=normal)


if __name__ == "__main__":
    main()
