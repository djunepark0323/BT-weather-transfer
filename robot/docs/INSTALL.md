# 설치: 처음부터 세팅하기

새 Pi나 새 노트북에서 처음부터 똑같이 만들 때 이 순서대로 한다.
**이미 돌아가는 Pi는 건너뛰고 [RUN.md](RUN.md)로 바로 가면 된다.**

전체 구성:

```
[노트북: Windows + WSL2 (Ubuntu 24.04, ROS 2 Jazzy)]   지도 보기 · git
        │  같은 Wi-Fi (Pi = 192.168.1.156)
[Raspberry Pi 5: Ubuntu 24.04 호스트]                   docker · tmux · 블루투스
   ├─ Docker 컨테이너 create3-slam (Ubuntu 22.04 + ROS 2 Humble)
   │     RTAB-Map · Nav2 · explore_lite · RealSense
   ├─ USB 3 ── RealSense D435
   └─ USB-C (usb0, 192.168.186.3) ── iRobot Create 3 (192.168.186.2, /robot_2)
```

왜 Docker인가: Create 3는 ROS 2 Humble(Ubuntu 22.04용)과 맞춰야 하는데 Pi 5 호스트는 Ubuntu 24.04라서, Humble이 들어 있는 22.04 환경을 컨테이너로 띄운다.

---

## 1. Create 3 설정 (로봇 웹페이지)

Pi와 USB로 연결한 뒤 브라우저에서 `http://192.168.186.2` (안 되면 `:8080`).

- 펌웨어: **Humble** 버전
- Application → Configuration
  - ROS 2 Namespace: **`/robot_2`**
  - RMW_IMPLEMENTATION: **`rmw_fastrtps_cpp`**
  - ROS_DOMAIN_ID: `0`
- 저장 후 로봇 재시작

---

## 2. Pi 5 호스트 (Ubuntu 24.04)

### 2-1. 기본 도구

```bash
sudo apt update
sudo apt install -y git tmux docker.io bluez usbutils iputils-ping
sudo usermod -aG docker $USER      # docker를 sudo 없이
# 로그아웃 후 다시 접속 (그룹 적용)
docker ps                          # 에러 없이 빈 목록이 나오면 OK
```

블루투스 신호 세기 도구 확인 (7장 블루투스 기록을 쓸 때만):
```bash
which hcitool btmgmt
```
둘 중 하나만 있어도 된다. 둘 다 없으면 Ubuntu 버전에 따라 `bluez` 또는 `bluez-deprecated` 패키지에 들어 있다.

### 2-2. Create 3 USB 네트워크 (usb0) — 이미 `ping 192.168.186.2`가 되면 건너뜀

Pi의 USB-C 포트를 "USB 랜카드" 모드로 바꿔 로봇과 네트워크로 연결한다.
iRobot Create 3 공식 문서의 Raspberry Pi 설정과 같은 내용이다. **파일을 고치기 전에 백업한다.**

1. `/boot/firmware/config.txt` 맨 아래에 추가:
   ```
   dtoverlay=dwc2,dr_mode=peripheral
   ```
2. `/boot/firmware/cmdline.txt` 한 줄 안, `rootwait` 바로 뒤에 추가 (줄바꿈 하지 말 것):
   ```
   modules-load=dwc2,g_ether
   ```
3. `/etc/netplan/` 에 usb0 고정 주소 설정 (예: `/etc/netplan/60-usb0.yaml`):
   ```yaml
   network:
     version: 2
     ethernets:
       usb0:
         dhcp4: false
         addresses: [192.168.186.3/24]
         optional: true
   ```
   ```bash
   sudo chmod 600 /etc/netplan/60-usb0.yaml
   sudo netplan apply
   sudo reboot
   ```
4. 확인:
   ```bash
   ip addr show usb0          # 192.168.186.3 이 보여야 함
   ping -c 3 192.168.186.2    # 로봇 응답
   ```

### 2-3. D435

Pi 5의 **파란색 USB 3 포트**에 데이터 선으로 꽂는다.
```bash
lsusb -t | grep -B2 -i video     # 5000M 이면 USB 3 OK, 480M 이면 다른 포트/커넥터 뒤집기
```

### 2-4. repo 받기

```bash
cd ~
git clone https://github.com/djunepark0323/BT-weather-transfer.git
ln -s ~/BT-weather-transfer/robot ~/robot2    # 아래 문서의 ~/robot2 = repo 안의 robot/ 폴더
cd ~/robot2
chmod +x scripts/*.sh docker/*.sh
```

