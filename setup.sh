#!/usr/bin/env bash
# =============================================================================
# setup.sh  —  새 Pi 5 (Ubuntu 24.04)를 한 번에 세팅
#
# 실행 위치: Pi 호스트, repo 폴더에서, 일반 사용자로 (sudo 붙이지 말 것)
#
#   ./setup.sh                          # 도구 설치 + ~/robot2 링크 + Docker 이미지 빌드 + 컨테이너
#   ./setup.sh --usb0                   # 위 + Create 3 USB 네트워크 설정 (끝나면 재부팅 필요)
#   ./setup.sh --bt-allow <JETSON_MAC>  # 위 + 블루투스 수신 서비스 설치 (페어링은 먼저 따로)
#   ./setup.sh --rebuild                # Dockerfile이 바뀌었을 때: 이미지와 컨테이너를 새로 만듦
#   ./setup.sh --no-docker              # Docker 빌드·컨테이너는 건너뜀 (블루투스만 쓸 때)
#
# 여러 번 실행해도 된다. 이미 된 단계는 건너뛴다.
# 이미지 빌드는 처음에 20~40분 걸린다. tmux 밖에서 실행하면 tmux 세션 "setup"을 스스로 열어
# 그 안에서 돌기 때문에 SSH가 끊겨도 계속된다.
#   잠깐 나가기: Ctrl+b 다음 d   /   다시 보기: tmux attach -t setup
# =============================================================================
set -euo pipefail

REPO="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
ROBOT_DIR="$REPO/robot"
LINK="$HOME/robot2"
IMAGE=create3-slam:latest
CONTAINER=create3-slam

DO_USB0=0
DO_DOCKER=1
REBUILD=0
BT_ALLOW=""
ORIG_ARGS=("$@")   # 아래 옵션 처리에서 shift로 비워지므로, tmux로 다시 실행할 때 쓸 원래 인자를 저장

usage() { sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'; exit 0; }
while [ $# -gt 0 ]; do
  case "$1" in
    --usb0)       DO_USB0=1; shift ;;
    --bt-allow)   BT_ALLOW="${2:?--bt-allow 뒤에 Jetson MAC을 넣으세요}"; shift 2 ;;
    --rebuild)    REBUILD=1; shift ;;
    --no-docker)  DO_DOCKER=0; shift ;;
    -h|--help)    usage ;;
    *) echo "알 수 없는 옵션: $1 (--help 참고)"; exit 1 ;;
  esac
done

step() { printf '\n\033[1;36m[setup] %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m  ✓ %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m  ! %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m  ✗ %s\033[0m\n' "$*" >&2; exit 1; }

# SSH가 끊겨도 계속되도록, tmux 밖에서 실행하면 tmux 세션 "setup" 안에서 스스로 다시 실행한다.
if [ -z "${TMUX:-}" ] && [ -z "${SETUP_NO_TMUX:-}" ] && command -v tmux >/dev/null 2>&1; then
  if tmux has-session -t setup 2>/dev/null; then
    echo "이미 setup 세션이 있습니다. 들어가기: tmux attach -t setup"
    echo "(새로 하려면 그 안에서 exit 한 뒤 다시 ./setup.sh)"
    exit 1
  fi
  echo "tmux 세션 'setup' 안에서 실행합니다. SSH가 끊기면 다시 접속해서: tmux attach -t setup"
  sleep 2
  exec tmux new -s setup "$(printf '%q ' "$0" "${ORIG_ARGS[@]}"); echo; echo '끝. 이 창을 닫으려면 Enter'; read -r _"
fi

[ "$(id -u)" -ne 0 ] || die "sudo 없이 일반 사용자로 실행하세요: ./setup.sh (필요할 때 sudo 비밀번호를 묻습니다)"
[ -d "$ROBOT_DIR" ] || die "$ROBOT_DIR 가 없습니다. repo 폴더 안의 setup.sh를 실행하세요."

NEED_REBOOT=0
NEED_RELOGIN=0

# ---------- 1. 기본 도구 ----------
step "1/6 기본 도구 설치"
PKGS="git gh tmux docker.io bluez libbluetooth-dev usbutils iputils-ping"
sudo apt-get update -qq
# shellcheck disable=SC2086
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $PKGS
ok "설치됨: $PKGS"
if ! command -v hcitool >/dev/null && ! command -v btmgmt >/dev/null; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq bluez-deprecated 2>/dev/null \
    && ok "bluez-deprecated 설치 (hcitool)" \
    || warn "hcitool/btmgmt가 없습니다. 블루투스 신호 세기 기록이 비어 있을 수 있습니다."
