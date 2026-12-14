#!/usr/bin/env bash
# =============================================================================
# start_all.sh  —  robot_2 자동 탐색 맵핑을 tmux 창 하나에서 한 번에 켜기
#
# 실행 위치: Pi 호스트 (evl@evl:~$), Docker 밖
#
#   ./scripts/start_all.sh                         # 새 지도 만들기 (mapping)
#   ./scripts/start_all.sh --mode localization     # 예전 지도로 위치 인식 (RUN.md 6장)
#   ./scripts/start_all.sh --no-robot-reboot       # 로봇 토픽이 안 보여도 로봇을 자동 재부팅하지 않음
#   ./scripts/start_all.sh --bt-mac AA:BB:CC:DD:EE:FF \
#                  --bt-cmd "python3 ~/bt_auto_send.py"   # 블루투스 좌표 기록까지 (RUN.md 7장)
#   ./scripts/start_all.sh --bt-mac <JETSON_MAC> --bt-stop
#                  # 맵핑 중 신호가 가장 센 지점으로 돌아가 멈추고, Jetson 큐를 다 받은 뒤 탐색 재개 (RUN.md 7-7)
#
# tmux 창(탭) 구성:
#   A_relay    중계 (/robot_2/tf -> /tf, /cmd_vel -> /robot_2/cmd_vel)
#   B_camera   D435
#   C_rtabmap  카메라 위치 TF + RTAB-Map
#   D_nav2     Nav2
#   E_explore  undock + 제자리 한 바퀴 + explore (localization 모드: undock + 한 바퀴 + 목표 보내는 법 안내)  ← 명령만 입력해 두고 Enter는 직접 누른다 (로봇이 움직이므로)
#   F_btlog    bt_pose_logger.py          (--bt-mac 줬을 때, --bt-stop이면 멈춤/전송/재개까지)
#   G_bttx     수신 서비스 로그(bt-receiver), 또는 --bt-cmd로 준 명령 (Pi 호스트)
#   H_btmon    bt_rssi_monitor.py         (--bt-mac 줬을 때, Pi 호스트, sudo 비밀번호 입력)
#   check      빈 컨테이너 셸 (확인용)
#
# 끄기: ./scripts/stop_all.sh   (지도 저장까지: ./scripts/stop_all.sh --save room1)
# =============================================================================

set -u

# ---------- 설정 ----------
SESSION=robot2
CONTAINER=create3-slam
ROBOT_IP=192.168.186.2
CAM_X=0.15          # 카메라: 로봇 중심에서 앞으로 (m)
CAM_Z=0.20          # 카메라: 바닥에서 높이 (m)
# 이 스크립트가 있는 폴더(repo의 scripts/)에서 먼저 찾고, 없으면 홈 폴더
SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
pick() { [ -f "$SCRIPT_DIR/$1" ] && echo "$SCRIPT_DIR/$1" || echo "$HOME/$1"; }
BT_MONITOR="$(pick bt_rssi_monitor.py)"
BT_LOGGER_HOST="$(pick bt_pose_logger.py)"

MODE=mapping
RESTART=1
ROBOT_REBOOT=1   # 로봇 토픽이 안 보이면 로봇을 자동으로 한 번 재부팅 (--no-robot-reboot 로 끄기)
BT_MAC=""
BT_CMD=""
BT_STOP=0

# ---------- 인자 ----------
usage() { sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'; exit 0; }
while [ $# -gt 0 ]; do
  case "$1" in
    --mode)        MODE="$2"; shift 2 ;;
    --no-restart)  RESTART=0; shift ;;
    --no-robot-reboot) ROBOT_REBOOT=0; shift ;;
    --bt-mac)      BT_MAC="$2"; shift 2 ;;
    --bt-cmd)      BT_CMD="$2"; shift 2 ;;
    --bt-stop)     BT_STOP=1; shift ;;
    -h|--help)     usage ;;
    *) echo "알 수 없는 옵션: $1 (--help 참고)"; exit 1 ;;
  esac
