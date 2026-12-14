#!/usr/bin/env bash
# =============================================================================
# stop_all.sh  —  start_all.sh로 켠 것을 순서대로 끄기
#
# 실행 위치: Pi 호스트 (evl@evl:~$)
#
#   ./scripts/stop_all.sh               # 그냥 끄기
#   ./scripts/stop_all.sh --save room1  # 끄기 전에 2D 지도 + 3D DB(+ 블루투스 기록) 저장 → ~/maps/room1/
#   ./scripts/stop_all.sh --no-restart  # 마지막에 컨테이너 재시작 생략
#
# tmux 창을 닫아도 컨테이너 안 프로세스는 남을 수 있어서(그래서 /relay가 여러 개 생겼음),
# 각 창에 Ctrl+C를 보내 정상 종료시킨 뒤 마지막에 컨테이너를 재시작해 깨끗하게 정리한다.
# =============================================================================

set -u
SESSION=robot2
CONTAINER=create3-slam
SAVE=""
RESTART=1

while [ $# -gt 0 ]; do
  case "$1" in
    --save)       SAVE="$2"; shift 2 ;;
    --no-restart) RESTART=0; shift ;;
    -h|--help)    sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "알 수 없는 옵션: $1"; exit 1 ;;
  esac
done

log()  { printf '\033[1;36m[stop_all]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[stop_all] %s\033[0m\n' "$*"; }

if docker ps >/dev/null 2>&1; then DOCKER="docker"; else DOCKER="sudo docker"; fi

# ---------- 1. 저장 (RTAB-Map이 켜져 있을 때만 가능) ----------
if [ -n "$SAVE" ]; then
  OUT="$HOME/maps/$SAVE"
  mkdir -p "$OUT"
  log "2D 지도 저장 중..."
  # ROS 2 로그는 stderr로 나오므로 2>&1 로 합쳐서 본다 (2>/dev/null 이면 "Map saved"를 못 봐서 성공해도 실패로 나왔음).
  # 판정은 로그 문구 대신 실제 파일이 생겼는지로 한다.
  $DOCKER exec "$CONTAINER" bash -ic "mkdir -p /root/ws/maps && rm -f /root/ws/maps/$SAVE.pgm /root/ws/maps/$SAVE.yaml && ros2 run nav2_map_server map_saver_cli -f /root/ws/maps/$SAVE --ros-args -r map:=/rtabmap/map -p save_map_timeout:=10.0" >/tmp/stop_all_mapsaver.log 2>&1
  if $DOCKER exec "$CONTAINER" test -s "/root/ws/maps/$SAVE.pgm"; then
    $DOCKER cp "$CONTAINER:/root/ws/maps/$SAVE.pgm"  "$OUT/" && \
    $DOCKER cp "$CONTAINER:/root/ws/maps/$SAVE.yaml" "$OUT/" && log "2D 지도 → $OUT/"
  else
    warn "2D 지도 저장 실패 (RTAB-Map이 꺼져 있거나 /rtabmap/map이 없음). 로그: /tmp/stop_all_mapsaver.log"
    warn "3D 지도(rtabmap_$SAVE.db)는 아래에서 따로 저장되며, 거기서 2D 지도를 다시 뽑을 수 있습니다."
  fi
fi

# ---------- 2. 창마다 Ctrl+C (뒤에서부터) ----------
if tmux has-session -t "$SESSION" 2>/dev/null; then
  for w in H_btmon G_bttx F_btlog E_explore D_nav2 C_rtabmap B_camera A_relay; do
    if tmux list-windows -t "$SESSION" -F '#W' | grep -qx "$w"; then
      log "종료: $w"
      tmux send-keys -t "$SESSION:$w" C-c
      sleep 2
    fi
  done
  sleep 3   # RTAB-Map이 DB를 마무리할 시간
  tmux kill-session -t "$SESSION"
else
  warn "tmux 세션 $SESSION 이 없습니다 (이미 꺼짐)"
fi

# ---------- 3. 3D DB / 블루투스 기록 꺼내기 ----------
if [ -n "$SAVE" ]; then
  $DOCKER cp "$CONTAINER:/root/.ros/rtabmap.db" "$OUT/rtabmap_$SAVE.db" 2>/dev/null \
    && log "3D 지도 → $OUT/rtabmap_$SAVE.db" || warn "rtabmap.db 복사 실패"
  $DOCKER cp "$CONTAINER:/root/ws/bt_logs" "$OUT/" 2>/dev/null && log "블루투스 기록 → $OUT/bt_logs/"
  [ "$DOCKER" = "sudo docker" ] && sudo chown -R "$USER" "$OUT"
fi

# ---------- 4. 컨테이너 재시작 (남은 노드 정리) ----------
if [ "$RESTART" = 1 ]; then
  log "컨테이너 재시작 (남은 중계·노드 정리)"
  $DOCKER restart "$CONTAINER" >/dev/null
fi
log "끝"
