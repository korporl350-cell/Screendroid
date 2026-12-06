#!/usr/bin/env python3
"""
Screendroid Host GUI v1.1.2 — Autor: KorCore Sym (GNU GPLv3)
Interfaz grafica moderna para Windows (ScreendroidHost.exe) con pantalla
superior de telemetria en vivo (FPS, resolucion, Mbps + grafica sparkline)
y botones tactiles para todas las acciones del host.
"""

from collections import deque
import ctypes
import io
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import scrolledtext

# Locate usb_display_host.py both when running from source and inside PyInstaller
_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ASSETS_HOST = os.path.abspath(
    os.path.join(_HERE, "..", "app", "src", "main", "assets", "pc_host")
)
for _cand in (_REPO_ASSETS_HOST, _HERE):
    if os.path.isdir(_cand) and _cand not in sys.path:
        sys.path.insert(0, _cand)

import usb_display_host as host  # noqa: E402

APP_VERSION = "1.1.2"

# Screendroid dark cyber-cyan palette (matches the Android app)
C_BG = "#060A0F"
C_SURFACE = "#0B131D"
C_SURFACE_ALT = "#0F1A27"
C_HERO_BG = "#061620"
C_HERO_CELL = "#081C28"
C_BORDER = "#182A3C"
C_BORDER_BRIGHT = "#1F4258"
C_CYAN = "#00E5FF"
C_CYAN_HOVER = "#38ECFF"
C_CYAN_DIM = "#0B3544"
C_CYAN_TEXT = "#7CEFFF"
C_GREEN = "#22E58B"
C_GREEN_DIM = "#0B3224"
C_AMBER = "#FFB020"
C_AMBER_DIM = "#33250B"
C_RED = "#FF4D6A"
C_RED_HOVER = "#FF6B84"
C_RED_DIM = "#38121B"
C_VIOLET = "#8B95FF"
C_VIOLET_DIM = "#1C2147"
C_TEXT = "#ECF6FF"
C_TEXT_MUTED = "#7D97AD"
C_TEXT_DARK = "#031016"
C_LOG_BG = "#04080D"

FONT_UI = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
FONT_MONO = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"


def _apply_windows_dark_titlebar(root: tk.Tk):
    """Enables immersive dark mode on the native Windows 10/11 window frame."""
    if sys.platform != "win32":
        return
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        val = ctypes.c_int(1)
        for attr in (20, 19):  # Win11/Win10 20H1+, fallback Win10 1903
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
            )
    except Exception:
        pass


def _find_asset_path(filename: str):
    """Finds bundled icon/image inside PyInstaller _MEIPASS or local workspace."""
    roots = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(meipass)
        roots.append(os.path.join(meipass, "assets"))
    roots.extend([
        _HERE,
        os.path.abspath(os.path.join(_HERE, "..", "build_exe")),
        os.path.abspath(os.path.join(_HERE, "..", "app", "src", "main", "res", "drawable")),
    ])
    for base in roots:
        p = os.path.join(base, filename)
        if os.path.isfile(p):
            return p
    return None


class _QueueLogStream(io.TextIOBase):
    """Captures print() output safely even when PyInstaller runs with --windowed."""

    def __init__(self, log_queue: queue.Queue, is_stderr: bool = False):
        self._queue = log_queue
        self._is_stderr = is_stderr
        self._buf = ""
        self._lock = threading.Lock()

    def write(self, s):
        if not s:
            return 0
        text = str(s)
        with self._lock:
            self._buf += text.replace("\r\n", "\n").replace("\r", "\n")
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                clean = line.strip()
                if clean:
                    self._enqueue(clean)
        return len(text)

    def flush(self):
        with self._lock:
            clean = self._buf.strip()
            self._buf = ""
        if clean:
            self._enqueue(clean)

    def _enqueue(self, line: str):
        try:
            self._queue.put_nowait((line, self._is_stderr))
        except queue.Full:
            pass

    def isatty(self) -> bool:
        return False


class FlatActionButton(tk.Frame):
    """Crisp flat dark-mode button with optional subtitle, hover glow, and border."""

    def __init__(
        self,
        parent,
        title: str,
        subtitle: str = "",
        badge: str = "",
        command=None,
        bg: str = C_SURFACE_ALT,
        hover_bg: str = "#162638",
        border: str = C_BORDER,
        fg: str = C_TEXT,
        sub_fg: str = C_TEXT_MUTED,
        title_size: int = 10,
        title_bold: bool = True,
        padx: int = 12,
        pady: int = 9,
        align: str = "left",
    ):
        super().__init__(
            parent,
            bg=bg,
            highlightbackground=border,
            highlightcolor=border,
            highlightthickness=1,
            bd=0,
            cursor="hand2",
        )
        self._command = command
        self._bg = bg
        self._hover_bg = hover_bg
        self._border = border
        self._fg = fg
        self._sub_fg = sub_fg
        self._enabled = True

        self._inner = tk.Frame(self, bg=bg)
        self._inner.pack(fill="both", expand=True, padx=padx, pady=pady)

        weight = "bold" if title_bold else "normal"
        if align == "center":
            self._title_lbl = tk.Label(
                self._inner,
                text=title,
                bg=bg,
                fg=fg,
                font=(FONT_UI, title_size, weight),
                anchor="center",
            )
            self._title_lbl.pack(fill="x", expand=True)
            self._badge_lbl = None
        else:
            top_row = tk.Frame(self._inner, bg=bg)
            top_row.pack(fill="x")
            self._top_row = top_row
            self._title_lbl = tk.Label(
                top_row,
                text=title,
                bg=bg,
                fg=fg,
                font=(FONT_UI, title_size, weight),
                anchor="w",
            )
            self._title_lbl.pack(side="left", fill="x", expand=True)
            self._badge_lbl = tk.Label(
                top_row,
                text=badge,
                bg=bg,
                fg=sub_fg,
                font=(FONT_MONO, 8, "bold"),
                anchor="e",
            )
            if badge:
                self._badge_lbl.pack(side="right", padx=(6, 0))

        self._sub_lbl = None
        if subtitle or align != "center":
            self._sub_lbl = tk.Label(
                self._inner,
                text=subtitle,
                bg=bg,
                fg=sub_fg,
                font=(FONT_UI, 8),
                anchor="center" if align == "center" else "w",
            )
            if subtitle:
                self._sub_lbl.pack(fill="x", pady=(2, 0))

        self._bind_recursive(self)

    def _bind_recursive(self, widget):
        widget.bind("<Enter>", self._on_enter)
        widget.bind("<Leave>", self._on_leave)
        widget.bind("<Button-1>", self._on_click)
        for child in widget.winfo_children():
            self._bind_recursive(child)

    def _apply_bg(self, color: str):
        self.configure(bg=color)
        self._inner.configure(bg=color)
        self._title_lbl.configure(bg=color)
        if hasattr(self, "_top_row"):
            self._top_row.configure(bg=color)
        if self._badge_lbl is not None:
            self._badge_lbl.configure(bg=color)
        if self._sub_lbl is not None:
            self._sub_lbl.configure(bg=color)

    def _on_enter(self, _ev):
        if self._enabled:
            self._apply_bg(self._hover_bg)

    def _on_leave(self, _ev):
        self._apply_bg(self._bg)

    def _on_click(self, _ev):
        if self._enabled and self._command is not None:
            self._command()

    def set_style(
        self,
        title: str = None,
        subtitle: str = None,
        badge: str = None,
        bg: str = None,
        hover_bg: str = None,
        border: str = None,
        fg: str = None,
        sub_fg: str = None,
        badge_fg: str = None,
        enabled: bool = None,
    ):
        if enabled is not None:
            self._enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
        if bg is not None:
            self._bg = bg
        if hover_bg is not None:
            self._hover_bg = hover_bg
        if border is not None:
            self._border = border
            self.configure(highlightbackground=border, highlightcolor=border)
        if fg is not None:
            self._fg = fg
            self._title_lbl.configure(fg=fg)
        if sub_fg is not None:
            self._sub_fg = sub_fg
            if self._sub_lbl is not None:
                self._sub_lbl.configure(fg=sub_fg)
        if badge_fg is not None and self._badge_lbl is not None:
            self._badge_lbl.configure(fg=badge_fg)
        if title is not None:
            self._title_lbl.configure(text=title)
        if badge is not None and self._badge_lbl is not None:
            self._badge_lbl.configure(text=badge)
            if badge and not self._badge_lbl.winfo_ismapped():
                self._badge_lbl.pack(side="right", padx=(6, 0))
            elif not badge and self._badge_lbl.winfo_ismapped():
                self._badge_lbl.pack_forget()
        if subtitle is not None and self._sub_lbl is not None:
            self._sub_lbl.configure(text=subtitle)
            if subtitle and not self._sub_lbl.winfo_ismapped():
                self._sub_lbl.pack(fill="x", pady=(2, 0))
            elif not subtitle and self._sub_lbl.winfo_ismapped():
                self._sub_lbl.pack_forget()
        self._apply_bg(self._bg)