done
case "$MODE" in mapping|localization) ;; *) echo "--mode는 mapping 또는 localization"; exit 1 ;; esac
if [ "$BT_STOP" = 1 ] && [ -z "$BT_MAC" ]; then echo "--bt-stop은 --bt-mac <JETSON_MAC>과 같이 써야 합니다"; exit 1; fi
if [ "$BT_STOP" = 1 ] && [ "$MODE" != mapping ]; then echo "--bt-stop은 맵핑(explore) 중에만 씁니다. localization 모드에서는 빼세요"; exit 1; fi

# ---------- 출력 ----------
log()  { printf '\033[1;36m[start_all]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[start_all] %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m[start_all] %s\033[0m\n' "$*" >&2; exit 1; }

# ---------- 준비물 확인 ----------
command -v tmux >/dev/null || die "tmux가 없습니다: sudo apt install -y tmux"
tmux has-session -t "$SESSION" 2>/dev/null && \
  die "이미 실행 중입니다. 다시 보기: tmux attach -t $SESSION   /  끄기: ./scripts/stop_all.sh"

if docker ps >/dev/null 2>&1; then
  DOCKER="docker"
else
  DOCKER="sudo docker"
  warn "docker를 sudo로 씁니다. tmux 창마다 비밀번호를 물을 수 있어요."
  warn "한 번만 해두면 안 물어봅니다: sudo usermod -aG docker \$USER  (그 다음 로그아웃/재접속)"
  sudo -v || die "sudo 실패"
fi

$DOCKER container inspect "$CONTAINER" >/dev/null 2>&1 || die "컨테이너 $CONTAINER 가 없습니다"

# 컨테이너 안에서 ROS 명령 실행 (.bashrc 읽음)
cros() { $DOCKER exec "$CONTAINER" bash -ic "$1" 2>/dev/null; }

# 조건이 맞을 때까지 기다리기: wait_for "설명" 최대초 "컨테이너 안 명령"
wait_for() {
  local desc=$1 limit=$2 cmd=$3 start=$SECONDS
  log "기다리는 중: $desc (최대 ${limit}초)"
  until cros "$cmd" >/dev/null; do
    if (( SECONDS - start > limit )); then
      warn "시간 초과: $desc"
      return 1
    fi
    sleep 3
  done
  log "OK: $desc ($(( SECONDS - start ))초)"
}

# tmux 창 만들기
FIRST_WIN=1
new_win() {   # 이름
  if [ "$FIRST_WIN" = 1 ]; then
    tmux new-session -d -s "$SESSION" -n "$1" -x 200 -y 50
    FIRST_WIN=0
  else
    tmux new-window -t "$SESSION" -n "$1"
  fi
}
# 컨테이너 셸 창: ctr_win 이름 "명령" [run=1|type=0]
ctr_win() {
  local name=$1 cmd=$2 run=${3:-1}
  new_win "$name"
  tmux send-keys -t "$SESSION:$name" "$DOCKER exec -it $CONTAINER bash -i" Enter
  sleep 2
  [ -z "$cmd" ] && return
  if [ "$run" = 1 ]; then tmux send-keys -t "$SESSION:$name" "$cmd" Enter
  else                    tmux send-keys -t "$SESSION:$name" "$cmd"; fi
}
# Pi 호스트 셸 창: host_win 이름 "명령"
host_win() {
  new_win "$1"
  [ -n "$2" ] && tmux send-keys -t "$SESSION:$1" "$2" Enter
}

# =============================================================================
# 1. 컨테이너 / 로봇 / 카메라
# =============================================================================
if [ "$RESTART" = 1 ]; then
  log "컨테이너 재시작 (남아 있는 중계·노드 정리)"
  $DOCKER restart "$CONTAINER" >/dev/null || die "컨테이너 재시작 실패"
else
  $DOCKER start "$CONTAINER" >/dev/null || die "컨테이너 시작 실패"
fi

log "로봇 연결 확인 ($ROBOT_IP)"
ping -c 2 -W 2 "$ROBOT_IP" >/dev/null || die "로봇이 ping에 응답 없음. USB 선/로봇 전원 확인 (RUN.md 1-2)"

