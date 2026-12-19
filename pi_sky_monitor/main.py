"""CLI monitora nieba (SSH-friendly). Opcjonalnie: python main.py --gui

Przykłady:
  python main.py --source film.mp4
  python main.py --source folder_klatek/
  python main.py --live --camera 0
  python main.py --live --camera 0 --save-recording
"""

from __future__ import annotations

import argparse
import signal
import sys
from pathlib import Path

from config import CONF, DEFAULT_MODEL, FRAMES_PER_STACK, IMGSZ, OUTPUT_ROOT
from pipeline import PipelineConfig, SkyMonitorPipeline


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Stacki 1m + YOLO — offline (wideo/folder) albo live z kamery"
    )
    src = p.add_mutually_exclusive_group(required=False)
    src.add_argument(
        "--source",
        type=Path,
        help="Offline: plik wideo albo folder klatek JPG",
    )
    src.add_argument(
        "--live",
        action="store_true",
        help="Live: bierz klatki od razu z kamery (stackuj + detekcja w trakcie)",
    )
    p.add_argument(
        "--camera",
        type=int,
        default=0,
        help="Index kamery przy --live (domyślnie 0; USB/OpenCV)",
    )
    p.add_argument(
        "--camera-backend",
        choices=("auto", "opencv", "picamera2"),
        default="auto",
        help="Live: auto (OpenCV→Picamera2), opencv (USB), picamera2 (CSI na Pi)",
    )
    p.add_argument(
        "--save-recording",
        action="store_true",
        help="Przy --live zapisuj też surowe mp4 do output/.../raw/",
    )
    p.add_argument(
        "--model",
        type=Path,
        default=DEFAULT_MODEL,
        help=f"Ścieżka do best.pt (domyślnie {DEFAULT_MODEL})",
    )
    p.add_argument(
        "--output",
        type=Path,
        default=OUTPUT_ROOT,
        help=f"Folder wyników (domyślnie {OUTPUT_ROOT})",
    )
    p.add_argument("--conf", type=float, default=CONF)
    p.add_argument("--imgsz", type=int, default=IMGSZ)
    p.add_argument(
        "--n",
        type=int,
        default=FRAMES_PER_STACK,
        help=(
            f"Klatek na stack bazowy (domyślnie {FRAMES_PER_STACK} dla ekspozycji 5 s; "
            "dla 15 s użyj 2), para = 2×n ≈ 1 min"
        ),
    )
    p.add_argument(
        "--gui",
        action="store_true",
        help="Opcjonalne okno tkinter (nie używaj przez zwykłe SSH)",
    )
    return p


def run_cli(args: argparse.Namespace) -> int:
    if args.live:
        cfg = PipelineConfig(
            model_path=args.model,
            live_camera=args.camera,
            camera_backend=args.camera_backend,
            save_recording=bool(args.save_recording),
            output_root=args.output,
            frames_per_stack=args.n,
            conf=args.conf,
            imgsz=args.imgsz,
        )
    elif args.source is not None:
        cfg = PipelineConfig(
            model_path=args.model,
            source_path=args.source,
            output_root=args.output,
            frames_per_stack=args.n,
            conf=args.conf,
            imgsz=args.imgsz,
        )
    else:
        print(
            "Podaj --source PATH albo --live [--camera N]",
            file=sys.stderr,
        )
        return 2

    pipeline = SkyMonitorPipeline(
        cfg,
        on_status=lambda m: print(m, flush=True),
        on_detection=lambda d: print(
            f"  DET {d['class_name']} {d['confidence']:.2f} → {d['crop_file']}",
            flush=True,
        ),
    )

    def _handle_sig(_signum, _frame) -> None:
        print("Ctrl+C — zatrzymywanie…", flush=True)
        pipeline.stop()

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    pipeline.run_blocking()
    return 0


def run_gui() -> int:
    import tkinter as tk

    from gui import MonitorGui

    root = tk.Tk()
    MonitorGui(root)
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.gui:
        return run_gui()
    return run_cli(args)


if __name__ == "__main__":
    raise SystemExit(main())
