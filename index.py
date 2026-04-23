#!/usr/bin/env python3
"""
Simple Color Auto-Clicker (debugged/refined)
- Fix: avoid double F7 toggling by preferring global hotkey, fallback to Tk binding.
- Fix: add 150 ms debounce on Start/Pause toggles.
- Perf: cache a single screenshot per scan cycle if direct pixel reads fail, instead of one per pixel.
- UX: log actual center pixel value.
- Hardening: safer cleanup for hotkey.
"""
from __future__ import annotations

import os
import threading
import time
import traceback
from datetime import datetime
from typing import Optional, Tuple, Any

import tkinter as tk
from tkinter import ttk, messagebox

# External libs (defensive import handling)
try:
    import pyautogui  # type: ignore
except Exception as exc:  # pragma: no cover - dependency error path
    msg = "pyautogui is required. Install with: pip install pyautogui\n\n" + str(exc)
    try:
        messagebox.showerror("Missing dependency", msg)
    except Exception:
        print(msg)
    raise SystemExit(msg)

try:
    import keyboard  # type: ignore
except Exception as exc:  # pragma: no cover - dependency error path
    msg = (
        "The 'keyboard' module is required to detect Enter while your mouse is outside the window.\n"
        "Install with: pip install keyboard\n\nNote: on some OSes it requires elevated privileges."
    ) + "\n\n" + str(exc)
    try:
        messagebox.showerror("Missing dependency", msg)
    except Exception:
        print(msg)
    raise SystemExit(msg)


# ---------- Defaults (can be changed in Advanced Settings) ----------
DEFAULT_CHECK_INTERVAL: float = 0.5   # seconds between scans when running
DEFAULT_COLOR_TOLERANCE: int = 40     # ± tolerance per channel (0-255)
DEFAULT_SCAN_BOX: int = 1             # 1 = single pixel, 3 = 3x3, etc.
DEFAULT_CLICK_INTERVAL: float = 0.2   # seconds between repeated clicks
DEFAULT_REPEAT_AMOUNT: int = 1        # default number of clicks per match
DEFAULT_REPEAT_UNTIL_STOPPED: bool = False
# --------------------------------------------------------------------


