"""Logika aplikacji — bez GUI.

Odpowiada za:
- wczytanie i posortowanie stacków z folderu,
- nawigację prev / current / next,
- przechowywanie etykiet (boxy + status),
- zapis / odczyt pliku etykiety JSON.
"""

from __future__ import annotations

import json
import random
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

# Id klasy to dowolny niepusty string (konfigurowalne w ustawieniach).
LabelClass = str

FrameStatus = Literal["unreviewed", "reviewed", "empty"]

# Tryb zapisu JSON pod późniejszy trening
ExportMode = Literal["single", "triplet"]

# Podział zbioru
SplitName = Literal["train", "val", "test"]
NightAssignment = Literal["train", "val", "test", "skip"]

# Klasa: (id, nazwa wyświetlana, skrót klawiszowy)
ClassEntry = tuple[str, str, str]

DEFAULT_CLASSES: list[ClassEntry] = [
    ("meteor", "Meteor", "1"),
    ("satelita", "Satelita", "2"),
    ("flara satelitarna", "Flara satelitarna", "3"),
    ("samolot", "Samolot", "4"),
    ("niezidentyfikowane", "Niezidentyfikowane", "5"),
]

DEFAULT_CLASS_COLORS: dict[str, str] = {
    "meteor": "#f59e0b",
    "satelita": "#34d399",
    "flara satelitarna": "#38bdf8",
    "samolot": "#fb7185",
    "niezidentyfikowane": "#c084fc",
}

_COLOR_FALLBACKS = [
    "#f59e0b",
    "#34d399",
    "#38bdf8",
    "#fb7185",
    "#c084fc",
    "#a3e635",
    "#f472b6",
    "#22d3ee",
    "#f87171",
    "#eab308",
]

# Aktywna lista klas / kolorów — ładowana z settings.json albo DEFAULT_*
CLASSES: list[ClassEntry] = list(DEFAULT_CLASSES)
CLASS_COLORS: dict[str, str] = dict(DEFAULT_CLASS_COLORS)

SETTINGS_PATH = Path(__file__).resolve().parent / "settings.json"


@dataclass
class Box:
    """Prostokąt w współrzędnych znormalizowanych 0–1 względem obrazu."""

    class_id: LabelClass
    x: float
    y: float
    w: float
    h: float

    def clamp(self) -> Box:
        x = min(max(self.x, 0.0), 1.0)
        y = min(max(self.y, 0.0), 1.0)
        w = min(max(self.w, 0.0), 1.0 - x)
        h = min(max(self.h, 0.0), 1.0 - y)
        return Box(self.class_id, x, y, w, h)


@dataclass
class FrameLabel:
    file_name: str
    status: FrameStatus = "unreviewed"
    boxes: list[Box] = field(default_factory=list)


@dataclass
class NightStats:
    """Podsumowanie jednej nocy (podfolder ze stackami + etykiety.json)."""

    folder: Path
    name: str
    reviewed: int = 0
    empty: int = 0
    unreviewed: int = 0
    boxes: dict[str, int] = field(default_factory=dict)
    events: dict[str, int] = field(default_factory=dict)

    @property
    def exportable(self) -> int:
        return self.reviewed + self.empty


def natural_key(name: str) -> list:
    """Sortowanie jak w eksploratorze: stack_2 przed stack_10."""
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def list_image_files(folder: Path) -> list[Path]:
    files = [
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    ]
    return sorted(files, key=lambda p: natural_key(p.name))


def discover_night_folders(parent: Path) -> list[Path]:
    """Podfoldery z etykiety.json, posortowane naturalnie."""
    parent = parent.resolve()
    if not parent.is_dir():
        raise NotADirectoryError(parent)
    nights = [
        p
        for p in parent.iterdir()
        if p.is_dir() and (p / "etykiety.json").is_file()
    ]
    return sorted(nights, key=lambda p: natural_key(p.name))


def _count_class_events(frames: list[FrameLabel]) -> dict[str, int]:
    class_ids = [cid for cid, _n, _k in CLASSES]
    present: list[set[str]] = []
    for fr in frames:
        present.append({b.class_id for b in fr.boxes})
    events = {cid: 0 for cid in class_ids}
    for cid in class_ids:
        run = 0
        for cs in present:
            if cid in cs:
                run += 1
            elif run:
                events[cid] += 1
                run = 0
        if run:
            events[cid] += 1
    return events


