# robot_2 자동 탐색 맵핑: 실행부터 지도 보기까지

- 로봇: iRobot Create 3 (`/robot_2` 네임스페이스)
- Pi 5 (호스트 Ubuntu 24.04, IP `192.168.1.156`) 안의 Docker 컨테이너 `create3-slam` (Ubuntu 22.04 + ROS 2 Humble)
- 카메라: RealSense D435 (로봇 중심에서 앞 15cm, 높이 20cm)
- 노트북: Windows + WSL2 (Ubuntu 24.04, ROS 2 Jazzy)

처음 세팅(Create 3 설정, Pi, Docker 이미지 빌드, WSL2)은 [INSTALL.md](INSTALL.md). 이 문서는 설치가 끝난 뒤 실행하는 방법이다.
명령의 `scripts/...`, `config/...`는 repo 폴더(`~/robot2`) 기준이다.

전체 흐름:
**중계 → 카메라 → RTAB-Map(지도 그리기) → Nav2(운전) → explore(갈 곳 정하기) → 맵 저장 → 노트북에서 보기**

---

## 0. 먼저 알아둘 것

### 프롬프트로 지금 어디 있는지 구분

| 프롬프트 | 위치 | 여기서 치는 것 |
|---|---|---|
| `evl@evl:~$` | Pi (호스트) | `docker`, `lsusb`, `ping`, `hostname -I` |
| `root@evl:~/ws#` | 컨테이너 안 | `ros2 ...` |
| `june@DESKTOP-...:~$` | 노트북 WSL2 | `scp`, `rtabmap-databaseViewer` |

### 컨테이너 들어가기

```bash
sudo docker exec -it create3-slam bash -i
```

- `-i`를 꼭 붙인다 (`.bashrc`가 읽혀야 ROS 환경이 잡힘).
- 이 줄까지만 치고 `root@evl:~/ws#`로 바뀐 걸 확인한 다음 나머지 명령을 친다. 여러 줄을 한꺼번에 붙여넣으면 뒷줄은 컨테이너 밖에서 실행된다.
- 이미 컨테이너 안에서 또 `docker exec`를 치면 `docker: command not found`가 나온다. 무시하면 된다.

### 설정 파일 (컨테이너 안, 이미 만들어 둠)

- `~/ws/config/nav2_params.yaml` (약 169줄)
- `~/ws/config/explore_params.yaml`

확인:
```bash
wc -l ~/ws/config/nav2_params.yaml
grep -n "rtabmap/map" ~/ws/config/*.yaml     # 4줄 나와야 정상
```

---

## 1. 시작 전 준비 (Pi에서, `evl@evl:~$`)

### 1-1. 컨테이너 깨끗하게 다시 켜기

이전에 켰던 중계·노드가 뒤에서 남아 있으면 중복돼서 Create 3 연결이 불안정해진다.
매번 처음 시작할 때는 재시작한다.

```bash
sudo docker restart create3-slam
```

(꺼져 있으면 `sudo docker start create3-slam`)

### 1-2. 로봇 연결 확인

```bash
ping -c 3 192.168.186.2
```

응답이 오면 USB 연결 OK. 로봇이 이상하면 명령으로 재부팅:
```bash
curl -X POST http://192.168.186.2/api/reboot
```
재부팅 후 1~2분 기다린다. 링 라이트가 흰색으로 멈추면 준비 완료.

### 1-3. 카메라 연결 확인

```bash
lsusb -t | grep -B2 -i video
```

- 아무것도 안 나오면: 카메라를 다시 꽂는다.
- `480M`이면 USB 2: 다른 파란 포트에 꽂거나 USB-C 커넥터를 뒤집어 꽂는다.
- `5000M`이면 USB 3: OK.

---

## 2. 실행

### 2-0. 한 번에 켜기: `start_all.sh` (추천)

SSH 창을 여러 개 열 필요 없이, Pi에서 스크립트 하나로 A~D(+블루투스)를 tmux 창 하나 안에 순서대로 켠다.
각 단계가 준비됐는지(로봇 토픽, TF, 카메라, `/rtabmap/map`, Nav2 active) 확인하고 다음으로 넘어가며, 실패하면 어디서 막혔는지 알려주고 멈춘다.
아래 터미널 A~E 설명은 스크립트가 안에서 하는 일과 같다. 문제가 생기면 해당 창을 보고 이 설명대로 확인한다.

