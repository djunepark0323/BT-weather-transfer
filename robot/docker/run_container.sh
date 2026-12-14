#!/usr/bin/env bash
# =============================================================================
# run_container.sh  —  create3-slam 이미지로 컨테이너를 만든다 (처음 한 번만)
#
# 실행 위치: Pi 호스트, repo 안 어디서든
#   ./docker/run_container.sh
#
# 그 다음부터는 컨테이너를 다시 만들 필요 없이 scripts/start_all.sh 만 쓴다.
#
# 연결되는 폴더 (컨테이너를 지워도 남음):
#   repo/config   → /root/ws/config    (nav2_params.yaml, explore_params.yaml)
#   repo/scripts  → /root/ws/scripts   (go_to_avoid.py, bt_pose_logger.py 등)
#   ~/robot2_data/ros     → /root/.ros       (rtabmap.db = 3D 지도)
#   ~/robot2_data/maps    → /root/ws/maps    (2D 지도 .pgm/.yaml)
#   ~/robot2_data/bt_logs → /root/ws/bt_logs (블루투스 좌표 기록)
# =============================================================================
set -eu

NAME=create3-slam
IMAGE=create3-slam:latest
REPO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
DATA="$HOME/robot2_data"

if docker ps >/dev/null 2>&1; then D=docker; else D="sudo docker"; fi

if $D container inspect "$NAME" >/dev/null 2>&1; then
  echo "이미 '$NAME' 컨테이너가 있습니다."
  echo "  기존 것을 남겨두려면:  $D rename $NAME ${NAME}-old"
  echo "  지우고 새로 만들려면:  $D rm -f $NAME   (컨테이너 안에만 있던 파일은 사라짐)"
  exit 1
fi

$D image inspect "$IMAGE" >/dev/null 2>&1 || {
  echo "이미지 $IMAGE 가 없습니다. 먼저 빌드: $D build -t $IMAGE -f docker/Dockerfile ."
  exit 1
}

mkdir -p "$DATA/ros" "$DATA/maps" "$DATA/bt_logs"

# --net=host          : Create 3(usb0)와 같은 네트워크를 그대로 써야 /robot_2/... 토픽이 보임
# --privileged -v /dev: USB로 꽂은 D435를 컨테이너가 쓸 수 있게
# --restart unless-stopped : Pi가 재부팅돼도 컨테이너 자동 시작
# -dit                : 뒤에서 bash를 계속 켜 둠 (docker exec로 들어감)
$D run -dit --name "$NAME" \
  --restart unless-stopped \
  --net=host --privileged -v /dev:/dev \
  -v "$REPO/config:/root/ws/config" \
  -v "$REPO/scripts:/root/ws/scripts" \
  -v "$DATA/ros:/root/.ros" \
  -v "$DATA/maps:/root/ws/maps" \
  -v "$DATA/bt_logs:/root/ws/bt_logs" \
  "$IMAGE"

echo
echo "완료. 들어가기: $D exec -it $NAME bash -i"
echo "확인:   ros2 pkg list | grep -E 'explore_lite|rtabmap_slam|nav2_bringup|realsense2_camera'"