def load_night_stats(folder: Path) -> NightStats:
    """Policz reviewed/empty/boxy/serie z etykiety.json bez otwierania GUI."""
    folder = folder.resolve()
    labels_path = folder / "etykiety.json"
    data = json.loads(labels_path.read_text(encoding="utf-8"))
    frames_raw = data.get("frames", [])
    frames: list[FrameLabel] = []
    reviewed = empty = unreviewed = 0
    boxes: dict[str, int] = {cid: 0 for cid, _n, _k in CLASSES}
    for item in frames_raw:
        status = item.get("status", "unreviewed")
        if status == "reviewed":
            reviewed += 1
        elif status == "empty":
            empty += 1
        else:
            unreviewed += 1
        box_list: list[Box] = []
        for b in item.get("boxes", []):
            cid = b["class_id"]
            boxes[cid] = boxes.get(cid, 0) + 1
            box_list.append(
                Box(
                    class_id=cid,
                    x=float(b["x"]),
                    y=float(b["y"]),
                    w=float(b["w"]),
                    h=float(b["h"]),
                )
            )
        frames.append(
            FrameLabel(
                file_name=item["file_name"],
                status=status,
                boxes=box_list,
            )
        )
    return NightStats(
        folder=folder,
        name=folder.name,
        reviewed=reviewed,
        empty=empty,
        unreviewed=unreviewed,
        boxes=boxes,
        events=_count_class_events(frames),
    )


def load_frame_labels(labels_path: Path) -> dict[str, FrameLabel]:
    data = json.loads(labels_path.read_text(encoding="utf-8"))
    loaded: dict[str, FrameLabel] = {}
    for item in data.get("frames", []):
        boxes = [
            Box(
                class_id=b["class_id"],
                x=float(b["x"]),
                y=float(b["y"]),
                w=float(b["w"]),
                h=float(b["h"]),
            )
            for b in item.get("boxes", [])
        ]
        loaded[item["file_name"]] = FrameLabel(
            file_name=item["file_name"],
            status=item.get("status", "unreviewed"),
            boxes=boxes,
        )
    return loaded


def filter_boxes(
    boxes: list[Box],
    *,
    exclude_classes: set[str] | None = None,
) -> list[Box]:
    if not exclude_classes:
        return boxes
    return [b for b in boxes if b.class_id not in exclude_classes]


def _color_for(class_id: str, index: int, colors: dict[str, str] | None = None) -> str:
    if colors and class_id in colors:
        return colors[class_id]
    if class_id in DEFAULT_CLASS_COLORS:
        return DEFAULT_CLASS_COLORS[class_id]
    return _COLOR_FALLBACKS[index % len(_COLOR_FALLBACKS)]


def normalize_classes(
    entries: list[ClassEntry] | list[dict],
    colors: dict[str, str] | None = None,
) -> tuple[list[ClassEntry], dict[str, str]]:
    """Walidacja listy klas. Rzuca ValueError przy złych danych."""
    parsed: list[ClassEntry] = []
    out_colors: dict[str, str] = {}
    seen_ids: set[str] = set()
    seen_keys: set[str] = set()

    for i, item in enumerate(entries):
        if isinstance(item, dict):
            cid = str(item.get("id", "")).strip()
            name = str(item.get("name", "")).strip() or cid
            key = str(item.get("shortcut", "")).strip()
            color = str(item.get("color", "")).strip() or None
        else:
            cid, name, key = item[0].strip(), item[1].strip(), item[2].strip()
            color = None
            if colors and cid in colors:
                color = colors[cid]
        if not cid:
            raise ValueError(f"Klasa #{i + 1}: puste id")
        if not key:
            raise ValueError(f"Klasa '{cid}': pusty skrót klawiszowy")
        if len(key) != 1:
            raise ValueError(f"Klasa '{cid}': skrót musi być 1 znakiem (jest {key!r})")
        if cid in seen_ids:
            raise ValueError(f"Zduplikowane id klasy: {cid}")
        if key in seen_keys:
            raise ValueError(f"Zduplikowany skrót klawiszowy: {key}")
        # zarezerwowane skróty aplikacji
        if key.lower() in {"a", "d", "e", "s"} or key == "0":
            raise ValueError(
                f"Skrót '{key}' jest zajęty przez nawigację aplikacji (A/D/E/S/0)"
            )
        seen_ids.add(cid)
        seen_keys.add(key)
        parsed.append((cid, name or cid, key))
        out_colors[cid] = color or _color_for(cid, i, colors)

    if not parsed:
        raise ValueError("Lista klas nie może być pusta")
    return parsed, out_colors


def apply_classes(
    entries: list[ClassEntry] | list[dict],
    colors: dict[str, str] | None = None,
) -> list[ClassEntry]:
    """Ustaw globalne CLASSES / CLASS_COLORS (mutacja in-place — GUI trzyma referencje)."""
    parsed, out_colors = normalize_classes(entries, colors)
    CLASSES.clear()
    CLASSES.extend(parsed)
    CLASS_COLORS.clear()
    CLASS_COLORS.update(out_colors)
    return CLASSES


