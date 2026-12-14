# 새 SD카드로 처음부터: Pi 5 세팅 → 맵 만들기 → 블루투스 좌표 기록

빈 SD카드 하나로 로봇용 Raspberry Pi 5를 처음부터 세팅하고, 자동 탐색 맵을 만들고,
블루투스 신호가 잡히는 지점을 지도 좌표로 기록하는 데까지의 순서다.
명령은 위에서부터 그대로 따라 치면 된다.

자세한 설명은 다음 문서에 있다.
- 블루투스 전송: [../README.md](../README.md)
- 로봇 설치: [../robot/docs/INSTALL.md](../robot/docs/INSTALL.md)
- 로봇 실행: [../robot/docs/RUN.md](../robot/docs/RUN.md)

| 단계 | 어디서 | 걸리는 시간 |
|---|---|---|
| 1. SD카드 굽기 | Windows 노트북 | 10분 |
| 2. 첫 부팅, IP 확인 | Pi (모니터) | 5분 |
| 3. SSH 접속 | 노트북 | 1분 |
| 4. 도구 설치, GitHub 로그인 | Pi (SSH) | 5분 |
| 5. repo 받기 | Pi (SSH) | 1분 |
| 6. Docker 이미지 빌드 | Pi (SSH) | 20~40분 |
| 7. 로봇에 옮기기 | | 5분 |
| 8. Create 3 연결, 카메라, 컨테이너 | 로봇 위의 Pi | 15분 |
| 9. 블루투스 (선택) | Pi + Jetson | 10분 |
| 10. 맵 만들기 | 로봇 위의 Pi | 매번 |

1~6은 책상에서 하는 것을 추천한다. 설치한 것은 전부 SD카드에 남으므로 나중에 로봇으로 옮겨도 그대로 있다.
그리고 Docker 빌드처럼 오래 걸리는 작업은 전원과 네트워크가 안정적인 책상에서 하는 편이 안전하다.

## 빠른 방법: `setup.sh`

3단계(SSH 접속)까지 마친 다음, 4~6단계와 8~9단계의 설치를 `setup.sh` 하나로 할 수 있다.
여러 번 실행해도 된다. 이미 된 단계는 건너뛴다.

```bash
sudo apt update && sudo apt install -y git tmux
git clone https://github.com/djunepark0323/BT-weather-transfer.git
cd BT-weather-transfer
./setup.sh               # 도구 설치 + ~/robot2 링크 + Docker 이미지 빌드(20~40분) + 컨테이너
```
`setup.sh`는 스스로 tmux 세션 `setup`을 열고 그 안에서 돈다. SSH가 끊겨도 계속되므로, 다시 접속해서 `tmux attach -t setup`으로 들어가면 된다.
잠깐 나가려면 `Ctrl+b` 다음 `d`를 누른다.

로봇에 옮긴 다음(7단계) 실행한다.
```bash
cd ~/BT-weather-transfer
./setup.sh --usb0                     # Create 3 USB 네트워크 설정 → 끝나면 sudo reboot
./setup.sh --bt-allow <JETSON_MAC>    # 블루투스 수신 서비스 (Jetson과 페어링한 뒤)
```

| 옵션 | 하는 일 |
|---|---|
| (없음) | 도구 설치, docker 그룹, `~/robot2` 링크, 이미지 빌드, 컨테이너 생성 |
| `--usb0` | `config.txt`, `cmdline.txt`, netplan에 usb0 설정 추가 (원본은 `.bak_<시각>`으로 백업). 재부팅 필요 |
| `--bt-allow <MAC>` | `pi/install.sh --allow <MAC>` 실행 |
| `--rebuild` | Dockerfile이 바뀌었을 때. 이미지를 다시 빌드하고, 기존 컨테이너는 `create3-slam-old-<시각>`으로 보관한 뒤 새로 만듦 |
| `--no-docker` | Docker는 건너뜀 (블루투스 전송만 쓸 때) |