if command -v lsusb >/dev/null; then
  if ! lsusb | grep -qi "8086:0b07"; then
    die "D435가 안 보입니다. 카메라를 다시 꽂으세요 (RUN.md 1-3)"
  fi
  if ! lsusb -t | grep -B2 -i video | grep -q 5000M; then
    warn "D435가 USB 2로 연결됨. 돌아가긴 하지만, 파란 포트에 꽂거나 커넥터를 뒤집어 보세요"
  fi
fi

# 로봇 토픽: Pi나 SD카드를 바꾼 직후에는 ping은 되는데 토픽이 안 보이는 일이 흔하다.
# 그때는 로봇을 한 번 재부팅하면 풀리므로, 자동으로 한 번 재부팅하고 다시 기다린다.
ODOM_CHECK="ros2 topic list --no-daemon --spin-time 3 | grep -qx /robot_2/odom"
if ! wait_for "로봇 토픽 (/robot_2/odom)" 90 "$ODOM_CHECK"; then
  if [ "$ROBOT_REBOOT" = 1 ]; then
    warn "로봇이 토픽을 안 보냅니다. 로봇을 한 번 재부팅합니다 (로봇은 움직이지 않음, 1~2분)"
    curl -s -m 5 -X POST "http://$ROBOT_IP/api/reboot" >/dev/null || warn "재부팅 요청 실패 (계속 기다려 봅니다)"
    sleep 30   # 로봇이 내려갔다 다시 올라오기 시작할 때까지
    wait_for "로봇 재부팅 후 토픽 (/robot_2/odom)" 240 "$ODOM_CHECK" \
      || die "재부팅 후에도 로봇 토픽이 없습니다. 로봇 웹페이지 설정 확인 (Namespace /robot_2, rmw_fastrtps_cpp, Domain 0): docs/NEW_PI_SETUP.md '막힐 때'"
  else
    die "로봇 토픽이 안 올라옵니다. 로봇 재부팅: curl -X POST http://$ROBOT_IP/api/reboot  (1~2분 뒤 다시 실행)"
  fi
fi

# 지도 파일 확인 / 백업
if [ "$MODE" = mapping ]; then
  if $DOCKER exec "$CONTAINER" test -f /root/.ros/rtabmap.db; then
    mkdir -p "$HOME/maps_backup"
    BK="$HOME/maps_backup/rtabmap_$(date +%Y%m%d_%H%M%S).db"
    log "이전 지도 자동 백업 → $BK  (mapping 모드는 이전 지도를 지우고 시작하므로)"
    $DOCKER cp "$CONTAINER:/root/.ros/rtabmap.db" "$BK" || warn "백업 실패"
  fi
else
  $DOCKER exec "$CONTAINER" test -f /root/.ros/rtabmap.db || \
    die "localization 모드인데 /root/.ros/rtabmap.db 가 없습니다. 백업에서 되돌리기: RUN.md 6-3"
fi

# =============================================================================
# 2. A~D
# =============================================================================
ctr_win A_relay "ros2 run topic_tools relay /robot_2/tf /tf & ros2 run topic_tools relay /cmd_vel /robot_2/cmd_vel"
wait_for "중계 (odom -> base_link)" 30 \
  "timeout 6 ros2 run tf2_ros tf2_echo odom base_link 2>&1 | grep -q Translation" \
  || die "TF 중계가 안 됩니다. tmux attach -t $SESSION 후 A_relay 창 확인"

ctr_win B_camera "ros2 launch realsense2_camera rs_launch.py align_depth.enable:=true rgb_camera.color_profile:=424x240x15 depth_module.depth_profile:=424x240x15"
wait_for "카메라 토픽" 60 \
  "ros2 topic list --no-daemon --spin-time 3 | grep -qx /camera/camera/aligned_depth_to_color/image_raw" \
  || die "카메라 토픽이 안 나옵니다. B_camera 창 확인"

GRID_ARGS="--Reg/Force3DoF true --Grid/FromDepth true --Grid/RangeMax 3.0 --Grid/MaxObstacleHeight 0.5 --Grid/RayTracing true"
if [ "$MODE" = mapping ]; then
  RTAB_EXTRA="rtabmap_args:=\"--delete_db_on_start $GRID_ARGS\""
