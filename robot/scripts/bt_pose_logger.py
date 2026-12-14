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

With --stop-at-best (used by start_all.sh --bt-stop), once per run:
  1. While exploring, track the strongest signal.
  2. When the signal has clearly passed its peak (dropped by --drop dB, or the
     Jetson has been out of range for --lost-sec seconds), pause explore_lite
     (/explore/resume = false).
  3. Drive back to the strongest point with Nav2 and stop there.
  4. Print the coordinates and save them ("stop" in bt_hotspot_<stamp>.json).
  5. Wait until the Jetson has sent its whole queue: the Pi receiver
     (pi/bt_receiver.py) reports each file and a normal hang-up over UDP
     (--transfer-port, default 5006). Gives up after --transfer-timeout s.
  6. Resume explore_lite (/explore/resume = true).

Output folder: ~/ws/bt_logs  (change with --out)

Usage:
    python3 ~/ws/bt_pose_logger.py
    python3 ~/ws/bt_pose_logger.py --stop-at-best
    python3 ~/ws/bt_pose_logger.py --port 5005 --map-frame map --base-frame base_link

Stop with Ctrl+C.
"""

import argparse
import csv
import json
import math
import os
import socket
import time
from datetime import datetime

import rclpy
from rclpy.node import Node
from rclpy.time import Time
from tf2_ros import Buffer, TransformListener


def yaw_from_quat(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def udp_listener(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", port))
    s.setblocking(False)
    return s


def drain(sock):
    """Yield every JSON message waiting on a non-blocking UDP socket."""
    while True:
        try:
            data, _ = sock.recvfrom(4096)
        except BlockingIOError:
            return
        try:
            yield json.loads(data.decode())
        except Exception:
            continue


class BtPoseLogger(Node):
    def __init__(self, args):
        super().__init__("bt_pose_logger")
        self.args = args
        self.map_frame = args.map_frame
        self.base_frame = args.base_frame

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

        self.sock = udp_listener(args.port)

        os.makedirs(args.out, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.csv_path = os.path.join(args.out, f"bt_log_{stamp}.csv")
        self.events_path = os.path.join(args.out, f"bt_events_{stamp}.log")
        self.summary_path = os.path.join(args.out, f"bt_hotspot_{stamp}.json")

        self.csv_file = open(self.csv_path, "w", newline="")
        self.csv = csv.writer(self.csv_file)
        self.csv.writerow(["time", "x", "y", "yaw_deg", "event", "connected", "rssi", "rssi_src", "mac"])

        self.first_connect = None
        self.best = None
        self.mac = None
        self.warned_tf = False

        # ----- stop-at-best state -----
        self.stop = None              # what happened at the stop, saved in the summary
        self.stage = "off"
        if args.stop_at_best:
            from std_msgs.msg import Bool
            from rclpy.action import ActionClient
            from nav2_msgs.action import NavigateToPose
            self._Bool = Bool
            self._NavigateToPose = NavigateToPose
            self.resume_pub = self.create_publisher(Bool, "/explore/resume", 10)
            self.nav = ActionClient(self, NavigateToPose, "navigate_to_pose")
            self.xfer_sock = udp_listener(args.transfer_port)
            self.stage = "track"      # track -> pause -> goto -> wait -> done
            self.stage_t = time.monotonic()
            self.conn_samples = 0
            self.last_conn_t = None
            self.goal_handle = None
            self.files_ok = 0
            self.create_timer(0.5, self._tick)

        self.create_timer(0.05, self._poll)
        mode = " (stop at strongest point: ON)" if args.stop_at_best else ""
        self.get_logger().info(f"Listening on 127.0.0.1:{args.port}. Logging to {args.out}{mode}")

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
        if self.stop is not None:
            data["stop"] = self.stop
        with open(self.summary_path, "w") as f:
            json.dump(data, f, indent=2)

    # ---------- main ----------
    def _poll(self):
        for msg in drain(self.sock):
            self._handle(msg)
        if self.stage != "off":
            for msg in drain(self.xfer_sock):
                self._handle_transfer(msg)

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
                self.best = {"time": now, "x": round(x, 3), "y": round(y, 3),
                             "yaw_deg": round(yaw, 1), "rssi": rssi}
                self._event(f"NEW STRONGEST  rssi={rssi}  at {where}")
                changed = True

            # Has the signal clearly passed its peak? (only while still exploring)
            if self.stage == "track":
                self.conn_samples += 1
                self.last_conn_t = time.monotonic()
                if (self.conn_samples >= self.args.min_samples
                        and rssi <= self.best["rssi"] - self.args.drop):
                    self._begin_stop(f"signal dropped to {rssi} (best {self.best['rssi']})")

        if changed:
            self._write_summary()

    # ---------- stop at the strongest point ----------
    def _set_stage(self, stage):
        self.stage = stage
        self.stage_t = time.monotonic()

    def _explore(self, run):
        msg = self._Bool()
        msg.data = run
        self.resume_pub.publish(msg)

    def _begin_stop(self, why):
        self._event(f"PEAK PASSED ({why}). Pausing exploration, going back to the strongest point "
                    f"({self.best['x']:.2f}, {self.best['y']:.2f}) rssi={self.best['rssi']}")
        self.stop = {"target": dict(self.best), "reason": why}
        self._explore(False)
        self._set_stage("pause")   # give explore a moment to cancel its own goal first

    def _send_goal(self):
        self._set_stage("goto")
        if not self.nav.wait_for_server(timeout_sec=2.0):
            self._event("Nav2 (navigate_to_pose) not available; stopping where the robot is")
            self._arrived(False)
            return
        goal = self._NavigateToPose.Goal()
        goal.pose.header.frame_id = self.map_frame
        goal.pose.header.stamp = self.get_clock().now().to_msg()
        goal.pose.pose.position.x = float(self.best["x"])
        goal.pose.pose.position.y = float(self.best["y"])
        half = math.radians(self.best.get("yaw_deg", 0.0)) / 2.0
        goal.pose.pose.orientation.z = math.sin(half)
        goal.pose.pose.orientation.w = math.cos(half)
        self.nav.send_goal_async(goal).add_done_callback(self._goal_response)

    def _goal_response(self, future):
        handle = future.result()
        if self.stage != "goto":
            return
        if not handle.accepted:
            self._event("Nav2 rejected the goal; stopping where the robot is")
            self._arrived(False)
            return
        self.goal_handle = handle
        handle.get_result_async().add_done_callback(self._goal_result)

    def _goal_result(self, future):
        if self.stage != "goto":
            return
        from action_msgs.msg import GoalStatus
        ok = future.result().status == GoalStatus.STATUS_SUCCEEDED
        if not ok:
            self._event("Could not reach the strongest point (Nav2 failed); stopping where the robot is")
        self._arrived(ok)

    def _arrived(self, reached):
        pose = self._pose()
        x, y = (pose[0], pose[1]) if pose else (None, None)
        self._set_stage("wait")
        self.files_ok = 0
        self.stop.update({
            "reached": reached,
            "stopped_at": {"x": round(x, 3), "y": round(y, 3)} if x is not None else None,
            "arrived_time": datetime.now().isoformat(timespec="seconds"),
        })
        self._write_summary()
        t = self.stop["target"]
        here = f"({x:.2f}, {y:.2f})" if x is not None else "(no pose)"
        banner = [
            "",
            "=" * 64,
            "  STOPPED AT THE STRONGEST BLUETOOTH POINT" if reached else
            "  STOPPED NEAR THE STRONGEST BLUETOOTH POINT (could not reach it exactly)",
            f"  strongest point : x={t['x']:.2f}  y={t['y']:.2f}  rssi={t['rssi']}",
            f"  robot is at     : {here}",
            f"  waiting for the Jetson to send its queue (max {self.args.transfer_timeout:.0f} s)...",
            "=" * 64,
            "",
        ]
        print("\n".join(banner), flush=True)
        self._event(f"ARRIVED reached={reached} at {here}; waiting for transfer")

    def _handle_transfer(self, msg):
        ev = msg.get("event")
        if ev == "file":
            self._event(f"RX {msg.get('result')} seq={msg.get('seq')} {msg.get('name')} ({msg.get('bytes')} bytes)")
            if self.stage == "wait" and msg.get("result") in ("OK", "DUP", "SEQ_RESET"):
                self.files_ok += 1
        elif ev == "closed":
            self._event(f"RX connection closed: {msg.get('files')} file(s), normal={msg.get('normal')}")
            # The sender hangs up normally only after its whole queue went through.
            if self.stage == "wait" and msg.get("normal") and self.files_ok > 0:
                self._finish(f"transfer complete ({self.files_ok} file(s))")

    def _finish(self, why):
        self.stop.update({"files_received": self.files_ok, "result": why,
                          "resumed_time": datetime.now().isoformat(timespec="seconds")})
        self._write_summary()
        print(f"\n>>> {why}. Resuming exploration.\n", flush=True)
        self._event(f"DONE: {why}. Resuming exploration")
        self._explore(True)
        self._set_stage("done")    # once per run (one Jetson)

    def _tick(self):
        now = time.monotonic()
        waited = now - self.stage_t
        if self.stage == "track":
            # Left the Jetson's range after having been connected: the peak is behind us.
            if (self.best is not None and self.last_conn_t is not None
                    and now - self.last_conn_t > self.args.lost_sec):
                self._begin_stop(f"no connection for {self.args.lost_sec:.0f} s")
        elif self.stage == "pause":
            if waited > 1.5:
                self._explore(False)   # once more, in case the first one was missed
                self._send_goal()
        elif self.stage == "goto":
            if waited > self.args.nav_timeout:
                self._event(f"Nav2 took longer than {self.args.nav_timeout:.0f} s; stopping where the robot is")
                if self.goal_handle is not None:
                    self.goal_handle.cancel_goal_async()
                self._arrived(False)
        elif self.stage == "wait":
            if waited > self.args.transfer_timeout:
                self._finish(f"timed out after {self.args.transfer_timeout:.0f} s "
                             f"({self.files_ok} file(s) received)")

    def close(self):
        if self.stage in ("pause", "goto", "wait"):
            # Stopped (Ctrl+C) in the middle of a stop: don't leave explore paused
            try:
                self._explore(True)
            except Exception:
                # Ctrl+C already shut ROS down, so we can no longer publish
                print("\n! Exploration may still be paused. To resume it, run in the container:\n"
                      "  ros2 topic pub --once /explore/resume std_msgs/msg/Bool '{data: true}'\n", flush=True)
        self._write_summary()
        self.csv_file.close()
        self.sock.close()
        if self.stage != "off":
            self.xfer_sock.close()


def main():
    ap = argparse.ArgumentParser(description="Stamp Bluetooth reports with robot map coordinates")
    ap.add_argument("--port", type=int, default=5005, help="UDP port of bt_rssi_monitor.py reports")
    ap.add_argument("--out", default=os.path.expanduser("~/ws/bt_logs"))
    ap.add_argument("--map-frame", default="map")
    ap.add_argument("--base-frame", default="base_link")
    g = ap.add_argument_group("stop at the strongest point (--stop-at-best)")
    g.add_argument("--stop-at-best", action="store_true",
                   help="Pause exploring, go back to the strongest point, wait for the transfer, resume")
    g.add_argument("--drop", type=float, default=4.0,
                   help="Peak is passed when RSSI is this much below the best (default 4)")
    g.add_argument("--min-samples", type=int, default=3,
                   help="Connected samples needed before judging the peak (default 3)")
    g.add_argument("--lost-sec", type=float, default=20.0,
                   help="Peak is passed when not connected for this long after a connection (default 20)")
    g.add_argument("--nav-timeout", type=float, default=90.0, help="Max seconds to drive back (default 90)")
    g.add_argument("--transfer-port", type=int, default=5006,
                   help="UDP port of transfer events from pi/bt_receiver.py (default 5006)")
    g.add_argument("--transfer-timeout", type=float, default=120.0,
                   help="Max seconds to wait for the transfer before moving on (default 120)")
    args = ap.parse_args()

    rclpy.init()
    node = BtPoseLogger(args)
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
            if node.stop:
                print(f"stop          : {node.stop}")
            print(f"saved to      : {node.summary_path}")
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
