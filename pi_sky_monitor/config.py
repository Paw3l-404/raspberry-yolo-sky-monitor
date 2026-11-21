"""Domyślna konfiguracja monitora nieba."""

from __future__ import annotations

from pathlib import Path

# Katalog roboczy programu (tu powstanie output/)
ROOT = Path(__file__).resolve().parent
OUTPUT_ROOT = ROOT / "output"

# Stackowanie jak w make_max_stacks: N klatek → max, potem pary nachodzące ≈ 1 min
FRAMES_PER_STACK = 6
MAKE_PAIRS = True  # (1+2), (2+3), ... → n12_pair

# Detekcja
DEFAULT_MODEL = ROOT / "weights" / "best.pt"
IMGSZ = 640
CONF = 0.25
IOU = 0.45

# Klasy (zgodne z treningiem; YOLO names z .pt nadpiszą to przy starcie)
CLASS_NAMES = {
    0: "meteor",
    1: "satelita",
    2: "flara satelitarna",
    3: "samolot",
}

# Zapis wycinków
CROP_PAD = 0.15  # zapas wokół boxa
MIN_CROP_PX = 16
JPEG_QUALITY = 90
