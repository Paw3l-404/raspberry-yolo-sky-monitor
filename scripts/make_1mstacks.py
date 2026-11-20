"""Buduje stacki max z filmów według schematu promotora:

1) Grupuje klatki po N (domyślnie 6 → 6×5 s = 30 s) i liczy max.
2) Łączy kolejne stacki w pary z nakładaniem: (1+2), (2+3), (3+4), ...
   Dzięki temu obiekt na granicy dwóch okien 30 s nie ginie.
   Para = 12 klatek ≈ 60 s → folder wynikowy stacki_1m.

Wyjście: filmy/stacki_1m/<data_nagrania>/*.jpg

Przykłady:
  python make_max_stacks.py
  python make_max_stacks.py --source filmy/wejsciowe/new --skip-existing
  python make_max_stacks.py --source film.mp4 --no-pair   # tylko stacki 30 s, bez par
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import cv2
import numpy as np

VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".m4v"}


def extract_recording_tag(source: Path) -> str:
    """Tag z nazwy pliku, np. niebo_2026-09-09_19-53."""
    stem = source.stem
    tag = re.sub(r"[^\w\-]+", "_", stem, flags=re.UNICODE).strip("_")
    return tag or "nagranie"


def save_stack(
    stack: np.ndarray,
    out_dir: Path,
    tag: str,
    stack_id: int,
    frame_start: int,
    frame_end: int,
    n: int,
    paired: bool,
) -> Path:
    kind = "pair" if paired else "base"
    name = (
        f"{tag}_stack_{stack_id:05d}_f{frame_start:05d}-{frame_end:05d}"
        f"_n{n}_{kind}.jpg"
    )
    out_path = out_dir / name
    cv2.imwrite(str(out_path), stack, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    return out_path


def list_videos(source: Path) -> list[Path]:
    if source.is_file():
        return [source]
    if not source.is_dir():
        raise SystemExit(f"Brak ścieżki: {source}")

    videos = sorted(
        p for p in source.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS
    )
    if not videos:
        raise SystemExit(f"Brak plików wideo w: {source}")
    return videos


def build_base_stacks(
    source: Path, n: int
) -> tuple[list[np.ndarray], list[tuple[int, int]], str, int]:
    """Zwraca listę stacków bazowych (max z N klatek) + zakresy klatek."""
    tag = extract_recording_tag(source)
    cap = cv2.VideoCapture(str(source))
    if not cap.isOpened():
        print(f"  POMINIĘTO (nie otwarto): {source.name}")
        return [], [], tag, 0

    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    print(f"Film: {source.name}")
    print(f"Tag:  {tag}")
    print(f"Klatki: {total}, FPS: {fps:.3f}, N={n} (bazowy stack ~{n * 5}s przy 5s/klatka)")

    buf: list[np.ndarray] = []
    frame_idx = 0
    frame_start = 0
    stacks: list[np.ndarray] = []
    ranges: list[tuple[int, int]] = []

    while True:
        ok, frame = cap.read()
        if not ok:
            break

        if not buf:
            frame_start = frame_idx
        buf.append(frame.astype(np.float32))
        frame_idx += 1

        if len(buf) == n:
            stack = np.max(np.stack(buf, axis=0), axis=0).astype(np.uint8)
            frame_end = frame_idx - 1
            stacks.append(stack)
            ranges.append((frame_start, frame_end))
            buf.clear()
            if len(stacks) % 20 == 0:
                print(f"  bazowych stacków: {len(stacks)} (klatka {frame_idx}/{total})")

    if buf:
        stack = np.max(np.stack(buf, axis=0), axis=0).astype(np.uint8)
        frame_end = frame_idx - 1
        stacks.append(stack)
        ranges.append((frame_start, frame_end))

    cap.release()
    print(f"  bazowych stacków łącznie: {len(stacks)}")
    return stacks, ranges, tag, total


def process_video(
    source: Path,
    out_root: Path,
    n: int,
    pair: bool,
) -> int:
    stacks, ranges, tag, _total = build_base_stacks(source, n)
    if not stacks:
        return 0

    out_dir = out_root / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Wyjście: {out_dir.resolve()}")

    saved = 0

    if not pair:
        for i, (stack, (f0, f1)) in enumerate(zip(stacks, ranges)):
            save_stack(stack, out_dir, tag, i, f0, f1, n, paired=False)
            saved += 1
        print(f"Gotowe: {saved} stacków bazowych (bez par) z {source.name}\n")
        return saved

    # Pary z nakładaniem: (0,1), (1,2), (2,3), ...
    if len(stacks) == 1:
        f0, f1 = ranges[0]
        save_stack(stacks[0], out_dir, tag, 0, f0, f1, n, paired=False)
        print(
            f"Gotowe: 1 stack (za mało bazowych do pary) z {source.name}\n"
        )
        return 1

    for i in range(len(stacks) - 1):
        paired = np.maximum(stacks[i], stacks[i + 1])
        f0 = ranges[i][0]
        f1 = ranges[i + 1][1]
        # para obejmuje 2 okna po n klatek (z nakładaniem czasowym sąsiadów)
        save_stack(
            paired,
            out_dir,
            tag,
            i,
            f0,
            f1,
            n * 2,
            paired=True,
        )
        saved += 1
        if (i + 1) % 20 == 0 or i == len(stacks) - 2:
            print(f"  zapisanych par: {saved}/{len(stacks) - 1}")

    print(
        f"Gotowe: {saved} stacków-par "
        f"(z {len(stacks)} bazowych ×{n} klatek) z {source.name}\n"
    )
    return saved


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Max-stack: N klatek (domyślnie 6), potem pary 12,23,34... → stacki_1m"
        )
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("filmy/wejsciowe"),
        help="Folder z filmami albo pojedynczy plik wideo",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("filmy/stacki_1m"),
        help="Folder wynikowy (podfolder na każde nagranie)",
    )
    parser.add_argument(
        "--n",
        type=int,
        default=6,
        help="Ile klatek na jeden stack bazowy (6 × 5s = 30s)",
    )
    parser.add_argument(
        "--no-pair",
        action="store_true",
        help="Nie łącz w pary — zapisz tylko stacki bazowe (30s)",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="Pomiń film, jeśli jego podfolder wynikowy już ma jpg",
    )
    args = parser.parse_args()

    videos = list_videos(args.source)
    print(f"Znaleziono {len(videos)} film(ów) w {args.source.resolve()}")
    print(f"Wyjście:  {args.out.resolve()}")
    print(f"N={args.n}, pary={'NIE' if args.no_pair else 'TAK (12,23,34,...)'}\n")

    total_stacks = 0
    pair = not args.no_pair

    for i, video in enumerate(videos, start=1):
        print(f"=== [{i}/{len(videos)}] ===")
        tag = extract_recording_tag(video)
        existing = args.out / tag
        if args.skip_existing and existing.is_dir() and any(existing.glob("*.jpg")):
            print(f"Pomijam (już są stacki): {video.name}\n")
            continue
        total_stacks += process_video(video, args.out, args.n, pair=pair)

    print(f"Wszystkie filmy: łącznie {total_stacks} zapisanych stacków.")


if __name__ == "__main__":
    main()