class TelemetrySparkline(tk.Canvas):
    """Smooth live FPS sparkline rendered directly inside the top telemetry display."""

    def __init__(self, parent, height: int = 44):
        super().__init__(
            parent,
            height=height,
            bg="#041018",
            highlightthickness=1,
            highlightbackground="#102C3D",
            bd=0,
        )
        self._samples = deque(maxlen=60)
        self._target_fps = 60.0
        self._live = False
        self.bind("<Configure>", lambda _e: self.redraw())

    def push(self, fps: float, target_fps: float):
        self._samples.append(max(0.0, float(fps)))
        self._target_fps = max(15.0, float(target_fps))
        self._live = True
        self.redraw()

    def clear(self, target_fps: float = None):
        self._samples.clear()
        if target_fps is not None:
            self._target_fps = max(15.0, float(target_fps))
        self._live = False
        self.redraw()

    def redraw(self):
        self.delete("all")
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())

        # Subtle grid lines
        self.create_line(0, h * 0.5, w, h * 0.5, fill="#0C2230", dash=(3, 4))

        max_val = max(self._target_fps * 1.15, max(self._samples, default=0.0) * 1.08, 30.0)
        target_y = h - 4 - ((self._target_fps / max_val) * (h - 8))
        self.create_line(0, target_y, w, target_y, fill="#164A5E", dash=(4, 3))
        self.create_text(
            w - 6,
            max(8, target_y - 6),
            text=f"{int(self._target_fps)} FPS",
            fill="#478097",
            font=(FONT_MONO, 7),
            anchor="e",
        )

        if len(self._samples) < 2:
            label = "HISTORIAL FPS EN TIEMPO REAL" if self._live else "EN ESPERA DE SEÑAL DE VIDEO..."
            self.create_text(
                10,
                h / 2,
                text=label,
                fill="#2E576B",
                font=(FONT_MONO, 8),
                anchor="w",
            )
            return

        step = (w - 4) / max(1, (self._samples.maxlen - 1))
        offset_x = w - 2 - step * (len(self._samples) - 1)
        pts = []
        for idx, val in enumerate(self._samples):
            x = offset_x + idx * step
            y = h - 3 - ((val / max_val) * (h - 8))
            y = max(3, min(h - 3, y))
            pts.append((x, y))

        poly = [(pts[0][0], h - 1)] + pts + [(pts[-1][0], h - 1)]
        flat_poly = [coord for pt in poly for coord in pt]
        flat_line = [coord for pt in pts for coord in pt]
        self.create_polygon(flat_poly, fill="#0A3242", outline="")
        self.create_line(flat_line, fill=C_CYAN, width=2, smooth=False)

        lx, ly = pts[-1]
        self.create_oval(lx - 3, ly - 3, lx + 3, ly + 3, fill=C_GREEN, outline=C_HERO_BG)
        self.create_text(
            8,
            10,
            text=f"FPS LIVE · max {max(self._samples):.0f}",
            fill="#5EA0B8",
            font=(FONT_MONO, 7),
            anchor="w",
        )


