"""Opcjonalne GUI (PC / VNC). Przez SSH używaj CLI: python main.py --live"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from config import CONF, DEFAULT_MODEL, IMGSZ, OUTPUT_ROOT
from pipeline import PipelineConfig, SkyMonitorPipeline


class MonitorGui:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Sky Monitor — opcjonalne GUI")
        self.root.geometry("820x560")
        self.root.minsize(720, 480)

        self.mode_var = tk.StringVar(value="offline")  # offline | live
        self.source_var = tk.StringVar()
        self.camera_var = tk.IntVar(value=0)
        self.save_rec_var = tk.BooleanVar(value=False)
        self.model_var = tk.StringVar(value=str(DEFAULT_MODEL))
        self.output_var = tk.StringVar(value=str(OUTPUT_ROOT))
        self.conf_var = tk.DoubleVar(value=CONF)
        self.imgsz_var = tk.IntVar(value=IMGSZ)
        self.status_var = tk.StringVar(value="Gotowy. (Na Pi przez SSH lepiej CLI)")
        self.pipeline: SkyMonitorPipeline | None = None

        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(400, self._poll_alive)

    def _build(self) -> None:
        pad = {"padx": 10, "pady": 4}
        frm = ttk.Frame(self.root, padding=10)
        frm.pack(fill=tk.BOTH, expand=True)

        mode = ttk.Frame(frm)
        mode.grid(row=0, column=0, columnspan=4, sticky=tk.W)
        ttk.Label(mode, text="Tryb:").pack(side=tk.LEFT)
        ttk.Radiobutton(
            mode, text="Offline (wideo/folder)", value="offline", variable=self.mode_var
        ).pack(side=tk.LEFT, padx=6)
        ttk.Radiobutton(
            mode, text="Live (kamera)", value="live", variable=self.mode_var
        ).pack(side=tk.LEFT, padx=6)

        ttk.Label(frm, text="Źródło offline / kamera").grid(row=1, column=0, sticky=tk.W)
        ttk.Entry(frm, textvariable=self.source_var).grid(
            row=2, column=0, columnspan=2, sticky=tk.EW, **pad
        )
        ttk.Button(frm, text="Wideo…", command=self._pick_video).grid(row=2, column=2, **pad)
        ttk.Button(frm, text="Folder…", command=self._pick_folder).grid(
            row=2, column=3, **pad
        )

        cam = ttk.Frame(frm)
        cam.grid(row=3, column=0, columnspan=4, sticky=tk.W, pady=4)
        ttk.Label(cam, text="Index kamery").pack(side=tk.LEFT)
        ttk.Spinbox(cam, from_=0, to=9, textvariable=self.camera_var, width=4).pack(
            side=tk.LEFT, padx=6
        )
        ttk.Checkbutton(
            cam, text="Zapisuj też surowe mp4 (live)", variable=self.save_rec_var
        ).pack(side=tk.LEFT, padx=12)

        ttk.Label(frm, text="Model YOLO (.pt)").grid(row=4, column=0, sticky=tk.W)
        ttk.Entry(frm, textvariable=self.model_var).grid(
            row=5, column=0, columnspan=2, sticky=tk.EW, **pad
        )
        ttk.Button(frm, text="Wybierz…", command=self._pick_model).grid(row=5, column=2, **pad)

        ttk.Label(frm, text="Folder wyników").grid(row=6, column=0, sticky=tk.W)
        ttk.Entry(frm, textvariable=self.output_var).grid(
            row=7, column=0, columnspan=2, sticky=tk.EW, **pad
        )
        ttk.Button(frm, text="Wybierz…", command=self._pick_output).grid(
            row=7, column=2, **pad
        )
        ttk.Button(frm, text="Otwórz", command=self._open_output).grid(row=7, column=3, **pad)

        opts = ttk.Frame(frm)
        opts.grid(row=8, column=0, columnspan=4, sticky=tk.W, pady=6)
        ttk.Label(opts, text="conf").pack(side=tk.LEFT)
        ttk.Spinbox(
            opts, from_=0.05, to=0.95, increment=0.05, textvariable=self.conf_var, width=6
        ).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Label(opts, text="imgsz").pack(side=tk.LEFT)
        ttk.Spinbox(
            opts, from_=320, to=1280, increment=64, textvariable=self.imgsz_var, width=6
        ).pack(side=tk.LEFT, padx=(4, 12))

        btns = ttk.Frame(frm)
        btns.grid(row=9, column=0, columnspan=4, sticky=tk.W, pady=4)
        self.start_btn = ttk.Button(btns, text="Start", command=self.on_start)
        self.start_btn.pack(side=tk.LEFT)
        self.stop_btn = ttk.Button(btns, text="Stop", command=self.on_stop, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=8)

        ttk.Label(frm, textvariable=self.status_var).grid(
            row=10, column=0, columnspan=4, sticky=tk.W, pady=(8, 2)
        )

        ttk.Label(frm, text="Log").grid(row=11, column=0, sticky=tk.W)
        self.log = tk.Text(frm, height=12, wrap=tk.WORD)
        self.log.grid(row=12, column=0, columnspan=4, sticky=tk.NSEW, pady=4)

        ttk.Label(frm, text="Ostatnie detekcje").grid(row=13, column=0, sticky=tk.W)
        self.det_list = tk.Listbox(frm, height=8)
        self.det_list.grid(row=14, column=0, columnspan=4, sticky=tk.NSEW, pady=4)

        frm.columnconfigure(0, weight=1)
        frm.rowconfigure(12, weight=2)
        frm.rowconfigure(14, weight=1)

    def _append_log(self, msg: str) -> None:
        self.log.insert(tk.END, msg + "\n")
        self.log.see(tk.END)
        self.status_var.set(msg)

    def _on_status(self, msg: str) -> None:
        self.root.after(0, lambda: self._append_log(msg))

    def _on_detection(self, det: dict) -> None:
        line = (
            f"{det.get('class_name')} {det.get('confidence', 0):.2f}  "
            f"← {Path(str(det.get('crop_file', ''))).name}"
        )
        self.root.after(0, lambda: self._push_det(line))

    def _push_det(self, line: str) -> None:
        self.det_list.insert(0, line)
        if self.det_list.size() > 200:
            self.det_list.delete(200, tk.END)

    def _pick_video(self) -> None:
        path = filedialog.askopenfilename(
            title="Wideo",
            filetypes=[("Wideo", "*.mp4 *.avi *.mov *.mkv *.m4v"), ("Wszystkie", "*.*")],
        )
        if path:
            self.mode_var.set("offline")
            self.source_var.set(path)

    def _pick_folder(self) -> None:
        path = filedialog.askdirectory(title="Folder klatek")
        if path:
            self.mode_var.set("offline")
            self.source_var.set(path)

    def _pick_model(self) -> None:
        path = filedialog.askopenfilename(
            title="Model YOLO",
            filetypes=[("PyTorch", "*.pt"), ("Wszystkie", "*.*")],
        )
        if path:
            self.model_var.set(path)

    def _pick_output(self) -> None:
        path = filedialog.askdirectory(title="Folder wyników")
        if path:
            self.output_var.set(path)

    def _open_output(self) -> None:
        out = Path(self.output_var.get())
        out.mkdir(parents=True, exist_ok=True)
        try:
            import os
            import subprocess
            import sys

            if sys.platform.startswith("win"):
                os.startfile(out)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(out)])
            else:
                subprocess.Popen(["xdg-open", str(out)])
        except Exception:
            messagebox.showinfo("Folder", str(out))

    def on_start(self) -> None:
        model = Path(self.model_var.get().strip())
        output = Path(self.output_var.get().strip() or str(OUTPUT_ROOT))
        if not model.is_file():
            messagebox.showerror("Model", f"Brak pliku:\n{model}")
            return

        if self.mode_var.get() == "live":
            cfg = PipelineConfig(
                model_path=model,
                live_camera=int(self.camera_var.get()),
                save_recording=bool(self.save_rec_var.get()),
                output_root=output,
                conf=float(self.conf_var.get()),
                imgsz=int(self.imgsz_var.get()),
            )
        else:
            source = Path(self.source_var.get().strip())
            if not source.exists():
                messagebox.showerror("Źródło", "Wskaż wideo lub folder klatek.")
                return
            cfg = PipelineConfig(
                model_path=model,
                source_path=source,
                output_root=output,
                conf=float(self.conf_var.get()),
                imgsz=int(self.imgsz_var.get()),
            )

        self.pipeline = SkyMonitorPipeline(
            cfg, on_status=self._on_status, on_detection=self._on_detection
        )
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        self._append_log("Uruchamianie…")
        try:
            self.pipeline.start()
        except Exception as exc:  # noqa: BLE001
            self.start_btn.configure(state=tk.NORMAL)
            self.stop_btn.configure(state=tk.DISABLED)
            messagebox.showerror("Start", str(exc))

    def on_stop(self) -> None:
        if self.pipeline is not None:
            self.pipeline.stop()
            self._append_log("Zatrzymywanie…")

    def _poll_alive(self) -> None:
        if self.pipeline is not None and not self.pipeline.running:
            self.start_btn.configure(state=tk.NORMAL)
            self.stop_btn.configure(state=tk.DISABLED)
        self.root.after(400, self._poll_alive)

    def _on_close(self) -> None:
        if self.pipeline is not None and self.pipeline.running:
            self.pipeline.stop()
            self.pipeline.join(timeout=2.0)
        self.root.destroy()