fi
sudo systemctl enable --now docker >/dev/null 2>&1 || true
sudo systemctl enable --now bluetooth >/dev/null 2>&1 || true

# ---------- 2. docker 그룹 ----------
step "2/6 docker 권한"
if id -nG "$USER" | tr ' ' '\n' | grep -qx docker; then
  ok "$USER 는 이미 docker 그룹"
else
  sudo usermod -aG docker "$USER"
  NEED_RELOGIN=1
  ok "$USER 를 docker 그룹에 추가 (다음 로그인부터 sudo 없이 docker 사용)"
fi
# 이번 실행에서는 그룹이 아직 적용 안 됐을 수 있으니 필요하면 sudo로
if docker ps >/dev/null 2>&1; then D=docker; else D="sudo docker"; fi

# ---------- 3. ~/robot2 링크 + 실행 권한 ----------
step "3/6 ~/robot2 링크"
if [ -L "$LINK" ]; then
  if [ "$(readlink -f "$LINK")" = "$(readlink -f "$ROBOT_DIR")" ]; then
    ok "$LINK -> $ROBOT_DIR (이미 있음)"
  else
    warn "$LINK 가 다른 곳을 가리킵니다: $(readlink -f "$LINK"). 바꾸려면: ln -sfn $ROBOT_DIR $LINK"
  fi
elif [ -e "$LINK" ]; then
  warn "$LINK 가 이미 폴더/파일로 있습니다. 건드리지 않습니다. 예전 것을 옮긴 뒤: ln -s $ROBOT_DIR $LINK"
else
  ln -s "$ROBOT_DIR" "$LINK"
  ok "$LINK -> $ROBOT_DIR"
