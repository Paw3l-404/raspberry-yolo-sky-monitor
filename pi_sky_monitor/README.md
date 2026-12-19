# Sky Monitor (CLI / Raspberry Pi)

Pipeline: **klatki → stacki 1m → YOLO → foldery po datach**.

Działa przez **SSH (CLI)**. GUI jest opcjonalne (`--gui`) i nie nadaje się do zwykłego SSH.

## Tryby źródła

| Tryb | Komenda | Opis |
|------|---------|------|
| Offline wideo | `--source film.mp4` | Jak dotychczas |
| Offline klatki | `--source folder/` | Folder JPG |
| **Live** | `--live --camera 0` | Klatki od razu z kamery, stack + detekcja w trakcie |
| Live + nagranie | `--live --save-recording` | Dodatkowo surowe `output/.../raw/*.mp4` |

```text
output/
  2026-11-21/
    stacks/
    detections/meteor|satelita|...
    raw/                 # tylko przy --save-recording
    events.jsonl
```

## PC

```bat
cd pi_sky_monitor
python -m pip install -r requirements.txt
copy ...\best.pt weights\best.pt

python main.py --source "C:\path\film.mp4"
python main.py --live --camera 0 --save-recording
```

Stop live: **Ctrl+C**.

## Raspberry Pi (SSH)

```bash
scp -r pi_sky_monitor pi@IP:~/
ssh pi@IP
cd ~/pi_sky_monitor
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# best.pt już w weights/

# offline
python main.py --source ~/nagrania/niebo.mp4 --model weights/best.pt

# live — kamera CSI (ribbon) na Pi:
python main.py --live --camera-backend picamera2 --model weights/best.pt --save-recording
```

Na Pi masz **CSI (unicam `/dev/video0`)** — zwykłe OpenCV często otwiera urządzenie, ale **nie czyta klatek**. Użyj Picamera2:

```bash
sudo apt install -y python3-picamera2
# venv musi widzieć pakiety systemowe (albo zrób nowy):
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
```

USB webcam: `--camera-backend opencv --camera 0`.

## Parametry

```bash
python main.py --live --camera 0 --conf 0.25 --imgsz 640 --output ./output
```

| Flaga | Znaczenie |
|-------|-----------|
| `--model` | ścieżka do `.pt` (wymiana modelu bez zmiany kodu) |
| `--conf` | próg detekcji |
| `--imgsz` | rozmiar YOLO |
| `--output` | katalog wyników |
| `--gui` | okno tkinter (PC/VNC, nie SSH) |

## Uwagi

- Live ≠ YOLO na każdej klatce: zbierane są klatki, co 6 powstaje stack, pary ≈ 1 min, potem detekcja.
- Na słabym Pi trzymaj `imgsz=640` i `yolov8n`.
- Panel web — kolejny krok; na razie SSH + foldery + `events.jsonl`.
