#!/usr/bin/env python3
"""
bt_pose_logger.py  (inside the create3-slam container, ROS 2 Humble)

Receives Bluetooth reports from bt_rssi_monitor.py (Pi host) over UDP and
stamps each one with the robot's current position in the map frame
(TF map -> base_link, provided by RTAB-Map + the /robot_2/tf relay).

Records:
  - every report            -> bt_log_<stamp>.csv
  - first connection point  -> bt_hotspot_<stamp>.json  ("first_connect")
  - strongest-signal point  -> bt_hotspot_<stamp>.json  ("best")
  - events (connect, disconnect, new best) -> bt_events_<stamp>.log and the console

Output folder: ~/ws/bt_logs  (change with --out)

Usage:
    python3 ~/ws/bt_pose_logger.py
    python3 ~/ws/bt_pose_logger.py --port 5005 --map-frame map --base-frame base_link

Stop with Ctrl+C.
"""

import argparse
import csv
import json
import math
import os
import socket
from datetime import datetime

import rclpy
from rclpy.node import Node
from rclpy.time import Time
from tf2_ros import Buffer, TransformListener


def yaw_from_quat(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


class BtPoseLogger(Node):
    def __init__(self, port, out_dir, map_frame, base_frame):
        super().__init__("bt_pose_logger")
        self.map_frame = map_frame
        self.base_frame = base_frame

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", port))
        self.sock.setblocking(False)

        os.makedirs(out_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.csv_path = os.path.join(out_dir, f"bt_log_{stamp}.csv")
        self.events_path = os.path.join(out_dir, f"bt_events_{stamp}.log")
        self.summary_path = os.path.join(out_dir, f"bt_hotspot_{stamp}.json")

        self.csv_file = open(self.csv_path, "w", newline="")
        self.csv = csv.writer(self.csv_file)
        self.csv.writerow(["time", "x", "y", "yaw_deg", "event", "connected", "rssi", "rssi_src", "mac"])

        self.first_connect = None
        self.best = None
        self.mac = None
        self.warned_tf = False

        self.create_timer(0.05, self._poll)
        self.get_logger().info(f"Listening on 127.0.0.1:{port}. Logging to {out_dir}")

    # ---------- helpers ----------
    def _pose(self):
        try:
            t = self.tf_buffer.lookup_transform(self.map_frame, self.base_frame, Time())
        except Exception as e:
            if not self.warned_tf:
                self.get_logger().warn(
                    f"No TF {self.map_frame}->{self.base_frame} yet ({e.__class__.__name__}). "
                    "Is RTAB-Map + relay running? Logging without coordinates for now.")
                self.warned_tf = True
            return None
        self.warned_tf = False
        tr = t.transform.translation
        return tr.x, tr.y, math.degrees(yaw_from_quat(t.transform.rotation))

    def _event(self, text):
        line = f"[{datetime.now().isoformat(timespec='seconds')}] {text}"
        self.get_logger().info(text)
        with open(self.events_path, "a") as f:
            f.write(line + "\n")

    def _write_summary(self):
        data = {"mac": self.mac, "first_connect": self.first_connect, "best": self.best}
        with open(self.summary_path, "w") as f:
            json.dump(data, f, indent=2)

    # ---------- main ----------
    def _poll(self):
        while True:
            try:
                data, _ = self.sock.recvfrom(4096)
            except BlockingIOError:
                return
            try:
                msg = json.loads(data.decode())
            except Exception:
                continue
            self._handle(msg)

    def _handle(self, msg):
        now = datetime.now().isoformat(timespec="milliseconds")
        pose = self._pose()
        x, y, yaw = pose if pose else (None, None, None)

        event = msg.get("event", "sample")
        connected = bool(msg.get("connected", False))
        rssi = msg.get("rssi")
        self.mac = msg.get("mac", self.mac)

        self.csv.writerow([
            now,
            f"{x:.3f}" if x is not None else "",
            f"{y:.3f}" if y is not None else "",
            f"{yaw:.1f}" if yaw is not None else "",
            event, int(connected), "" if rssi is None else rssi,
            msg.get("rssi_src") or "", self.mac or "",
        ])
        self.csv_file.flush()

        where = f"({x:.2f}, {y:.2f})" if x is not None else "(no pose)"
        changed = False

        if event == "connected" or (event == "start" and connected):
            self._event(f"CONNECTED  rssi={rssi}  at {where}")
            if self.first_connect is None and x is not None:
                self.first_connect = {"time": now, "x": round(x, 3), "y": round(y, 3), "rssi": rssi}
                changed = True
        elif event == "disconnected":
            self._event(f"DISCONNECTED  at {where}")

        if connected and rssi is not None and x is not None:
            if self.best is None or rssi > self.best["rssi"]:
                self.best = {"time": now, "x": round(x, 3), "y": round(y, 3), "rssi": rssi}
                self._event(f"NEW STRONGEST  rssi={rssi}  at {where}")
                changed = True

        if changed:
            self._write_summary()

    def close(self):
        self._write_summary()
        self.csv_file.close()
        self.sock.close()


def main():
    ap = argparse.ArgumentParser(description="Stamp Bluetooth reports with robot map coordinates")
    ap.add_argument("--port", type=int, default=5005)
    ap.add_argument("--out", default=os.path.expanduser("~/ws/bt_logs"))
    ap.add_argument("--map-frame", default="map")
    ap.add_argument("--base-frame", default="base_link")
    args = ap.parse_args()

    rclpy.init()
    node = BtPoseLogger(args.port, args.out, args.map_frame, args.base_frame)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.close()
        if node.first_connect or node.best:
            print("\n=== Summary ===")
            print(f"first connect : {node.first_connect}")
            print(f"strongest     : {node.best}")
            print(f"saved to      : {node.summary_path}")
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