else
  RTAB_EXTRA="localization:=true rtabmap_args:=\"$GRID_ARGS\""
fi
ctr_win C_rtabmap "ros2 run tf2_ros static_transform_publisher --x $CAM_X --y 0 --z $CAM_Z --frame-id base_link --child-frame-id camera_link & sleep 2; ros2 launch rtabmap_launch rtabmap.launch.py rgb_topic:=/camera/camera/color/image_raw depth_topic:=/camera/camera/aligned_depth_to_color/image_raw camera_info_topic:=/camera/camera/color/camera_info frame_id:=base_link odom_frame_id:=odom visual_odometry:=false approx_sync:=true rtabmap_viz:=false $RTAB_EXTRA"
wait_for "RTAB-Map (/rtabmap/map)" 120 \
  "ros2 topic list --no-daemon --spin-time 3 | grep -qx /rtabmap/map" \
  || die "RTAB-Map이 안 켜집니다. C_rtabmap 창 확인"

ctr_win D_nav2 "ros2 launch nav2_bringup navigation_launch.py params_file:=/root/ws/config/nav2_params.yaml use_sim_time:=false"
wait_for "Nav2 active" 120 \
  "ros2 lifecycle get /bt_navigator 2>/dev/null | grep -q active" \
  || warn "Nav2가 아직 active가 아닙니다. D_nav2 창 확인 (계속 진행)"

# =============================================================================
# 3. E (명령만 입력해 둠, Enter는 사용자가)
# =============================================================================
UNDOCK='ros2 action send_goal /robot_2/undock irobot_create_msgs/action/Undock "{}"'
# 제자리 한 바퀴: 카메라는 앞만 보므로, 출발 전에 주변을 한 번 둘러봐야 지도가 생긴다.
# 안 하면 explore가 로봇 바로 옆(아직 안 본 곳)을 목표로 골라, Nav2가 "도착"과 재시도를 끝없이 반복하며 멈춰 있는다.
# 순서가 중요하다: explore는 켜진 뒤에 새로 오는 지도만 받고, RTAB-Map은 지도가 바뀔 때만 보낸다.
# 그래서 explore를 먼저 백그라운드로 켜 두고, 그다음 한 바퀴 돌아 지도가 갱신되게 한 뒤 fg로 앞으로 가져온다.
# (explore는 지도를 받기 전까지 목표를 안 보내므로 회전과 부딪히지 않고, fg 후에는 Ctrl+C로 끌 수 있다)
SPIN='ros2 action send_goal /robot_2/rotate_angle irobot_create_msgs/action/RotateAngle "{angle: 6.28, max_rotation_speed: 0.5}"'
EXPLORE='ros2 run explore_lite explore --ros-args --params-file /root/ws/config/explore_params.yaml'
if [ "$MODE" = mapping ]; then
  # undock은 이미 도크 밖이면 실패할 수 있으므로 ; 로 이어서, 실패해도 다음으로 넘어가게 한다
  ctr_win E_explore "$UNDOCK; $EXPLORE & sleep 5; $SPIN; fg" 0
else
  # 위치 인식 모드: undock 후 한 바퀴 돌아 지도에서 자기 위치를 찾게 하고, 다음 할 일을 화면에 안내한다
  GOTO_HINT='echo; echo "== 위치를 찾았으면 (C_rtabmap 창 확인) 목표 보내기. 예: (0,0)으로 =="; echo "ros2 action send_goal /navigate_to_pose nav2_msgs/action/NavigateToPose \"{pose: {header: {frame_id: map}, pose: {position: {x: 0.0, y: 0.0}, orientation: {w: 1.0}}}}\""; echo "도크에 올리기: ros2 action send_goal /robot_2/dock irobot_create_msgs/action/Dock \"{}\""'
  ctr_win E_explore "$UNDOCK; $SPIN; $GOTO_HINT" 0
fi

