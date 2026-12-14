# robot_2: Create 3 자동 탐색 맵핑

iRobot Create 3(`/robot_2`)가 RealSense D435로 주변을 보면서 **혼자 돌아다니며 지도를 만든다**.
만든 지도로 원하는 좌표에 보내거나, 블루투스 기기와 연결되는 지점의 좌표를 기록할 수 있다.

```
D435 + 바퀴 odom ─▶ RTAB-Map (지도) ─▶ explore_lite (갈 곳 선택) ─▶ Nav2 (운전) ─▶ Create 3
```

## 빠른 시작 (이미 설치된 Pi에서)

```bash
cd ~/robot2
./scripts/start_all.sh                 # A~D를 tmux 안에서 순서대로 켬
# E_explore 창에서 Enter → 탐색 시작
./scripts/stop_all.sh --save room1     # 지도 저장 후 정리 → ~/maps/room1/
```

## 문서

| 문서 | 내용 |
|---|---|
| [../docs/NEW_PI_SETUP.md](../docs/NEW_PI_SETUP.md) | **새 SD카드로 처음부터**: 굽기 → SSH → 설치 → 맵 만들기 → 블루투스 좌표, 한 문서에 순서대로 |
| [docs/INSTALL.md](docs/INSTALL.md) | 처음부터 세팅: Create 3 설정, Pi(usb0·docker·tmux), Docker 이미지 빌드, WSL2 |
| [docs/RUN.md](docs/RUN.md) | 실행: 한 번에/하나씩 켜기, 맵 저장, 노트북에서 보기, 예전 지도로 위치 인식, 지도 확장, 블루투스 좌표 기록, 막힐 때 |

## 폴더

```
docker/
  Dockerfile           Ubuntu 22.04 + Humble + RTAB-Map + Nav2 + RealSense + explore_lite
  run_container.sh     컨테이너 만들기 (config/, scripts/, 데이터 폴더 연결)
config/
  nav2_params.yaml     Nav2 (Create 3 크기·속도, /rtabmap/map 사용)
  explore_params.yaml  explore_lite (/rtabmap/map 사용)
scripts/
  start_all.sh         Pi 호스트: 전부 tmux로 켜기 (--mode localization, --bt-mac 옵션)
  stop_all.sh          Pi 호스트: 순서대로 끄기 + 저장 (--save 이름)
  go_to_avoid.py       컨테이너: odom + IR만으로 (x, y)까지 가기 (Bug2 벽 따라가기)
  bt_rssi_monitor.py   Pi 호스트: 저장된 블루투스 기기 연결 여부·신호 세기 읽기
  bt_pose_logger.py    컨테이너: 블루투스 신호에 로봇 지도 좌표 붙여 기록
```

## 환경

| 장치 | OS / 버전 |
|---|---|
| Raspberry Pi 5 (호스트) | Ubuntu 24.04, Docker |
| 컨테이너 `create3-slam` | Ubuntu 22.04, ROS 2 Humble, `rmw_fastrtps_cpp` |
| iRobot Create 3 | Humble 펌웨어, namespace `/robot_2`, USB 192.168.186.2 |
| 카메라 | RealSense D435 (로봇 중심 앞 15 cm, 높이 20 cm) |
| 노트북 | Windows + WSL2 Ubuntu 24.04, ROS 2 Jazzy |

지도(`*.db`, `*.pgm`)와 블루투스 기록은 `.gitignore`로 제외한다. `rtabmap.db`는 수백 MB라 GitHub 제한(100 MB)을 넘을 수 있다.
