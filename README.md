# bt-weather-transfer

Store-and-forward file transfer over Bluetooth, with end-to-end verification.

A weather-station machine (currently a Jetson writing fake data) keeps CSV files
in a queue. A Raspberry Pi 5 rides on a robot; whenever it comes within
Bluetooth range, the queued files are sent to it. Every file is checked with
SHA-256 and a sequence number, so the Pi only keeps complete, unaltered data,
and both sides keep a log that can be reconciled afterwards.

```
Weather station (Jetson)                               Robot (Raspberry Pi 5)
sensor / fake_weather.py -> outbox/
bt_sender.py             -> queue/  --- Bluetooth RFCOMM --->  bt_receiver.py
  Pi out of range: files wait,                                   -> raw/  (verified, read-only)
  retried every 10 s                                             -> received_log.csv
                          <- sent/   <------- OK / NG ---------
                             sent_log.csv
```

Nothing needs a terminal left open: both ends run as systemd services, start
at boot, and restart themselves if they stop.

## What is checked

| Check | How | What it catches |
|---|---|---|
| Content is identical | SHA-256 of the whole file, computed by the sender and re-computed by the Pi | Any changed byte |
| Failed transfers are retried | Pi replies `OK` or `NG` (stop-and-wait ARQ); `NG` is resent up to 3 times | Corrupted transfers |
| Nothing missing or doubled | Every file carries a sequence number | Duplicates (`DUP`), gaps (`GAP`) |
| Half-sent files never count | Pi writes to `incoming/*.part` and moves to `raw/` only after the hash matches | Connection dropped mid-file |
| Whole history matches | `tools/verify_transfer.py` reconciles both logs and re-hashes `raw/` | Lost records, files changed on disk later |

**Setting up a new Raspberry Pi from a blank SD card (Korean, step by step):** [docs/NEW_PI_SETUP.md](docs/NEW_PI_SETUP.md) — or just run `./setup.sh` on the Pi (`--help` for options)

## Requirements

On both machines (Ubuntu / Raspberry Pi OS / JetPack):

```bash
sudo apt update
sudo apt install bluetooth bluez libbluetooth-dev
python3 -c "import socket; print(socket.AF_BLUETOOTH)"   # prints a number -> OK
```

Only the Python standard library is used; there is nothing to `pip install`.

## 1. Pair the two machines (once)

