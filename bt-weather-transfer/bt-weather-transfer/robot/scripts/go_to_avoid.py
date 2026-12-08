#!/usr/bin/env python3
"""
go_to_avoid.py

Drive an iRobot Create 3 (robot_2) toward a GIVEN (x, y) goal using only
odometry + front IR proximity sensors. No LIDAR, no camera, no Nav2, no map.

Navigation strategy: a practical Bug2-style planner.
    SEEK   - head straight along the "m-line" (the straight line from the
             start point to the goal) toward the goal.
    FOLLOW - when an obstacle blocks the front, follow its edge (wall) instead
             of just spinning. The robot keeps the wall on one side (chosen
             based on which way the goal is) and works its way along it.
    Leave-condition: while following, if the robot re-crosses the m-line at a
             point CLOSER to the goal than where it first hit the obstacle, it
             drops the wall and returns to SEEK. This is what lets it get past
             long walls instead of oscillating in front of them.

WALL FOLLOWING WITH IR-ONLY -- honest note:
    The Create 3's IR sensors are clustered near the front (the side sensors
    have a narrow view), so smooth "keep the wall exactly 20 cm to my left"
    control isn't really possible. Instead we do a blocky edge-follow: when
    the front is blocked, rotate away from the wall a bit; when the front is
    open, creep forward and gently curve back toward the wall to hug it. This
    traces convex walls well enough to round them toward the goal. Concave
    mazes can still trap it -- that needs a real range sensor (LIDAR/depth).

Usage:
    python3 go_to_avoid.py X Y
    e.g.  python3 go_to_avoid.py 1.0 0.0
          python3 go_to_avoid.py 0.0 0.0     # go back to origin

Stop any time with Ctrl+C (sends a zero-velocity stop before exiting).
"""

import sys
import math

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data

from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from irobot_create_msgs.msg import IrIntensityVector, HazardDetectionVector


ROBOT_NS = "robot_2"

# --- tuning knobs ---
IR_THRESHOLD    = 150     # front-IR above this = obstacle ahead
CLEAR_THRESHOLD = 100     # front-IR below this = "open" (hysteresis vs above)
FORWARD_SPEED   = 0.15    # m/s cruising / following
TURN_SPEED      = 0.8     # rad/s for in-place turns
ALIGN_GAIN      = 1.5     # steering gain toward goal heading (SEEK)
HUG_CURVE       = 0.6     # rad/s gentle curve back toward the wall (FOLLOW)
GOAL_TOLERANCE  = 0.15    # m; within this of goal = arrived
HEADING_OK      = 0.15    # rad (~9 deg) facing goal closely enough -> go straight
MLINE_TOL       = 0.20    # m; how close to the m-line counts as "on it"
PROGRESS_EPS    = 0.10    # m; must be at least this much closer to goal to leave
CONTROL_HZ      = 20

FRONT_SENSORS = {
    "ir_intensity_front_left",
    "ir_intensity_front_center_left",
    "ir_intensity_front_center_right",
    "ir_intensity_front_right",
}


def yaw_from_quat(z, w):
    return math.atan2(2.0 * w * z, 1.0 - 2.0 * z * z)


def norm_angle(a):
    return math.atan2(math.sin(a), math.cos(a))


def point_line_distance(px, py, ax, ay, bx, by):
    # Perpendicular distance from point P to the infinite line through A,B.
    dx, dy = bx - ax, by - ay
    seg = math.hypot(dx, dy)
    if seg < 1e-9:
        return math.hypot(px - ax, py - ay)
    # |cross product| / |AB|
    return abs((px - ax) * dy - (py - ay) * dx) / seg


