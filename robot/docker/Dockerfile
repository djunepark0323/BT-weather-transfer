# =============================================================================
# create3-slam 이미지: Ubuntu 22.04 + ROS 2 Humble + RTAB-Map + Nav2 + RealSense + explore_lite
#
# Pi 5 호스트는 Ubuntu 24.04라서 Create 3가 쓰는 Humble을 바로 못 깔기 때문에 Docker로 돌린다.
#
# 빌드 (Pi에서, repo 최상위 폴더에서):
#   docker build -t create3-slam:latest -f docker/Dockerfile .
# Pi 5에서 20~40분 걸린다.
#
# 설치 중 겪었던 에러를 미리 막아 둔 부분:
#   - rosdep 초기화 안 됨           → rosdep init (이미 돼 있으면 넘어감)
#   - explore_lite_msgs 못 찾음     → --packages-up-to explore_lite (msgs까지 같이 빌드)
#   - docker exec에서 ROS 환경 없음 → .bashrc에 source 추가 (exec 때는 bash -i로 들어갈 것)
# =============================================================================
FROM ros:humble-ros-base

ENV DEBIAN_FRONTEND=noninteractive \
    RMW_IMPLEMENTATION=rmw_fastrtps_cpp

# --- apt로 받는 것들 ---
RUN apt-get update && apt-get install -y --no-install-recommends \
      ros-humble-rtabmap-ros \
      ros-humble-navigation2 \
      ros-humble-nav2-bringup \
      ros-humble-realsense2-camera \
      ros-humble-topic-tools \
      ros-humble-irobot-create-msgs \
      ros-humble-rmw-fastrtps-cpp \
      ros-humble-tf2-tools \
      ros-humble-foxglove-bridge \
      python3-colcon-common-extensions \
      python3-rosdep \
      git nano usbutils iputils-ping \
    && rm -rf /var/lib/apt/lists/*

# --- explore_lite: apt에 없어서 소스로 빌드 ---
WORKDIR /root/ws
RUN git clone --depth 1 https://github.com/robo-friends/m-explore-ros2.git src/m-explore-ros2 \
 && (rosdep init 2>/dev/null || true) \
 && rosdep update \
 && apt-get update \
 && rosdep install --from-paths src --ignore-src -y \
 && . /opt/ros/humble/setup.sh \
 && colcon build --packages-up-to explore_lite \
 && rm -rf build log /var/lib/apt/lists/*

# --- 셸 들어올 때마다 ROS 환경 자동 적용 ---
RUN { echo 'source /opt/ros/humble/setup.bash'; \
      echo 'source /root/ws/install/setup.bash'; \
      echo 'export RMW_IMPLEMENTATION=rmw_fastrtps_cpp'; } >> /root/.bashrc \
 && mkdir -p /root/ws/config /root/ws/scripts /root/ws/maps /root/ws/bt_logs /root/.ros

CMD ["bash"]
