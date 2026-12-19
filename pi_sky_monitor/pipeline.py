"""Pipeline: źródło klatek → stacki 1m → YOLO → foldery po datach/klasach.

Źródła:
- plik wideo (offline)
- folder klatek (offline)
- kamera live (klatki od razu z „nagrywania”)
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

import cv2
import numpy as np

from config import (
    CLASS_NAMES,
    CONF,
    CROP_PAD,
    FRAMES_PER_STACK,
    IMGSZ,
    IOU,
    JPEG_QUALITY,
    MAKE_PAIRS,
    MIN_CROP_PX,
    OUTPUT_ROOT,
)

VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".m4v"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

StatusCb = Callable[[str], None]
DetectionCb = Callable[[dict], None]


@dataclass
class PipelineConfig:
    model_path: Path
    # dokładnie jedno z: source_path (plik/folder) albo live_camera
    source_path: Path | None = None
    live_camera: int | None = None  # np. 0 = /dev/video0 albo kamera USB
    # auto | opencv | picamera2 — na Pi CSI (unicam) zwykle trzeba picamera2
    camera_backend: str = "auto"
    save_recording: bool = False  # przy live zapisuj też surowe mp4
    output_root: Path = field(default_factory=lambda: OUTPUT_ROOT)
    frames_per_stack: int = FRAMES_PER_STACK
    make_pairs: bool = MAKE_PAIRS
    conf: float = CONF
    iou: float = IOU
    imgsz: int = IMGSZ
    class_names: dict[int, str] = field(default_factory=lambda: dict(CLASS_NAMES))

    def validate(self) -> None:
        has_path = self.source_path is not None
        has_cam = self.live_camera is not None
        if has_path == has_cam:
            raise ValueError("Podaj albo --source (plik/folder), albo --live/--camera")
        if self.source_path is not None and not self.source_path.exists():
            raise FileNotFoundError(f"Brak źródła: {self.source_path}")


@dataclass
class DetectionEvent:
    time: str
    date: str
    class_id: int
    class_name: str
    confidence: float
    box_xyxy: list[float]
    stack_file: str
    crop_file: str
    session: str


def _safe_name(text: str) -> str:
    tag = re.sub(r"[^\w\-]+", "_", text, flags=re.UNICODE).strip("_")
    return tag or "session"


def session_tag(cfg: PipelineConfig) -> str:
    if cfg.live_camera is not None:
        return datetime.now().strftime("niebo_%Y-%m-%d_%H-%M")
    assert cfg.source_path is not None
    if cfg.source_path.is_file():
        return _safe_name(cfg.source_path.stem)
    return _safe_name(cfg.source_path.name)


def list_image_paths(folder: Path) -> list[Path]:
    return sorted(
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    )


def max_stack(frames: list[np.ndarray]) -> np.ndarray:
    if not frames:
        raise ValueError("Brak klatek do stacka")
    arr = np.stack(frames, axis=0)
    return np.max(arr, axis=0)


def pair_stacks(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.maximum(a, b)


def save_jpeg(path: Path, image_bgr: np.ndarray, quality: int = JPEG_QUALITY) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok = cv2.imwrite(
        str(path),
        image_bgr,
        [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)],
    )
    if not ok:
        raise OSError(f"Nie zapisano: {path}")


def crop_box(
    image_bgr: np.ndarray,
    xyxy: list[float],
    pad: float = CROP_PAD,
) -> np.ndarray:
    h, w = image_bgr.shape[:2]
    x1, y1, x2, y2 = xyxy
    bw, bh = max(1.0, x2 - x1), max(1.0, y2 - y1)
    px, py = bw * pad, bh * pad
    xa = int(max(0, np.floor(x1 - px)))
    ya = int(max(0, np.floor(y1 - py)))
    xb = int(min(w, np.ceil(x2 + px)))
    yb = int(min(h, np.ceil(y2 + py)))
    if xb - xa < MIN_CROP_PX:
        mid = (xa + xb) // 2
        xa = max(0, mid - MIN_CROP_PX // 2)
        xb = min(w, xa + MIN_CROP_PX)
    if yb - ya < MIN_CROP_PX:
        mid = (ya + yb) // 2
        ya = max(0, mid - MIN_CROP_PX // 2)
        yb = min(h, ya + MIN_CROP_PX)
    return image_bgr[ya:yb, xa:xb].copy()


class FrameSource:
    """Iterator klatek BGR: wideo / folder / kamera live (OpenCV albo Picamera2).

    W live osobny wątek ciągle czyta kamerę i trzyma tylko najnowszą klatkę.
    Dzięki temu długa detekcja YOLO nie zapycha bufora kamery.
    """

    def __init__(
        self,
        *,
        source_path: Path | None = None,
        camera_index: int | None = None,
        camera_backend: str = "auto",
        stop_event: threading.Event | None = None,
        record_path: Path | None = None,
    ) -> None:
        self.stop_event = stop_event or threading.Event()
        self._cap: cv2.VideoCapture | None = None
        self._picam2 = None
        self._writer: cv2.VideoWriter | None = None
        self._images: list[Path] = []
        self._index = 0
        self._live = camera_index is not None
        self._record_path = record_path
        self._lock = threading.Lock()
        self._latest: np.ndarray | None = None
        self._seq = 0
        self._last_seq = 0
        self._grabber: threading.Thread | None = None
        self._grabber_error: BaseException | None = None

        if camera_index is not None:
            backend = (camera_backend or "auto").lower().strip()
            if backend not in {"auto", "opencv", "picamera2"}:
                raise ValueError(
                    "camera_backend: auto | opencv | picamera2"
                )
            if backend == "picamera2":
                self._open_picamera2(record_path)
            elif backend == "opencv":
                self._open_opencv_camera(camera_index, record_path)
            else:
                # auto: USB/OpenCV jeśli czyta klatki; inaczej CSI → Picamera2
                try:
                    self._open_opencv_camera(camera_index, record_path)
                    ok, frame = self._cap.read() if self._cap else (False, None)
                    if not (ok and frame is not None):
                        self._release_devices()
                        self._open_picamera2(record_path)
                except OSError:
                    self._release_devices()
                    self._open_picamera2(record_path)
            self._start_grabber()
            return

        assert source_path is not None
        source_path = source_path.resolve()
        if source_path.is_file() and source_path.suffix.lower() in VIDEO_EXTS:
            self._cap = cv2.VideoCapture(str(source_path))
            if not self._cap.isOpened():
                raise OSError(f"Nie otwarto wideo: {source_path}")
        elif source_path.is_dir():
            self._images = list_image_paths(source_path)
            if not self._images:
                raise OSError(f"Brak obrazów w: {source_path}")
        else:
            raise OSError(f"Źródło musi być wideo lub folderem: {source_path}")

    def _open_opencv_camera(
        self, camera_index: int, record_path: Path | None
    ) -> None:
        self._cap = cv2.VideoCapture(camera_index)
        if not self._cap.isOpened():
            raise OSError(
                f"Nie otwarto kamery index={camera_index}. "
                "Na Pi CSI użyj --camera-backend picamera2 "
                "(apt: python3-picamera2 + venv --system-site-packages)."
            )
        self._setup_writer_from_size(
            record_path,
            int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1280),
            int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 720),
            float(self._cap.get(cv2.CAP_PROP_FPS) or 5.0),
        )

    def _open_picamera2(self, record_path: Path | None) -> None:
        try:
            from picamera2 import Picamera2  # type: ignore
        except ImportError as exc:
            raise OSError(
                "Brak picamera2. Na Raspberry Pi:\n"
                "  sudo apt install -y python3-picamera2\n"
                "  # venv musi widzieć pakiety systemowe:\n"
                "  deactivate; rm -rf .venv\n"
                "  python3 -m venv --system-site-packages .venv\n"
                "  source .venv/bin/activate && pip install ..."
            ) from exc
        picam = Picamera2()
        # Te same parametry co nocne nagranie:
        # rpicam-vid --width 1920 --height 1080 --gain 30 --shutter 5000000 --framerate 0
        frame_us = 5_000_000
        config = picam.create_video_configuration(
            main={"size": (1920, 1080), "format": "RGB888"}
        )
        picam.configure(config)
        picam.set_controls(
            {
                "AeEnable": False,
                "ExposureTime": frame_us,
                "AnalogueGain": 30.0,
                "FrameDurationLimits": (frame_us, frame_us),
            }
        )
        picam.start()
        time.sleep(0.3)
        self._picam2 = picam
        self._setup_writer_from_size(record_path, 1920, 1080, 1.0 / 5.0)

    def _setup_writer_from_size(
        self,
        record_path: Path | None,
        w: int,
        h: int,
        fps: float,
    ) -> None:
        if record_path is None:
            return
        if fps <= 0:
            fps = 5.0
        record_path.parent.mkdir(parents=True, exist_ok=True)
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        self._writer = cv2.VideoWriter(str(record_path), fourcc, fps, (w, h))
        if not self._writer.isOpened():
            self._writer = None
            raise OSError(f"Nie utworzono nagrania: {record_path}")

    def _start_grabber(self) -> None:
        self._grabber = threading.Thread(
            target=self._grab_loop, name="camera-grabber", daemon=True
        )
        self._grabber.start()

    def _grab_loop(self) -> None:
        try:
            while not self.stop_event.is_set():
                frame = self._read_live_frame()
                if frame is None:
                    time.sleep(0.01)
                    continue
                if self._writer is not None:
                    self._writer.write(frame)
                with self._lock:
                    self._latest = frame
                    self._seq += 1
        except BaseException as exc:  # noqa: BLE001 — przekaż do __next__
            self._grabber_error = exc
            self.stop_event.set()

    def __iter__(self) -> Iterator[np.ndarray]:
        return self

    def __next__(self) -> np.ndarray:
        if self._live:
            while not self.stop_event.is_set():
                if self._grabber_error is not None:
                    raise RuntimeError(
                        f"Błąd wątku kamery: {self._grabber_error}"
                    ) from self._grabber_error
                with self._lock:
                    if self._seq > self._last_seq and self._latest is not None:
                        self._last_seq = self._seq
                        return self._latest.copy()
                time.sleep(0.01)
            self.close()
            raise StopIteration

        if self._cap is not None:
            ok, frame = self._cap.read()
            if not ok or frame is None:
                self.close()
                raise StopIteration
            return frame

        if self._index >= len(self._images):
            raise StopIteration
        path = self._images[self._index]
        self._index += 1
        img = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if img is None:
            return self.__next__()
        return img

    def _read_live_frame(self) -> np.ndarray | None:
        if self._picam2 is not None:
            rgb = self._picam2.capture_array()
            if rgb is None:
                return None
            return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        if self._cap is not None:
            ok, frame = self._cap.read()
            if ok and frame is not None:
                return frame
        return None

    def _release_devices(self) -> None:
        if self._writer is not None:
            self._writer.release()
            self._writer = None
        if self._picam2 is not None:
            try:
                self._picam2.stop()
            except Exception:
                pass
            try:
                self._picam2.close()
            except Exception:
                pass
            self._picam2 = None
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def close(self) -> None:
        self.stop_event.set()
        if self._grabber is not None and self._grabber.is_alive():
            self._grabber.join(timeout=2.0)
        self._grabber = None
        self._release_devices()


class SkyMonitorPipeline:
    def __init__(
        self,
        cfg: PipelineConfig,
        *,
        on_status: StatusCb | None = None,
        on_detection: DetectionCb | None = None,
    ) -> None:
        self.cfg = cfg
        self.on_status = on_status or (lambda _m: None)
        self.on_detection = on_detection or (lambda _d: None)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._model = None
        self._detect_ms: list[float] = []

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            raise RuntimeError("Pipeline już działa")
        self.cfg.validate()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def run_blocking(self) -> None:
        """CLI / SSH: działa w bieżącym wątku do końca albo Ctrl+C."""
        self.cfg.validate()
        self._stop.clear()
        self._run()

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _emit(self, msg: str) -> None:
        self.on_status(msg)

    def _load_model(self):
        from ultralytics import YOLO

        path = self.cfg.model_path
        if not path.is_file():
            raise FileNotFoundError(
                f"Brak modelu: {path}\n"
                "Skopiuj best.pt do pi_sky_monitor/weights/best.pt"
            )
        self._emit(f"Ładowanie modelu: {path.name}")
        model = YOLO(str(path))
        names = getattr(model, "names", None)
        if isinstance(names, dict) and names:
            self.cfg.class_names = {int(k): str(v) for k, v in names.items()}
        elif isinstance(names, (list, tuple)) and names:
            self.cfg.class_names = {i: str(n) for i, n in enumerate(names)}
        return model

    def _day_dirs(self, day: str) -> dict[str, Path]:
        root = self.cfg.output_root / day
        paths = {
            "root": root,
            "stacks": root / "stacks",
            "detections": root / "detections",
            "raw": root / "raw",
            "events": root / "events.jsonl",
        }
        paths["stacks"].mkdir(parents=True, exist_ok=True)
        paths["detections"].mkdir(parents=True, exist_ok=True)
        for name in self.cfg.class_names.values():
            (paths["detections"] / _safe_name(name)).mkdir(parents=True, exist_ok=True)
        (paths["detections"] / "_unknown").mkdir(parents=True, exist_ok=True)
        return paths

    def _append_event(self, events_path: Path, event: DetectionEvent) -> None:
        with events_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")

    def _detect_stack(
        self,
        stack_bgr: np.ndarray,
        stack_path: Path,
        day_dirs: dict[str, Path],
        session: str,
    ) -> int:
        assert self._model is not None
        results = self._model.predict(
            source=stack_bgr,
            conf=self.cfg.conf,
            iou=self.cfg.iou,
            imgsz=self.cfg.imgsz,
            verbose=False,
        )
        if not results:
            return 0
        r0 = results[0]
        if r0.boxes is None or len(r0.boxes) == 0:
            return 0

        n = 0
        now = datetime.now().isoformat(timespec="seconds")
        day = day_dirs["root"].name
        xyxy = r0.boxes.xyxy.cpu().numpy()
        confs = r0.boxes.conf.cpu().numpy()
        clss = r0.boxes.cls.cpu().numpy().astype(int)

        for i, (box, conf, cls_id) in enumerate(zip(xyxy, confs, clss)):
            class_name = self.cfg.class_names.get(int(cls_id), f"class_{cls_id}")
            class_dir = day_dirs["detections"] / _safe_name(class_name)
            if not class_dir.is_dir():
                class_dir = day_dirs["detections"] / "_unknown"
                class_dir.mkdir(parents=True, exist_ok=True)

            crop = crop_box(stack_bgr, box.tolist())
            crop_name = (
                f"{stack_path.stem}__{class_name.replace(' ', '_')}__"
                f"{conf:.2f}__{i:02d}.jpg"
            )
            crop_path = class_dir / crop_name
            save_jpeg(crop_path, crop)

            event = DetectionEvent(
                time=now,
                date=day,
                class_id=int(cls_id),
                class_name=class_name,
                confidence=float(conf),
                box_xyxy=[float(x) for x in box.tolist()],
                stack_file=str(stack_path.relative_to(day_dirs["root"])),
                crop_file=str(crop_path.relative_to(day_dirs["root"])),
                session=session,
            )
            self._append_event(day_dirs["events"], event)
            self.on_detection(asdict(event))
            n += 1
        return n

    def _process_unit_stack(
        self,
        unit: np.ndarray,
        *,
        session: str,
        stack_id: int,
        frame_start: int,
        frame_end: int,
        n_frames: int,
        paired: bool,
        day_dirs: dict[str, Path],
    ) -> None:
        kind = "pair" if paired else "unit"
        name = (
            f"{session}_stack_{stack_id:05d}_"
            f"f{frame_start:05d}-{frame_end:05d}_n{n_frames}_{kind}.jpg"
        )
        path = day_dirs["stacks"] / name
        save_jpeg(path, unit)
        t0 = time.perf_counter()
        found = self._detect_stack(unit, path, day_dirs, session)
        ms = (time.perf_counter() - t0) * 1000
        self._detect_ms.append(ms)
        self._emit(f"Stack {name}: detekcji={found}, czas detekcji={ms:.0f} ms")

    def _timing_summary(self) -> str:
        # pierwszy stack zawiera rozgrzewkę modelu, więc nie wchodzi do średniej
        times = self._detect_ms[1:] or self._detect_ms
        if not times:
            return ""
        s = sorted(times)
        return (
            f" Czas detekcji na stack (imgsz={self.cfg.imgsz}): "
            f"średnio {sum(s) / len(s):.0f} ms, mediana {s[len(s) // 2]:.0f} ms, "
            f"min {s[0]:.0f} ms, max {s[-1]:.0f} ms (pierwszy stack: {self._detect_ms[0]:.0f} ms)."
        )

    def _run(self) -> None:
        try:
            self._detect_ms = []
            self._model = self._load_model()
            session = session_tag(self.cfg)
            day = datetime.now().strftime("%Y-%m-%d")
            day_dirs = self._day_dirs(day)
            self.cfg.output_root.mkdir(parents=True, exist_ok=True)

            record_path = None
            if self.cfg.live_camera is not None:
                mode = f"LIVE camera={self.cfg.live_camera}"
                if self.cfg.save_recording:
                    day_dirs["raw"].mkdir(parents=True, exist_ok=True)
                    record_path = day_dirs["raw"] / f"{session}.mp4"
            else:
                assert self.cfg.source_path is not None
                mode = f"OFFLINE {self.cfg.source_path}"

            self._emit(f"Start [{mode}] → {day_dirs['root']}")

            source = FrameSource(
                source_path=self.cfg.source_path,
                camera_index=self.cfg.live_camera,
                camera_backend=self.cfg.camera_backend,
                stop_event=self._stop,
                record_path=record_path,
            )
            n = self.cfg.frames_per_stack
            buf: list[np.ndarray] = []
            unit_stacks: list[tuple[np.ndarray, int, int]] = []
            frame_i = 0
            unit_id = 0

            try:
                for frame in source:
                    if self._stop.is_set():
                        self._emit("Zatrzymano")
                        break
                    buf.append(frame)
                    frame_i += 1
                    if frame_i == 1 or frame_i % n == 0:
                        self._emit(f"Klatka {frame_i}…")
                    if len(buf) < n:
                        continue

                    start = frame_i - n
                    end = frame_i - 1
                    unit = max_stack(buf)
                    unit_stacks.append((unit, start, end))
                    # do par wystarczą 2 ostatnie; reszta tylko zjada RAM na długim filmie
                    if len(unit_stacks) > 2:
                        unit_stacks = unit_stacks[-2:]
                    buf = []

                    if not self.cfg.make_pairs:
                        self._process_unit_stack(
                            unit,
                            session=session,
                            stack_id=unit_id,
                            frame_start=start,
                            frame_end=end,
                            n_frames=n,
                            paired=False,
                            day_dirs=day_dirs,
                        )
                        unit_id += 1
                    elif len(unit_stacks) >= 2:
                        a, sa, _ea = unit_stacks[-2]
                        b, _sb, eb = unit_stacks[-1]
                        paired_img = pair_stacks(a, b)
                        self._process_unit_stack(
                            paired_img,
                            session=session,
                            stack_id=unit_id,
                            frame_start=sa,
                            frame_end=eb,
                            n_frames=n * 2,
                            paired=True,
                            day_dirs=day_dirs,
                        )
                        unit_id += 1
            finally:
                source.close()

            extra = f" Nagranie: {record_path}" if record_path else ""
            self._emit(
                f"Koniec. Stacków: {unit_id}. Wyniki: {day_dirs['root']}.{extra}"
                f"{self._timing_summary()}"
            )
        except Exception as exc:  # noqa: BLE001
            self._emit(f"BŁĄD: {exc}")
        finally:
            self._model = None