---

## 3. Docker 이미지와 컨테이너

### 3-1. 이미지 빌드 (한 번, 20~40분)

```bash
cd ~/robot2
docker build -t create3-slam:latest -f docker/Dockerfile .
```

[`docker/Dockerfile`](../docker/Dockerfile)이 설치하는 것:

| 패키지 | 역할 |
|---|---|
| `ros-humble-rtabmap-ros` | 지도 그리기 (SLAM) |
| `ros-humble-navigation2`, `nav2-bringup` | 길 찾기·운전 |
| `ros-humble-realsense2-camera` | D435 드라이버 |
| `ros-humble-topic-tools` | `/robot_2/tf` → `/tf` 중계 |
| `ros-humble-irobot-create-msgs` | Create 3 메시지 (undock/dock 등) |
| `ros-humble-tf2-tools` | TF 확인 (`tf2_echo`) |
| `ros-humble-foxglove-bridge` | 노트북 브라우저로 실시간 보기 (선택) |
| `explore_lite` (소스 빌드) | 갈 곳(frontier) 자동 선택 |

직접 설치하다 막혔던 부분은 Dockerfile에 이미 반영돼 있다:
- `rosdep has not been initialized` → `rosdep init` 포함
- `Failed to find ... explore_lite_msgs` → `colcon build --packages-up-to explore_lite`
- ROS 환경이 안 잡힘 → `.bashrc`에 source 추가

### 3-2. 컨테이너 만들기 (한 번)

```bash
./docker/run_container.sh
```

- 이미 `create3-slam` 컨테이너가 있으면 멈추고 안내한다. 기존 것을 남기려면 `docker rename create3-slam create3-slam-old`.
- repo의 `config/`, `scripts/`가 컨테이너 안 `/root/ws/config`, `/root/ws/scripts`에 **연결**된다. Pi에서 설정 파일을 고치면 컨테이너에 바로 반영된다 (nano로 긴 파일 붙여넣다 잘리는 문제 없음).
- 지도(`rtabmap.db`), 2D 지도, 블루투스 기록은 `~/robot2_data/`에 저장된다. 컨테이너를 지워도 남는다.
- `--restart unless-stopped`라 Pi를 재부팅해도 컨테이너가 자동으로 켜진다.

확인:
```bash
docker exec -it create3-slam bash -i
ros2 pkg list | grep -E 'explore_lite|rtabmap_slam|nav2_bringup|realsense2_camera'   # 4개 다 나와야 함
ros2 topic list --no-daemon --spin-time 5 | grep robot_2/odom                         # 로봇 연결 확인
exit
```

### (참고) 기존 컨테이너를 그대로 쓰는 경우

지금 Pi의 `create3-slam`은 손으로 패키지를 깔아 만든 것이고, 이미 다 들어 있어서 그대로 써도 된다. 차이점:
- 설정 파일이 컨테이너 안 `/root/ws/config`에 복사본으로 있다 (repo와 연결 안 됨). repo에서 고친 걸 반영하려면:
  ```bash
  docker cp ~/robot2/config/. create3-slam:/root/ws/config/
  ```
- 지도는 컨테이너 안 `/root/.ros/rtabmap.db`에 있다. 컨테이너를 **지우면 같이 사라진다** (껐다 켜는 건 괜찮음).

---

## 4. 노트북 WSL2 (지도 보기, git)

```bash
# ROS 2 Jazzy가 이미 있으면
sudo apt update
sudo apt install -y ros-jazzy-rtabmap git
```
ROS 없이 뷰어만 필요하면 `sudo apt install -y rtabmap`.

보는 법은 [RUN.md 5장](RUN.md#5-노트북wsl2에서-지도-보기).

---

## 5. 설치 체크리스트

| 확인 | 명령 (위치) | 정상 |
|---|---|---|
| 로봇 연결 | `ping -c 3 192.168.186.2` (Pi) | 응답 |
| 카메라 | `lsusb -t \| grep -B2 -i video` (Pi) | `5000M` |
| docker 권한 | `docker ps` (Pi) | sudo 없이 됨 |
| 이미지 | `docker images \| grep create3-slam` (Pi) | 있음 |
| 패키지 | `ros2 pkg list \| grep explore_lite` (컨테이너) | 나옴 |
| 로봇 토픽 | `ros2 topic list --no-daemon --spin-time 5 \| grep robot_2` (컨테이너) | odom, tf 등 20여 개 |

다 되면 [RUN.md](RUN.md)의 `./scripts/start_all.sh`로 시작한다.