**처음 한 번**: tmux 설치와 docker 그룹 추가 ([INSTALL.md 2-1](INSTALL.md#2-1-기본-도구)). 안 하면 창마다 sudo 비밀번호를 묻는다.

**켜기**
```bash
./scripts/start_all.sh                          # 새 지도 만들기
./scripts/start_all.sh --mode localization      # 예전 지도로 위치 인식 (6장)
./scripts/start_all.sh --bt-mac AA:BB:CC:DD:EE:FF --bt-cmd "python3 ~/기존_블루투스_스크립트.py"   # 블루투스 좌표 기록까지 (7장)
```

- 시작할 때 컨테이너를 자동으로 재시작한다 (중복 노드 정리, 1-1).
- mapping 모드는 이전 `rtabmap.db`를 `~/maps_backup/rtabmap_<시각>.db`로 **자동 백업**한 다음 새로 시작한다.
- 다 켜지면 **E_explore 창**이 보인다. undock + explore 명령이 입력만 돼 있다. 로봇 주변을 확인하고 **Enter를 직접 눌러야** 출발한다.

**tmux 창 구성과 조작**

| 번호 | 창 | 내용 |
|---|---|---|
| 0 | A_relay | 중계 |
| 1 | B_camera | D435 |
| 2 | C_rtabmap | 카메라 위치 TF + RTAB-Map |
| 3 | D_nav2 | Nav2 |
| 4 | E_explore | undock + 제자리 한 바퀴 + explore (Enter 대기) |
| 5~7 | F_btlog / G_bttx / H_btmon | 블루투스 (옵션 줬을 때만). H에서 sudo 비밀번호 입력 |
| 마지막 | check | 빈 컨테이너 셸 (확인 명령용) |

- 창 이동: `Ctrl+b` 누르고 숫자, 또는 `n`(다음) / `p`(이전) / `w`(목록에서 고르기)
- 잠깐 나가기 (전부 계속 돌아감): `Ctrl+b` 누르고 `d` → 다시 보기: `tmux attach -t robot2`
- SSH가 끊겨도 tmux 안의 프로그램은 계속 돈다. 다시 접속해서 `tmux attach -t robot2`.
- 창 안에서 스크롤: `Ctrl+b` 누르고 `[` → 방향키 / PageUp, 끝내려면 `q`

**끄기**
```bash
./scripts/stop_all.sh                 # 각 창에 Ctrl+C → tmux 종료 → 컨테이너 재시작
./scripts/stop_all.sh --save room1    # 끄기 전에 저장: ~/maps/room1/ 에 room1.pgm, room1.yaml, rtabmap_room1.db, bt_logs/
```
그냥 tmux 창을 닫으면 컨테이너 안 프로세스가 남아서 `/relay`가 여러 개 생기니, 꼭 `stop_all.sh`로 끈다.

### 2-1. 하나씩 켜기 (수동, 터미널 5개)

각 터미널: 새 창 → Pi 접속 → `sudo docker exec -it create3-slam bash -i` → 아래 명령.
하나 켜고 정상인지 확인한 다음 다음 터미널로 넘어간다.

### 터미널 A: 중계 (전용, 절대 끄지 않기)

Create 3는 `/robot_2/tf`로 TF를 보내고 `/robot_2/cmd_vel`로 명령을 받는다.
다른 노드들은 `/tf`, `/cmd_vel`을 쓰므로 이어준다.

```bash
ros2 run topic_tools relay /robot_2/tf /tf &
ros2 run topic_tools relay /cmd_vel /robot_2/cmd_vel
```

출력 없이 멈춰 있으면 정상. 이 터미널에서는 Ctrl+C도 `exit`도 하지 않는다.

먼저 로봇 토픽이 다 올라왔는지 다른 터미널에서 확인:
```bash
ros2 topic list --no-daemon --spin-time 5 | grep robot_2
```
`/robot_2/odom`, `/robot_2/tf`가 없고 `transition_event`만 보이면 로봇이 아직 켜지는 중이다. 1분 기다렸다가 다시 본다.

중계 확인:
```bash
ros2 run tf2_ros tf2_echo odom base_link
```
`Translation:` 숫자가 1초마다 나오면 OK (Ctrl+C로 끄기).

### 터미널 B: 카메라

```bash
ros2 launch realsense2_camera rs_launch.py \
  align_depth.enable:=true \
  rgb_camera.color_profile:=424x240x15 \
  depth_module.depth_profile:=424x240x15
```

`No RealSense devices were found!`가 반복되면 1-3으로 돌아가 카메라를 다시 꽂는다.

토픽 이름은 `/camera/camera/...` (RealSense ROS v4.58).

### 터미널 C: 카메라 위치 + RTAB-Map

```bash
ros2 run tf2_ros static_transform_publisher \
  --x 0.15 --y 0 --z 0.20 \
  --frame-id base_link --child-frame-id camera_link &
```

```bash
ros2 launch rtabmap_launch rtabmap.launch.py \
  rgb_topic:=/camera/camera/color/image_raw \
  depth_topic:=/camera/camera/aligned_depth_to_color/image_raw \
  camera_info_topic:=/camera/camera/color/camera_info \
  frame_id:=base_link \
  odom_frame_id:=odom \
  visual_odometry:=false \
  approx_sync:=true \
  rtabmap_viz:=false \
  rtabmap_args:="--delete_db_on_start --Reg/Force3DoF true --Grid/FromDepth true --Grid/RangeMax 3.0 --Grid/MaxObstacleHeight 0.5 --Grid/RayTracing true"
```

- 지도 토픽은 `/map`이 아니라 **`/rtabmap/map`**.
- `--delete_db_on_start`: 켤 때마다 이전 맵(`~/.ros/rtabmap.db`)을 지우고 새로 시작. **켠 위치가 새 (0, 0)이 된다.** 이전 맵을 남기려면 먼저 6-3의 방법으로 백업해 둔다. 예전 지도를 그대로 쓰려면 이 명령 대신 6장의 위치 인식 모드로 켠다.

확인:
```bash
ros2 topic echo /rtabmap/map --once --field info
```
`resolution: 0.05`, `width`, `height`가 나오면 OK.

### 터미널 D: Nav2

```bash
ros2 launch nav2_bringup navigation_launch.py \
  params_file:=$HOME/ws/config/nav2_params.yaml \
  use_sim_time:=false
```

`Managed nodes are active`가 나오면 OK (10~30초).

### 터미널 E: undock → explore

```bash
ros2 action send_goal /robot_2/undock irobot_create_msgs/action/Undock "{}"
```
`Goal finished with status: SUCCEEDED` 확인 후:

```bash
ros2 run explore_lite explore --ros-args \
  --params-file $HOME/ws/config/explore_params.yaml
```

- `Waiting for costmap to become available`에서 멈춰 있으면: RTAB-Map은 로봇이 움직여야 지도를 새로 보낸다. **로봇을 손으로 20~30cm 밀거나 살짝 돌려준다.**
- `Connected to move_base nav2 server` 다음부터 로봇이 혼자 움직인다.
- `All frontiers traversed/tried out, stopping.` → 탐색 끝.
- 멈추려면 터미널 E에서 Ctrl+C. 급하면 로봇 버튼을 누르거나 들어 올린다.

탐색이 끝나면 자동으로 출발점에 돌아오게 하려면 (한 번만):
```bash
sed -i 's#return_to_init: false#return_to_init: true#' ~/ws/config/explore_params.yaml
```

---

## 3. 출발점 (0, 0)으로 돌아오기 + 도킹

A~D가 켜져 있는 상태에서 (컨테이너 안):

```bash
ros2 action send_goal /navigate_to_pose nav2_msgs/action/NavigateToPose \
  "{pose: {header: {frame_id: map}, pose: {position: {x: 0.0, y: 0.0}, orientation: {w: 1.0}}}}"
```

도착 후 도크에 올리기 (도크가 로봇 앞 1m 안에 보여야 함):
```bash
ros2 action send_goal /robot_2/dock irobot_create_msgs/action/Dock "{}"
```

A~D를 이미 껐다면: 좌표 자체는 `rtabmap.db`에 남아 있다. 6장의 위치 인식 모드로 다시 켜면 예전 (0, 0) 기준으로 돌아갈 수 있다. 그냥 새로 맵핑할 거면 로봇을 손으로 도크 앞에 옮긴다.

---

## 4. 맵 저장하고 꺼내기

**RTAB-Map(터미널 C)을 끄기 전에** 저장한다.

### 4-1. 2D 지도 저장 (컨테이너 안)

```bash
mkdir -p ~/ws/maps
ros2 run nav2_map_server map_saver_cli -f ~/ws/maps/my_map --ros-args -r map:=/rtabmap/map
```
→ `my_map.pgm` (그림), `my_map.yaml` (해상도·원점 정보)

3D 맵은 `~/.ros/rtabmap.db`에 자동 저장되어 있다.

### 4-2. 컨테이너 → Pi로 꺼내기 (Pi에서, `evl@evl:~$`)

INSTALL.md 방식으로 만든 컨테이너는 이미 Pi의 `~/robot2_data/`(`ros/rtabmap.db`, `maps/`, `bt_logs/`)에 저장되므로 꺼낼 필요가 없다. 아래는 기존 컨테이너용이다. `./scripts/stop_all.sh --save 이름`을 쓰면 어느 쪽이든 `~/maps/이름/`에 모아준다.

```bash
sudo docker cp create3-slam:/root/ws/maps ~/maps
sudo docker cp create3-slam:/root/.ros/rtabmap.db ~/rtabmap.db
```

---

## 5. 노트북(WSL2)에서 지도 보기

### 5-1. Pi → WSL2로 가져오기 (WSL2 터미널)

Pi 주소는 **`192.168.1.156`** (노트북과 같은 네트워크 주소).
`hostname -I`에 나오는 `192.168.186.3`은 로봇용, `172.17.0.1`은 Docker용이라 쓰지 않는다.

```bash
scp evl@192.168.1.156:~/rtabmap.db ~/
scp -r evl@192.168.1.156:~/maps ~/
```
명령은 한 줄씩 따로 친다. 비밀번호는 Pi(evl) 비밀번호.

### 5-2. 3D 맵 열기 (rtabmap-databaseViewer)

WSL2에는 ROS 2 **Jazzy**가 있다 (Humble 아님).

```bash
source /opt/ros/jazzy/setup.bash
QT_QPA_PLATFORM=xcb rtabmap-databaseViewer ~/rtabmap.db
```

- `command not found`면: `sudo apt update && sudo apt install -y ros-jazzy-rtabmap`
- `QT_QPA_PLATFORM=xcb`: WSL2 화면에서 창 붙이기·드래그가 잘 되게 X11 방식으로 연다.

보는 법:
- **View → Graph view**: 로봇이 지나간 경로 + 2D 지도
  - 파란/노란 선 = 로봇 경로, 빨간 선 = 루프 클로저(같은 곳을 다시 알아본 지점)
  - 경로가 길게 이어져 있으면 실제로 돌아다닌 것
  - 벽이 두 겹으로 겹쳐 보이면 위치 추정이 어긋난 것
- **View → 3D map**: 점 구름
- 왼쪽 슬라이더로 저장된 장면을 하나씩 넘겨볼 수 있다

### 5-3. Graph view 창이 떨어져 나와서 안 붙을 때

1. 위의 `QT_QPA_PLATFORM=xcb`로 다시 연다.
2. 그래도 떨어져서 열리면, 뷰어를 닫고 저장된 창 배치를 치운다:
   ```bash
   mkdir -p ~/.rtabmap/backup
   mv ~/.rtabmap/*.ini ~/.rtabmap/backup/
   QT_QPA_PLATFORM=xcb rtabmap-databaseViewer ~/rtabmap.db
   ```
   (지운 게 아니라 옮긴 것. 원래대로 하려면 backup에서 다시 옮기면 된다.)

### 5-4. 2D 지도 그림만 빨리 보기

`~/maps/my_map.pgm`을 이미지 뷰어(GIMP, IrfanView)로 연다.
Windows 탐색기로 열기: `explorer.exe ~/maps`
흰색 = 빈 공간, 검은색 = 벽·가구, 회색 = 아직 모르는 곳.

### (선택) 실시간으로 보기: Foxglove

탐색하는 동안 지도가 그려지는 걸 실시간으로 보고 싶을 때.

컨테이너 안 (처음 한 번 설치):
```bash
apt-get install -y ros-humble-foxglove-bridge
ros2 launch foxglove_bridge foxglove_bridge_launch.xml
```
노트북 브라우저: `https://app.foxglove.dev` → Open connection → Foxglove WebSocket → `ws://192.168.1.156:8765`
3D 패널 추가 → Display frame `map` → `/rtabmap/map`, `/tf` 켜기.

---

## 6. 예전 지도로 위치 인식해서 좌표로 보내기

### 6-1. 좌표는 언제 남고 언제 사라지나

- 지도와 로봇이 지나간 위치(좌표)는 전부 `~/.ros/rtabmap.db`에 저장된다.
- **A~D를 꺼도 DB 파일은 그대로 남는다.** 그래서 노트북으로 옮겨서 볼 수 있다.
- 좌표가 사라지는 건 끌 때가 아니라 **다시 켤 때**다. 2장의 RTAB-Map 명령에 있는 `--delete_db_on_start`가 켜는 순간 이전 DB를 지우고 그 자리를 새 (0, 0)으로 잡는다.
- 그러니 노트북에서 본 좌표로 가기 위해 **A~D를 계속 켜둘 필요는 없다.** 다음에 켤 때 RTAB-Map을 위치 인식 모드로 켜면 된다.

### 6-2. 위치 인식 모드(localization mode)란

지도를 새로 그리지 않고 예전 DB를 불러와서, 카메라로 주변을 보고 "여기는 예전 지도의 이 위치"라고 자기 위치를 찾는 모드.
위치를 찾은 다음부터는 좌표계가 예전과 똑같아서, 노트북에서 본 (x, y)를 Nav2에 그대로 보내면 거기로 간다.

### 6-3. 먼저 좋은 지도 백업하기

실수로 `--delete_db_on_start`가 있는 명령으로 켜면 지도가 지워진다.
좋은 지도가 나오면 이름을 붙여 따로 보관한다 (Pi에서, `evl@evl:~$`):

```bash
mkdir -p ~/maps_backup
sudo docker cp create3-slam:/root/.ros/rtabmap.db ~/maps_backup/rtabmap_room1.db
```

나중에 이 지도를 다시 쓰려면 컨테이너 안의 기본 위치로 되돌려 놓는다:

```bash
sudo docker cp ~/maps_backup/rtabmap_room1.db create3-slam:/root/.ros/rtabmap.db
```

### 6-4. 실행

로봇을 **예전에 맵핑을 시작했던 자리(도크 앞) 근처**에 둔다. 익숙한 장면이 카메라에 보여야 위치를 찾는다.

터미널 A(중계), B(카메라)는 2장과 똑같이 켠다.

**터미널 C**: 카메라 위치는 그대로, RTAB-Map 명령만 두 군데 바꾼다.
- `--delete_db_on_start` **빼기** (이전 지도 지우지 않기)
- `localization:=true` **추가**

```bash
ros2 run tf2_ros static_transform_publisher \
  --x 0.15 --y 0 --z 0.20 \
  --frame-id base_link --child-frame-id camera_link &
```

```bash
ros2 launch rtabmap_launch rtabmap.launch.py \
  rgb_topic:=/camera/camera/color/image_raw \
  depth_topic:=/camera/camera/aligned_depth_to_color/image_raw \
  camera_info_topic:=/camera/camera/color/camera_info \
  frame_id:=base_link \
  odom_frame_id:=odom \
  visual_odometry:=false \
  approx_sync:=true \
  rtabmap_viz:=false \
  localization:=true \
  rtabmap_args:="--Reg/Force3DoF true --Grid/FromDepth true --Grid/RangeMax 3.0 --Grid/MaxObstacleHeight 0.5 --Grid/RayTracing true"
```

**터미널 D**: Nav2는 2장과 똑같이 켠다.

**터미널 E**: explore는 켜지 않는다 (지도가 이미 있으므로). undock 후 목표 좌표를 보낸다:

```bash
ros2 action send_goal /robot_2/undock irobot_create_msgs/action/Undock "{}"
```

```bash
ros2 action send_goal /navigate_to_pose nav2_msgs/action/NavigateToPose \
  "{pose: {header: {frame_id: map}, pose: {position: {x: 1.5, y: -0.8}, orientation: {w: 1.0}}}}"
```
(`x`, `y`를 가고 싶은 좌표로 바꾼다.)

- 켜자마자 목표를 보내지 말고, 위치를 찾을 때까지 잠깐 기다린다. 잘 안 잡히면 제자리에서 한 바퀴 돌려준다:
  ```bash
  ros2 topic pub --times 60 --rate 10 /cmd_vel geometry_msgs/msg/Twist "{angular: {z: 0.6}}"
  ```
- 돌아오기: 6-4의 목표를 `x: 0.0, y: 0.0`으로 보내고, 3장의 dock 명령.

### 6-5. 좌표 읽는 법 (2D 지도 그림에서)

2D 지도(`my_map.pgm`)와 같이 저장된 `my_map.yaml`을 쓴다.

- `resolution: 0.05` → 그림 한 칸 = 0.05m
- `origin: [ox, oy, 0]` → 그림 **왼쪽 아래 모서리**의 좌표

그림의 왼쪽 아래에서 오른쪽으로 n칸, 위로 m칸 간 지점의 좌표:

```
x = ox + n × 0.05
y = oy + m × 0.05
```

예: origin이 `[-7.2, -4.1, 0]`이고 왼쪽 아래에서 오른쪽 160칸, 위로 90칸이면
x = -7.2 + 8.0 = 0.8, y = -4.1 + 4.5 = 0.4

- 이미지 프로그램은 보통 **왼쪽 위**를 (0, 0)으로 세니까, 그림 높이를 H칸이라 하면 위로 간 칸 수는 `m = H - (프로그램에 표시된 세로 픽셀값)`이다.
- (0, 0)은 맵핑을 시작한 자리(undock 직후 위치)다.

### 6-6. 기존 지도 확장하기 (새 구역 덧붙이기)

로봇을 손으로 원하는 자리에 옮기고 맵핑을 다시 켜도, RTAB-Map은 로봇이 어디로 옮겨졌는지 모른다.
켜는 방식에 따라 결과가 다르다.

| 켜는 방식 | 결과 |
|---|---|
| 2장 명령 그대로 (`--delete_db_on_start` 있음) | 예전 지도 삭제. 지금 자리가 새 (0, 0). **덧붙지 않음** |
| `--delete_db_on_start`만 빼고 맵핑 모드 | 일단 따로 떨어진 새 구간으로 그린다. 예전에 본 장면을 카메라가 알아보면 그때 합쳐지고, 끝까지 못 알아보면 **연결 안 된 채로 남음** (좌표도 안 맞음) |
| **위치 인식 → 맵핑 전환 (아래 방법)** | 예전 좌표계 그대로 새 구역이 붙음. **가장 확실** |

핵심: **먼저 위치를 알게 한 다음 지도를 이어 그린다.**

순서:

1. 6-3처럼 지금 지도를 백업해 둔다 (확장하다 망가지면 되돌릴 수 있게).
2. 6-4 그대로 **위치 인식 모드**로 켠다 (A, B, C(localization:=true), D).
3. 로봇이 예전 지도 위에서 자기 위치를 찾을 때까지 기다린다. 출발 자리 근처에서 제자리 회전하면 빨리 찾는다.
   확인: 출발점(0, 0) 근처라면 `ros2 run tf2_ros tf2_echo map base_link`의 Translation이 0 근처로 나와야 한다.
4. 끄지 말고 **맵핑 모드로 전환**한다 (아무 컨테이너 터미널에서):
   ```bash
   ros2 service call /rtabmap/set_mode_mapping std_srvs/srv/Empty
   ```
5. 새 구역으로 보낸다. 둘 중 하나:
   - 원하는 좌표로 직접 보내기 (6-4의 `navigate_to_pose`, 지도 밖 좌표도 가능. Nav2가 모르는 공간을 지나가도록 `allow_unknown: true`로 설정되어 있음)
   - 터미널 E에서 explore 켜기 (예전 지도 가장자리의 회색 부분부터 알아서 채워나감)
6. 다 그렸으면 4장처럼 2D 지도 저장하고 DB 꺼내기.

되돌리기: 맵핑 중에 다시 위치 인식 모드로 바꾸려면
```bash
ros2 service call /rtabmap/set_mode_localization std_srvs/srv/Empty
```

주의:
- 4번 전환은 꼭 **위치를 찾은 다음**에 한다. 위치를 모르는 상태에서 맵핑으로 바꾸면 엉뚱한 곳에 겹쳐 그려서 지도가 망가질 수 있다.
- 서비스 이름이 다르다는 에러가 나면 `ros2 service list | grep mode`로 실제 이름을 확인한다.

---

## 7. 블루투스 연결 지점을 지도 좌표로 기록하기

맵핑(또는 위치 인식) 중에 MAC이 저장된 기기(Jetson 등)와 블루투스가 연결되면,
**처음 연결된 지점**과 **신호가 가장 센 지점**의 좌표를 자동으로 남긴다.

### 7-1. 구조

```
[Pi 호스트, Docker 밖]
  기존 블루투스 자동전송 스크립트   ← 그대로 둔다 (연결·파일 전송 담당)
  bt_rssi_monitor.py               ← 새로 추가. 연결 여부·신호 세기만 "읽어서" 1초마다 전송
        │  UDP 127.0.0.1:5005  (컨테이너가 --net=host라 바로 통함)
        ▼
[컨테이너 create3-slam]
  bt_pose_logger.py                ← 새로 추가. 받는 순간 TF(map → base_link)로 로봇 좌표를 붙여 저장
```

- `bt_rssi_monitor.py`는 연결·페어링·파일 전송을 **하지 않는다**. 기존 스크립트와 부딪히지 않는다.
- 신호 세기(RSSI)는 **연결된 동안** `hcitool rssi`로 읽는다.
  클래식 블루투스에서 이 값은 상대값이다: 0에 가까울수록 강하고, 음수가 클수록 약하다.
  같은 날 같은 기기 안에서 "어디가 더 센지" 비교하는 용도로 충분하다.

### 7-2. 파일 놓기 (한 번만)

두 파일은 repo의 `scripts/`에 있다.
- INSTALL.md 방식으로 만든 컨테이너: `scripts/`가 컨테이너 `/root/ws/scripts`에 연결돼 있어서 따로 할 일 없음.
- 기존 컨테이너: `start_all.sh --bt-mac ...`이 처음 실행 때 `bt_pose_logger.py`를 컨테이너로 자동 복사한다.

`hcitool` 또는 `btmgmt`가 있는지 확인 (Pi에서): `which hcitool btmgmt` → 없으면 [INSTALL.md 2-1](INSTALL.md#2-1-기본-도구).

### 7-3. 실행 순서

1. 2장(또는 6장) 터미널 A~D를 평소처럼 켠다. 로거는 `map → base_link`가 있어야 좌표를 붙인다.
2. **터미널 F (컨테이너 안)**: 로거
   ```bash
   python3 /root/ws/scripts/bt_pose_logger.py   # 기존 컨테이너는 /root/ws/bt_pose_logger.py
   ```
   `Listening on 127.0.0.1:5005`가 나오면 OK.
3. **터미널 G (Pi, Docker 밖, `evl@evl:~$`)**: 기존 블루투스 자동전송 스크립트를 평소처럼 켠다.
4. **터미널 H (Pi, Docker 밖)**: 모니터 (MAC은 기존 스크립트에 저장된 그 기기의 MAC)
   ```bash
   sudo python3 ~/robot2/scripts/bt_rssi_monitor.py --mac AA:BB:CC:DD:EE:FF
   ```
5. 터미널 E에서 explore를 켜거나 Nav2로 목표를 보낸다. 로봇이 기기 근처를 지나가면 터미널 F에 이런 줄이 뜬다:
   ```
   CONNECTED  rssi=-6  at (2.25, -1.33)
   NEW STRONGEST  rssi=-2  at (2.61, -1.10)
   DISCONNECTED  at (3.40, -0.95)
   ```
6. 끝나면 터미널 F에서 Ctrl+C → 요약(처음 연결 지점, 가장 센 지점)이 출력된다.

### 7-4. 결과 파일 (컨테이너 `~/ws/bt_logs/`)

| 파일 | 내용 |
|---|---|
| `bt_log_<시각>.csv` | 1초마다: 시간, x, y, 방향, 이벤트, 연결 여부, RSSI |
| `bt_events_<시각>.log` | 연결 / 끊김 / 최고 신호 갱신만 |
| `bt_hotspot_<시각>.json` | `first_connect`(처음 연결 지점), `best`(가장 센 지점) 좌표 |

Pi로 꺼내기 (`evl@evl:~$`):
```bash
sudo docker cp create3-slam:/root/ws/bt_logs ~/bt_logs
```

### 7-5. 그 좌표로 다시 가기

`bt_hotspot_*.json`의 `best` 좌표를 6-4의 `navigate_to_pose`에 넣으면 된다.
**같은 지도 좌표계일 때만** 맞는다: 6장 위치 인식 모드로 켜거나, 기록한 그 맵핑 세션이 아직 켜져 있어야 한다.
`--delete_db_on_start`로 새로 켜면 (0, 0)이 바뀌어서 좌표가 안 맞는다.

### 7-6. 주의

- 로거가 `No TF map->base_link yet` 경고를 내면 RTAB-Map(C)이나 중계(A)가 안 켜진 것. 좌표 없이 기록만 된다.
- 연결은 기존 스크립트가 시도할 때 생긴다. 로봇이 빨리 지나가면 연결되기 전에 범위를 벗어날 수 있다. 속도를 낮추거나, 기기 근처에서 잠깐 멈추게 하면 잡히기 쉽다.
- RSSI가 계속 비어 있으면 `sudo hcitool rssi <MAC>`를 연결 중에 직접 쳐서 값이 나오는지 확인한다.
- 포트 5005가 이미 쓰이면 둘 다 `--port 5007`처럼 같은 번호로 바꾼다. (5006은 수신 서비스의 전송 알림이 쓴다, 7-7)

### 7-7. 신호가 가장 센 지점에서 멈추고, 파일을 다 받은 뒤 다시 탐색하기 (`--bt-stop`)

맵핑 중에 Jetson 근처를 지나가면 로봇이 스스로:

1. 신호가 가장 셌던 지점을 지나친 걸 알아챈다
   - 신호가 최고값보다 4 이상 떨어지거나 (`--drop`)
   - 연결됐다가 20초 동안 다시 연결이 안 되면 (`--lost-sec`)
2. 탐색(explore)을 잠깐 멈추고, **가장 셌던 지점으로 되돌아가 멈춘다** (Nav2)
3. F_btlog 창에 **좌표를 크게 표시**하고 `bt_hotspot_*.json`의 `stop`에 저장한다
4. Jetson이 **쌓인 파일을 다 보내고 연결을 끊을 때까지** 기다린다 (최대 120초, `--transfer-timeout`)
5. 탐색을 다시 시작한다

Jetson 하나에 **한 번만** 멈춘다. 그 뒤로는 기록만 한다.

**준비** (9단계/NEW_PI_SETUP 9단계와 같음)
- Pi: 수신 서비스 설치 `./setup.sh --bt-allow <JETSON_MAC>` (이미 설치했으면 `git pull` 후 `sudo systemctl restart bt-receiver`. 새 버전이 전송 알림을 보낸다)
- Jetson: 연결이 자주 일어나야 신호를 촘촘히 잰다. 보낼 파일이 계속 생기게, 시도 간격을 짧게:
  ```bash
  ./install.sh --pi <PI_MAC> --interval 3 --fake --fake-interval 2
  ```

**실행**
```bash
./scripts/start_all.sh --bt-mac <JETSON_MAC> --bt-stop
```
H_btmon 창에서 sudo 비밀번호를 넣고, E_explore 창에서 Enter.

멈추면 F_btlog 창(`Ctrl+b` 다음 `5`)에 이렇게 뜬다:
```
================================================================
  STOPPED AT THE STRONGEST BLUETOOTH POINT
  strongest point : x=2.61  y=-1.10  rssi=-2
  robot is at     : (2.58, -1.07)
  waiting for the Jetson to send its queue (max 120 s)...
================================================================
RX OK seq=41 weather_....csv (612 bytes)
RX OK seq=42 weather_....csv (612 bytes)
RX connection closed: 2 file(s), normal=True

>>> transfer complete (2 file(s)). Resuming exploration.
```

**동작 방식**
- 수신 서비스(`pi/bt_receiver.py`)가 파일을 받을 때마다, 그리고 Jetson이 큐를 다 보내고 정상적으로 끊을 때 UDP(127.0.0.1:5006)로 알린다.
  로거는 "멈춘 뒤 파일을 1개 이상 받고 + 정상 종료"를 보면 큐가 빈 것으로 본다.
- 탐색 일시정지/재개는 explore_lite의 `/explore/resume` 토픽(false/true)으로 한다.
- 최고점까지 못 가면 (Nav2 실패, 90초 초과) 그 자리에서 멈추고 똑같이 전송을 기다린다. 화면에 "could not reach it exactly"로 표시된다.
- 중간에 F_btlog 창을 Ctrl+C로 끄면 탐색을 다시 켜고 끝난다 (멈춘 채로 남지 않게).

**조정** (F_btlog 창에서 Ctrl+C 후 옵션을 붙여 다시 실행)
```bash
python3 /root/ws/scripts/bt_pose_logger.py --stop-at-best --drop 6 --lost-sec 30 --transfer-timeout 180
```
| 옵션 | 기본 | 뜻 |
|---|---|---|
| `--drop` | 4 | 최고값보다 이만큼 약해지면 지나친 것으로 봄. 너무 일찍 멈추면 키운다 |
| `--min-samples` | 3 | 판단하기 전에 필요한 연결 샘플 수 |
| `--lost-sec` | 20 | 연결이 이 시간 동안 없으면 지나친 것으로 봄. Jetson `--interval`보다 넉넉히 |
| `--nav-timeout` | 90 | 최고점으로 돌아가는 최대 시간 |
| `--transfer-timeout` | 120 | 전송을 기다리는 최대 시간 |

**주의**
- 신호 세기는 연결된 순간에만 읽히므로 Jetson `--interval`이 길면 최고점이 덜 정확하다 (7-6).
- 최고점으로 돌아가는 건 Nav2라서, 8장의 "벽 속에 있다" 증상이 있으면 못 간다. 그때는 그 자리에서 전송만 기다린다.

---

## 8. 막힐 때

### 로봇이 "벽 속에 있다"고 착각할 때: 그냥 손으로 도크에 옮긴다

**증상**: D_nav2 창에 아래가 계속 반복되고, 목표를 바꿔도 똑같이 실패한다.
```
Collision Ahead - Exiting Spin / spin failed / backup failed
GridBased: failed to create plan
Goal failed  (navigate_to_pose 결과: ABORTED)
```

**뜻**: 지도에서 로봇이 지금 서 있는 자리가 장애물과 겹쳐 있다고 판단한 상태다. 그래서 회전, 후진, 경로 계획이 전부 거부된다.
원인은 카메라 노이즈로 생긴 가짜 점이거나, 위치 추정이 틀어진 것이다. 이 상태는 명령으로 풀려고 해도 잘 안 풀린다.
costmap을 비워도 RTAB-Map 지도에서 같은 장애물이 바로 다시 들어오고, 위치 인식 모드에서도 위치를 다시 못 찾는 경우가 많다.

**이럴 때는 붙잡고 있지 말고 물리적으로 옮기는 게 낫다.**

1. 지금 지도를 남기고 싶으면 먼저 저장한다: `cd ~/robot2 && ./scripts/stop_all.sh --save 이름`
2. 로봇을 손으로 들어서 **도크 앞 1 m 안**, 도크를 바라보게 놓는다.
3. 도크에 올린다 (check 창 또는 컨테이너 안):
   ```bash
   ros2 action send_goal /robot_2/dock irobot_create_msgs/action/Dock "{}"
   ```
   이 명령은 Nav2 지도를 쓰지 않고 로봇 자체 센서로 도크를 찾으므로, 지도가 틀어져 있어도 된다.
   도크가 잘 안 잡히면 그냥 손으로 도크 위에 올려도 된다.
4. **처음부터 다시 시작한다**: `./scripts/stop_all.sh` → `./scripts/start_all.sh`

**들어서 옮긴 뒤에는 그 세션을 계속 쓰지 않는다.**
로봇은 바퀴가 돈 양으로 자기 위치를 계산하므로, 들어서 옮기면 옮겨진 걸 모른다.
그래서 지도상으로는 여전히 원래 자리(벽 속)에 있다고 생각하고, 기울여 들면 높이(z) 오차까지 쌓인다.
같은 세션에서 계속 움직이게 하면 지도가 더 틀어질 뿐이다.

| 상황 | 할 것 |
|---|---|
| 탐색 중 로봇을 살짝 비켜 줘야 함 | **들지 말고 바닥에서 밀기** (바퀴가 돌아서 위치가 반영됨) |
| 위 증상으로 완전히 막힘 | 저장 → 손으로 도크 앞에 옮김 → dock → 처음부터 다시 시작 |
| 이미 들어서 옮겼음 | 그 세션은 버리고 도크에서 다시 시작 |

### 그 밖의 증상


| 증상 | 원인 / 해결 |
|---|---|
| `tf2_echo`: `frame "odom" does not exist` | 터미널 A 중계가 꺼져 있거나, 로봇 토픽이 아직 안 올라옴 (`grep robot_2`로 확인) |
| `ros2 topic list`에 `/robot_2/...`가 몇 개 없음 | 로봇이 켜지는 중. 1분 대기. 계속이면 `curl -X POST http://192.168.186.2/api/reboot` |
| `ros2 topic pub ... cmd_vel`이 `Waiting for at least 1 matching subscription` | Create 3가 명령을 못 받는 중. `ros2 topic info /robot_2/cmd_vel`로 Subscription count 확인. 0이면 컨테이너 재시작(1-1)으로 중복 노드 정리 |
| `No RealSense devices were found!` | 카메라 다시 꽂기, 파란 포트, 데이터 선 |
| `/map` 토픽이 없음 | 정상. 이름이 `/rtabmap/map` |
| 로봇이 조금 가다 멈추고, D_nav2 창에 `Begin navigating from (x, y) to (거의 같은 x, y)` → `Reached the goal!` → `Goal succeeded`가 끝없이 반복 | explore가 로봇 바로 옆(카메라가 아직 안 본 곳)을 목표로 고름. 목표가 0.25 m 안이라 즉시 "도착"하고 같은 목표를 다시 보낸다. explore는 켜 둔 채로 check 창에서 제자리 한 바퀴: `ros2 action send_goal /robot_2/rotate_angle irobot_create_msgs/action/RotateAngle "{angle: 6.28, max_rotation_speed: 0.5}"`. (`start_all.sh`는 explore를 켠 뒤 한 바퀴 돌도록 되어 있음) |
| explore가 `Waiting for costmap`에서 멈춤 (explore를 나중에 다시 켰을 때) | RTAB-Map은 지도가 바뀔 때만 보내고, explore는 켜진 뒤에 오는 지도만 받는다. explore를 켜 둔 채 check 창에서 살짝 회전: `... RotateAngle "{angle: 0.5, max_rotation_speed: 0.5}"` 또는 손으로 살짝 밀기 |
| explore가 `Waiting for costmap`에서 멈춤 | 로봇을 손으로 살짝 밀기 |
| explore가 금방 `tried out`으로 끝남 + 로봇 안 움직임 | Nav2 명령이 로봇에 안 닿음. 위의 cmd_vel 항목 확인, 터미널 D에 `Failed`/`Aborting` 확인 |
| Nav2가 `Timed out waiting for transform ... map` | RTAB-Map(터미널 C)이 아직 지도를 못 만듦. 카메라 토픽 확인 |
| 이동 명령이 ABORTED | 로봇이 도크 위에 있음. undock 먼저 |
| 이동 명령이 ABORTED + `spin failed`, `failed to create plan` 반복 | 로봇이 "벽 속에 있다"고 착각한 상태. 위 **"그냥 손으로 도크에 옮긴다"** 참고 |
| `nav2_params.yaml`이 16줄 같은 작은 숫자 | 붙여넣기가 잘림. `cat > 파일 << 'EOF' ... EOF` 방식으로 다시 만들기 |
| `scp`: `Could not resolve hostname` | `<Pi IP>` 같은 자리표시를 그대로 쳤음. `192.168.1.156`으로 |
| `ros2 node list`에 `/relay`가 여러 개 | 이전에 켠 게 남아 있음. 1-1 컨테이너 재시작 |
| 위치 인식 모드인데 목표가 엉뚱한 데로 감 | 아직 자기 위치를 못 찾음. 출발 자리 근처로 옮기고 제자리 회전 (6-4) |
| `start_all.sh`: `이미 실행 중입니다` | 이전 세션이 남아 있음. `./scripts/stop_all.sh` 후 다시 |
| `start_all.sh`: 시간 초과 메시지 | 그 단계 창을 본다: `tmux attach -t robot2` → 해당 번호 창 |
| tmux 창마다 비밀번호를 물음 | docker 그룹 추가 안 됨. 2-0 "처음 한 번" 후 재접속 |
| 예전 지도가 사라짐 | `--delete_db_on_start`로 켰음. 6-3 백업에서 되돌려 놓기 |
| 확장한 부분이 예전 지도와 따로 떨어져 있음 | 위치를 찾기 전에 맵핑했음. 백업으로 되돌리고 6-6 순서대로 다시 |
| 확장 후 벽이 겹치거나 지도가 틀어짐 | 위치를 잘못 잡은 채로 맵핑 전환했음. 백업으로 되돌리기 |
