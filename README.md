# Pixel Detection

Desktop Python utility for watching a target screen color and auto-clicking when a matching pixel is found.

## Features

| Area | Status | Notes |
| --- | --- | --- |
| Point picking | Implemented | Capture a screen coordinate and target color from the UI |
| Global hotkey | Implemented | Toggle start and pause with `F7` |
| Tolerance matching | Implemented | Match within a configurable RGB tolerance |
| Scan box | Implemented | Check a configurable pixel area instead of a single point |
| Repeated clicking | Implemented | Supports finite repeat counts or repeat-until-stopped mode |
| Packaging | Included | Portable PyInstaller spec and icon are included |

## Requirements

- Python 3.10+
- Windows recommended
- `pyautogui`
- `keyboard`

## Install

```bash
pip install -r requirements.txt
```

## Run

```bash
python index.py
```

## Usage

1. Launch the app.
2. Click `Set Point & Color`.
3. Move the mouse over the pixel you want to watch and press `Enter`.
4. Press `Start (F7)` to begin monitoring.
5. Open `Advanced Settings` to adjust tolerance, scan box size, click interval, and repeat behavior.

## Build Executable

```bash
pyinstaller index.spec
```

## Notes

- The app stays on top for easier setup.
- The `keyboard` package may require elevated privileges on some systems.
- This utility is intended for local desktop automation only.