class ScreendroidHostApp:
    def __init__(self, root: tk.Tk, auto_start: bool = True):
        self.root = root
        self.root.title(f"Screendroid Host v{APP_VERSION} — KorCore Sym")
        self.root.configure(bg=C_BG)
        self.root.minsize(680, 600)

        self._event_queue = queue.Queue(maxsize=400)
        self._log_queue = queue.Queue(maxsize=600)
        self._host_thread = None
        self._state = None
        self._running = False
        self._closing = False
        self._pulse_on = True

        # User-selected settings (work both before starting and live)
        self._mode = "adb"
        self._selected_monitor = 2
        self._active_monitor = 2
        self._target_fps = 60
        self._preset_120 = False
        self._quality_override = None  # None = Auto
        self._codec_name = "MJPEG"
        self._h264_available = False
        self._audio_enabled = True
        self._win_vol_sync = True
        self._match_res_var = tk.BooleanVar(value=True)
        self._host_var = tk.StringVar(value="192.168.42.129")
        self._port_var = tk.StringVar(value="27183")
        self._tablet_size = (0, 0)
        self._monitors = []
        self._monitor_buttons = {}
        self._log_visible = True
        self._icon_photo = None
        self._status_code = "stopped"

        self._orig_stdout = sys.stdout
        self._orig_stderr = sys.stderr
        sys.stdout = _QueueLogStream(self._log_queue, is_stderr=False)
        sys.stderr = _QueueLogStream(self._log_queue, is_stderr=True)

        self._configure_window_geometry()
        self._load_window_icon()
        self._build_ui()
        self._bind_shortcuts()
        _apply_windows_dark_titlebar(self.root)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Populate monitors + adb availability immediately
        self._refresh_local_monitors(initial=True)
        adb_path = host.find_adb_executable()
        if adb_path:
            self._adb_badge.configure(text="ADB LISTO", fg=C_GREEN, bg=C_GREEN_DIM)
            self._append_log(f"ADB detectado: {adb_path}", "ok")
        else:
            self._adb_badge.configure(text="SIN ADB", fg=C_AMBER, bg=C_AMBER_DIM)
            self._append_log("Aviso: no se encontro adb.exe (usa modo Red TCP o instala Platform-Tools).", "warn")

        self._h264_available = host.check_ffmpeg_h264_usable()
        self._sync_action_buttons()

        self.root.after(80, self._poll_queues)
        self.root.after(650, self._pulse_status_dot)
        if auto_start:
            self.root.after(280, self.start_streaming)

    def _configure_window_geometry(self):
        w, h = 780, 740
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 20)
        self.root.geometry(f"{w}x{min(h, max(600, sh - 70))}+{x}+{y}")

    def _load_window_icon(self):
        ico = _find_asset_path("screendroid.ico")
        if ico and sys.platform == "win32":
            try:
                self.root.iconbitmap(ico)
            except Exception:
                pass
        try:
            from PIL import Image, ImageTk
            img_path = ico or _find_asset_path("usb_display_icon_1796215405553.jpg")
            if img_path:
                img = Image.open(img_path).convert("RGBA").resize((34, 34), Image.LANCZOS)
                self._icon_photo = ImageTk.PhotoImage(img)
                if not (ico and sys.platform == "win32"):
                    self.root.iconphoto(True, self._icon_photo)
        except Exception:
            self._icon_photo = None

    def _build_ui(self):
        outer = tk.Frame(self.root, bg=C_BG)
        outer.pack(fill="both", expand=True, padx=16, pady=12)

        # ---- 1. Header bar ----
        header = tk.Frame(outer, bg=C_BG)
        header.pack(fill="x", pady=(0, 10))

        brand = tk.Frame(header, bg=C_BG)
        brand.pack(side="left")
        if self._icon_photo is not None:
            tk.Label(brand, image=self._icon_photo, bg=C_BG).pack(side="left", padx=(0, 10))
        title_col = tk.Frame(brand, bg=C_BG)
        title_col.pack(side="left")
        t_row = tk.Frame(title_col, bg=C_BG)
        t_row.pack(anchor="w")
        tk.Label(t_row, text="SCREENDROID", bg=C_BG, fg=C_TEXT, font=(FONT_UI, 14, "bold")).pack(side="left")
        tk.Label(t_row, text=" HOST", bg=C_BG, fg=C_CYAN, font=(FONT_UI, 14, "bold")).pack(side="left")
        tk.Label(
            t_row,
            text=f" v{APP_VERSION} ",
            bg=C_CYAN_DIM,
            fg=C_CYAN,
            font=(FONT_MONO, 8, "bold"),
        ).pack(side="left", padx=(8, 0), pady=(2, 0))
        tk.Label(
            title_col,
            text="Monitor USB secundario · Video, cursor, tacto y audio · KorCore Sym",
            bg=C_BG,
            fg=C_TEXT_MUTED,
            font=(FONT_UI, 8),
        ).pack(anchor="w")

        self._status_pill = tk.Frame(
            header,
            bg=C_SURFACE_ALT,
            highlightbackground=C_BORDER,
            highlightthickness=1,
        )
        self._status_pill.pack(side="right", pady=2)
        self._status_dot = tk.Label(self._status_pill, text="●", bg=C_SURFACE_ALT, fg=C_TEXT_MUTED, font=(FONT_UI, 10))
        self._status_dot.pack(side="left", padx=(10, 4), pady=5)
        self._status_lbl = tk.Label(
            self._status_pill,
            text="DETENIDO",
            bg=C_SURFACE_ALT,
            fg=C_TEXT,
            font=(FONT_MONO, 9, "bold"),
        )
        self._status_lbl.pack(side="left", padx=(0, 11), pady=5)

        # ---- 2. TOP HERO TELEMETRY SCREEN ----
        self._hero = tk.Frame(
            outer,
            bg=C_HERO_BG,
            highlightbackground=C_BORDER_BRIGHT,
            highlightthickness=2,
        )
        self._hero.pack(fill="x", pady=(0, 12))

        hero_top = tk.Frame(self._hero, bg="#08202E")
        hero_top.pack(fill="x")
        tk.Label(
            hero_top,
            text="  TELEMETRÍA EN VIVO",
            bg="#08202E",
            fg=C_CYAN_TEXT,
            font=(FONT_MONO, 8, "bold"),
        ).pack(side="left", pady=4)

        self._adb_badge = tk.Label(
            hero_top,
            text="ADB ...",
            bg=C_SURFACE_ALT,
            fg=C_TEXT_MUTED,
            font=(FONT_MONO, 7, "bold"),
            padx=6,
            pady=1,
        )
        self._adb_badge.pack(side="right", padx=(4, 8), pady=3)
        self._codec_pill = tk.Label(
            hero_top,
            text="MJPEG TURBO",
            bg=C_CYAN_DIM,
            fg=C_CYAN,
            font=(FONT_MONO, 7, "bold"),
            padx=6,
            pady=1,
        )
        self._codec_pill.pack(side="right", padx=4, pady=3)
        self._mode_pill = tk.Label(
            hero_top,
            text="USB ADB",
            bg="#102736",
            fg=C_TEXT,
            font=(FONT_MONO, 7, "bold"),
            padx=6,
            pady=1,
        )
        self._mode_pill.pack(side="right", padx=4, pady=3)

        # 3 Giant KPI digital readouts: FPS | RESOLUCIÓN | MBPS
        kpi_grid = tk.Frame(self._hero, bg=C_HERO_BG)
        kpi_grid.pack(fill="x", padx=10, pady=(10, 8))
        kpi_grid.columnconfigure(0, weight=1, uniform="kpi")
        kpi_grid.columnconfigure(1, weight=1, uniform="kpi")
        kpi_grid.columnconfigure(2, weight=1, uniform="kpi")

        self._fps_val, self._fps_sub = self._build_kpi_cell(
            kpi_grid, 0, "VELOCIDAD DE CUADROS", "--.-", "FPS", "Objetivo: 60 FPS", C_CYAN
        )
        self._res_val, self._res_sub = self._build_kpi_cell(
            kpi_grid, 1, "RESOLUCIÓN ACTIVA", "---×---", "", "Tablet: esperando...", C_TEXT
        )
        self._mbps_val, self._mbps_sub = self._build_kpi_cell(
            kpi_grid, 2, "ANCHO DE BANDA", "--.--", "Mbps", "Omitidos: 0 · Auto", C_GREEN
        )

        # Mini live FPS sparkline graph
        self._sparkline = TelemetrySparkline(self._hero, height=44)
        self._sparkline.pack(fill="x", padx=12, pady=(0, 6))

        self._hero_msg = tk.Label(
            self._hero,
            text="Pulsa 'Iniciar transmisión' y conecta tu tablet por cable USB.",
            bg=C_HERO_BG,
            fg=C_TEXT_MUTED,
            font=(FONT_UI, 8),
            anchor="w",
        )
        self._hero_msg.pack(fill="x", padx=12, pady=(0, 7))

        # ---- 3. Primary Start/Stop + Connection Mode Bar ----
        ctrl_bar = tk.Frame(outer, bg=C_SURFACE, highlightbackground=C_BORDER, highlightthickness=1)
        ctrl_bar.pack(fill="x", pady=(0, 10))

        ctrl_row = tk.Frame(ctrl_bar, bg=C_SURFACE)
        ctrl_row.pack(fill="x", padx=10, pady=9)

        self._btn_start_stop = FlatActionButton(
            ctrl_row,
            title="▶  Iniciar transmisión",
            command=self.toggle_streaming,
            bg=C_CYAN,
            hover_bg=C_CYAN_HOVER,
            border=C_CYAN,
            fg=C_TEXT_DARK,
            title_size=10,
            padx=18,
            pady=9,
            align="center",
        )
        self._btn_start_stop.pack(side="left", padx=(0, 12))

        mode_wrap = tk.Frame(ctrl_row, bg=C_SURFACE)
        mode_wrap.pack(side="left")
        tk.Label(mode_wrap, text="MODO:", bg=C_SURFACE, fg=C_TEXT_MUTED, font=(FONT_MONO, 8, "bold")).pack(
            side="left", padx=(0, 6)
        )
        self._mode_buttons = {}
        for mode_id, label in (("adb", "USB ADB"), ("tcp", "Red TCP"), ("aoa", "USB AOA"), ("udp", "UDP")):
            btn = FlatActionButton(
                mode_wrap,
                title=label,
                command=lambda m=mode_id: self._select_mode(m),
                title_size=8,
                padx=9,
                pady=6,
                align="center",
            )
            btn.pack(side="left", padx=2)
            self._mode_buttons[mode_id] = btn

        self._chk_match_res = tk.Checkbutton(
            ctrl_row,
            text="Ajustar Monitor 2",
            variable=self._match_res_var,
            bg=C_SURFACE,
            fg=C_TEXT_MUTED,
            selectcolor=C_BG,
            activebackground=C_SURFACE,
            activeforeground=C_TEXT,
            font=(FONT_UI, 8),
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        self._chk_match_res.pack(side="right")

        # Conditional TCP / UDP endpoint bar (shown only when tcp/udp selected)
        self._net_row = tk.Frame(ctrl_bar, bg="#081018")
        tk.Label(self._net_row, text="IP Tablet:", bg="#081018", fg=C_TEXT_MUTED, font=(FONT_UI, 8)).pack(
            side="left", padx=(10, 4), pady=6
        )
        self._host_entry = tk.Entry(
            self._net_row,
            textvariable=self._host_var,
            width=18,
            bg=C_BG,
            fg=C_TEXT,
            insertbackground=C_CYAN,
            font=(FONT_MONO, 9),
            relief="flat",
            highlightthickness=1,
            highlightbackground=C_BORDER,
        )
        self._host_entry.pack(side="left", padx=(0, 12), pady=6)
        tk.Label(self._net_row, text="Puerto:", bg="#081018", fg=C_TEXT_MUTED, font=(FONT_UI, 8)).pack(
            side="left", padx=(0, 4), pady=6
        )
        self._port_entry = tk.Entry(
            self._net_row,
            textvariable=self._port_var,
            width=7,
            bg=C_BG,
            fg=C_TEXT,
            insertbackground=C_CYAN,
            font=(FONT_MONO, 9),
            relief="flat",
            highlightthickness=1,
            highlightbackground=C_BORDER,
        )
        self._port_entry.pack(side="left", pady=6)

        # ---- 4. Monitors Card ----
        mon_card = tk.Frame(outer, bg=C_SURFACE, highlightbackground=C_BORDER, highlightthickness=1)
        mon_card.pack(fill="x", pady=(0, 10))
        mon_hdr = tk.Frame(mon_card, bg=C_SURFACE)
        mon_hdr.pack(fill="x", padx=12, pady=(8, 5))
        tk.Label(mon_hdr, text="MONITORES", bg=C_SURFACE, fg=C_TEXT_MUTED, font=(FONT_MONO, 8, "bold")).pack(
            side="left"
        )
        tk.Label(
            mon_hdr,
            text="Pulsa para cambiar en vivo  ·  Teclas [1–9]",
            bg=C_SURFACE,
            fg="#4F6B82",
            font=(FONT_UI, 8),
        ).pack(side="left", padx=(8, 0))
        self._btn_rescan = FlatActionButton(
            mon_hdr,
            title="↻ Reescanear [R]",
            command=self._action_rescan_monitors,
            title_size=8,
            title_bold=False,
            padx=9,
            pady=3,
            align="center",
        )
        self._btn_rescan.pack(side="right")

        self._monitors_container = tk.Frame(mon_card, bg=C_SURFACE)
        self._monitors_container.pack(fill="x", padx=10, pady=(0, 10))

        # ---- 5. Action Buttons Grid (Live Controls) ----
        act_card = tk.Frame(outer, bg=C_SURFACE, highlightbackground=C_BORDER, highlightthickness=1)
        act_card.pack(fill="x", pady=(0, 10))
        act_hdr = tk.Frame(act_card, bg=C_SURFACE)
        act_hdr.pack(fill="x", padx=12, pady=(8, 5))
        tk.Label(act_hdr, text="ACCIONES Y CONTROLES EN VIVO", bg=C_SURFACE, fg=C_TEXT_MUTED, font=(FONT_MONO, 8, "bold")).pack(
            side="left"
        )
        self._mic_pill = tk.Label(
            act_hdr,
            text="◎ Mic tablet: en espera",
            bg=C_SURFACE,
            fg=C_TEXT_MUTED,
            font=(FONT_UI, 8),
        )
        self._mic_pill.pack(side="right")

        grid = tk.Frame(act_card, bg=C_SURFACE)
        grid.pack(fill="x", padx=10, pady=(0, 10))
        grid.columnconfigure(0, weight=1, uniform="act")
        grid.columnconfigure(1, weight=1, uniform="act")

        # Row 0: Audio PC & Windows Volume Sync
        self._btn_audio = FlatActionButton(
            grid,
            title="♪  Audio PC → Tablet: ON",
            subtitle="Loopback Windows automático",
            badge="[A]",
            command=self._action_toggle_audio,
        )
        self._btn_audio.grid(row=0, column=0, sticky="nsew", padx=(0, 5), pady=(0, 7))

        self._btn_win_vol = FlatActionButton(
            grid,
            title="≡  Vol. Windows: Sync",
            subtitle="Sigue volumen y silencio nativo",
            badge="[W]",
            command=self._action_toggle_win_vol,
        )
        self._btn_win_vol.grid(row=0, column=1, sticky="nsew", padx=(5, 0), pady=(0, 7))

        # Row 1: Codec Toggle & Preset 120 FPS Turbo
        self._btn_codec = FlatActionButton(
            grid,
            title="▣  Códec: MJPEG Turbo",
            subtitle="Pulsa para alternar con H.264",
            badge="[C]",
            command=self._action_toggle_codec,
        )
        self._btn_codec.grid(row=1, column=0, sticky="nsew", padx=(0, 5), pady=(0, 7))

        self._btn_preset_120 = FlatActionButton(
            grid,
            title="⚡  Perfil 120 FPS Turbo: OFF",
            subtitle="Activa 120 FPS + calidad optimizada (Q38)",
            badge="EXP",
            command=self._action_toggle_preset_120,
        )
        self._btn_preset_120.grid(row=1, column=1, sticky="nsew", padx=(5, 0), pady=(0, 7))

        # Row 2: FPS Target Segmented Selector & JPEG Quality Presets
        fps_box = tk.Frame(grid, bg=C_SURFACE_ALT, highlightbackground=C_BORDER, highlightthickness=1)
        fps_box.grid(row=2, column=0, sticky="nsew", padx=(0, 5))
        fps_top = tk.Frame(fps_box, bg=C_SURFACE_ALT)
        fps_top.pack(fill="x", padx=10, pady=(7, 4))
        tk.Label(fps_top, text="OBJETIVO FPS", bg=C_SURFACE_ALT, fg=C_TEXT_MUTED, font=(FONT_MONO, 8, "bold")).pack(
            side="left"
        )
        tk.Label(fps_top, text="[F]", bg=C_SURFACE_ALT, fg="#56758E", font=(FONT_MONO, 8, "bold")).pack(side="right")
        fps_row = tk.Frame(fps_box, bg=C_SURFACE_ALT)
        fps_row.pack(fill="x", padx=8, pady=(0, 8))
        self._fps_buttons = {}
        for fps_opt in (60, 90, 120):
            fps_row.columnconfigure(len(self._fps_buttons), weight=1)
            b = FlatActionButton(
                fps_row,
                title=f"{fps_opt} FPS",
                command=lambda f=fps_opt: self._action_set_fps(f),
                title_size=9,
                padx=6,
                pady=5,
                align="center",
            )
            b.grid(row=0, column=len(self._fps_buttons), sticky="ew", padx=2)
            self._fps_buttons[fps_opt] = b

        q_box = tk.Frame(grid, bg=C_SURFACE_ALT, highlightbackground=C_BORDER, highlightthickness=1)
        q_box.grid(row=2, column=1, sticky="nsew", padx=(5, 0))
        q_top = tk.Frame(q_box, bg=C_SURFACE_ALT)
        q_top.pack(fill="x", padx=10, pady=(7, 4))
        tk.Label(q_top, text="CALIDAD MJPEG", bg=C_SURFACE_ALT, fg=C_TEXT_MUTED, font=(FONT_MONO, 8, "bold")).pack(
            side="left"
        )
        tk.Label(q_top, text="En vivo", bg=C_SURFACE_ALT, fg="#56758E", font=(FONT_UI, 7)).pack(side="right")
        q_row = tk.Frame(q_box, bg=C_SURFACE_ALT)
        q_row.pack(fill="x", padx=8, pady=(0, 8))
        self._q_buttons = {}
        for q_opt, label in ((None, "Auto"), (38, "38"), (50, "50"), (70, "70")):
            col = len(self._q_buttons)
            q_row.columnconfigure(col, weight=1)
            b = FlatActionButton(
                q_row,
                title=label,
                command=lambda q=q_opt: self._action_set_quality(q),
                title_size=9,
                padx=4,
                pady=5,
                align="center",
            )
            b.grid(row=0, column=col, sticky="ew", padx=2)
            self._q_buttons[q_opt] = b

        # ---- 6. Collapsible Log Drawer ----
        self._log_card = tk.Frame(outer, bg=C_SURFACE, highlightbackground=C_BORDER, highlightthickness=1)
        self._log_card.pack(fill="both", expand=True)

        log_hdr = tk.Frame(self._log_card, bg=C_SURFACE)
        log_hdr.pack(fill="x", padx=10, pady=5)
        self._log_toggle_btn = tk.Label(
            log_hdr,
            text="▾  REGISTRO DE ACTIVIDAD",
            bg=C_SURFACE,
            fg=C_TEXT_MUTED,
            font=(FONT_MONO, 8, "bold"),
            cursor="hand2",
        )
        self._log_toggle_btn.pack(side="left")
        self._log_toggle_btn.bind("<Button-1>", lambda _e: self._toggle_log())

        btn_clr = tk.Label(
            log_hdr, text="Limpiar", bg=C_SURFACE, fg=C_TEXT_MUTED, font=(FONT_UI, 8), cursor="hand2", padx=6
        )
        btn_clr.pack(side="right")
        btn_clr.bind("<Button-1>", lambda _e: self._clear_log())

        btn_copy = tk.Label(
            log_hdr, text="Copiar log", bg=C_SURFACE, fg=C_CYAN_TEXT, font=(FONT_UI, 8), cursor="hand2", padx=6
        )
        btn_copy.pack(side="right")
        btn_copy.bind("<Button-1>", lambda _e: self._copy_log())

        self._log_text = scrolledtext.ScrolledText(
            self._log_card,
            height=6,
            bg=C_LOG_BG,
            fg="#B7D2E6",
            insertbackground=C_CYAN,
            font=(FONT_MONO, 8),
            relief="flat",
            bd=0,
            padx=8,
            pady=6,
            state="disabled",
            wrap="word",
        )
        self._log_text.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._log_text.tag_configure("ok", foreground=C_GREEN)
        self._log_text.tag_configure("info", foreground=C_CYAN_TEXT)
        self._log_text.tag_configure("warn", foreground=C_AMBER)
        self._log_text.tag_configure("err", foreground=C_RED)
        self._log_text.tag_configure("muted", foreground=C_TEXT_MUTED)

        self._sync_mode_buttons()

    def _build_kpi_cell(self, parent, col: int, label: str, value: str, unit: str, subtitle: str, color: str):
        cell = tk.Frame(
            parent,
            bg=C_HERO_CELL,
            highlightbackground="#113142",
            highlightthickness=1,
        )
        padx = (0, 6) if col == 0 else ((6, 0) if col == 2 else (3, 3))
        cell.grid(row=0, column=col, sticky="nsew", padx=padx)

        tk.Label(
            cell,
            text=label,
            bg=C_HERO_CELL,
            fg="#6393A8",
            font=(FONT_MONO, 7, "bold"),
        ).pack(anchor="w", padx=12, pady=(8, 0))

        val_row = tk.Frame(cell, bg=C_HERO_CELL)
        val_row.pack(anchor="w", padx=12, pady=(1, 0))
        val_lbl = tk.Label(
            val_row,
            text=value,
            bg=C_HERO_CELL,
            fg=color,
            font=(FONT_MONO, 24, "bold"),
        )
        val_lbl.pack(side="left")
        if unit:
            tk.Label(
                val_row,
                text=f" {unit}",
                bg=C_HERO_CELL,
                fg=C_TEXT_MUTED,
                font=(FONT_UI, 9, "bold"),
            ).pack(side="left", anchor="s", pady=(0, 6))

        sub_lbl = tk.Label(
            cell,
            text=subtitle,
            bg=C_HERO_CELL,
            fg=C_TEXT_MUTED,
            font=(FONT_UI, 8),
            anchor="w",
        )
        sub_lbl.pack(fill="x", padx=12, pady=(0, 8))
        return val_lbl, sub_lbl

    def _bind_shortcuts(self):
        self.root.bind("<Key>", self._on_key_press)
        self.root.bind("<Control-q>", lambda _e: self._on_close())

    def _on_key_press(self, event):
        if isinstance(self.root.focus_get(), tk.Entry):
            return
        ch = (event.char or "").lower()
        if not ch:
            return
        if ch.isdigit() and ch != "0":
            self._action_select_monitor(int(ch))
        elif ch == "a":
            self._action_toggle_audio()
        elif ch == "w":
            self._action_toggle_win_vol()
        elif ch == "c":
            self._action_toggle_codec()
        elif ch == "f":
            nxt = 90 if self._target_fps < 85 else (120 if self._target_fps < 115 else 60)
            self._action_set_fps(nxt)
        elif ch == "r":
            self._action_rescan_monitors()

    # ---- Streaming lifecycle ----
    def toggle_streaming(self):
        if self._running:
            self.stop_streaming()
        else:
            self.start_streaming()

    def start_streaming(self):
        if self._running:
            return
        try:
            port = int(self._port_var.get().strip() or "27183")
            if not (1 <= port <= 65535):
                raise ValueError
        except ValueError:
            self._append_log("Puerto invalido (usa un numero entre 1 y 65535).", "err")
            return

        host_ip = self._host_var.get().strip() or "127.0.0.1"
        cli_args = [
            "--mode", self._mode,
            "--host", host_ip,
            "--port", str(port),
            "--monitor", str(self._selected_monitor),
            "--fps", str(self._target_fps),
            "--codec", "h264" if self._codec_name == "H264" else "auto",
        ]
        if self._preset_120:
            cli_args.append("--preset-120")
        if self._quality_override is not None:
            cli_args.extend(["--quality", str(self._quality_override)])
        if not self._match_res_var.get():
            cli_args.append("--no-match-res")
        if not self._audio_enabled:
            cli_args.append("--no-audio")
        if not self._win_vol_sync:
            cli_args.append("--no-win-volume")

        parser = host.build_arg_parser()
        args = parser.parse_args(cli_args)

        self._state = host.MonitorState(
            self._selected_monitor,
            local_audio_enabled=self._audio_enabled,
            local_win_volume_enabled=self._win_vol_sync,
            initial_fps=120 if self._preset_120 else self._target_fps,
            telemetry_callback=self._on_telemetry_from_worker,
            initial_quality=self._quality_override,
        )
        self._running = True
        self._set_status("waiting", f"Esperando tablet ({self._mode.upper()})...")
        self._sparkline.clear(self._target_fps)
        self._sync_start_stop_button()
        self._sync_mode_buttons()

        def _worker():
            try:
                host.run_host(args, state=self._state, enable_key_listener=False, show_banner=False)
            except Exception as exc:
                self._on_telemetry_from_worker("error", {"message": str(exc)})
            finally:
                self._on_telemetry_from_worker("worker_exit", {})

        self._host_thread = threading.Thread(target=_worker, daemon=True)
        self._host_thread.start()

    def stop_streaming(self):
        if not self._running:
            return
        if self._state is not None:
            self._state.stop_requested = True
        self._hero_msg.configure(text="Deteniendo transmisión y restaurando resolución del monitor...", fg=C_AMBER)
        self._btn_start_stop.set_style(title="Deteniendo...", enabled=False)

    def _on_telemetry_from_worker(self, event_type: str, data: dict):
        try:
            self._event_queue.put_nowait((event_type, data))
        except queue.Full:
            if event_type == "stats":
                return
            try:
                self._event_queue.get_nowait()
                self._event_queue.put_nowait((event_type, data))
            except Exception:
                pass

    # ---- Queue polling & UI updates ----
    def _poll_queues(self):
        # Drain logs
        for _ in range(40):
            try:
                line, is_err = self._log_queue.get_nowait()
            except queue.Empty:
                break
            tag = "err" if is_err else self._classify_log_line(line)
            self._append_log(line, tag)

        # Drain telemetry events
        for _ in range(40):
            try:
                ev_type, data = self._event_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_telemetry(ev_type, data)

        if not self._closing:
            self.root.after(80, self._poll_queues)

    def _classify_log_line(self, line: str) -> str:
        low = line.lower()
        if "[error]" in low or "fallo" in low or "error" in low:
            return "err"
        if "[aviso]" in low or "esperando" in low or "nota:" in low:
            return "warn"
        if line.startswith("->") or "activo" in low or "conectado" in low:
            return "info"
        if line.startswith("===") or line.startswith("---"):
            return "muted"
        return ""

    def _handle_telemetry(self, ev_type: str, data: dict):
        if ev_type == "stats":
            fps = float(data.get("fps", 0.0))
            mbps = float(data.get("mbps", 0.0))
            w = int(data.get("width", 0))
            h = int(data.get("height", 0))
            mon = int(data.get("monitor", self._active_monitor))
            dropped = int(data.get("dropped", 0))
            codec = data.get("codec", self._codec_name)
            detail = data.get("detail", codec)
            target = int(data.get("target_fps", self._target_fps))

            prev_codec = self._codec_name
            prev_target = self._target_fps
            self._active_monitor = mon
            self._codec_name = codec
            self._target_fps = target
            fps_color = C_GREEN if fps >= target * 0.85 else (C_CYAN if fps >= target * 0.6 else C_AMBER)
            self._fps_val.configure(text=f"{fps:4.1f}", fg=fps_color)
            self._fps_sub.configure(text=f"Objetivo: {target} FPS")
            self._res_val.configure(text=f"{w}×{h}")
            tw, th = self._tablet_size
            tab_txt = f"Tablet {tw}×{th} · " if tw > 0 else ""
            self._res_sub.configure(text=f"{tab_txt}Monitor {mon}")
            self._mbps_val.configure(text=f"{mbps:4.2f}")
            self._mbps_sub.configure(text=f"Omitidos: {dropped} · {detail}")
            self._codec_pill.configure(
                text="H.264 HW" if codec == "H264" else "MJPEG TURBO",
                bg=C_VIOLET_DIM if codec == "H264" else C_CYAN_DIM,
                fg=C_VIOLET if codec == "H264" else C_CYAN,
            )
            self._sparkline.push(fps, target)
            if self._status_code != "live":
                self._set_status("live", f"Transmitiendo Monitor {mon} ({w}×{h}) · {detail}")
            else:
                self._hero_msg.configure(text=f"Transmitiendo Monitor {mon} con puntero visible · {detail}", fg=C_CYAN_TEXT)
            if codec != prev_codec or target != prev_target:
                self._sync_action_buttons()

        elif ev_type == "pipeline":
            codec = data.get("codec", self._codec_name)
            detail = data.get("detail", codec)
            w = int(data.get("width", 0))
            h = int(data.get("height", 0))
            mon = int(data.get("monitor", self._active_monitor))
            target = int(data.get("target_fps", self._target_fps))
            self._codec_name = codec
            self._active_monitor = mon
            self._target_fps = target
            if w > 0 and h > 0:
                self._res_val.configure(text=f"{w}×{h}")
            self._fps_sub.configure(text=f"Objetivo: {target} FPS")
            self._codec_pill.configure(
                text="H.264 HW" if codec == "H264" else "MJPEG TURBO",
                bg=C_VIOLET_DIM if codec == "H264" else C_CYAN_DIM,
                fg=C_VIOLET if codec == "H264" else C_CYAN,
            )
            self._hero_msg.configure(text=f"Pipeline activo: {detail} · Monitor {mon}", fg=C_CYAN_TEXT)
            self._sync_action_buttons()

        elif ev_type == "monitors":
            self._monitors = data.get("monitors", [])
            self._active_monitor = int(data.get("active", self._active_monitor))
            self._selected_monitor = self._active_monitor
            self._tablet_size = (int(data.get("tablet_w", 0)), int(data.get("tablet_h", 0)))
            self._render_monitor_buttons()

        elif ev_type == "monitor_selected":
            self._selected_monitor = int(data.get("index", self._selected_monitor))
            self._render_monitor_buttons()

        elif ev_type == "audio":
            audio_on = bool(data.get("audio_on", self._audio_enabled))
            local_on = bool(data.get("local_audio", self._audio_enabled))
            win_sync = bool(data.get("win_vol_sync", self._win_vol_sync))
            mic_on = bool(data.get("mic_on", False))
            a_status = str(data.get("audio_status", ""))
            m_status = str(data.get("mic_status", ""))
            self._audio_enabled = local_on
            self._win_vol_sync = bool(data.get("local_win_vol", win_sync))

            short_dev = a_status.replace("ACTIVO -> ", "").split("(")[0].strip()
            if len(short_dev) > 36:
                short_dev = short_dev[:35] + "…"
            self._btn_audio.set_style(
                title=f"♪  Audio PC → Tablet: {'ON' if audio_on else 'OFF'}",
                subtitle=short_dev or ("Activo" if audio_on else "Silenciado"),
                bg=C_GREEN_DIM if audio_on else C_SURFACE_ALT,
                hover_bg="#104431" if audio_on else "#162638",
                border=C_GREEN if audio_on else C_BORDER,
                fg=C_TEXT if audio_on else C_TEXT_MUTED,
            )
            self._btn_win_vol.set_style(
                title=f"≡  Vol. Windows: {'Sync' if win_sync else 'Fijo 100%'}",
                subtitle="Sigue volumen/mute nativo" if win_sync else "Ignora volumen de Windows",
                bg=C_CYAN_DIM if win_sync else C_SURFACE_ALT,
                hover_bg="#10475A" if win_sync else "#162638",
                border=C_CYAN if win_sync else C_BORDER,
                fg=C_TEXT if win_sync else C_TEXT_MUTED,
            )
            short_mic = m_status if len(m_status) <= 36 else m_status[:35] + "…"
            self._mic_pill.configure(
                text=f"◎ Mic tablet: {'ACTIVO' if mic_on else 'en espera'}",
                fg=C_GREEN if mic_on else C_TEXT_MUTED,
            )
            if mic_on and short_mic:
                self._mic_pill.configure(text=f"◎ {short_mic}", fg=C_GREEN)

        elif ev_type == "target_fps":
            self._target_fps = int(data.get("target_fps", self._target_fps))
            self._fps_sub.configure(text=f"Objetivo: {self._target_fps} FPS")
            self._sync_action_buttons()

        elif ev_type == "capabilities":
            self._h264_available = bool(data.get("h264_available", self._h264_available))
            self._sync_action_buttons()

        elif ev_type == "notice":
            msg = str(data.get("message", ""))
            if msg:
                self._hero_msg.configure(text=msg, fg=C_AMBER)

        elif ev_type == "status":
            st = data.get("state", "waiting")
            msg = str(data.get("message", ""))
            if st == "waiting":
                self._reset_kpi_readouts()
                self._set_status("waiting", msg or "Esperando tablet...")
            elif st == "connected":
                self._set_status("live", msg or "Tablet conectada")
            elif st == "stopped":
                self._reset_kpi_readouts()
                self._set_status("stopped", "Transmisión detenida. Pulsa 'Iniciar transmisión' para reconectar.")

        elif ev_type == "error":
            msg = str(data.get("message", "Error inesperado"))
            self._append_log(f"[ERROR] {msg}", "err")
            self._hero_msg.configure(text=f"Error: {msg}", fg=C_RED)

        elif ev_type == "worker_exit":
            self._running = False
            self._state = None
            self._reset_kpi_readouts()
            self._set_status("stopped", "Transmisión detenida.")
            self._sync_start_stop_button()
            self._sync_mode_buttons()

    def _reset_kpi_readouts(self):
        self._fps_val.configure(text="--.-", fg=C_CYAN)
        self._fps_sub.configure(text=f"Objetivo: {self._target_fps} FPS")
        self._res_val.configure(text="---×---")
        self._res_sub.configure(text="Tablet: esperando...")
        self._mbps_val.configure(text="--.--")
        self._mbps_sub.configure(text="Omitidos: 0")
        self._sparkline.clear(self._target_fps)

    def _set_status(self, code: str, message: str):
        self._status_code = code
        if code == "live":
            self._status_pill.configure(bg=C_GREEN_DIM, highlightbackground=C_GREEN)
            self._status_dot.configure(bg=C_GREEN_DIM, fg=C_GREEN)
            self._status_lbl.configure(bg=C_GREEN_DIM, fg=C_GREEN, text=f"EN VIVO · {self._mode.upper()}")
            self._hero.configure(highlightbackground=C_CYAN)
            self._hero_msg.configure(text=message, fg=C_CYAN_TEXT)
        elif code == "waiting":
            self._status_pill.configure(bg=C_AMBER_DIM, highlightbackground=C_AMBER)
            self._status_dot.configure(bg=C_AMBER_DIM, fg=C_AMBER)
            self._status_lbl.configure(bg=C_AMBER_DIM, fg=C_AMBER, text=f"ESPERANDO {self._mode.upper()}")
            self._hero.configure(highlightbackground="#3D5A6C")
            self._hero_msg.configure(text=message, fg=C_AMBER)
        else:
            self._status_pill.configure(bg=C_SURFACE_ALT, highlightbackground=C_BORDER)
            self._status_dot.configure(bg=C_SURFACE_ALT, fg=C_TEXT_MUTED)
            self._status_lbl.configure(bg=C_SURFACE_ALT, fg=C_TEXT_MUTED, text="DETENIDO")
            self._hero.configure(highlightbackground=C_BORDER_BRIGHT)
            self._hero_msg.configure(text=message, fg=C_TEXT_MUTED)

    def _pulse_status_dot(self):
        self._pulse_on = not self._pulse_on
        if self._status_code == "live":
            self._status_dot.configure(fg=C_GREEN if self._pulse_on else "#0E6B42")
        elif self._status_code == "waiting":
            self._status_dot.configure(fg=C_AMBER if self._pulse_on else "#6B4E12")
        if not self._closing:
            self.root.after(650, self._pulse_status_dot)

    # ---- Button Actions ----
    def _select_mode(self, mode_id: str):
        if self._running:
            self._hero_msg.configure(text="Detén la transmisión antes de cambiar el modo de conexión.", fg=C_AMBER)
            return
        self._mode = mode_id
        self._mode_pill.configure(text={"adb": "USB ADB", "tcp": "RED TCP", "aoa": "USB AOA", "udp": "UDP"}[mode_id])
        self._sync_mode_buttons()
        if mode_id in ("tcp", "udp"):
            self._net_row.pack(fill="x", padx=2, pady=(0, 2))
        else:
            self._net_row.pack_forget()

    def _refresh_local_monitors(self, initial: bool = False):
        mons = host.detect_monitors_summary()
        if mons:
            self._monitors = mons
            if initial:
                self._selected_monitor = 2 if len(mons) >= 2 else 1
                self._active_monitor = self._selected_monitor
        elif not self._monitors:
            self._monitors = [
                {"index": 1, "width": 1920, "height": 1080, "left": 0, "top": 0, "role": "Principal"},
            ]
        self._render_monitor_buttons()

    def _render_monitor_buttons(self):
        for child in self._monitors_container.winfo_children():
            child.destroy()
        self._monitor_buttons.clear()

        if not self._monitors:
            return

        for col, m in enumerate(self._monitors):
            idx = m["index"]
            self._monitors_container.columnconfigure(col, weight=1, uniform="mon")
            is_active = (idx == self._selected_monitor)
            btn = FlatActionButton(
                self._monitors_container,
                title=f"◫  Monitor {idx}",
                subtitle=f"{m['width']}×{m['height']} · {m['role']}",
                badge="ACTIVO" if is_active else f"[{idx}]",
                command=lambda i=idx: self._action_select_monitor(i),
                bg=C_CYAN_DIM if is_active else C_SURFACE_ALT,
                hover_bg="#104A5E" if is_active else "#162638",
                border=C_CYAN if is_active else C_BORDER,
                fg=C_CYAN if is_active else C_TEXT,
                sub_fg=C_TEXT if is_active else C_TEXT_MUTED,
                title_size=9,
                padx=11,
                pady=8,
            )
            btn.set_style(badge_fg=C_CYAN if is_active else C_TEXT_MUTED)
            pad_l = 0 if col == 0 else 4
            pad_r = 0 if col == len(self._monitors) - 1 else 4
            btn.grid(row=0, column=col, sticky="ew", padx=(pad_l, pad_r))
            self._monitor_buttons[idx] = btn

    def _action_select_monitor(self, idx: int):
        if idx < 1:
            return
        if self._monitors and idx > len(self._monitors):
            return
        self._selected_monitor = idx
        self._active_monitor = idx
        if self._state is not None:
            self._state.set_index(idx)
            self._append_log(f"-> Cambiando a Monitor {idx}...", "info")
        self._render_monitor_buttons()

    def _action_rescan_monitors(self):
        self._append_log("-> Reescaneando monitores de Windows...", "info")
        if self._state is not None:
            self._state.request_rescan()
        self._refresh_local_monitors(initial=False)

    def _action_toggle_audio(self):
        if self._state is not None:
            new_val = self._state.toggle_local_audio()
            self._audio_enabled = new_val
            self._append_log(f"-> Audio PC -> Tablet: {'ACTIVADO' if new_val else 'SILENCIADO'}", "info")
        else:
            self._audio_enabled = not self._audio_enabled
        self._sync_action_buttons()

    def _action_toggle_win_vol(self):
        if self._state is not None:
            new_val = self._state.toggle_local_win_volume()
            self._win_vol_sync = new_val
            self._append_log(
                f"-> Volumen nativo de Windows: {'SINCRONIZADO' if new_val else 'FIJO 100%'}", "info"
            )
        else:
            self._win_vol_sync = not self._win_vol_sync
        self._sync_action_buttons()

    def _action_toggle_codec(self):
        if self._state is not None:
            self._state.request_codec_toggle()
            self._append_log("-> Solicitando cambio de códec (MJPEG <-> H.264)...", "info")
        else:
            if self._codec_name == "MJPEG":
                if self._h264_available or host.check_ffmpeg_h264_usable():
                    self._h264_available = True
                    self._codec_name = "H264"
                else:
                    self._append_log("[Aviso] ffmpeg con libx264 no encontrado; se usará MJPEG Turbo.", "warn")
                    self._hero_msg.configure(text="ffmpeg (libx264) no disponible; usando MJPEG Turbo.", fg=C_AMBER)
            else:
                self._codec_name = "MJPEG"
            self._sync_action_buttons()

    def _action_set_fps(self, fps: int):
        self._target_fps = fps
        if fps != 120:
            self._preset_120 = False
        self._fps_sub.configure(text=f"Objetivo: {fps} FPS")
        if self._state is not None:
            if self._state.set_target_fps(fps):
                self._append_log(f"-> Cambiando objetivo a {fps} FPS...", "info")
        self._sync_action_buttons()

    def _action_set_quality(self, quality):
        self._quality_override = quality
        if self._state is not None:
            if self._state.set_quality_override(quality):
                lbl = "Auto" if quality is None else str(quality)
                self._append_log(f"-> Calidad MJPEG ajustada a {lbl}...", "info")
        self._sync_action_buttons()

    def _action_toggle_preset_120(self):
        self._preset_120 = not self._preset_120
        if self._preset_120:
            self._target_fps = 120
            self._quality_override = 38
            self._append_log("-> Perfil 120 FPS Turbo ACTIVADO (120 FPS · Q38).", "info")
        else:
            self._target_fps = 60
            self._quality_override = None
            self._append_log("-> Perfil 120 FPS Turbo DESACTIVADO (60 FPS · Auto).", "info")
        if self._state is not None:
            self._state.set_quality_override(self._quality_override)
            self._state.set_target_fps(self._target_fps)
        self._sync_action_buttons()

    # ---- Button visual sync ----
    def _sync_start_stop_button(self):
        if self._running:
            self._btn_start_stop.set_style(
                title="■  Detener transmisión",
                bg=C_RED,
                hover_bg=C_RED_HOVER,
                border=C_RED,
                fg="#FFFFFF",
                enabled=True,
            )
        else:
            self._btn_start_stop.set_style(
                title="▶  Iniciar transmisión",
                bg=C_CYAN,
                hover_bg=C_CYAN_HOVER,
                border=C_CYAN,
                fg=C_TEXT_DARK,
                enabled=True,
            )

    def _sync_mode_buttons(self):
        for mode_id, btn in self._mode_buttons.items():
            sel = (mode_id == self._mode)
            btn.set_style(
                bg=C_CYAN_DIM if sel else C_SURFACE_ALT,
                hover_bg="#104A5E" if sel else "#162638",
                border=C_CYAN if sel else C_BORDER,
                fg=C_CYAN if sel else C_TEXT_MUTED,
                enabled=not self._running,
            )
        self._chk_match_res.configure(state="disabled" if self._running else "normal")

    def _sync_action_buttons(self):
        self._btn_audio.set_style(
            title=f"♪  Audio PC → Tablet: {'ON' if self._audio_enabled else 'OFF'}",
            bg=C_GREEN_DIM if self._audio_enabled else C_SURFACE_ALT,
            hover_bg="#104431" if self._audio_enabled else "#162638",
            border=C_GREEN if self._audio_enabled else C_BORDER,
            fg=C_TEXT if self._audio_enabled else C_TEXT_MUTED,
        )
        self._btn_win_vol.set_style(
            title=f"≡  Vol. Windows: {'Sync' if self._win_vol_sync else 'Fijo 100%'}",
            subtitle="Sigue volumen/mute nativo" if self._win_vol_sync else "Ignora volumen de Windows",
            bg=C_CYAN_DIM if self._win_vol_sync else C_SURFACE_ALT,
            hover_bg="#10475A" if self._win_vol_sync else "#162638",
            border=C_CYAN if self._win_vol_sync else C_BORDER,
            fg=C_TEXT if self._win_vol_sync else C_TEXT_MUTED,
        )
        is_h264 = (self._codec_name == "H264")
        h264_hint = "Pulsa para volver a MJPEG" if is_h264 else (
            "Pulsa para alternar a H.264" if self._h264_available else "Universal · ffmpeg no detectado"
        )
        self._btn_codec.set_style(
            title=f"▣  Códec: {'H.264 (ffmpeg)' if is_h264 else 'MJPEG Turbo'}",
            subtitle=h264_hint,
            bg=C_VIOLET_DIM if is_h264 else C_SURFACE_ALT,
            hover_bg="#262D5C" if is_h264 else "#162638",
            border=C_VIOLET if is_h264 else C_BORDER,
            fg=C_TEXT,
        )
        self._codec_pill.configure(
            text="H.264 HW" if is_h264 else "MJPEG TURBO",
            bg=C_VIOLET_DIM if is_h264 else C_CYAN_DIM,
            fg=C_VIOLET if is_h264 else C_CYAN,
        )
        self._btn_preset_120.set_style(
            title=f"⚡  Perfil 120 FPS Turbo: {'ON' if self._preset_120 else 'OFF'}",
            subtitle="120 FPS + Q38 activo (experimental)" if self._preset_120 else "Activa 120 FPS + calidad Q38",
            bg=C_VIOLET_DIM if self._preset_120 else C_SURFACE_ALT,
            hover_bg="#262D5C" if self._preset_120 else "#162638",
            border=C_VIOLET if self._preset_120 else C_BORDER,
            fg=C_VIOLET if self._preset_120 else C_TEXT,
        )
        for fps_opt, btn in self._fps_buttons.items():
            active = (self._target_fps == fps_opt)
            is_hi = (fps_opt == 120)
            btn.set_style(
                bg=(C_VIOLET_DIM if is_hi else C_CYAN_DIM) if active else C_BG,
                hover_bg=("#262D5C" if is_hi else "#104A5E") if active else "#122130",
                border=(C_VIOLET if is_hi else C_CYAN) if active else C_BORDER,
                fg=(C_VIOLET if is_hi else C_CYAN) if active else C_TEXT_MUTED,
            )
        for q_opt, btn in self._q_buttons.items():
            active = (self._quality_override == q_opt)
            btn.set_style(
                bg=C_CYAN_DIM if active else C_BG,
                hover_bg="#104A5E" if active else "#122130",
                border=C_CYAN if active else C_BORDER,
                fg=C_CYAN if active else C_TEXT_MUTED,
            )

    # ---- Log helpers ----
    def _append_log(self, text: str, tag: str = ""):
        ts = time.strftime("%H:%M:%S")
        self._log_text.configure(state="normal")
        self._log_text.insert("end", f"[{ts}] ", "muted")
        if tag:
            self._log_text.insert("end", text + "\n", tag)
        else:
            self._log_text.insert("end", text + "\n")
        # Keep log bounded to 350 lines
        lines = int(self._log_text.index("end-1c").split(".")[0])
        if lines > 350:
            self._log_text.delete("1.0", f"{lines - 350}.0")
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    def _clear_log(self):
        self._log_text.configure(state="normal")
        self._log_text.delete("1.0", "end")
        self._log_text.configure(state="disabled")

    def _copy_log(self):
        content = self._log_text.get("1.0", "end-1c")
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        self._hero_msg.configure(text="Registro copiado al portapapeles.", fg=C_GREEN)

    def _toggle_log(self):
        self._log_visible = not self._log_visible
        if self._log_visible:
            self._log_text.pack(fill="both", expand=True, padx=8, pady=(0, 8))
            self._log_toggle_btn.configure(text="▾  REGISTRO DE ACTIVIDAD")
        else:
            self._log_text.pack_forget()
            self._log_toggle_btn.configure(text="▸  REGISTRO DE ACTIVIDAD (oculto)")

    # ---- Clean Shutdown ----
    def _on_close(self):
        if self._closing:
            return
        self._closing = True
        if self._state is not None:
            self._state.stop_requested = True
        self._hero_msg.configure(text="Cerrando y restaurando monitor...", fg=C_AMBER)
        self._wait_close(deadline=time.monotonic() + 2.5)

    def _wait_close(self, deadline: float):
        t = self._host_thread
        if t is not None and t.is_alive() and time.monotonic() < deadline:
            self.root.after(80, lambda: self._wait_close(deadline))
            return
        sys.stdout = self._orig_stdout
        sys.stderr = self._orig_stderr
        try:
            self.root.destroy()
        except Exception:
            pass


def _run_smoke_test(out_path: str) -> int:
    """Headless self-check used by CI inside the frozen --windowed .exe."""
    adb_bin = host.find_adb_executable()
    parser = host.build_arg_parser()
    help_text = parser.format_help()
    result = {
        "ok": True,
        "version": APP_VERSION,
        "tkinter_version": getattr(tk, "TkVersion", None),
        "tcl_version": getattr(tk, "TclVersion", None),
        "adb_found": bool(adb_bin),
        "adb_path": adb_bin or "",
        "has_preset_120": "--preset-120" in help_text,
        "frozen": bool(getattr(sys, "frozen", False)),
    }
    if not result["has_preset_120"] or result["tkinter_version"] is None:
        result["ok"] = False
    if out_path:
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
    return 0 if result["ok"] else 1


def main():
    argv = sys.argv[1:]
    if "--smoke-test" in argv:
        idx = argv.index("--smoke-test")
        out_file = argv[idx + 1] if idx + 1 < len(argv) else ""
        sys.exit(_run_smoke_test(out_file))

    if "--cli" in argv:
        sys.argv = [sys.argv[0]] + [a for a in argv if a != "--cli"]
        host.main()
        return

    auto_start = "--no-autostart" not in argv
    host.enable_windows_dpi_awareness()
    root = tk.Tk()
    ScreendroidHostApp(root, auto_start=auto_start)
    root.mainloop()


if __name__ == "__main__":
    main()
