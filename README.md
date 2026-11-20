# Etykietowanie stacków nieba

Aplikacja do oznaczania obiektów na stackach all-sky (poprzedni | bieżący | następny). Python + tkinter + Pillow.

## Start

```bat
python -m pip install -r requirements.txt
python main.py
```

## Etykietowanie

1. **Otwórz folder** z jedną nocą (JPG/PNG).
2. Na **CURRENT** rysujesz box i wybierasz klasę.
3. PREV/NEXT służą do porównania; Spacja = blink.
4. **S** zapisuje `etykiety.json` w tym folderze (wczyta się przy kolejnym otwarciu).

Domyślne klasy: meteor, satelita, flara satelitarna, samolot, niezidentyfikowane.  
Zmiana klas: **Ustawienia…** → zapis do `settings.json`.

## Zbiór treningowy

- **Ułóż zbiór…** — jedna otwarta noc, losowy podział klatek.
- **Zbiór z nocy…** — folder nadrzędny (np. `stacki_1m`), całe noce → train / val / test (ręcznie albo losowo ~70/15/15), format YOLO.

## Skróty

| Klawisz | Akcja |
|---------|--------|
| A / ←, D / → | Sąsiedni stack |
| 1–9 (wg ustawień) | Klasa |
| E | Puste + dalej |
| Enter | Status + dalej |
| Backspace | Cofnij box |
| S | Zapisz JSON |
| kółko / PPM | Zoom / pan |
| 0 | Reset zoom |

## Pliki wyjściowe

- `etykiety.json` — status klatki + boxy (`class_id`, `x`, `y`, `w`, `h` w 0–1)
- `settings.json` — lista klas
- eksport YOLO — `images/`, `labels/`, `data.yaml`, `manifest.json`