class GoToAvoid(Node):
    def __init__(self, goal_x, goal_y):
        super().__init__("go_to_avoid")
        self.goal_x = goal_x
        self.goal_y = goal_y

        self._x = self._y = self._yaw = None
        self._ir = {}
        self._bump = False

        # m-line endpoints: start pose (filled on first odom) -> goal
        self._start_x = None
        self._start_y = None

        self._pub = self.create_publisher(Twist, f"/{ROBOT_NS}/cmd_vel", 10)
        self.create_subscription(
            Odometry, f"/{ROBOT_NS}/odom", self._odom_cb, qos_profile_sensor_data)
        self.create_subscription(
            IrIntensityVector, f"/{ROBOT_NS}/ir_intensity", self._ir_cb,
            qos_profile_sensor_data)
        self.create_subscription(
            HazardDetectionVector, f"/{ROBOT_NS}/hazard_detection", self._hazard_cb,
            qos_profile_sensor_data)

        # state machine
        self._state = "SEEK"           # SEEK | FOLLOW
        self._wall_side = 1.0          # +1 = wall on the LEFT (turn right to avoid)
                                       # -1 = wall on the RIGHT (turn left to avoid)
        self._hit_dist = None          # distance-to-goal when we hit the obstacle
        self._left_mline = False       # have we moved off the m-line since hit?
        self._arrived = False

        self.create_timer(1.0 / CONTROL_HZ, self._loop)
        self.get_logger().info(
            f"Going to ({goal_x}, {goal_y}) with Bug2 wall-following. Ctrl+C to stop.")

    # --- callbacks ---
    def _odom_cb(self, msg):
        p = msg.pose.pose.position
        q = msg.pose.pose.orientation
        self._x, self._y = p.x, p.y
        self._yaw = yaw_from_quat(q.z, q.w)
        if self._start_x is None:
            self._start_x, self._start_y = p.x, p.y  # m-line start

    def _ir_cb(self, msg):
        for r in msg.readings:
            self._ir[r.header.frame_id] = r.value

    def _hazard_cb(self, msg):
        # Only a real front BUMP counts (type 1). Other detection types
        # (BACKUP_LIMIT etc.) must NOT be treated as obstacles.
        self._bump = any(d.type == 1 for d in msg.detections)

    # --- helpers ---
    def _front_max(self):
        return max((self._ir.get(n, 0) for n in FRONT_SENSORS), default=0)

    def _front_blocked(self):
        return self._front_max() > IR_THRESHOLD or self._bump

    def _front_open(self):
        return self._front_max() < CLEAR_THRESHOLD and not self._bump

    def _dist_to_goal(self):
        return math.hypot(self.goal_x - self._x, self.goal_y - self._y)

    def _publish(self, linear, angular):
        t = Twist()
        t.linear.x = float(linear)
        t.angular.z = float(angular)
        self._pub.publish(t)

    def _enter_follow(self, heading_err):
        # Choose which side to keep the wall on. If the goal is to the LEFT
        # (heading_err > 0), keep the wall on the RIGHT and curve left around
        # it (and vice-versa) so following tends to wrap toward the goal.
        self._wall_side = -1.0 if heading_err >= 0 else 1.0
        self._hit_dist = self._dist_to_goal()
        self._left_mline = False
        self._state = "FOLLOW"
        self._publish(0.0, 0.0)
        cause = "bump" if self._bump else f"IR={self._front_max()}"
        wall = "right" if self._wall_side < 0 else "left"
        self.get_logger().info(
            f"Obstacle ({cause}). Following wall on the {wall}, "
            f"hit_dist={self._hit_dist:.2f} m.")

    # --- main loop ---
    def _loop(self):
        if self._x is None or self._start_x is None:
            return
        if self._arrived:
            self._publish(0.0, 0.0)
            return

        dx = self.goal_x - self._x
        dy = self.goal_y - self._y
        dist = math.hypot(dx, dy)

        if dist <= GOAL_TOLERANCE:
            self._arrived = True
            self._publish(0.0, 0.0)
            self.get_logger().info(
                f"Arrived at goal ({self.goal_x}, {self.goal_y}). dist={dist:.2f} m")
            return

        goal_heading = math.atan2(dy, dx)
        heading_err = norm_angle(goal_heading - self._yaw)

        # ---------- SEEK: follow the m-line to the goal ----------
        if self._state == "SEEK":
            if self._front_blocked():
                self._enter_follow(heading_err)
                return
            if abs(heading_err) > HEADING_OK:
                self._publish(0.05, ALIGN_GAIN * heading_err)
            else:
                self._publish(FORWARD_SPEED, ALIGN_GAIN * heading_err)
            return

        # ---------- FOLLOW: trace the obstacle edge (Bug2) ----------
        if self._state == "FOLLOW":
            # Leave-condition check: are we back on the m-line, closer to goal
            # than where we hit, and having actually left the m-line since hit?
            d_mline = point_line_distance(
                self._x, self._y, self._start_x, self._start_y,
                self.goal_x, self.goal_y)

            if d_mline > MLINE_TOL:
                self._left_mline = True   # we've departed the line at least once

            on_mline = d_mline <= MLINE_TOL
            closer = dist < (self._hit_dist - PROGRESS_EPS)
            front_ok = self._front_open()

            if self._left_mline and on_mline and closer and front_ok:
                self._state = "SEEK"
                self.get_logger().info(
                    f"Back on m-line and closer (dist={dist:.2f} < "
                    f"hit={self._hit_dist:.2f}). Leaving wall, seeking goal.")
                self._publish(FORWARD_SPEED, 0.0)
                return

            # Edge-following motion (blocky, IR-only):
            #   - front blocked -> turn AWAY from the wall (in place)
            #   - front open    -> creep forward while curving BACK toward the
            #                      wall, so we hug the edge instead of drifting off
            if self._front_blocked():
                # wall on left (+1) -> turn right (-) ; wall on right (-1) -> turn left (+)
                self._publish(0.0, -self._wall_side * TURN_SPEED)
            else:
                # curve back toward the wall side while moving forward
                self._publish(FORWARD_SPEED, self._wall_side * HUG_CURVE)
            return

    def stop(self):
        for _ in range(5):
            if not rclpy.ok():
                break
            try:
                self._publish(0.0, 0.0)
                rclpy.spin_once(self, timeout_sec=0.02)
            except Exception:
                break


def main():
    if len(sys.argv) != 3:
        print("Usage: python3 go_to_avoid.py X Y   (e.g. python3 go_to_avoid.py 1.0 0.0)")
        sys.exit(1)
    try:
        gx, gy = float(sys.argv[1]), float(sys.argv[2])
    except ValueError:
        print("X and Y must be numbers.")
        sys.exit(1)

    rclpy.init()
    node = GoToAvoid(gx, gy)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        print("Stopping (Ctrl+C).")
        node.stop()
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