def load_settings(path: Path | None = None) -> dict:
    """Wczytaj settings.json i zastosuj klasy. Brak pliku → DEFAULT_CLASSES."""
    path = path or SETTINGS_PATH
    if not path.is_file():
        apply_classes(DEFAULT_CLASSES, DEFAULT_CLASS_COLORS)
        return {"classes": _classes_to_dicts()}
    data = json.loads(path.read_text(encoding="utf-8"))
    raw = data.get("classes")
    if not isinstance(raw, list) or not raw:
        apply_classes(DEFAULT_CLASSES, DEFAULT_CLASS_COLORS)
        return {"classes": _classes_to_dicts()}
    apply_classes(raw)
    return {"classes": _classes_to_dicts()}


def save_settings(path: Path | None = None) -> Path:
    path = path or SETTINGS_PATH
    payload = {"version": 1, "classes": _classes_to_dicts()}
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _classes_to_dicts() -> list[dict]:
    return [
        {
            "id": cid,
            "name": name,
            "shortcut": key,
            "color": CLASS_COLORS.get(cid, _color_for(cid, i)),
        }
        for i, (cid, name, key) in enumerate(CLASSES)
    ]


def reset_classes_to_default() -> list[ClassEntry]:
    apply_classes(DEFAULT_CLASSES, DEFAULT_CLASS_COLORS)
    return CLASSES


def random_night_assignments(
    nights: list[NightStats],
    train_pct: float = 70.0,
    val_pct: float = 15.0,
    test_pct: float = 15.0,
    *,
    seed: int = 42,
) -> dict[str, SplitName]:
    """Losowy podział nocy ≈ train/val/test względem liczby reviewed+empty.

    Noce są tasowane seedem, potem każda trafia do splitu, któremu
    najbardziej brakuje do docelowego udziału (żeby nie wyszły puste val/test
    przy nierównych nocach).
    """
    if not nights:
        return {}
    total_pct = train_pct + val_pct + test_pct
    if total_pct <= 0:
        raise ValueError("Suma procentów musi być > 0")
    train_pct, val_pct, test_pct = (
        100 * train_pct / total_pct,
        100 * val_pct / total_pct,
        100 * test_pct / total_pct,
    )

    rng = random.Random(seed)
    order = list(nights)
    rng.shuffle(order)

    weights = {st.name: max(st.reviewed + st.empty, 1) for st in order}
    total_w = float(sum(weights.values()))
    targets = {
        "train": total_w * train_pct / 100.0,
        "val": total_w * val_pct / 100.0,
        "test": total_w * test_pct / 100.0,
    }
    loads: dict[str, float] = {"train": 0.0, "val": 0.0, "test": 0.0}
    counts: dict[str, int] = {"train": 0, "val": 0, "test": 0}
    result: dict[str, SplitName] = {}

    # Przy ≥3 nocach zapewnij po jednej nocy w val i test, jeśli % > 0
    reserve: list[SplitName] = []
    if len(order) >= 3:
        if val_pct > 0:
            reserve.append("val")
        if test_pct > 0:
            reserve.append("test")

    for i, st in enumerate(order):
        w = weights[st.name]
        if reserve and i < len(reserve):
            split = reserve[i]
        else:
            # wybierz split z największym brakiem do targetu
            deficits = {
                s: targets[s] - loads[s]
                for s in ("train", "val", "test")
                if targets[s] > 0 or counts[s] == 0
            }
            # jeśli jakiś split z target>0 jest pusty, a zostało mało nocy — preferuj go
            remaining = len(order) - i
            empty_needed = [
                s for s in ("val", "test", "train")
                if targets[s] > 0 and counts[s] == 0
            ]
            if empty_needed and remaining <= len(empty_needed):
                split = empty_needed[0]
            else:
                split = max(deficits, key=lambda s: deficits[s])
        result[st.name] = split
        loads[split] += w
        counts[split] += 1

    return result


