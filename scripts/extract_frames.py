"""Rozkłada jeden film na osobne klatki (JPEG).

Data / nazwa nagrania jest w nazwie pliku i w nazwie podfolderu.
Uruchamiaj z folderu projektu, np.:
  python extract_frames.py --source filmy/wejsciowe/niebo_2026-09-08_19-39.mp4
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import cv2


VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".m4v"}


def extract_recording_tag(source: Path) -> str:
    stem = source.stem
    tag = re.sub(r"[^\w\-]+", "_", stem, flags=re.UNICODE).strip("_")
    return tag or "nagranie"


def main() -> None:
    parser = argparse.ArgumentParser(description="Rozkład filmu na klatki")
    parser.add_argument(
        "--source",
        type=Path,
        required=True,
        help="Ścieżka do jednego pliku wideo",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("filmy/klatki"),
        help="Folder wynikowy (powstanie podfolder z nazwą nagrania)",
    )
    parser.add_argument(
        "--every",
        type=int,
        default=1,
        help="Zapisuj co N-tą klatkę (domyślnie każdą)",
    )
    parser.add_argument(
        "--max-frames",
        type=int,
        default=0,
        help="Limit klatek (0 = bez limitu), przydatne do testu",
    )
    args = parser.parse_args()

    source = args.source
    if not source.is_file():
        raise SystemExit(f"Brak pliku: {source}")
    if source.suffix.lower() not in VIDEO_EXTS:
        raise SystemExit(f"To nie wygląda na wideo: {source}")
    if args.every < 1:
        raise SystemExit("--every musi być >= 1")

    tag = extract_recording_tag(source)
    out_dir = args.out / tag
    out_dir.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(str(source))
    if not cap.isOpened():
        raise SystemExit(f"Nie można otworzyć: {source}")

    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    print(f"Film: {source.name}")
    print(f"Tag:  {tag}")
    print(f"Klatki (meta): {total}, FPS: {fps:.3f}")
    print(f"Zapis co {args.every}. klatkę")
    print(f"Wyjście: {out_dir.resolve()}")

    frame_idx = 0
    saved = 0

    while True:
        ok, frame = cap.read()
        if not ok:
            break

        if frame_idx % args.every == 0:
            name = f"{tag}_frame_{frame_idx:05d}.jpg"
            out_path = out_dir / name
            cv2.imwrite(str(out_path), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
            saved += 1

            if saved % 50 == 0:
                print(f"  zapisano {saved} (klatka {frame_idx}/{total})")

            if args.max_frames and saved >= args.max_frames:
                break

        frame_idx += 1

    cap.release()
    print(f"Gotowe: {saved} klatek w {out_dir.resolve()}")


if __name__ == "__main__":
    main()