class AutoClickerApp:
    """Main application class for the color auto-clicker."""

    # Type annotations for instance attributes used across methods
    root: tk.Tk
    style: ttk.Style
    _lock: threading.Lock
    coords: Optional[Tuple[int, int]]
    target_color: Optional[Tuple[int, int, int]]
    running_event: threading.Event
    stop_event: threading.Event
    worker_thread: Optional[threading.Thread]
    _hotkey_handle: Optional[Any]
    _hotkey_registered: bool

    # Configurable
    check_interval: float
    color_tolerance: int
    scan_box: int
    click_interval: float
    repeat_amount: int
    repeat_until_stopped: bool

    # Click counters
    _click_count: int

    # Debounce
    _last_toggle_ts: float

    # GUI variables
    status_var: tk.StringVar
    coords_var: tk.StringVar
    color_var: tk.StringVar
    config_label_var: tk.StringVar

    # Widget placeholders
    status_label: Optional[ttk.Label]
    color_swatch: Optional[tk.Canvas]
    toggle_btn: Optional[tk.Button]

    # Other windows
    settings_win: Optional[tk.Toplevel]

    # Icon
    icon_path: Optional[str]

    def __init__(self, root: tk.Tk, icon_path: Optional[str] = None) -> None:
        self.root = root
        root.title("Simple Color Auto-Clicker")
        root.geometry("560x360")
        root.resizable(False, False)
        root.attributes("-topmost", True)

        # Theme & style
        self.style = ttk.Style()
        try:
            if "clam" in self.style.theme_names():
                self.style.theme_use("clam")
        except Exception:
            # if theme fails, fall back silently
            pass

        self.style.configure("TLabel", font=("Segoe UI", 10))
        self.style.configure("TButton", font=("Segoe UI", 10), padding=6)
        self.style.configure("H1.TLabel", font=("Segoe UI", 11, "bold"))

        # State variables
        self._lock = threading.Lock()
        self.coords = None
        self.target_color = None
        self.running_event = threading.Event()
        self.stop_event = threading.Event()
        self.worker_thread = None
        self._hotkey_handle = None
        self._hotkey_registered = False

        # Icon path propagated to child windows
        self.icon_path = icon_path

        # Config defaults
        self.check_interval = DEFAULT_CHECK_INTERVAL
        self.color_tolerance = DEFAULT_COLOR_TOLERANCE
        self.scan_box = DEFAULT_SCAN_BOX
        self.click_interval = DEFAULT_CLICK_INTERVAL
        self.repeat_amount = DEFAULT_REPEAT_AMOUNT
        self.repeat_until_stopped = DEFAULT_REPEAT_UNTIL_STOPPED

        # Click counters
        self._click_count = 0

        # Debounce
        self._last_toggle_ts = 0.0

        # GUI vars
        self.status_var = tk.StringVar(value="Waiting")
        self.coords_var = tk.StringVar(value="Not set")
        self.color_var = tk.StringVar(value="Not set")
        self.config_label_var = tk.StringVar(value=self._config_text())

        # Widgets
        self.status_label = None
        self.color_swatch = None
        self.toggle_btn = None
        self.settings_win = None

        # Build UI and start worker
        self._build_ui()
        self._start_worker_thread()

        # Bind keys (prefer global; fallback to Tk binding)
        try:
            self._hotkey_handle = keyboard.add_hotkey("F7", self.toggle_start_pause)
            self._hotkey_registered = True
        except Exception as exc:
            print("Could not register global F7 hotkey with 'keyboard' module:", exc)
            self._hotkey_handle = None
            self._hotkey_registered = False

        if not self._hotkey_registered:
            root.bind_all("<F7>", lambda e: self.toggle_start_pause())

    # ---------- UI ----------
    def _build_ui(self) -> None:
        pad = 12
        frame = ttk.Frame(self.root, padding=pad)
        frame.pack(fill="both", expand=True)

        # Status section
        status_frame = ttk.LabelFrame(frame, text="Status", padding=10)
        status_frame.pack(fill="x", pady=(0, 10))

        status_row = ttk.Frame(status_frame)
        status_row.pack(fill="x")
        ttk.Label(status_row, text="State:", style="H1.TLabel").pack(side="left")
        self.status_label = ttk.Label(status_row, textvariable=self.status_var, font=("Segoe UI", 11, "bold"))
        self.status_label.pack(side="left", padx=(8, 0))

        # Target settings
        target_frame = ttk.LabelFrame(frame, text="Target Settings", padding=10)
        target_frame.pack(fill="x", pady=(0, 10))

        coords_row = ttk.Frame(target_frame)
        coords_row.pack(fill="x", pady=4)
        ttk.Label(coords_row, text="Coordinates:").pack(side="left")
        ttk.Label(coords_row, textvariable=self.coords_var).pack(side="left", padx=(8, 0))

        color_row = ttk.Frame(target_frame)
        color_row.pack(fill="x", pady=4)
        ttk.Label(color_row, text="Target Color (R,G,B):").pack(side="left")
        ttk.Label(color_row, textvariable=self.color_var).pack(side="left", padx=(8, 8))

        # Swatch (canvas used for reliable background across platforms)
        self.color_swatch = tk.Canvas(color_row, width=22, height=22, bd=1, relief="solid", highlightthickness=0)
        self.color_swatch.pack(side="left")
        # initial swatch
        self.color_swatch.create_rectangle(0, 0, 22, 22, fill="#ffffff", outline="#aaaaaa")

        # Controls
        ctrl_frame = ttk.LabelFrame(frame, text="Controls", padding=10)
        ctrl_frame.pack(fill="x", pady=(0, 10))

        btn_row = ttk.Frame(ctrl_frame)
        btn_row.pack(fill="x", pady=4)

        self.set_point_btn = ttk.Button(btn_row, text="🎯 Set Point & Color", command=self.set_point_and_color)
        self.set_point_btn.grid(row=0, column=0, padx=6, sticky="ew")

        # Big start/pause button (tk.Button used to allow bg color changes reliably)
        self.toggle_btn = tk.Button(
            btn_row,
            text="▶ Start (F7)",
            font=("Segoe UI", 12, "bold"),
            width=16,
            height=2,
            bg="#2e8b57",
            fg="white",
            activebackground="#2e8b57",
            command=self.toggle_start_pause,
            bd=0,
            relief="raised",
        )
        self.toggle_btn.grid(row=0, column=1, padx=8, sticky="ew")

        self.adv_btn = ttk.Button(btn_row, text="⚙ Advanced Settings", command=self.open_advanced_settings)
        self.adv_btn.grid(row=0, column=2, padx=6, sticky="ew")

        self.quit_btn = ttk.Button(btn_row, text="✖ Quit", command=self.quit)
        self.quit_btn.grid(row=0, column=3, padx=6, sticky="ew")

        # Spread columns evenly so Quit isn't cut off
        for col in range(4):
            btn_row.grid_columnconfigure(col, weight=1, uniform="btns", minsize=150)
        # prevent label truncation on HDPI by giving explicit widths
        try:
            self.set_point_btn.config(width=18)
            self.adv_btn.config(width=18)
            self.quit_btn.config(width=10)
            if self.toggle_btn:
                self.toggle_btn.config(width=18)
        except Exception:
            pass

        # Help & config
        help_text = (
            "Click 'Set Point & Color' → move mouse → press Enter.\n"
            "Press F7 or use the Start button to toggle run/pause."
        )
        ttk.Label(frame, text=help_text, wraplength=520, foreground="gray").pack(anchor="w", pady=(6, 6))
        ttk.Separator(frame, orient="horizontal").pack(fill="x", pady=(6, 8))
        ttk.Label(frame, textvariable=self.config_label_var, foreground="gray").pack(anchor="w")

        # initial visual state
        self._update_status_visual("Waiting")

    def _config_text(self) -> str:
        reps = "∞" if self.repeat_until_stopped else str(self.repeat_amount)
        return (
            f"Tolerance: {self.color_tolerance}   Scan box: {self.scan_box}x{self.scan_box}   "
            f"Scan interval: {self.check_interval}s   Click interval: {self.click_interval}s   Repeat: {reps}"
        )

    # ---------- UI helpers ----------
    def set_status(self, text: str) -> None:
        """Thread-safe updater for status string & visuals."""
        def _update() -> None:
            self.status_var.set(text)
            self._update_status_visual(text)
        self.root.after(0, _update)

    def _update_status_visual(self, text: str) -> None:
        """Update label color and start-button color based on status text."""
        lower = text.lower() if isinstance(text, str) else ""
        try:
            if "running" in lower or "click" in lower:
                # running
                if self.status_label:
                    self.status_label.config(foreground="green")
                if self.toggle_btn:
                    self.toggle_btn.config(text="⏸ Pause (F7)", bg="#c0392b", activebackground="#c0392b")
            elif "paused" in lower:
                if self.status_label:
                    self.status_label.config(foreground="red")
                if self.toggle_btn:
                    self.toggle_btn.config(text="▶ Start (F7)", bg="#2e8b57", activebackground="#2e8b57")
            elif "waiting" in lower or "setting point" in lower:
                if self.status_label:
                    self.status_label.config(foreground="orange")
                if self.toggle_btn:
                    self.toggle_btn.config(text="▶ Start (F7)", bg="#2e8b57", activebackground="#2e8b57")
            elif "completed" in lower:
                if self.status_label:
                    self.status_label.config(foreground="gray")
                if self.toggle_btn:
                    self.toggle_btn.config(text="▶ Start (F7)", bg="#2e8b57", activebackground="#2e8b57")
            else:
                if self.status_label:
                    self.status_label.config(foreground="black")
        except Exception:
            # be defensive: if widget was destroyed or unavailable, ignore
            pass

    def set_coords_label(self, coords: Optional[Tuple[int, int]]) -> None:
        if coords is None:
            self.root.after(0, lambda: self.coords_var.set("Not set"))
        else:
            self.root.after(0, lambda: self.coords_var.set(f"{coords[0]}, {coords[1]}"))

    def set_color_label(self, color: Optional[Tuple[int, int, int]]) -> None:
        """Update the color label and swatch in the main UI (thread-safe)."""
        if color is None:
            def _clear() -> None:
                self.color_var.set("Not set")
                if self.color_swatch:
                    self.color_swatch.delete("all")
                    self.color_swatch.create_rectangle(0, 0, 22, 22, fill="#ffffff", outline="#aaaaaa")
            self.root.after(0, _clear)
        else:
            def _update() -> None:
                self.color_var.set(f"{color[0]}, {color[1]}, {color[2]}")
                hex_color = "#%02x%02x%02x" % color
                if self.color_swatch:
                    self.color_swatch.delete("all")
                    self.color_swatch.create_rectangle(1, 1, 21, 21, fill=hex_color, outline="#666666")
            self.root.after(0, _update)

    def set_config_label(self) -> None:
        self.root.after(0, lambda: self.config_label_var.set(self._config_text()))

    # ---------- Point & color capture ----------
    def set_point_and_color(self) -> None:
        """Spawn a background thread that waits for Enter to capture mouse position and color."""
        def waiter() -> None:
            try:
                self.set_status("Setting point: move mouse and press Enter...")
                print("[INFO] Move your mouse to the desired location and press Enter.")
                # blocking wait is performed in a background thread, safe for UI
                keyboard.wait("enter")
                pos = pyautogui.position()
                try:
                    color = pyautogui.pixel(pos.x, pos.y)
                except Exception:
                    # fallback to screenshot getpixel
                    im = pyautogui.screenshot()
                    color = im.getpixel((pos.x, pos.y))

                with self._lock:
                    self.coords = (int(pos.x), int(pos.y))
                    self.target_color = (int(color[0]), int(color[1]), int(color[2]))
                    self._click_count = 0

                self.set_coords_label(self.coords)
                self.set_color_label(self.target_color)
                self.set_status("Waiting")
                print(f"[INFO] Point set to {self.coords} with color {self.target_color}")
            except Exception:
                traceback.print_exc()
                # show a simple error if capturing point fails
                try:
                    self.root.after(0, lambda: messagebox.showerror("Error", "Failed to set point & color."))
                except Exception:
                    pass
                self.set_status("Waiting")

        t = threading.Thread(target=waiter, daemon=True)
        t.start()

    # ---------- Start / Pause ----------
    def toggle_start_pause(self) -> None:
        """Toggle running_event; do validation before starting."""
        # Debounce to avoid double toggles from keyboard + Tk or repeat key repeats
        now = time.monotonic()
        if now - self._last_toggle_ts < 0.15:
            return
        self._last_toggle_ts = now

        if self.running_event.is_set():
            # pause
            self.running_event.clear()
            self.root.after(0, lambda: self.set_status("Paused"))
            print("[INFO] Paused.")
            return

        # start attempt
        with self._lock:
            coords_ok = self.coords is not None
            color_ok = self.target_color is not None

        if not coords_ok or not color_ok:
            # notify user
            try:
                messagebox.showwarning("Not ready", "Please set point & color first.")
            except Exception:
                print("Warning: Please set point & color first.")
            return

        # ensure scan_box is valid (odd, >=1)
        if self.scan_box < 1:
            self.scan_box = 1
        if self.scan_box % 2 == 0:
            self.scan_box += 1

        with self._lock:
            self._click_count = 0

        self.running_event.set()
        self.root.after(0, lambda: self.set_status(self._running_status_text()))
        print("[INFO] Running.")

    def _running_status_text(self) -> str:
        target = "∞" if self.repeat_until_stopped else str(self.repeat_amount)
        return f"Running — clicks: {self._click_count} / {target}"

    # Helper to safely read a pixel with optional cached screenshot
    def _safe_pixel(self, x: int, y: int, screen_img_ref: list) -> Optional[Tuple[int, int, int]]:
        try:
            p = pyautogui.pixel(x, y)
            return (int(p[0]), int(p[1]), int(p[2]))
        except Exception:
            # Cache a single screenshot per cycle
            if screen_img_ref[0] is None:
                try:
                    screen_img_ref[0] = pyautogui.screenshot()
                except Exception:
                    return None
            try:
                p = screen_img_ref[0].getpixel((x, y))
                return (int(p[0]), int(p[1]), int(p[2]))
            except Exception:
                return None

    def _color_match(self, c1: Tuple[int, int, int], c2: Tuple[int, int, int], tol: int) -> bool:
        """Return True if two (r,g,b) tuples match within tolerance per channel."""
        return all(abs(int(a) - int(b)) <= tol for a, b in zip(c1, c2))

    # ---------- Worker thread ----------
    def _start_worker_thread(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            return
        t = threading.Thread(target=self._worker_loop, daemon=True)
        self.worker_thread = t
        t.start()

    def _worker_loop(self) -> None:
        """
        Background worker that samples the configured pixel(s) and clicks when a match occurs.
        All UI updates are scheduled with root.after().
        """
        try:
            while not self.stop_event.is_set():
                if not self.running_event.is_set():
                    time.sleep(0.15)
                    continue

                # snapshot local state under lock
                with self._lock:
                    coords_local = self.coords
                    target_color_local = self.target_color
                    tol = self.color_tolerance
                    interval = self.check_interval
                    scan_box = self.scan_box
                    click_interval = self.click_interval
                    repeat_amount = self.repeat_amount
                    repeat_until_stopped = self.repeat_until_stopped

                if coords_local is None or target_color_local is None:
                    print("[WARN] Missing point or color; pausing.")
                    self.running_event.clear()
                    self.set_status("Paused (missing config)")
                    continue

                x, y = coords_local
                half = max(0, (scan_box // 2))

                # Prepare a screenshot cache if direct pixel reads fail
                screen_img_ref = [None]  # list as a mutable single-item reference

                # Log center pixel value specifically
                center_pixel = self._safe_pixel(x, y, screen_img_ref)
                now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                if center_pixel is not None:
                    print(f"[{now}] Center pixel ({x},{y}) = {center_pixel} (scan_box={scan_box})")

                # scan to find a match (within the configured scan_box)
                matched = False
                match_pos: Optional[Tuple[int, int]] = None

                for dx in range(-half, half + 1):
                    if matched:
                        break
                    for dy in range(-half, half + 1):
                        sx = x + dx
                        sy = y + dy
                        pixel = self._safe_pixel(sx, sy, screen_img_ref)
                        if pixel is None:
                            continue
                        if self._color_match(pixel, target_color_local, tol):
                            matched = True
                            match_pos = (sx, sy)
                            break

                now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                if matched and match_pos is not None:
                    print(f"[{now}] MATCH at {match_pos} — target {target_color_local}, starting clicking sequence")
                    if repeat_until_stopped:
                        # Keep clicking while the target color is found.
                        # If it disappears, idle and keep checking until it comes back.
                        while self.running_event.is_set() and not self.stop_event.is_set():
                            still_matched = False
                            for dx in range(-half, half + 1):
                                if still_matched:
                                    break
                                for dy in range(-half, half + 1):
                                    sx2 = x + dx
                                    sy2 = y + dy
                                    pix2 = self._safe_pixel(sx2, sy2, screen_img_ref)
                                    if pix2 is None:
                                        continue
                                    if self._color_match(pix2, target_color_local, tol):
                                        still_matched = True
                                        match_pos = (sx2, sy2)  # update to current match position
                                        break

                            if not still_matched:
                                # target disappeared — idle until it reappears
                                self.set_status("Waiting for target...")
                                time.sleep(interval)
                                # reset screenshot cache for next loop
                                screen_img_ref[0] = None
                                continue  # loop back and re-check

                            # target still there → click
                            try:
                                pyautogui.click(match_pos[0], match_pos[1])
                                with self._lock:
                                    self._click_count += 1
                                self.set_status(self._running_status_text())
                                print(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] CLICK #{self._click_count} at {match_pos}")
                            except Exception as exc:
                                print("[ERROR] Failed to click:", exc)

                            time.sleep(click_interval)
                            # reset screenshot cache for next scan
                            screen_img_ref[0] = None

                    else:
                        # finite-repeat behaviour
                        for _ in range(repeat_amount):
                            if not self.running_event.is_set() or self.stop_event.is_set():
                                break
                            try:
                                pyautogui.click(match_pos[0], match_pos[1])
                                with self._lock:
                                    self._click_count += 1
                                self.set_status(self._running_status_text())
                                print(f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]}] CLICK #{self._click_count} at {match_pos}")
                            except Exception as exc:
                                print("[ERROR] Failed to click:", exc)
                            time.sleep(click_interval)
                        # after finite clicks, auto-pause
                        self.running_event.clear()
                        self.set_status("Completed")
                        print("[INFO] Completed finite repeat; paused.")
                else:
                    # No match found this cycle
                    self.set_status(self._running_status_text() + " — no match")

                time.sleep(interval)
        except Exception:
            traceback.print_exc()
        finally:
            print("[INFO] Worker thread exiting.")



    # ---------- Advanced Settings ----------
    def open_advanced_settings(self) -> None:
        """Open a single-instance settings window with a cleaner, aligned layout."""
        # If already open, focus and return
        if getattr(self, "settings_win", None) is not None and self.settings_win.winfo_exists():
            try:
                self.settings_win.deiconify()
                self.settings_win.lift()
                self.settings_win.focus_force()
            except Exception:
                pass
            return

        win = tk.Toplevel(self.root)
        self.settings_win = win
        win.title("Advanced Settings")
        win.transient(self.root)
        win.attributes("-topmost", True)
        win.minsize(440, 300)
        win.resizable(True, False)

        # Center over parent
        try:
            self.root.update_idletasks()
            rx = self.root.winfo_rootx()
            ry = self.root.winfo_rooty()
            rw = self.root.winfo_width()
            rh = self.root.winfo_height()
            ww, wh = 480, 320
            x = rx + (rw // 2) - (ww // 2)
            y = ry + (rh // 2) - (wh // 2)
            win.geometry(f"{ww}x{wh}+{x}+{y}")
        except Exception:
            win.geometry("480x320")

        # Match icon with main window if available
        try:
            if self.icon_path and os.path.exists(self.icon_path):
                win.iconbitmap(self.icon_path)
        except Exception:
            pass

        frm = ttk.Frame(win, padding=12)
        frm.pack(fill="both", expand=True)

        # Grid weights: label | control | value
        frm.grid_columnconfigure(0, weight=0, uniform="cols")
        frm.grid_columnconfigure(1, weight=1, uniform="cols")
        frm.grid_columnconfigure(2, weight=0, uniform="cols")

        # variables local to the settings window
        tol_var = tk.IntVar(value=self.color_tolerance)
        scan_var = tk.IntVar(value=self.scan_box)
        interval_var = tk.DoubleVar(value=self.check_interval)
        click_interval_var = tk.DoubleVar(value=self.click_interval)
        repeat_amount_var = tk.IntVar(value=self.repeat_amount)
        repeat_until_stopped_var = tk.BooleanVar(value=self.repeat_until_stopped)

        # helper to create a labeled slider with live value label
        def make_slider(row: int, text: str, var: tk.Variable, lo: float, hi: float, fmt: str = "{:.2f}") -> None:
            lbl = ttk.Label(frm, text=text, width=22)
            lbl.grid(row=row, column=0, sticky="w", pady=6)
            scale = ttk.Scale(frm, variable=var, from_=lo, to=hi, orient="horizontal")
            scale.grid(row=row, column=1, sticky="ew", padx=6)
            val = ttk.Label(frm, text=fmt.format(float(var.get())), width=8, anchor="e")
            val.grid(row=row, column=2, sticky="e")

            def _trace(*_a: object) -> None:
                try:
                    val.config(text=fmt.format(float(var.get())))
                except Exception:
                    val.config(text=str(var.get()))
            try:
                var.trace_add("write", lambda *_: _trace())
            except Exception:
                try:
                    var.trace("w", lambda *_: _trace())
                except Exception:
                    pass

        # Rows
        make_slider(0, "Color Tolerance (±):", tol_var, 0.0, 100.0, fmt="{:.0f}")

        ttk.Label(frm, text="Scan box size (odd):", width=22).grid(row=1, column=0, sticky="w", pady=6)
        scan_spin = tk.Spinbox(frm, from_=1, to=51, increment=2, textvariable=scan_var, width=8, justify="right")
        scan_spin.grid(row=1, column=1, sticky="w")
        ttk.Label(frm, text="", width=8).grid(row=1, column=2, sticky="e")

        make_slider(2, "Scan interval (s):", interval_var, 0.01, 2.0, fmt="{:.2f}")
        make_slider(3, "Click interval (s):", click_interval_var, 0.005, 2.0, fmt="{:.2f}")
        make_slider(4, "Repeat amount:", repeat_amount_var, 1.0, 300.0, fmt="{:.0f}")

        repeat_check = ttk.Checkbutton(frm, text="Repeat Until Stopped (infinite)", variable=repeat_until_stopped_var)
        repeat_check.grid(row=5, column=0, columnspan=3, pady=(8, 0), sticky="w")

        # Button bar
        btnbar = ttk.Frame(frm)
        btnbar.grid(row=6, column=0, columnspan=3, sticky="e", pady=(16, 0))
        save_btn = ttk.Button(btnbar, text="Save & Close")
        cancel_btn = ttk.Button(btnbar, text="Cancel")
        cancel_btn.grid(row=0, column=0, padx=(0, 8))
        save_btn.grid(row=0, column=1)

        # Actions
        def apply_and_close() -> None:
            try:
                new_tol = int(tol_var.get())
                new_scan = int(scan_var.get())
                new_interval = float(interval_var.get())
                new_click_interval = float(click_interval_var.get())
                new_repeat_amount = int(repeat_amount_var.get())
                new_repeat_until = bool(repeat_until_stopped_var.get())

                # enforce constraints
                if new_scan < 1:
                    new_scan = 1
                if new_scan % 2 == 0:
                    new_scan += 1

                if new_tol < 0:
                    new_tol = 0
                if new_interval <= 0:
                    new_interval = 0.01
                if new_click_interval <= 0:
                    new_click_interval = 0.005
                if new_repeat_amount < 1:
                    new_repeat_amount = 1

                with self._lock:
                    self.color_tolerance = new_tol
                    self.scan_box = new_scan
                    self.check_interval = new_interval
                    self.click_interval = new_click_interval
                    self.repeat_amount = new_repeat_amount
                    self.repeat_until_stopped = new_repeat_until

                self.set_config_label()
                print(f"[CONFIG] Saved: tolerance={new_tol}, scan_box={new_scan}, scan_interval={new_interval}, click_interval={new_click_interval}, repeat_amount={new_repeat_amount}, repeat_until_stopped={new_repeat_until}")
                on_close()
            except Exception as exc:
                messagebox.showerror("Invalid value", f"Error saving settings: {exc}")

        def on_close() -> None:
            try:
                self.adv_btn.config(state="normal")
            except Exception:
                pass
            try:
                win.grab_release()
            except Exception:
                pass
            try:
                win.destroy()
            finally:
                self.settings_win = None

        save_btn.configure(command=apply_and_close)
        cancel_btn.configure(command=on_close)

        win.protocol("WM_DELETE_WINDOW", on_close)
        try:
            self.adv_btn.config(state="disabled")
        except Exception:
            pass

        # Modal-ish: focus and capture
        try:
            win.grab_set()
        except Exception:
            pass
        win.bind("<Return>", lambda e: apply_and_close())
        win.bind("<Escape>", lambda e: on_close())
        try:
            scan_spin.focus_set()
        except Exception:
            pass

    # ---------- Shutdown ----------
    def quit(self) -> None:
        if not messagebox.askokcancel("Quit", "Are you sure you want to quit?"):
            return
        print("[INFO] Quitting...")
        self.stop_event.set()
        self.running_event.clear()
        try:
            if self._hotkey_registered and self._hotkey_handle is not None:
                try:
                    keyboard.remove_hotkey(self._hotkey_handle)
                except Exception:
                    # keyboard implementations vary; fail silently
                    pass
        except Exception:
            pass
        # give worker small time to exit
        time.sleep(0.15)
        try:
            self.root.destroy()
        except Exception:
            pass


def main() -> None:
    root = tk.Tk()

    # icon path - optional; safe-guard with exists check
    ICON_PATH = r"C:\Users\Veok\Desktop\Pixel detection\select-color.ico"
    if os.path.exists(ICON_PATH):
        try:
            root.iconbitmap(ICON_PATH)
        except Exception as exc:
            print("Failed to set icon:", exc)

    app = AutoClickerApp(root, icon_path=ICON_PATH)

    # center the window
    root.update_idletasks()
    w = root.winfo_width()
    h = root.winfo_height()
    ws = root.winfo_screenwidth()
    hs = root.winfo_screenheight()
    x = (ws // 2) - (w // 2)
    y = (hs // 2) - (h // 2)
    root.geometry(f'{w}x{h}+{x}+{y}')

    try:
        root.mainloop()
    except KeyboardInterrupt:
        print("Interrupted by user; exiting.")
        try:
            app.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