끝나면 **꼭 한 번 다시 로그인한다.** 리눅스는 그룹 권한을 로그인할 때만 읽기 때문에, 처음 설치한 사람은 누구나 한 번 필요하다.
```bash
tmux kill-server   # tmux도 예전 권한으로 떠 있으므로 같이 정리
exit               # 그다음 다시 ssh 접속
docker ps          # 에러 없이 목록이 나오면 OK
```
그다음 바로 [10. 맵 만들기](#10-맵-만들기-매번)로 가면 된다.
아래 단계별 설명은 스크립트가 하는 일과 같다. 스크립트가 막히면 해당 단계를 보고 직접 한다.

---

## 1. SD카드 굽기 (Windows 노트북)

1. Raspberry Pi Imager를 설치한다. PowerShell에서:
   ```powershell
   winget install RaspberryPiFoundation.RaspberryPiImager
   ```
   winget이 안 되면 raspberrypi.com/software 에서 설치 파일을 받는다.
2. SD카드를 노트북에 꽂고 Imager를 실행한다.
3. **Device**: Raspberry Pi 5
4. **OS**: Other general-purpose OS → Ubuntu → **Ubuntu Server 24.04.x LTS (64-bit)**
   - Desktop이 아니라 **Server**를 고른다. 로봇 위에서는 화면 없이 SSH로 쓰고, Desktop은 RTAB-Map과 Nav2가 쓸 메모리와 CPU를 잡아먹는다.
5. **Storage**: 꽂은 SD카드를 고른다. 용량을 보고 노트북 드라이브가 아닌지 꼭 확인한다.
6. Next → **Edit settings**에서 아래를 넣는다.
   - hostname (예: `robot2-pi`)
   - 사용자명과 비밀번호
   - Wi-Fi 이름과 비밀번호, 국가는 `US`
   - **Services** 탭에서 SSH 켜기
7. Save → Yes. 굽기와 검증이 끝날 때까지 기다린다.

## 2. 첫 부팅, IP 확인 (Pi, 모니터 연결)

1. SD카드를 Pi에 꽂고 HDMI 모니터와 키보드를 연결한 다음 전원을 넣는다.
   처음 부팅은 초기 설정 때문에 3~5분 걸린다.
2. 1-6에서 정한 사용자명과 비밀번호로 로그인한다.
3. IP를 확인한다.
   ```bash
   hostname -I
   ```
   첫 번째로 나오는 숫자가 IP다 (예: `192.168.1.34`).

아무것도 안 나오거나 `127.x`, `172.x`만 나오면 Wi-Fi가 안 붙은 것이다.
```bash
ip a                      # wlan0에 inet 주소가 있는지 확인
cat /etc/netplan/*.yaml   # Imager에서 넣은 Wi-Fi 이름이 있는지 확인
sudo reboot               # 1~2분 기다려도 안 되면 재부팅
```

모니터가 없을 때는 노트북(Windows PowerShell)에서 IP를 찾는다. Pi 5의 MAC은 `2c-cf-67` 또는 `d8-3a-dd`로 시작한다.
```powershell
1..254 | % { ping -n 1 -w 100 192.168.1.$_ > $null }
arp -a | findstr "2c-cf-67 d8-3a-dd"
```
노트북 IP가 `192.168.1.x`가 아니면, `ipconfig`로 노트북 IP를 확인해서 첫 줄의 `192.168.1.` 부분을 맞게 바꾼다.

## 3. SSH 접속 (노트북)

```bash
ssh 사용자명@192.168.1.34
```
- 처음 접속할 때 `Are you sure you want to continue connecting?`라고 물으면 `yes`를 친다.
- 비밀번호를 입력해도 화면에 아무것도 안 보이는 게 정상이다.
- `Host key verification failed`가 나오면, 같은 IP에 예전 OS로 접속한 적이 있어서 그렇다. 예전 키를 지우고 다시 접속한다.
  ```bash
  ssh-keygen -R 192.168.1.34
  ```
- `Connection refused`가 나오면 Pi에서 `sudo systemctl enable --now ssh`를 친다.

노트북과 Pi는 같은 공유기에 연결돼 있어야 한다. 학교 Wi-Fi(eduroam, UIC-WiFi)는 기기끼리 서로 접속하는 것을 막을 수 있다.

## 4. 도구 설치, GitHub 로그인 (Pi, SSH)

```bash
sudo apt update
sudo apt install -y git gh tmux docker.io bluez libbluetooth-dev usbutils iputils-ping
sudo usermod -aG docker $USER
```

repo는 공개라서 받기(clone)만 할 때는 로그인이 필요 없다.
이 Pi에서 코드를 고쳐서 GitHub에 올릴(push) 사람만 로그인한다.
```bash
gh auth login     # 선택: push할 때만
```
GitHub.com → HTTPS → Login with a web browser 순서로 고른다.
화면에 나온 8자리 코드를 노트북 브라우저의 https://github.com/login/device 에 입력한다.

docker 그룹을 적용하려면 로그아웃했다가 다시 접속해야 한다.
```bash
exit
ssh 사용자명@192.168.1.34
docker ps        # 에러 없이 빈 목록이 나오면 OK
```

## 5. repo 받기 (Pi, SSH)

```bash
cd ~
git clone https://github.com/djunepark0323/BT-weather-transfer.git
ln -s ~/BT-weather-transfer/robot ~/robot2       # 로봇 문서의 ~/robot2 = repo 안의 robot/ 폴더
chmod +x ~/robot2/scripts/*.sh ~/robot2/docker/*.sh
```

## 6. Docker 이미지 빌드 (Pi, SSH, 20~40분)

```bash
cd ~/robot2
docker build -t create3-slam:latest -f docker/Dockerfile .
```
SSH가 끊겨도 빌드가 계속되게 하려면 tmux 안에서 실행한다.
```bash
tmux new -s build                  # 이 안에서 위 docker build 실행
# 잠깐 나가기: Ctrl+b 누르고 d   /   다시 보기: tmux attach -t build
```
끝나면 `docker images | grep create3-slam`으로 이미지가 있는지 확인한다.

## 7. 로봇에 옮기기

1. Pi를 끈다. **그냥 뽑으면 SD카드가 깨질 수 있다.**
   ```bash
   sudo shutdown -h now
   ```
   초록 LED가 깜빡임을 멈출 때까지 기다린다.
2. SD카드를 로봇 위의 Pi 5에 꽂고 전원을 넣는다.
3. 책상에서 쓴 Pi와 로봇의 Pi가 **다른 본체**라면 두 가지가 바뀐다.
   - **IP**: 로봇 Pi에서 `hostname -I`로 다시 확인한다. 아니면 2단계의 `arp -a` 방법을 쓴다.
   - **블루투스 MAC**: `bluetoothctl show`의 `Controller` 줄로 확인한다. 9단계와 Jetson의 `--pi` 값에 이 MAC을 쓴다.

## 8. Create 3 연결, 카메라, 컨테이너 (로봇 위의 Pi)

1. Create 3 USB 네트워크(usb0)를 설정한다: [INSTALL.md 2-2](../robot/docs/INSTALL.md).
   ```bash
   ping -c 3 192.168.186.2       # 응답이 오면 OK
   ```
2. 카메라를 확인한다.
   ```bash
   lsusb -t | grep -B2 -i video  # 5000M이면 OK. 480M이면 다른 파란 포트에 꽂거나 USB-C를 뒤집기
   ```
3. 컨테이너를 만든다 (한 번만).
   ```bash
   cd ~/robot2
   ./docker/run_container.sh
   ```
4. [INSTALL.md 5. 설치 체크리스트](../robot/docs/INSTALL.md)로 확인한다.

## 9. 블루투스 (선택: 좌표 기록이나 파일 전송을 쓸 때)

**페어링** ([README 1단계](../README.md#1-pair-the-two-machines-once))

Jetson이 예전 SD카드와 페어링한 적이 있으면, 그 기록을 먼저 지운다.
Pi 본체가 같아서 MAC이 같아도, 페어링 키는 예전 SD카드에 있었으므로 다시 페어링해야 한다.
```bash
# Jetson에서
bluetoothctl remove <PI_MAC>
```
그다음 README 1단계대로 양쪽에서 pair와 trust를 한다.

**수신 서비스 설치** (Pi)
```bash
cd ~/BT-weather-transfer/pi
./install.sh --allow <JETSON_MAC>
which hcitool btmgmt      # 둘 중 하나는 나와야 신호 세기를 읽을 수 있다
```

**송신 서비스** (Jetson). Pi의 MAC이 바뀌었다면 새 MAC으로 다시 설치한다.
```bash
cd BT-weather-transfer/jetson
./install.sh --pi <PI_MAC> --interval 3 --fake --fake-interval 2
```
`--interval 3`: 3초마다 연결을 시도해서 신호 세기를 더 자주 잰다 (기본 10초).

## 10. 맵 만들기 (매번)

로봇은 충전된 상태로 도크 위에 두고 시작한다. **SSH 터미널 하나면 된다.**
`start_all.sh`가 tmux 안에 필요한 창을 전부 띄운다.

**확인**
```bash
ping -c 3 192.168.186.2
lsusb -t | grep -B2 -i video
```

**켜기**
```bash
cd ~/robot2
./scripts/start_all.sh                          # 맵만
./scripts/start_all.sh --bt-mac <JETSON_MAC>    # 맵 + 블루투스 좌표 기록
./scripts/start_all.sh --bt-mac <JETSON_MAC> --bt-stop
# 맵 + 신호가 가장 센 지점으로 돌아가 멈춤 → 좌표 표시 → Jetson 파일을 다 받으면 탐색 재개 (RUN.md 7-7)
```
- 단계마다 준비됐는지 확인하고, 막히면 어디서 막혔는지 알려주고 멈춘다.
- 예전 `rtabmap.db`는 `~/maps_backup/`에 자동으로 백업한 다음 새 지도를 시작한다.
- `--bt-mac`을 줬으면 **H_btmon 창**(`Ctrl+b` 다음 `7`)에서 sudo 비밀번호를 입력한다.
- `--bt-cmd`는 필요 없다. 수신은 9단계에서 설치한 `bt-receiver` 서비스가 하고 있다.

**출발**
- **E_explore 창**(`Ctrl+b` 다음 `4`)에서 로봇 주변에 걸릴 게 없는지 보고 **Enter**를 누른다.
  로봇이 도크에서 나와 explore를 켜고, 제자리에서 한 바퀴 돌며 주변을 본 다음, 혼자 돌아다니며 지도를 그린다.
- 블루투스를 켰다면 **F_btlog 창**(`Ctrl+b` 다음 `5`)에 이런 줄이 뜬다.
  ```
  CONNECTED  rssi=-6  at (2.25, -1.33)
  NEW STRONGEST  rssi=-2  at (2.61, -1.10)
  ```

| tmux 조작 | 키 |
|---|---|
| 창 이동 | `Ctrl+b` 다음 숫자 (또는 `n` 다음 창, `p` 이전 창, `w` 목록) |
| 잠깐 나가기 (전부 계속 돌아감) | `Ctrl+b` 다음 `d` |
| 다시 보기 | `tmux attach -t robot2` |
| 창 안에서 스크롤 | `Ctrl+b` 다음 `[`, 끝내려면 `q` |

**저장하고 끄기** (check 창이나 새 SSH 창에서)
```bash
cd ~/robot2
./scripts/stop_all.sh --save room1
```
`~/maps/room1/`에 아래가 저장된다.
- 2D 지도: `room1.pgm`, `room1.yaml`
- 3D 지도: `rtabmap_room1.db`
- 블루투스 기록: `bt_logs/`

tmux 창을 그냥 닫으면 프로세스가 남는다. 꼭 `stop_all.sh`로 끈다.

> **탐색 중에 로봇을 들어서 옮기지 않는다.** 비켜 줘야 하면 바닥에서 민다.
> 로봇은 바퀴가 돈 양으로 위치를 계산하므로, 들어서 옮기면 지도상 위치가 틀어진다.
> 로봇이 완전히 막혔을 때는 명령으로 씨름하지 말고, 손으로 도크 앞에 옮겨 dock한 뒤 처음부터 다시 시작하는 게 낫다 (아래 "막힐 때" 참고).

**블루투스 결과** (`bt_logs/`)

| 파일 | 내용 |
|---|---|
| `bt_hotspot_*.json` | `first_connect`(처음 연결된 지점), `best`(신호가 가장 센 지점)의 지도 좌표 |
| `bt_log_*.csv` | 1초마다 기록한 좌표, 연결 여부, RSSI |
| `bt_events_*.log` | 연결, 끊김, 최고 신호 갱신만 |

**노트북에서 지도 보기**는 [RUN.md 5장](../robot/docs/RUN.md)에 있다.
RUN.md의 `evl@evl`과 `192.168.1.156`은 예전 Pi 기준이므로, 지금 Pi의 사용자명과 IP로 바꿔서 쓴다.

---

## 블루투스 좌표: 알아둘 점

- 신호 세기(RSSI)는 **블루투스가 연결된 동안에만** 읽힌다.
- Jetson은 **보낼 파일이 있을 때만** Pi에 연결하고, 다 보내면 바로 끊는다. 시도 간격은 10초다.
- 그래서 로봇이 움직이는 동안 RSSI 샘플이 드문드문 찍힌다. `best`는 정확히 가장 센 지점이 아니라, **샘플이 찍힌 지점들 중에서** 가장 센 곳이다.
- 정확도를 올리는 방법
  - Jetson을 `--fake --fake-interval 2`처럼 짧은 간격으로 설치해서 보낼 파일이 계속 있게 한다.
  - 로봇을 천천히 움직이거나, Jetson 근처에서 잠깐 멈추게 한다.
- RSSI는 상대값이다. 0에 가까울수록 강하다. 같은 날 같은 기기 안에서 위치끼리 비교하는 용도로 쓴다.
- `best` 좌표로 로봇을 다시 보내는 것은 **같은 지도**를 쓸 때만 맞는다. 위치 인식 모드로 켜야 한다 ([RUN.md 6장](../robot/docs/RUN.md), [7-5](../robot/docs/RUN.md)).

## 막힐 때

| 증상 | 해결 |
|---|---|
| `hostname -I`에 IP가 없음 | Wi-Fi 설정 확인 (2단계), 재부팅 |
| SSH `Connection refused` | Pi에서 `sudo systemctl enable --now ssh` |
| SSH `Host key verification failed` | 노트북에서 `ssh-keygen -R <IP>` |
| `git push`가 비밀번호를 물음 | `gh auth login` 후 다시 push |
| `docker ps`가 `permission denied` | 처음 설치 후 재접속을 안 함. `tmux kill-server` → `exit` → 다시 SSH 접속 (tmux가 켜져 있으면 재접속해도 예전 권한이 남음) |
| tmux 창마다 비밀번호를 물음 | 위와 같음 |
| `start_all.sh`: `시간 초과: 로봇 토픽 (/robot_2/odom)` | Pi나 SD카드를 바꾼 직후에 흔하다. `start_all.sh`가 로봇을 자동으로 한 번 재부팅하고 다시 기다린다. 직접 할 때는 `curl -X POST http://192.168.186.2/api/reboot` 후 **링 라이트가 흰색으로 멈출 때까지 (1~2분)** 기다린다. 재부팅 중에는 `/robot_2/cmd_vel` 등 몇 개만 보이는 게 정상. 재부팅 요청을 연달아 보내지 말 것 |
| 재부팅해도 로봇 토픽이 계속 없음 | 노트북에서 `ssh -L 8080:192.168.186.2:80 사용자명@<Pi IP>` → 브라우저 `http://localhost:8080` → Application → Configuration: Namespace `/robot_2`, RMW `rmw_fastrtps_cpp`, Domain `0` |
| 로봇이 조금 가다 멈춤, D_nav2에 `Reached the goal!` / `Goal succeeded`만 끝없이 반복 | 로봇 주변을 아직 못 봐서 생김. [RUN.md 8. 막힐 때](../robot/docs/RUN.md)의 같은 항목: explore를 켜 둔 채 제자리 한 바퀴 |
| `spin failed` / `backup failed` / `failed to create plan`이 계속 반복, 목표를 바꿔도 ABORTED | 로봇이 지도에서 "벽 속에 있다"고 착각한 상태. **명령으로 풀려고 하지 말고 물리적으로 옮긴다**: 저장 → 손으로 도크 앞 1 m 안에 놓기 → `ros2 action send_goal /robot_2/dock irobot_create_msgs/action/Dock "{}"` → 처음부터 다시 시작. 자세한 내용: [RUN.md 8장](../robot/docs/RUN.md) |
| `ping 192.168.186.2` 응답 없음 | usb0 설정 확인 ([INSTALL.md 2-2](../robot/docs/INSTALL.md)), 로봇 재부팅 |
| 카메라가 `480M` | 다른 파란 포트에 꽂기, USB-C 커넥터 뒤집기 |
| F_btlog에 `CONNECTED`가 안 뜸 | Jetson `bt-sender` 동작 확인 (`journalctl -u bt-sender -f`), 페어링 확인 |
| RSSI가 계속 비어 있음 | 연결된 동안 `sudo hcitool rssi <JETSON_MAC>`를 직접 쳐서 값이 나오는지 확인 |
| 그 밖의 문제 | [RUN.md 8. 막힐 때](../robot/docs/RUN.md) |