fi
chmod +x "$ROBOT_DIR"/scripts/*.sh "$ROBOT_DIR"/docker/*.sh "$REPO"/pi/install.sh "$REPO"/jetson/install.sh 2>/dev/null || true

# ---------- 4. Create 3 USB 네트워크 (usb0) ----------
step "4/6 Create 3 USB 네트워크 (usb0)"
if [ "$DO_USB0" -eq 1 ]; then
  CFG=/boot/firmware/config.txt
  CMD=/boot/firmware/cmdline.txt
  NP=/etc/netplan/60-usb0.yaml
  [ -f "$CFG" ] && [ -f "$CMD" ] || die "$CFG / $CMD 가 없습니다. Raspberry Pi용 Ubuntu가 맞나요?"
  STAMP=$(date +%Y%m%d_%H%M%S)

  if grep -q '^dtoverlay=dwc2,dr_mode=peripheral' "$CFG"; then
    ok "config.txt: 이미 설정됨"
  else
    sudo cp "$CFG" "$CFG.bak_$STAMP"
    echo 'dtoverlay=dwc2,dr_mode=peripheral' | sudo tee -a "$CFG" >/dev/null
    NEED_REBOOT=1; ok "config.txt에 dtoverlay 추가 (백업: $CFG.bak_$STAMP)"
  fi

  if grep -q 'modules-load=dwc2,g_ether' "$CMD"; then
    ok "cmdline.txt: 이미 설정됨"
  else
    grep -q 'rootwait' "$CMD" || die "cmdline.txt에 rootwait가 없습니다. INSTALL.md 2-2를 보고 직접 고치세요."
    sudo cp "$CMD" "$CMD.bak_$STAMP"
    sudo sed -i '1 s/rootwait/rootwait modules-load=dwc2,g_ether/' "$CMD"
    NEED_REBOOT=1; ok "cmdline.txt에 modules-load 추가 (백업: $CMD.bak_$STAMP)"
  fi

  if [ -f "$NP" ]; then
    ok "$NP: 이미 있음"
  else
    sudo tee "$NP" >/dev/null <<'EOF'
network:
  version: 2
  ethernets:
    usb0:
      dhcp4: false
      addresses: [192.168.186.3/24]
      optional: true
EOF
    sudo chmod 600 "$NP"
    sudo netplan apply 2>/dev/null || true
    NEED_REBOOT=1; ok "$NP 생성 (usb0 = 192.168.186.3)"
  fi
else
  if ping -c 1 -W 2 192.168.186.2 >/dev/null 2>&1; then
    ok "로봇 응답 있음 (192.168.186.2)"
  else
    warn "건너뜀. 로봇에 연결한 Pi라면 ./setup.sh --usb0 로 설정하세요 (끝나면 재부팅)."
  fi
fi

# ---------- 5. Docker 이미지 + 컨테이너 ----------
step "5/6 Docker 이미지와 컨테이너"
if [ "$DO_DOCKER" -eq 0 ]; then
  warn "--no-docker: 건너뜀"
else
  if [ "$REBUILD" -eq 1 ] || ! $D image inspect "$IMAGE" >/dev/null 2>&1; then
    echo "  이미지 빌드 시작 (처음엔 20~40분)…"
    (cd "$ROBOT_DIR" && $D build -t "$IMAGE" -f docker/Dockerfile .)
    ok "이미지 $IMAGE 빌드 완료"
  else
    ok "이미지 $IMAGE 이미 있음 (새로 빌드: --rebuild)"
  fi

  if $D container inspect "$CONTAINER" >/dev/null 2>&1; then
    if [ "$REBUILD" -eq 1 ]; then
      OLD="${CONTAINER}-old-$(date +%Y%m%d_%H%M%S)"
      $D stop "$CONTAINER" >/dev/null 2>&1 || true
      $D rename "$CONTAINER" "$OLD"
      $D update --restart=no "$OLD" >/dev/null 2>&1 || true
      ok "기존 컨테이너를 $OLD 로 이름 바꿔 보관 (필요 없으면: $D rm $OLD)"
    else
      ok "컨테이너 $CONTAINER 이미 있음"
    fi
  fi
  if ! $D container inspect "$CONTAINER" >/dev/null 2>&1; then
    # run_container.sh는 sudo 여부를 스스로 판단한다
    "$ROBOT_DIR/docker/run_container.sh"
    ok "컨테이너 $CONTAINER 생성"
  fi
fi

# ---------- 6. 블루투스 수신 서비스 ----------
step "6/6 블루투스 수신 서비스"
if [ -n "$BT_ALLOW" ]; then
  (cd "$REPO/pi" && ./install.sh --allow "$BT_ALLOW")
  ok "bt-receiver 설치 (허용: $BT_ALLOW)"
else
  warn "건너뜀. Jetson과 페어링한 뒤: ./setup.sh --bt-allow <JETSON_MAC>  (또는 pi/install.sh)"
fi

# ---------- 요약 ----------
step "완료"
# 바깥(공유기)으로 나가는 주소. hostname -I의 첫 번째는 docker(172.17.x)나 usb0일 수 있어서 쓰지 않는다.
PI_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')"
echo "  Pi IP:          ${PI_IP:-알 수 없음 (hostname -I 로 확인)}"
echo "  블루투스 MAC:   $(bluetoothctl show 2>/dev/null | awk '/^Controller/{print $2; exit}')"
if [ "$NEED_REBOOT" -eq 1 ]; then
  warn "usb0 설정을 적용하려면 재부팅: sudo reboot  → 다시 접속 후 ping -c 3 192.168.186.2"
fi
# 지금 이 터미널(과 그 tmux)에 docker 그룹이 아직 없으면, 재접속 안내를 크게 띄운다.
# (그룹은 로그인할 때만 읽히므로 처음 설치한 사람은 누구나 한 번 필요하다)
if [ "$NEED_RELOGIN" -eq 1 ] || ! id -nG | tr ' ' '\n' | grep -qx docker; then
  printf '\n\033[1;41;97m%s\033[0m\n' "  ⚠ 꼭 한 번: 다시 로그인해야 docker를 sudo 없이 쓸 수 있습니다  "
  cat <<'EOF'
     1) tmux kill-server     ← tmux도 예전 권한으로 떠 있으므로 같이 정리
     2) exit                 ← SSH 끊기
     3) 다시 ssh 접속
     4) docker ps            ← 에러 없이 목록이 나오면 OK
  안 하면: docker 명령이 "permission denied", start_all.sh가 창마다 비밀번호를 묻습니다.
EOF
fi
echo
echo "  다음: 카메라 확인  lsusb -t | grep -B2 -i video   (5000M 이면 OK)"
echo "        맵 만들기    cd ~/robot2 && ./scripts/start_all.sh"