> Step-by-step pairing in Korean, with the problems we actually hit (sender blocking discovery, half-pairing, discoverable timeout, range, re-flashed SD card) and fixes: [docs/NEW_PI_SETUP.md §9](docs/NEW_PI_SETUP.md#9-블루투스-선택-좌표-기록이나-파일-전송을-쓸-때)

Find each machine's Bluetooth MAC with `bluetoothctl show` (the `Controller` line).

On the **Pi**:
```
bluetoothctl
power on
agent on
default-agent
pairable on
discoverable on
```
Leave it open. On the **Jetson**:
```
bluetoothctl
power on
agent on
default-agent
scan on            # wait until the Pi's MAC appears
scan off
pair <PI_MAC>
trust <PI_MAC>
```
Answer `yes` on both sides if asked to confirm a passkey. Back on the **Pi**:
```
trust <JETSON_MAC>
discoverable off
exit
```
Check with `bluetoothctl info <OTHER_MAC>` on each side: `Paired: yes`, `Trusted: yes`.

To start Bluetooth automatically at boot, make sure `/etc/bluetooth/main.conf`
contains `AutoEnable=true` under `[Policy]` (not commented out).

## 2. Install

Run as your normal user, not with `sudo`. The scripts ask for sudo themselves.

**Pi (receiver):**
```bash
git clone https://github.com/djunepark0323/BT-weather-transfer.git
cd BT-weather-transfer/pi
./install.sh --allow <JETSON_MAC>
```

**Jetson (sender), with fake weather data for testing:**
```bash
git clone https://github.com/djunepark0323/BT-weather-transfer.git
cd BT-weather-transfer/jetson
./install.sh --pi <PI_MAC> --fake --fake-interval 10
```

Leave out `--fake` once a real sensor is writing CSVs into `~/bt_out/outbox/`.
Add `--dry-run` to either script to print the service files without installing anything.

## 3. Watch it work

| Where | Command |
|---|---|
| Pi, live | `journalctl -u bt-receiver -f` |
| Pi, received files | `ls ~/bt_data/raw` |
| Pi, transfer record | `column -s, -t ~/bt_data/received_log.csv \| less -S` |
| Jetson, live | `journalctl -u bt-sender -f` |
| Jetson, waiting to send | `ls ~/bt_out/queue` |
| Jetson, confirmed by the Pi | `ls ~/bt_out/sent` |

Typical log lines:
```
# Jetson
QUEUED seq=12 weather_20261208_101500.csv
Pi not reachable (...); 3 file(s) waiting, will keep trying
Pi in range, sending 3 file(s)
SENT   seq=12 weather_20261208_101500.csv (612 bytes) sha256=54dccb894ae7...

# Pi
Connected: 58:02:05:BD:D7:F8
OK  seq=12 weather_20261208_101500.csv (612 bytes) sha256=54dccb894ae7... -> /home/evl/bt_data/raw/00000012_weather_20261208_101500.csv
```

To test range behaviour, move the Pi away (Classic Bluetooth reaches roughly
10 m indoors) or run `bluetoothctl power off` on it for a minute, then turn it
back on: the queued files arrive together.

## 4. Sending your own files

Copy any file into the outbox; the sender picks it up within 10 seconds:
```bash
cp weather_data.csv ~/bt_out/outbox/
```
A program that writes into the outbox should write to a name ending in `.tmp`
first and rename it when complete, so a half-written file is never sent.
`fake_weather.py` shows how.

## 5. Prove the transfer was complete

Copy the Jetson's log to the Pi, then reconcile:
```bash
scp <jetson_user>@<jetson_ip>:~/bt_out/sent_log.csv /tmp/
python3 tools/verify_transfer.py /tmp/sent_log.csv ~/bt_data/received_log.csv --raw ~/bt_data/raw
```
```
Files confirmed by the Jetson (OK):  120
Files stored on the Pi (OK):         120
SHA-256 match:                       120 / 120
raw/ files re-hashed:                120 (0 changed)

ALL MATCH: every file the Jetson sent arrived on the Pi with an identical SHA-256.
```
Any single file can also be checked by hand: `sha256sum` on both machines
must print the same 64 characters.

## 6. Failure tests

`tools/test_send.py` sends one file with a chosen sequence number and can break
it on purpose. Run the tests against a temporary receiver so they never mix
with the real record:

```bash
# Pi: pause the service and start a throw-away receiver
sudo systemctl stop bt-receiver
python3 pi/bt_receiver.py --allow <JETSON_MAC> --base /tmp/bt_test

# Jetson: pause the sender so it doesn't connect in the middle
sudo systemctl stop bt-sender
```

| Command (on the Jetson) | Expected on the Pi |
|---|---|
| `python3 tools/test_send.py --bt <PI_MAC> --seq 1 f.csv` | `OK` |
| same command again | `DUP` (discarded, still replies OK) |
| `... --seq 2 --corrupt f.csv` | `NG`, nothing stored |
| `... --seq 2 --cut f.csv` | connection lost, nothing stored |
| `... --seq 5 f.csv` | `GAP` warning for 2-4, file stored |

Afterwards stop the test receiver (`Ctrl+C`) and restart both services
(`sudo systemctl start bt-receiver` / `bt-sender`).

The same tests run without any Bluetooth hardware by using TCP on one machine:
`--tcp 5555` on both `bt_receiver.py` and `test_send.py` instead of `--allow` / `--bt`.

## Updating and removing

```bash
git pull
sudo systemctl restart bt-receiver          # Pi
sudo systemctl restart bt-sender            # Jetson (and fake-weather if used)

./install.sh --uninstall                    # removes the service(s); data is kept
```

## Folder layout

```
pi/       bt_receiver.py, install.sh
jetson/   bt_sender.py, fake_weather.py, install.sh
tools/    test_send.py, verify_transfer.py

Pi data (~/bt_data)          Jetson data (~/bt_out)
  raw/                         outbox/    put files to send here
  incoming/   (empty when idle)   queue/     numbered, waiting for the Pi
  received_log.csv             sent/      confirmed by the Pi
                               sent_log.csv
                               next_seq.txt
```

`received_log.csv` is also how the Pi remembers the last sequence number
across reboots. Don't delete it unless you are starting over, in which case
remove the whole `~/bt_data` on the Pi **and** `~/bt_out` on the Jetson
together. If only the Jetson side is reset, the Pi notices (`SEQ_RESET`) and
keeps the new files under a distinct name instead of discarding them.

## Protocol

One RFCOMM connection (channel 1) can carry several files, one after another.
All integers are big-endian.

```
sender -> [seq: 8 bytes][name length: 4 bytes][name: UTF-8][size: 8 bytes][sha256: 32 bytes][data: size bytes]
Pi     -> "OK" | "NG"
```

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Sender: `Connection refused` | Receiver not running on the Pi (`systemctl status bt-receiver`) |
| Sender: `Host is down` / `No route to host` / timed out | Pi out of range, Bluetooth off, or wrong `--pi` MAC |
| Pi: `Rejected connection from unauthorized device XX:...` | That MAC isn't in `--allow`; re-run `install.sh --allow XX:...` |
| Pi: `Connection reset by peer` right after `OK` | Normal for RFCOMM when the sender hangs up |
| `No space left on device` | Check `df -h /`; a runaway log (`/var/log/syslog`) or a large map/database file is the usual cause |