# =============================================================================
# 4. 블루투스 (선택)
# =============================================================================
BT_LOGGER_CTR=/root/ws/bt_pose_logger.py
if [ -n "$BT_MAC" ]; then
  # INSTALL.md 방식으로 만든 컨테이너는 scripts/가 /root/ws/scripts에 연결돼 있음
  if $DOCKER exec "$CONTAINER" test -f /root/ws/scripts/bt_pose_logger.py; then
    BT_LOGGER_CTR=/root/ws/scripts/bt_pose_logger.py
  elif ! $DOCKER exec "$CONTAINER" test -f /root/ws/bt_pose_logger.py; then
    if [ -f "$BT_LOGGER_HOST" ]; then
      log "bt_pose_logger.py를 컨테이너로 복사"
      $DOCKER cp "$BT_LOGGER_HOST" "$CONTAINER:/root/ws/bt_pose_logger.py"
    else
      warn "bt_pose_logger.py가 없습니다 ($BT_LOGGER_HOST). 블루투스 기록은 건너뜁니다."
      BT_MAC=""
    fi
  fi
fi
if [ -n "$BT_MAC" ]; then
  if [ "$BT_STOP" = 1 ]; then
    ctr_win F_btlog "python3 $BT_LOGGER_CTR --stop-at-best"
  else
    ctr_win F_btlog "python3 $BT_LOGGER_CTR"
  fi
  sleep 3
  if [ -n "$BT_CMD" ]; then
    host_win G_bttx "$BT_CMD"
  elif systemctl is-active --quiet bt-receiver 2>/dev/null; then
    # 수신은 systemd 서비스(pi/install.sh)가 이미 하고 있음. 여기서는 로그만 본다.
    host_win G_bttx "journalctl -u bt-receiver -f -n 5 || sudo journalctl -u bt-receiver -f -n 5"
  else
    warn "bt-receiver 서비스가 안 돌고 있습니다. 파일을 받으려면: cd ~/BT-weather-transfer && ./setup.sh --bt-allow <JETSON_MAC>"
    [ "$BT_STOP" = 1 ] && warn "--bt-stop: 수신 서비스가 없으면 최고점에서 전송을 기다리다 시간 초과(120초) 후 탐색을 재개합니다."
    host_win G_bttx "echo 'bt-receiver 서비스가 없습니다: cd ~/BT-weather-transfer && ./setup.sh --bt-allow <JETSON_MAC>'"
  fi
  [ -f "$BT_MONITOR" ] || warn "$BT_MONITOR 가 없습니다. H_btmon 창에서 경로를 고쳐 실행하세요."
  host_win H_btmon "sudo python3 $BT_MONITOR --mac $BT_MAC"
fi

ctr_win check ""

# =============================================================================
# 5. 안내 + 붙기
# =============================================================================
tmux select-window -t "$SESSION:E_explore"
cat << EOF

$(printf '\033[1;32m')준비 완료 ($MODE 모드)$(printf '\033[0m')
  - 지금 화면: E_explore 창. 명령이 입력돼 있습니다. 로봇 주변을 확인하고 Enter를 누르면 출발합니다.
  - 창 이동:   Ctrl+b 누른 뒤 숫자(0~8) 또는 n(다음)/p(이전)/w(목록)
  - 잠깐 나가기: Ctrl+b 누른 뒤 d   (모두 계속 돌아감. 다시 보기: tmux attach -t $SESSION)
  - 끄기:      ./scripts/stop_all.sh    (지도 저장까지: ./scripts/stop_all.sh --save 이름)
$( [ -n "$BT_MAC" ] && echo "  - H_btmon 창에서 sudo 비밀번호를 입력해야 블루투스 모니터가 시작됩니다." )
$( [ "$BT_STOP" = 1 ] && echo "  - --bt-stop: 신호가 가장 센 지점에서 멈추면 F_btlog 창(Ctrl+b 5)에 좌표가 크게 표시됩니다." )

EOF
sleep 2
if [ -n "${TMUX:-}" ]; then
  tmux switch-client -t "$SESSION"
else
  tmux attach -t "$SESSION"
fi