class LabelAppLogic:
    """Stan sekwencji stacków + etykiet."""

    def __init__(self) -> None:
        self.folder: Path | None = None
        self.files: list[Path] = []
        self.index: int = 0
        self.labels: dict[str, FrameLabel] = {}
        self.active_class: LabelClass = CLASSES[0][0] if CLASSES else "meteor"
        self.labels_path: Path | None = None

    def ensure_active_class(self) -> None:
        """Po zmianie listy klas: aktywna klasa musi istnieć."""
        ids = {cid for cid, _n, _k in CLASSES}
        if self.active_class not in ids and CLASSES:
            self.active_class = CLASSES[0][0]

    # --- folder / nawigacja -------------------------------------------------

    def open_folder(self, folder: Path, labels_path: Path | None = None) -> int:
        folder = folder.resolve()
        if not folder.is_dir():
            raise NotADirectoryError(folder)
        files = list_image_files(folder)
        self.folder = folder
        self.files = files
        self.index = 0
        self.labels = {}
        self.labels_path = labels_path or (folder / "etykiety.json")
        if self.labels_path.is_file():
            self.load_labels(self.labels_path)
        return len(files)

    def count(self) -> int:
        return len(self.files)

    def current_path(self) -> Path | None:
        if not self.files:
            return None
        return self.files[self.index]

    def prev_path(self) -> Path | None:
        if self.index <= 0 or not self.files:
            return None
        return self.files[self.index - 1]

    def next_path(self) -> Path | None:
        if not self.files or self.index >= len(self.files) - 1:
            return None
        return self.files[self.index + 1]

    def go(self, delta: int) -> None:
        if not self.files:
            return
        self.index = min(max(self.index + delta, 0), len(self.files) - 1)

    def go_to(self, index: int) -> None:
        if not self.files:
            return
        self.index = min(max(index, 0), len(self.files) - 1)

    # --- etykiety -----------------------------------------------------------

    def _ensure_label(self) -> FrameLabel | None:
        path = self.current_path()
        if path is None:
            return None
        key = path.name
        if key not in self.labels:
            self.labels[key] = FrameLabel(file_name=key)
        return self.labels[key]

    def current_label(self) -> FrameLabel | None:
        path = self.current_path()
        if path is None:
            return None
        return self.labels.get(path.name) or FrameLabel(file_name=path.name)

    def set_active_class(self, class_id: LabelClass) -> None:
        self.active_class = class_id

    def add_box(self, x: float, y: float, w: float, h: float) -> Box | None:
        lab = self._ensure_label()
        if lab is None:
            return None
        box = Box(self.active_class, x, y, w, h).clamp()
        if box.w < 0.004 or box.h < 0.004:
            return None
        lab.boxes.append(box)
        lab.status = "reviewed"
        return box

    def clear_boxes(self) -> None:
        lab = self._ensure_label()
        if lab is None:
            return
        lab.boxes.clear()

    def delete_last_box(self) -> None:
        lab = self._ensure_label()
        if lab is None or not lab.boxes:
            return
        lab.boxes.pop()
        if not lab.boxes and lab.status == "reviewed":
            lab.status = "unreviewed"

    def mark_empty(self) -> None:
        lab = self._ensure_label()
        if lab is None:
            return
        lab.boxes.clear()
        lab.status = "empty"

    def mark_reviewed_and_next(self) -> None:
        lab = self._ensure_label()
        if lab is None:
            return
        if lab.status != "empty":
            lab.status = "reviewed" if lab.boxes else "empty"
        self.go(1)

    def stats(self) -> dict[str, int]:
        reviewed = empty = boxes = 0
        for lab in self.labels.values():
            if lab.status == "reviewed":
                reviewed += 1
            elif lab.status == "empty":
                empty += 1
            boxes += len(lab.boxes)
        return {
            "total": len(self.files),
            "reviewed": reviewed,
            "empty": empty,
            "boxes": boxes,
            "touched": reviewed + empty,
        }

    # --- JSON ---------------------------------------------------------------

    def neighbors_for(self, file_name: str) -> tuple[str | None, str | None]:
        """Zwraca (prev, next) nazwy plików dla danej klatki w posortowanej liście."""
        names = [p.name for p in self.files]
        try:
            i = names.index(file_name)
        except ValueError:
            return None, None
        prev = names[i - 1] if i > 0 else None
        nxt = names[i + 1] if i < len(names) - 1 else None
        return prev, nxt

    def save_labels(
        self,
        path: Path | None = None,
        mode: ExportMode = "single",
    ) -> Path:
        """Zapisz etykiety.

        mode='single'  — tylko bieżący plik + boxy (trening 1-klatkowy).
        mode='triplet' — do każdej klatki dopisuje prev/next z kolejności folderu
                         (trening 3-klatkowy); boxy nadal dotyczą current.
        """
        out = path or self.labels_path
        if out is None:
            raise ValueError("Brak ścieżki zapisu etykiet")
        if mode == "triplet":
            note = (
                "Eksport TRIPLET: boxy dotyczą current. Pola prev_file / next_file "
                "wiążą sąsiadów z tej samej sekwencji. Brak sąsiada → complete=false "
                "(brzeg nocy / listy)."
            )
        else:
            note = (
                "Eksport SINGLE: jedna klatka + boxy. Sąsiedzi nie są zapisani — "
                "pod trening 1-klatkowy."
            )
        payload: dict = {
            "version": 2,
            "export_mode": mode,
            "folder": str(self.folder) if self.folder else None,
            "note": note,
            "classes": [
                {"id": cid, "name": name, "shortcut": key}
                for cid, name, key in CLASSES
            ],
            "frames": [],
        }
        seen: set[str] = set()
        for p in self.files:
            lab = self.labels.get(p.name, FrameLabel(file_name=p.name))
            seen.add(p.name)
            payload["frames"].append(self._frame_dict(lab, mode))
        for name, lab in self.labels.items():
            if name not in seen:
                payload["frames"].append(self._frame_dict(lab, mode))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        self.labels_path = out
        return out

    def _frame_dict(self, lab: FrameLabel, mode: ExportMode) -> dict:
        entry: dict = {
            "file_name": lab.file_name,
            "status": lab.status,
            "boxes": [asdict(b) for b in lab.boxes],
        }
        if mode == "triplet":
            prev, nxt = self.neighbors_for(lab.file_name)
            entry["prev_file"] = prev
            entry["next_file"] = nxt
            entry["complete"] = prev is not None and nxt is not None
        return entry

    def load_labels(self, path: Path) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        frames = data.get("frames", [])
        loaded: dict[str, FrameLabel] = {}
        for item in frames:
            boxes = [
                Box(
                    class_id=b["class_id"],
                    x=float(b["x"]),
                    y=float(b["y"]),
                    w=float(b["w"]),
                    h=float(b["h"]),
                )
                for b in item.get("boxes", [])
            ]
            loaded[item["file_name"]] = FrameLabel(
                file_name=item["file_name"],
                status=item.get("status", "unreviewed"),
                boxes=boxes,
            )
        self.labels = loaded
        self.labels_path = path

    def triplet_names(self) -> tuple[str | None, str | None, str | None]:
        """Nazwy plików (prev, current, next) — pod późniejszy eksport 3-klatkowy."""
        cur = self.current_path()
        prev = self.prev_path()
        nxt = self.next_path()
        return (
            prev.name if prev else None,
            cur.name if cur else None,
            nxt.name if nxt else None,
        )

    def path_by_name(self, name: str) -> Path | None:
        for p in self.files:
            if p.name == name:
                return p
        return None

    def collect_export_samples(
        self,
        mode: ExportMode,
        *,
        include_empty: bool = True,
        only_with_boxes: bool = False,
    ) -> list[FrameLabel]:
        """Klatki kwalifikujące się do zbioru (jednostka podziału = current)."""
        out: list[FrameLabel] = []
        for p in self.files:
            lab = self.labels.get(p.name)
            if lab is None:
                continue
            if lab.status == "unreviewed":
                continue
            if lab.status == "empty" and not include_empty:
                continue
            if only_with_boxes and not lab.boxes:
                continue
            if mode == "triplet":
                prev, nxt = self.neighbors_for(lab.file_name)
                if prev is None or nxt is None:
                    continue
            out.append(lab)
        return out

    @staticmethod
    def split_counts(
        n: int, train_pct: float, val_pct: float, test_pct: float
    ) -> tuple[int, int, int]:
        """Policz ile próbek do train/val/test. Procenty ~100; reszta → train."""
        if n <= 0:
            return 0, 0, 0
        total = train_pct + val_pct + test_pct
        if total <= 0:
            raise ValueError("Suma procentów musi być > 0")
        train_pct, val_pct, test_pct = (
            100 * train_pct / total,
            100 * val_pct / total,
            100 * test_pct / total,
        )
        n_train = int(n * train_pct / 100)
        n_val = int(n * val_pct / 100)
        n_test = n - n_train - n_val  # reszta → test, potem korekta
        # przy bardzo małych n zapewnij sensowne minima
        if n >= 3 and min(train_pct, val_pct, test_pct) > 0:
            if n_train == 0:
                n_train = 1
            if n_val == 0:
                n_val = 1
            if n_test == 0:
                n_test = 1
            while n_train + n_val + n_test > n:
                if n_train >= n_val and n_train >= n_test and n_train > 1:
                    n_train -= 1
                elif n_val >= n_test and n_val > 1:
                    n_val -= 1
                elif n_test > 1:
                    n_test -= 1
                else:
                    break
            # dobierz resztę do train
            rem = n - (n_train + n_val + n_test)
            n_train += rem
        else:
            n_test = n - n_train - n_val
        return n_train, n_val, n_test

    def build_dataset(
        self,
        dest: Path,
        mode: ExportMode,
        train_pct: float,
        val_pct: float,
        test_pct: float,
        *,
        include_empty: bool = True,
        only_with_boxes: bool = False,
        seed: int = 42,
        yolo_format: bool = False,
    ) -> dict:
        """Skopiuj próbki do dest i zapisz manifest.

        yolo_format=False:
          dest/{train,val,test}/<id>/{prev?,current,next?,label.json}
        yolo_format=True (Ultralytics):
          dest/images/{train,val,test}/ + dest/labels/... + dest/data.yaml
          (zawsze tylko current — YOLO nie bierze tripletów natywnie)
        """
        if not self.files or self.folder is None:
            raise ValueError("Najpierw otwórz folder ze stackami")

        samples = self.collect_export_samples(
            mode, include_empty=include_empty, only_with_boxes=only_with_boxes
        )
        if not samples:
            raise ValueError(
                "Brak próbek do eksportu (oznacz reviewed/empty; przy triplet potrzebne sąsiedzi)."
            )

        rng = random.Random(seed)
        order = samples[:]
        rng.shuffle(order)
        n_train, n_val, n_test = self.split_counts(
            len(order), train_pct, val_pct, test_pct
        )
        buckets = {
            "train": order[:n_train],
            "val": order[n_train : n_train + n_val],
            "test": order[n_train + n_val :],
        }

        dest = dest.resolve()
        dest.mkdir(parents=True, exist_ok=True)

        if yolo_format:
            written = self._write_yolo_dataset(dest, buckets, mode)
            note = (
                "Format Ultralytics YOLO: images/ + labels/ (.txt cx cy w h) + data.yaml. "
                "Eksportuje tylko current (nawet jeśli wybór próbek był triplet)."
            )
        else:
            written = self._write_sample_dataset(dest, buckets, mode)
            note = (
                "Podział losowy po próbkach (current). Przy triplet każda próbka ma "
                "prev/current/next; boxy w label.json dotyczą current."
            )

        class_list = [
            {"id": cid, "name": name, "shortcut": key}
            for cid, name, key in CLASSES
        ]
        manifest = {
            "version": 1,
            "export_mode": mode,
            "yolo_format": yolo_format,
            "source_folder": str(self.folder),
            "destination": str(dest),
            "seed": seed,
            "percentages": {
                "train": train_pct,
                "val": val_pct,
                "test": test_pct,
            },
            "counts": {k: len(v) for k, v in written.items()},
            "samples": written,
            "classes": class_list,
            "note": note,
        }
        if yolo_format:
            manifest["data_yaml"] = str(dest / "data.yaml")
        (dest / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (dest / "classes.json").write_text(
            json.dumps(class_list, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return manifest

    def build_dataset_from_nights(
        self,
        dest: Path,
        assignments: dict[Path, NightAssignment],
        mode: ExportMode = "single",
        *,
        include_empty: bool = True,
        yolo_format: bool = True,
        exclude_classes: set[str] | None = None,
    ) -> dict:
        """Złóż zbiór z wielu nocy: cała noc → train albo val albo test.

        assignments: {folder_nocy: 'train'|'val'|'test'|'skip'}
        """
        exclude_classes = exclude_classes or set()
        export_classes = [
            (cid, name, key)
            for cid, name, key in CLASSES
            if cid not in exclude_classes
        ]
        if not export_classes:
            raise ValueError("Po wykluczeniu klas nie zostało nic do eksportu")

        # (split, night_folder, FrameLabel)
        queued: dict[str, list[tuple[Path, FrameLabel]]] = {
            "train": [],
            "val": [],
            "test": [],
        }
        used_nights: dict[str, list[str]] = {"train": [], "val": [], "test": []}

        for night_dir, assign in sorted(
            assignments.items(), key=lambda kv: natural_key(kv[0].name)
        ):
            if assign == "skip":
                continue
            night_dir = night_dir.resolve()
            labels_path = night_dir / "etykiety.json"
            if not labels_path.is_file():
                raise FileNotFoundError(f"Brak etykiety.json w {night_dir}")
            files = list_image_files(night_dir)
            names = [p.name for p in files]
            labels = load_frame_labels(labels_path)
            used_nights[assign].append(night_dir.name)

            for p in files:
                lab = labels.get(p.name)
                if lab is None:
                    continue
                if lab.status == "unreviewed":
                    continue
                if lab.status == "empty" and not include_empty:
                    continue
                if mode == "triplet":
                    try:
                        i = names.index(p.name)
                    except ValueError:
                        continue
                    if i <= 0 or i >= len(names) - 1:
                        continue
                boxes = filter_boxes(lab.boxes, exclude_classes=exclude_classes)
                # puste po odfiltrowaniu klas zostają jako negatywy tylko jeśli
                # status był empty albo reviewed bez innych boxów
                if lab.status == "reviewed" and lab.boxes and not boxes:
                    # były tylko wykluczone klasy — pomiń (nie mieszaj z true empty)
                    continue
                export_lab = FrameLabel(
                    file_name=lab.file_name,
                    status=lab.status,
                    boxes=boxes,
                )
                queued[assign].append((night_dir, export_lab))

        if not any(queued.values()):
            raise ValueError(
                "Brak próbek do eksportu. Przypisz noce do train/val/test "
                "i upewnij się, że mają reviewed/empty."
            )

        dest = dest.resolve()
        if dest.exists():
            # nie kasuj całego dest — nadpisuj strukturę YOLO/sample
            pass
        dest.mkdir(parents=True, exist_ok=True)

        if yolo_format:
            written = self._write_yolo_dataset_multi(
                dest, queued, export_classes=export_classes
            )
            note = (
                "Podział po nocach (cała noc → jeden split). "
                "Format Ultralytics YOLO: images/ + labels/ + data.yaml."
            )
        else:
            written = self._write_sample_dataset_multi(
                dest, queued, mode=mode, export_classes=export_classes
            )
            note = (
                "Podział po nocach. Folderowy format próbek "
                "(current + opcjonalnie prev/next)."
            )

        class_list = [
            {"id": cid, "name": name, "shortcut": key}
            for cid, name, key in export_classes
        ]
        manifest = {
            "version": 2,
            "split_by": "night",
            "export_mode": mode,
            "yolo_format": yolo_format,
            "destination": str(dest),
            "nights": used_nights,
            "exclude_classes": sorted(exclude_classes),
            "counts": {k: len(v) for k, v in written.items()},
            "samples": written,
            "classes": class_list,
            "note": note,
        }
        if yolo_format:
            manifest["data_yaml"] = str(dest / "data.yaml")
        (dest / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (dest / "classes.json").write_text(
            json.dumps(class_list, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return manifest

    def _write_sample_dataset_multi(
        self,
        dest: Path,
        queued: dict[str, list[tuple[Path, FrameLabel]]],
        *,
        mode: ExportMode,
        export_classes: list[ClassEntry],
    ) -> dict[str, list[str]]:
        _ = export_classes
        written: dict[str, list[str]] = {"train": [], "val": [], "test": []}
        for split, items in queued.items():
            split_dir = dest / split
            split_dir.mkdir(parents=True, exist_ok=True)
            for night_dir, lab in items:
                sample_id = Path(lab.file_name).stem
                sample_dir = split_dir / sample_id
                if sample_dir.exists():
                    shutil.rmtree(sample_dir)
                sample_dir.mkdir(parents=True)
                cur_path = night_dir / lab.file_name
                if not cur_path.is_file():
                    shutil.rmtree(sample_dir)
                    continue
                shutil.copy2(cur_path, sample_dir / f"current{cur_path.suffix.lower()}")
                label_payload: dict = {
                    "sample_id": sample_id,
                    "split": split,
                    "night": night_dir.name,
                    "export_mode": mode,
                    "file_name": lab.file_name,
                    "status": lab.status,
                    "boxes": [asdict(b) for b in lab.boxes],
                }
                if mode == "triplet":
                    files = list_image_files(night_dir)
                    names = [p.name for p in files]
                    try:
                        i = names.index(lab.file_name)
                    except ValueError:
                        shutil.rmtree(sample_dir)
                        continue
                    if i <= 0 or i >= len(names) - 1:
                        shutil.rmtree(sample_dir)
                        continue
                    prev_path = files[i - 1]
                    next_path = files[i + 1]
                    shutil.copy2(
                        prev_path, sample_dir / f"prev{prev_path.suffix.lower()}"
                    )
                    shutil.copy2(
                        next_path, sample_dir / f"next{next_path.suffix.lower()}"
                    )
                    label_payload["prev_file"] = prev_path.name
                    label_payload["next_file"] = next_path.name
                    label_payload["complete"] = True
                (sample_dir / "label.json").write_text(
                    json.dumps(label_payload, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                written[split].append(sample_id)
        return written

    def _write_yolo_dataset_multi(
        self,
        dest: Path,
        queued: dict[str, list[tuple[Path, FrameLabel]]],
        *,
        export_classes: list[ClassEntry],
    ) -> dict[str, list[str]]:
        class_to_idx = {cid: i for i, (cid, _n, _k) in enumerate(export_classes)}
        names = [name for _cid, name, _k in export_classes]
        written: dict[str, list[str]] = {"train": [], "val": [], "test": []}

        for split, items in queued.items():
            img_dir = dest / "images" / split
            lbl_dir = dest / "labels" / split
            img_dir.mkdir(parents=True, exist_ok=True)
            lbl_dir.mkdir(parents=True, exist_ok=True)
            for night_dir, lab in items:
                cur_path = night_dir / lab.file_name
                if not cur_path.is_file():
                    continue
                sample_id = Path(lab.file_name).stem
                ext = cur_path.suffix.lower()
                shutil.copy2(cur_path, img_dir / f"{sample_id}{ext}")
                lines: list[str] = []
                for b in lab.boxes:
                    idx = class_to_idx.get(b.class_id)
                    if idx is None:
                        continue
                    cx = b.x + b.w / 2.0
                    cy = b.y + b.h / 2.0
                    lines.append(f"{idx} {cx:.6f} {cy:.6f} {b.w:.6f} {b.h:.6f}")
                (lbl_dir / f"{sample_id}.txt").write_text(
                    "\n".join(lines) + ("\n" if lines else ""),
                    encoding="utf-8",
                )
                written[split].append(sample_id)

        yaml_lines = [
            f"path: {dest.as_posix()}",
            "train: images/train",
            "val: images/val",
            "test: images/test",
            "names:",
        ]
        for i, name in enumerate(names):
            yaml_lines.append(f"  {i}: {name}")
        (dest / "data.yaml").write_text("\n".join(yaml_lines) + "\n", encoding="utf-8")
        return written

    def _write_sample_dataset(
        self,
        dest: Path,
        buckets: dict[str, list[FrameLabel]],
        mode: ExportMode,
    ) -> dict[str, list[str]]:
        written: dict[str, list[str]] = {"train": [], "val": [], "test": []}
        for split, labs in buckets.items():
            split_dir = dest / split
            split_dir.mkdir(parents=True, exist_ok=True)
            for lab in labs:
                sample_id = Path(lab.file_name).stem
                sample_dir = split_dir / sample_id
                if sample_dir.exists():
                    shutil.rmtree(sample_dir)
                sample_dir.mkdir(parents=True)

                cur_path = self.path_by_name(lab.file_name)
                if cur_path is None:
                    continue
                shutil.copy2(cur_path, sample_dir / f"current{cur_path.suffix.lower()}")

                label_payload: dict = {
                    "sample_id": sample_id,
                    "split": split,
                    "export_mode": mode,
                    "file_name": lab.file_name,
                    "status": lab.status,
                    "boxes": [asdict(b) for b in lab.boxes],
                }

                if mode == "triplet":
                    prev_name, next_name = self.neighbors_for(lab.file_name)
                    assert prev_name and next_name
                    prev_path = self.path_by_name(prev_name)
                    next_path = self.path_by_name(next_name)
                    if prev_path is None or next_path is None:
                        shutil.rmtree(sample_dir)
                        continue
                    shutil.copy2(prev_path, sample_dir / f"prev{prev_path.suffix.lower()}")
                    shutil.copy2(next_path, sample_dir / f"next{next_path.suffix.lower()}")
                    label_payload["prev_file"] = prev_name
                    label_payload["next_file"] = next_name
                    label_payload["complete"] = True

                (sample_dir / "label.json").write_text(
                    json.dumps(label_payload, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                written[split].append(sample_id)
        return written

    def _write_yolo_dataset(
        self,
        dest: Path,
        buckets: dict[str, list[FrameLabel]],
        mode: ExportMode,
    ) -> dict[str, list[str]]:
        """Ultralytics layout: images/{split}/ + labels/{split}/*.txt + data.yaml."""
        class_to_idx = {cid: i for i, (cid, _n, _k) in enumerate(CLASSES)}
        names = [name for _cid, name, _k in CLASSES]
        written: dict[str, list[str]] = {"train": [], "val": [], "test": []}

        for split, labs in buckets.items():
            img_dir = dest / "images" / split
            lbl_dir = dest / "labels" / split
            img_dir.mkdir(parents=True, exist_ok=True)
            lbl_dir.mkdir(parents=True, exist_ok=True)
            for lab in labs:
                cur_path = self.path_by_name(lab.file_name)
                if cur_path is None:
                    continue
                sample_id = Path(lab.file_name).stem
                ext = cur_path.suffix.lower()
                dst_img = img_dir / f"{sample_id}{ext}"
                shutil.copy2(cur_path, dst_img)

                lines: list[str] = []
                for b in lab.boxes:
                    idx = class_to_idx.get(b.class_id)
                    if idx is None:
                        continue
                    cx = b.x + b.w / 2.0
                    cy = b.y + b.h / 2.0
                    lines.append(
                        f"{idx} {cx:.6f} {cy:.6f} {b.w:.6f} {b.h:.6f}"
                    )
                (lbl_dir / f"{sample_id}.txt").write_text(
                    "\n".join(lines) + ("\n" if lines else ""),
                    encoding="utf-8",
                )
                written[split].append(sample_id)

        # data.yaml — ścieżki względne względem pliku yaml
        yaml_lines = [
            f"path: {dest.as_posix()}",
            "train: images/train",
            "val: images/val",
            "test: images/test",
            "names:",
        ]
        for i, name in enumerate(names):
            yaml_lines.append(f"  {i}: {name}")
        if mode == "triplet":
            yaml_lines.append(
                "# note: sample selection may require triplet neighbors,"
                " but images are current-only for YOLO"
            )
        (dest / "data.yaml").write_text("\n".join(yaml_lines) + "\n", encoding="utf-8")
        return written
