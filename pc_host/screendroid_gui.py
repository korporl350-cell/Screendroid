#!/usr/bin/env python3
"""
Screendroid Host GUI v1.1.2 — Autor: KorCore Sym (GNU GPLv3)
Aplicacion grafica simple y moderna para Windows (sin ventana CMD).
Incluye pantalla superior con FPS, resolucion y Mbps en vivo, y controles
claros para usuarios cotidianos.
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

import customtkinter as ctk

# Locate usb_display_host.py both from source tree and inside PyInstaller bundle
_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ASSETS_HOST = os.path.abspath(
    os.path.join(_HERE, "..", "app", "src", "main", "assets", "pc_host")
)
for _cand in (_REPO_ASSETS_HOST, _HERE):
    if os.path.isdir(_cand) and _cand not in sys.path:
        sys.path.insert(0, _cand)

import usb_display_host as host  # noqa: E402

APP_VERSION = "1.1.2"

# Modern dark Screendroid palette
C_BG = "#070C12"
C_CARD = "#0F1824"
C_CARD_INNER = "#142131"
C_HERO = "#081A26"
C_HERO_TILE = "#0D2534"
C_BORDER = "#1D2F42"
C_BORDER_IDLE = "#1A3A4E"
C_CYAN = "#00E5FF"
C_CYAN_HOVER = "#3BEBFF"
C_CYAN_SOFT = "#0C3848"
C_CYAN_TEXT = "#7FEFFF"
C_GREEN = "#22E58B"
C_GREEN_SOFT = "#0C3526"
C_AMBER = "#FFB020"
C_AMBER_SOFT = "#38280B"
C_RED = "#FF4D6A"
C_RED_HOVER = "#FF6C85"
C_TEXT = "#F0F7FF"
C_MUTED = "#87A0B5"
C_DARK_TEXT = "#041218"

FONT_UI = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
FONT_NUM = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
FONT_MONO = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"


def _apply_windows_dark_titlebar(window):
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        val = ctypes.c_int(1)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
            )
    except Exception:
        pass


def _find_asset(filename: str):
    roots = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.extend([meipass, os.path.join(meipass, "assets")])
    roots.extend([
        _HERE,
        os.path.abspath(os.path.join(_HERE, "..", "build_exe")),
        os.path.abspath(os.path.join(_HERE, "..", "app", "src", "main", "res", "drawable")),
    ])
    for base in roots:
        path = os.path.join(base, filename)
        if os.path.isfile(path):
            return path
    return None


def _humanize_wait_message(raw: str, mode: str) -> str:
    """Translates technical ADB / socket messages into plain, friendly Spanish."""
    low = (raw or "").lower()
    if mode == "adb":
        if "unauthorized" in low:
            return "Acepta el permiso USB que apareció en la pantalla de tu tablet."
        if "offline" in low:
            return "Tablet sin respuesta. Desconecta y vuelve a conectar el cable USB."
        if "no devices" in low or "not found" in low or "sin dispositivo" in low:
            return "Conecta tu tablet por cable USB y activa la depuración USB."
        if "more than one" in low:
            return "Hay más de un dispositivo USB conectado. Deja solo la tablet."
        if "no se encontro 'adb'" in low:
            return "Falta el controlador USB (adb). Usa modo Wi-Fi o reinstala la app."
        if "tardo mas" in low or "timed out" in low or "timeout" in low:
            return "Esperando respuesta de tu tablet por cable USB..."
        if "refused" in low or "rechaz" in low or "10061" in low or "closed" in low or "reset" in low or "interrumpida" in low:
            return "Cable listo. Abre la app Screendroid en tu tablet para iniciar."
        return "Buscando tu tablet por cable USB..."
    if mode in ("tcp", "udp"):
        if "refused" in low or "10061" in low:
            return "Abre Screendroid en tu tablet y verifica que la IP sea correcta."
        if "timed out" in low or "timeout" in low or "unreachable" in low:
            return "No se alcanza la tablet. Revisa que estén en la misma red o IP."
        return "Conectando con la tablet por red..."
    return "Buscando tablet por USB directo..."


class _SilentLogCapture(io.TextIOBase):
    """Captures stdout/stderr safely in --windowed mode without showing a CMD console."""

    def __init__(self, ring: deque):
        self._ring = ring
        self._lock = threading.Lock()
        self._buf = ""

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
                    self._ring.append(f"[{time.strftime('%H:%M:%S')}] {clean}")
        return len(text)

    def flush(self):
        with self._lock:
            clean = self._buf.strip()
            self._buf = ""
        if clean:
            self._ring.append(f"[{time.strftime('%H:%M:%S')}] {clean}")

    def isatty(self) -> bool:
        return False


class MiniFpsWave(tk.Canvas):
    """Clean, subtle live FPS wave graph inside the top telemetry display."""

    def __init__(self, parent, height: int = 34):
        super().__init__(
            parent,
            height=height,
            bg="#06141E",
            highlightthickness=0,
            bd=0,
        )
        self._samples = deque(maxlen=50)
        self._target = 60.0
        self.bind("<Configure>", lambda _e: self.redraw())

    def push(self, fps: float, target: float):
        self._samples.append(max(0.0, float(fps)))
        self._target = max(15.0, float(target))
        self.redraw()

    def clear(self, target: float = None):
        self._samples.clear()
        if target is not None:
            self._target = max(15.0, float(target))
        self.redraw()

    def redraw(self):
        self.delete("all")
        w = max(2, self.winfo_width())
        h = max(2, self.winfo_height())
        if len(self._samples) < 2:
            self.create_line(10, h * 0.65, w - 10, h * 0.65, fill="#113143", width=1, dash=(4, 4))
            return

        max_v = max(self._target * 1.15, max(self._samples) * 1.08, 30.0)
        ty = h - 4 - (self._target / max_v) * (h - 8)
        self.create_line(0, ty, w, ty, fill="#154457", dash=(3, 4))

        step = (w - 4) / max(1, self._samples.maxlen - 1)
        x0 = w - 2 - step * (len(self._samples) - 1)
        pts = []
        for i, val in enumerate(self._samples):
            x = x0 + i * step
            y = max(3, min(h - 3, h - 3 - (val / max_v) * (h - 8)))
            pts.append((x, y))

        poly = [(pts[0][0], h)] + pts + [(pts[-1][0], h)]
        self.create_polygon([c for p in poly for c in p], fill="#0B3546", outline="")
        self.create_line([c for p in pts for c in p], fill=C_CYAN, width=2, smooth=True)
        lx, ly = pts[-1]
        self.create_oval(lx - 3, ly - 3, lx + 3, ly + 3, fill=C_GREEN, outline=C_HERO)


class ScreendroidDesktopApp(ctk.CTk):
    BASE_HEIGHT = 605
    ADV_EXTRA_HEIGHT = 178

    def __init__(self, auto_start: bool = True):
        super().__init__(fg_color=C_BG)
        self.title("Screendroid")
        self.resizable(False, False)

        self._events = queue.Queue(maxsize=300)
        self._logs = deque(maxlen=400)
        self._orig_stdout = sys.stdout
        self._orig_stderr = sys.stderr
        sys.stdout = _SilentLogCapture(self._logs)
        sys.stderr = _SilentLogCapture(self._logs)

        self._state = None
        self._worker = None
        self._running = False
        self._closing = False
        self._status_code = "idle"
        self._pulse = True
        self._adv_open = False
        self._log_window = None
        self._logo_img = None

        # App state
        self._mode = "adb"
        self._selected_monitor = 2
        self._active_monitor = 2
        self._monitors = []
        self._tablet_size = (0, 0)
        self._target_fps = 60
        self._codec_name = "MJPEG"
        self._h264_available = False
        self._quality_override = None
        self._preset_120 = False
        self._audio_var = ctk.BooleanVar(value=True)
        self._win_vol_var = ctk.BooleanVar(value=True)
        self._match_res_var = ctk.BooleanVar(value=True)
        self._ip_var = ctk.StringVar(value="192.168.42.129")
        self._port_var = ctk.StringVar(value="27183")
        self._audio_device_hint = "Se escucha en la tablet"

        self._center_window(590, self.BASE_HEIGHT)
        self._load_icon()
        self._build_ui()
        _apply_windows_dark_titlebar(self)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Quick initial hardware detection
        self._refresh_monitors(initial=True)
        self._h264_available = host.check_ffmpeg_h264_usable()

        self.after(90, self._poll_events)
        self.after(700, self._tick_pulse)
        if auto_start:
            self.after(320, self.start_streaming)

    def _center_window(self, width: int, height: int):
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = max(0, (sw - width) // 2)
        y = max(0, (sh - height) // 2 - 20)
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _load_icon(self):
        ico = _find_asset("screendroid.ico")
        if ico and sys.platform == "win32":
            try:
                self.iconbitmap(ico)
            except Exception:
                pass
        try:
            from PIL import Image
            img_path = ico or _find_asset("usb_display_icon_1796215405553.jpg")
            if img_path:
                pil_img = Image.open(img_path).convert("RGBA")
                self._logo_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(38, 38))
        except Exception:
            self._logo_img = None

    def _build_ui(self):
        root = ctk.CTkFrame(self, fg_color="transparent")
        root.pack(fill="both", expand=True, padx=20, pady=16)

        # ---- 1. Header ----
        hdr = ctk.CTkFrame(root, fg_color="transparent")
        hdr.pack(fill="x", pady=(0, 12))

        left = ctk.CTkFrame(hdr, fg_color="transparent")
        left.pack(side="left")
        if self._logo_img is not None:
            ctk.CTkLabel(left, text="", image=self._logo_img).pack(side="left", padx=(0, 10))
        titles = ctk.CTkFrame(left, fg_color="transparent")
        titles.pack(side="left")
        t_row = ctk.CTkFrame(titles, fg_color="transparent")
        t_row.pack(anchor="w")
        ctk.CTkLabel(
            t_row, text="Screendroid", font=(FONT_UI, 19, "bold"), text_color=C_TEXT
        ).pack(side="left")
        ctk.CTkLabel(
            t_row,
            text=f"v{APP_VERSION}",
            font=(FONT_UI, 10, "bold"),
            text_color=C_CYAN,
            fg_color=C_CYAN_SOFT,
            corner_radius=6,
            padx=6,
            pady=1,
        ).pack(side="left", padx=(8, 0), pady=(2, 0))
        ctk.CTkLabel(
            titles,
            text="Usa tu tablet como segunda pantalla",
            font=(FONT_UI, 11),
            text_color=C_MUTED,
        ).pack(anchor="w")

        self._status_pill = ctk.CTkFrame(
            hdr,
            fg_color=C_CARD,
            border_color=C_BORDER,
            border_width=1,
            corner_radius=20,
        )
        self._status_pill.pack(side="right", pady=4)
        self._status_dot = ctk.CTkLabel(
            self._status_pill, text="●", font=(FONT_UI, 11), text_color=C_MUTED, width=10
        )
        self._status_dot.pack(side="left", padx=(11, 4), pady=4)
        self._status_text = ctk.CTkLabel(
            self._status_pill, text="Listo", font=(FONT_UI, 11, "bold"), text_color=C_MUTED
        )
        self._status_text.pack(side="left", padx=(0, 12), pady=4)

        # ---- 2. Top Live Screen (FPS | Resolución | Mbps) ----
        self._hero = ctk.CTkFrame(
            root,
            fg_color=C_HERO,
            border_color=C_BORDER_IDLE,
            border_width=2,
            corner_radius=18,
        )
        self._hero.pack(fill="x", pady=(0, 14))

        self._guide_lbl = ctk.CTkLabel(
            self._hero,
            text="Conecta tu tablet por cable USB y pulsa Conectar.",
            font=(FONT_UI, 12),
            text_color=C_CYAN_TEXT,
            anchor="w",
        )
        self._guide_lbl.pack(fill="x", padx=16, pady=(12, 8))

        tiles = ctk.CTkFrame(self._hero, fg_color="transparent")
        tiles.pack(fill="x", padx=14, pady=(0, 10))
        tiles.grid_columnconfigure((0, 1, 2), weight=1, uniform="tile")

        self._fps_val, self._fps_sub = self._make_kpi_tile(tiles, 0, "FPS", "--", "Objetivo 60", C_CYAN)
        self._res_val, self._res_sub = self._make_kpi_tile(tiles, 1, "RESOLUCIÓN", "--", "Sin señal", C_TEXT)
        self._mbps_val, self._mbps_sub = self._make_kpi_tile(tiles, 2, "MBPS", "--", "Velocidad", C_GREEN)

        wave_wrap = ctk.CTkFrame(self._hero, fg_color="#06141E", corner_radius=10)
        wave_wrap.pack(fill="x", padx=14, pady=(0, 12))
        self._wave = MiniFpsWave(wave_wrap, height=34)
        self._wave.pack(fill="x", padx=6, pady=4)

        # ---- 3. Main Big Connect / Stop Button ----
        self._main_btn = ctk.CTkButton(
            root,
            text="▶   Conectar tablet",
            font=(FONT_UI, 15, "bold"),
            height=48,
            corner_radius=14,
            fg_color=C_CYAN,
            hover_color=C_CYAN_HOVER,
            text_color=C_DARK_TEXT,
            command=self.toggle_streaming,
        )
        self._main_btn.pack(fill="x", pady=(0, 14))

        # ---- 4. Screen / Monitor Selector ----
        mon_card = ctk.CTkFrame(
            root, fg_color=C_CARD, border_color=C_BORDER, border_width=1, corner_radius=16
        )
        mon_card.pack(fill="x", pady=(0, 12))

        mon_hdr = ctk.CTkFrame(mon_card, fg_color="transparent")
        mon_hdr.pack(fill="x", padx=14, pady=(10, 6))
        ctk.CTkLabel(
            mon_hdr, text="Pantalla a compartir", font=(FONT_UI, 12, "bold"), text_color=C_TEXT
        ).pack(side="left")
        ctk.CTkButton(
            mon_hdr,
            text="↻ Actualizar",
            font=(FONT_UI, 11),
            width=92,
            height=26,
            corner_radius=8,
            fg_color=C_CARD_INNER,
            hover_color="#1E3247",
            text_color=C_CYAN_TEXT,
            command=self._action_rescan,
        ).pack(side="right")

        self._mon_row = ctk.CTkFrame(mon_card, fg_color="transparent")
        self._mon_row.pack(fill="x", padx=12, pady=(0, 12))

        # ---- 5. Quick Friendly Controls (2x2) ----
        ctrl_card = ctk.CTkFrame(
            root, fg_color=C_CARD, border_color=C_BORDER, border_width=1, corner_radius=16
        )
        ctrl_card.pack(fill="x", pady=(0, 10))

        grid = ctk.CTkFrame(ctrl_card, fg_color="transparent")
        grid.pack(fill="x", padx=12, pady=12)
        grid.grid_columnconfigure((0, 1), weight=1, uniform="ctrl")

        # Audio switch tile
        a_tile = ctk.CTkFrame(grid, fg_color=C_CARD_INNER, corner_radius=12)
        a_tile.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 8))
        a_left = ctk.CTkFrame(a_tile, fg_color="transparent")
        a_left.pack(side="left", fill="both", expand=True, padx=(12, 4), pady=10)
        ctk.CTkLabel(
            a_left, text="Sonido del PC", font=(FONT_UI, 12, "bold"), text_color=C_TEXT, anchor="w"
        ).pack(fill="x")
        self._audio_sub = ctk.CTkLabel(
            a_left, text="Se escucha en la tablet", font=(FONT_UI, 10), text_color=C_MUTED, anchor="w"
        )
        self._audio_sub.pack(fill="x")
        self._audio_sw = ctk.CTkSwitch(
            a_tile,
            text="",
            width=44,
            variable=self._audio_var,
            progress_color=C_GREEN,
            button_color="#FFFFFF",
            button_hover_color="#E5F7FF",
            fg_color="#25384B",
            command=self._action_toggle_audio,
        )
        self._audio_sw.pack(side="right", padx=(0, 10))

        # Windows volume sync switch tile
        v_tile = ctk.CTkFrame(grid, fg_color=C_CARD_INNER, corner_radius=12)
        v_tile.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 8))
        v_left = ctk.CTkFrame(v_tile, fg_color="transparent")
        v_left.pack(side="left", fill="both", expand=True, padx=(12, 4), pady=10)
        ctk.CTkLabel(
            v_left, text="Volumen Windows", font=(FONT_UI, 12, "bold"), text_color=C_TEXT, anchor="w"
        ).pack(fill="x")
        self._vol_sub = ctk.CTkLabel(
            v_left, text="Sincronizado con el PC", font=(FONT_UI, 10), text_color=C_MUTED, anchor="w"
        )
        self._vol_sub.pack(fill="x")
        self._vol_sw = ctk.CTkSwitch(
            v_tile,
            text="",
            width=44,
            variable=self._win_vol_var,
            progress_color=C_CYAN,
            button_color="#FFFFFF",
            button_hover_color="#E5F7FF",
            fg_color="#25384B",
            command=self._action_toggle_win_vol,
        )
        self._vol_sw.pack(side="right", padx=(0, 10))

        # FPS selector tile
        f_tile = ctk.CTkFrame(grid, fg_color=C_CARD_INNER, corner_radius=12)
        f_tile.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        ctk.CTkLabel(
            f_tile, text="Fluidez (FPS)", font=(FONT_UI, 11, "bold"), text_color=C_MUTED, anchor="w"
        ).pack(fill="x", padx=12, pady=(8, 4))
        self._fps_seg = ctk.CTkSegmentedButton(
            f_tile,
            values=["60", "90", "120"],
            font=(FONT_UI, 12, "bold"),
            height=30,
            corner_radius=9,
            fg_color="#0A131D",
            selected_color=C_CYAN,
            selected_hover_color=C_CYAN_HOVER,
            unselected_color="#0A131D",
            unselected_hover_color="#1A2C3E",
            text_color=C_TEXT,
            text_color_disabled=C_MUTED,
            command=self._action_fps_seg,
        )
        self._fps_seg.set("60")
        self._fps_seg.pack(fill="x", padx=10, pady=(0, 10))
        self._style_segmented_text(self._fps_seg, "60")

        # Video mode selector tile
        c_tile = ctk.CTkFrame(grid, fg_color=C_CARD_INNER, corner_radius=12)
        c_tile.grid(row=1, column=1, sticky="nsew", padx=(6, 0))
        ctk.CTkLabel(
            c_tile, text="Modo de video", font=(FONT_UI, 11, "bold"), text_color=C_MUTED, anchor="w"
        ).pack(fill="x", padx=12, pady=(8, 4))
        self._codec_seg = ctk.CTkSegmentedButton(
            c_tile,
            values=["Rápido", "Compacto"],
            font=(FONT_UI, 12, "bold"),
            height=30,
            corner_radius=9,
            fg_color="#0A131D",
            selected_color=C_CYAN,
            selected_hover_color=C_CYAN_HOVER,
            unselected_color="#0A131D",
            unselected_hover_color="#1A2C3E",
            text_color=C_TEXT,
            command=self._action_codec_seg,
        )
        self._codec_seg.set("Rápido")
        self._codec_seg.pack(fill="x", padx=10, pady=(0, 10))
        self._style_segmented_text(self._codec_seg, "Rápido")

        # ---- 6. Subtle Footer + Hidden Advanced Options ----
        footer = ctk.CTkFrame(root, fg_color="transparent")
        footer.pack(fill="x", pady=(2, 0))

        self._adv_btn = ctk.CTkButton(
            footer,
            text="▸  Opciones avanzadas",
            font=(FONT_UI, 11),
            height=26,
            width=155,
            fg_color="transparent",
            hover_color=C_CARD,
            text_color=C_MUTED,
            anchor="w",
            command=self._toggle_advanced,
        )
        self._adv_btn.pack(side="left")

        self._mic_lbl = ctk.CTkLabel(
            footer,
            text="KorCore Sym · GPLv3",
            font=(FONT_UI, 10),
            text_color="#4D667A",
        )
        self._mic_lbl.pack(side="right")

        # Collapsible Advanced Panel (CLOSED by default)
        self._adv_panel = ctk.CTkFrame(
            root, fg_color=C_CARD, border_color=C_BORDER, border_width=1, corner_radius=14
        )
        adv_row1 = ctk.CTkFrame(self._adv_panel, fg_color="transparent")
        adv_row1.pack(fill="x", padx=12, pady=(10, 6))
        ctk.CTkLabel(adv_row1, text="Conexión:", font=(FONT_UI, 11), text_color=C_MUTED).pack(
            side="left", padx=(0, 8)
        )
        self._mode_seg = ctk.CTkSegmentedButton(
            adv_row1,
            values=["Cable USB", "Wi-Fi / Red", "USB Directo"],
            font=(FONT_UI, 11, "bold"),
            height=28,
            corner_radius=8,
            fg_color="#0A131D",
            selected_color=C_CYAN_SOFT,
            selected_hover_color="#124A5E",
            unselected_color="#0A131D",
            unselected_hover_color="#1A2C3E",
            text_color=C_TEXT,
            command=self._action_mode_seg,
        )
        self._mode_seg.set("Cable USB")
        self._mode_seg.pack(side="left", fill="x", expand=True)

        self._net_row = ctk.CTkFrame(self._adv_panel, fg_color="transparent")
        ctk.CTkLabel(self._net_row, text="IP Tablet:", font=(FONT_UI, 11), text_color=C_MUTED).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkEntry(
            self._net_row,
            textvariable=self._ip_var,
            width=155,
            height=28,
            corner_radius=8,
            fg_color="#0A131D",
            border_color=C_BORDER,
            font=(FONT_MONO, 11),
        ).pack(side="left", padx=(0, 12))
        ctk.CTkLabel(self._net_row, text="Puerto:", font=(FONT_UI, 11), text_color=C_MUTED).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkEntry(
            self._net_row,
            textvariable=self._port_var,
            width=80,
            height=28,
            corner_radius=8,
            fg_color="#0A131D",
            border_color=C_BORDER,
            font=(FONT_MONO, 11),
        ).pack(side="left")

        self._adv_row2 = ctk.CTkFrame(self._adv_panel, fg_color="transparent")
        self._adv_row2.pack(fill="x", padx=12, pady=(4, 6))
        ctk.CTkLabel(self._adv_row2, text="Calidad:", font=(FONT_UI, 11), text_color=C_MUTED).pack(
            side="left", padx=(0, 14)
        )
        self._q_seg = ctk.CTkSegmentedButton(
            self._adv_row2,
            values=["Auto", "Turbo", "Media", "Alta"],
            font=(FONT_UI, 11, "bold"),
            height=28,
            corner_radius=8,
            fg_color="#0A131D",
            selected_color=C_CYAN_SOFT,
            selected_hover_color="#124A5E",
            unselected_color="#0A131D",
            unselected_hover_color="#1A2C3E",
            text_color=C_TEXT,
            command=self._action_quality_seg,
        )
        self._q_seg.set("Auto")
        self._q_seg.pack(side="left", fill="x", expand=True)

        adv_row3 = ctk.CTkFrame(self._adv_panel, fg_color="transparent")
        adv_row3.pack(fill="x", padx=12, pady=(4, 10))
        self._match_chk = ctk.CTkCheckBox(
            adv_row3,
            text="Ajustar resolución de Pantalla 2",
            variable=self._match_res_var,
            font=(FONT_UI, 11),
            text_color=C_MUTED,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=5,
            fg_color=C_CYAN,
            hover_color=C_CYAN_HOVER,
            checkmark_color=C_DARK_TEXT,
        )
        self._match_chk.pack(side="left")
        ctk.CTkButton(
            adv_row3,
            text="Ver historial técnico",
            font=(FONT_UI, 11),
            height=26,
            width=136,
            corner_radius=8,
            fg_color=C_CARD_INNER,
            hover_color="#1E3247",
            text_color=C_MUTED,
            command=self._open_log_dialog,
        ).pack(side="right")

    def _make_kpi_tile(self, parent, col: int, title: str, value: str, sub: str, color: str):
        tile = ctk.CTkFrame(parent, fg_color=C_HERO_TILE, corner_radius=14)
        padx = (0, 6) if col == 0 else ((6, 0) if col == 2 else (3, 3))
        tile.grid(row=0, column=col, sticky="nsew", padx=padx)

        ctk.CTkLabel(
            tile, text=title, font=(FONT_UI, 10, "bold"), text_color="#6EA0B6"
        ).pack(pady=(10, 0))
        val_lbl = ctk.CTkLabel(
            tile, text=value, font=(FONT_NUM, 28, "bold"), text_color=color
        )
        val_lbl.pack(pady=(2, 0))
        sub_lbl = ctk.CTkLabel(
            tile, text=sub, font=(FONT_UI, 10), text_color=C_MUTED
        )
        sub_lbl.pack(pady=(0, 10))
        return val_lbl, sub_lbl

    def _style_segmented_text(self, seg: ctk.CTkSegmentedButton, selected_value: str):
        """Ensures dark readable text on the bright cyan active pill."""
        try:
            for val, btn in seg._buttons_dict.items():
                btn.configure(text_color=C_DARK_TEXT if val == selected_value else C_TEXT)
        except Exception:
            pass

    # ---- Monitor buttons ----
    def _refresh_monitors(self, initial: bool = False):
        found = host.detect_monitors_summary()
        if found:
            self._monitors = found
            if initial:
                self._selected_monitor = 2 if len(found) >= 2 else 1
                self._active_monitor = self._selected_monitor
        elif not self._monitors:
            self._monitors = [
                {"index": 1, "width": 1920, "height": 1080, "left": 0, "top": 0, "role": "Principal"}
            ]
        self._render_monitors()

    def _render_monitors(self):
        for w in self._mon_row.winfo_children():
            w.destroy()
        count = len(self._monitors)
        if count == 0:
            return
        for col, m in enumerate(self._monitors):
            idx = m["index"]
            self._mon_row.grid_columnconfigure(col, weight=1, uniform="mon")
            active = (idx == self._selected_monitor)
            role = "Principal" if m["role"] == "Principal" else "Secundaria"
            label = f"Pantalla {idx}  ·  {role}\n{m['width']} × {m['height']}"
            btn = ctk.CTkButton(
                self._mon_row,
                text=label,
                font=(FONT_UI, 12, "bold" if active else "normal"),
                height=52,
                corner_radius=12,
                fg_color=C_CYAN_SOFT if active else C_CARD_INNER,
                hover_color="#114C61" if active else "#1B2E42",
                border_color=C_CYAN if active else C_BORDER,
                border_width=2 if active else 1,
                text_color=C_CYAN if active else C_TEXT,
                command=lambda i=idx: self._action_select_monitor(i),
            )
            pad_l = 0 if col == 0 else 5
            pad_r = 0 if col == count - 1 else 5
            btn.grid(row=0, column=col, sticky="ew", padx=(pad_l, pad_r))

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
            self._guide_lbl.configure(text="El puerto debe ser un numero entre 1 y 65535.", text_color=C_RED)
            return

        ip = self._ip_var.get().strip() or "127.0.0.1"
        cli = [
            "--mode", self._mode,
            "--host", ip,
            "--port", str(port),
            "--monitor", str(self._selected_monitor),
            "--fps", str(self._target_fps),
            "--codec", "h264" if self._codec_name == "H264" else "auto",
        ]
        if self._preset_120:
            cli.append("--preset-120")
        if self._quality_override is not None:
            cli.extend(["--quality", str(self._quality_override)])
        if not self._match_res_var.get():
            cli.append("--no-match-res")
        if not self._audio_var.get():
            cli.append("--no-audio")
        if not self._win_vol_var.get():
            cli.append("--no-win-volume")

        args = host.build_arg_parser().parse_args(cli)
        self._state = host.MonitorState(
            self._selected_monitor,
            local_audio_enabled=self._audio_var.get(),
            local_win_volume_enabled=self._win_vol_var.get(),
            initial_fps=self._target_fps,
            telemetry_callback=self._push_event,
            initial_quality=self._quality_override,
        )
        self._running = True
        self._set_status("waiting", _humanize_wait_message("", self._mode))
        self._wave.clear(self._target_fps)
        self._sync_main_button()
        self._mode_seg.configure(state="disabled")
        self._match_chk.configure(state="disabled")

        def _run():
            try:
                host.run_host(args, state=self._state, enable_key_listener=False, show_banner=False)
            except Exception as exc:
                self._push_event("error", {"message": str(exc)})
            finally:
                self._push_event("worker_exit", {})

        self._worker = threading.Thread(target=_run, daemon=True)
        self._worker.start()

    def stop_streaming(self):
        if not self._running:
            return
        if self._state is not None:
            self._state.stop_requested = True
        self._main_btn.configure(text="Deteniendo...", state="disabled")
        self._guide_lbl.configure(text="Desconectando y restaurando tu pantalla...", text_color=C_AMBER)

    def _push_event(self, ev_type: str, data: dict):
        try:
            self._events.put_nowait((ev_type, data))
        except queue.Full:
            if ev_type == "stats":
                return
            try:
                self._events.get_nowait()
                self._events.put_nowait((ev_type, data))
            except Exception:
                pass

    def _poll_events(self):
        for _ in range(30):
            try:
                ev_type, data = self._events.get_nowait()
            except queue.Empty:
                break
            self._handle_event(ev_type, data)
        if not self._closing:
            self.after(90, self._poll_events)

    def _handle_event(self, ev_type: str, data: dict):
        if ev_type == "stats":
            fps = float(data.get("fps", 0.0))
            mbps = float(data.get("mbps", 0.0))
            w = int(data.get("width", 0))
            h = int(data.get("height", 0))
            mon = int(data.get("monitor", self._active_monitor))
            target = int(data.get("target_fps", self._target_fps))
            codec = data.get("codec", self._codec_name)

            self._active_monitor = mon
            fps_col = C_GREEN if fps >= target * 0.85 else (C_CYAN if fps >= target * 0.6 else C_AMBER)
            self._fps_val.configure(text=f"{fps:.1f}", text_color=fps_col)
            self._fps_sub.configure(text=f"Objetivo {target}")
            self._res_val.configure(text=f"{w}×{h}")
            self._res_sub.configure(text=f"Pantalla {mon}")
            self._mbps_val.configure(text=f"{mbps:.1f}")
            self._mbps_sub.configure(text="Compacto" if codec == "H264" else "Rápido")
            self._wave.push(fps, target)

            if codec != self._codec_name:
                self._codec_name = codec
                lbl = "Compacto" if codec == "H264" else "Rápido"
                self._codec_seg.set(lbl)
                self._style_segmented_text(self._codec_seg, lbl)
            if self._status_code != "live":
                self._set_status("live", f"Transmitiendo Pantalla {mon} en tu tablet.")

        elif ev_type == "monitors":
            self._monitors = data.get("monitors", [])
            self._active_monitor = int(data.get("active", self._active_monitor))
            self._selected_monitor = self._active_monitor
            self._tablet_size = (int(data.get("tablet_w", 0)), int(data.get("tablet_h", 0)))
            self._render_monitors()

        elif ev_type == "audio":
            local_on = bool(data.get("local_audio", True))
            audio_on = bool(data.get("audio_on", local_on))
            win_sync = bool(data.get("local_win_vol", True))
            mic_on = bool(data.get("mic_on", False))
            status = str(data.get("audio_status", ""))
            short = status.replace("ACTIVO -> ", "").split("(")[0].strip()
            if len(short) > 24:
                short = short[:23] + "…"
            self._audio_var.set(local_on)
            self._win_vol_var.set(win_sync)
            self._audio_sub.configure(text=(short if audio_on and short else ("Se escucha en la tablet" if audio_on else "Silenciado")))
            self._vol_sub.configure(text="Sincronizado con el PC" if win_sync else "Volumen fijo al 100%")
            if mic_on:
                self._mic_lbl.configure(text="● Micrófono de tablet activo", text_color=C_GREEN)
            else:
                self._mic_lbl.configure(text="KorCore Sym · GPLv3", text_color="#4D667A")

        elif ev_type == "target_fps":
            fps = int(data.get("target_fps", self._target_fps))
            self._target_fps = fps
            self._fps_sub.configure(text=f"Objetivo {fps}")
            if str(fps) in ("60", "90", "120"):
                self._fps_seg.set(str(fps))
                self._style_segmented_text(self._fps_seg, str(fps))

        elif ev_type == "capabilities":
            self._h264_available = bool(data.get("h264_available", self._h264_available))

        elif ev_type == "notice":
            self._guide_lbl.configure(
                text="Modo Compacto requiere ffmpeg instalado; continuando en modo Rápido.",
                text_color=C_AMBER,
            )
            self._codec_name = "MJPEG"
            self._codec_seg.set("Rápido")
            self._style_segmented_text(self._codec_seg, "Rápido")

        elif ev_type == "status":
            st = data.get("state", "waiting")
            raw_msg = str(data.get("message", ""))
            if st == "waiting":
                self._reset_tiles()
                self._set_status("waiting", _humanize_wait_message(raw_msg, self._mode))
            elif st == "connected":
                self._set_status("live", "Tablet conectada. Iniciando imagen...")
            elif st == "stopped":
                self._reset_tiles()
                self._set_status("idle", "Desconectado. Pulsa Conectar cuando quieras volver.")

        elif ev_type == "error":
            self._guide_lbl.configure(
                text="Ocurrió un problema de conexión. Revisa el cable e intenta de nuevo.",
                text_color=C_RED,
            )

        elif ev_type == "worker_exit":
            self._running = False
            self._state = None
            self._reset_tiles()
            self._set_status("idle", "Desconectado. Pulsa Conectar tablet para iniciar.")
            self._sync_main_button()
            self._mode_seg.configure(state="normal")
            self._match_chk.configure(state="normal")

    def _reset_tiles(self):
        self._fps_val.configure(text="--", text_color=C_CYAN)
        self._fps_sub.configure(text=f"Objetivo {self._target_fps}")
        self._res_val.configure(text="--")
        self._res_sub.configure(text="Sin señal")
        self._mbps_val.configure(text="--")
        self._mbps_sub.configure(text="Velocidad")
        self._wave.clear(self._target_fps)

    def _set_status(self, code: str, message: str):
        self._status_code = code
        if code == "live":
            self._status_pill.configure(fg_color=C_GREEN_SOFT, border_color=C_GREEN)
            self._status_dot.configure(text_color=C_GREEN)
            self._status_text.configure(text="Conectado", text_color=C_GREEN)
            self._hero.configure(border_color=C_CYAN)
            self._guide_lbl.configure(text=message, text_color=C_CYAN_TEXT)
        elif code == "waiting":
            self._status_pill.configure(fg_color=C_AMBER_SOFT, border_color=C_AMBER)
            self._status_dot.configure(text_color=C_AMBER)
            self._status_text.configure(text="Buscando...", text_color=C_AMBER)
            self._hero.configure(border_color="#3D596A")
            self._guide_lbl.configure(text=message, text_color=C_AMBER)
        else:
            self._status_pill.configure(fg_color=C_CARD, border_color=C_BORDER)
            self._status_dot.configure(text_color=C_MUTED)
            self._status_text.configure(text="Listo", text_color=C_MUTED)
            self._hero.configure(border_color=C_BORDER_IDLE)
            self._guide_lbl.configure(text=message, text_color=C_MUTED)

    def _tick_pulse(self):
        self._pulse = not self._pulse
        if self._status_code == "live":
            self._status_dot.configure(text_color=C_GREEN if self._pulse else "#0D6A42")
        elif self._status_code == "waiting":
            self._status_dot.configure(text_color=C_AMBER if self._pulse else "#75520F")
        if not self._closing:
            self.after(700, self._tick_pulse)

    def _sync_main_button(self):
        if self._running:
            self._main_btn.configure(
                text="■   Detener",
                fg_color=C_RED,
                hover_color=C_RED_HOVER,
                text_color="#FFFFFF",
                state="normal",
            )
        else:
            self._main_btn.configure(
                text="▶   Conectar tablet",
                fg_color=C_CYAN,
                hover_color=C_CYAN_HOVER,
                text_color=C_DARK_TEXT,
                state="normal",
            )

    # ---- User Actions ----
    def _action_select_monitor(self, idx: int):
        self._selected_monitor = idx
        self._active_monitor = idx
        if self._state is not None:
            self._state.set_index(idx)
            self._guide_lbl.configure(text=f"Cambiando a Pantalla {idx}...", text_color=C_CYAN_TEXT)
        self._render_monitors()

    def _action_rescan(self):
        if self._state is not None:
            self._state.request_rescan()
        self._refresh_monitors(initial=False)

    def _action_toggle_audio(self):
        want = self._audio_var.get()
        if self._state is not None and self._state.local_audio_enabled != want:
            self._state.toggle_local_audio()
        self._audio_sub.configure(text="Se escucha en la tablet" if want else "Silenciado")

    def _action_toggle_win_vol(self):
        want = self._win_vol_var.get()
        if self._state is not None and self._state.local_win_volume_enabled != want:
            self._state.toggle_local_win_volume()
        self._vol_sub.configure(text="Sincronizado con el PC" if want else "Volumen fijo al 100%")

    def _action_fps_seg(self, value: str):
        self._style_segmented_text(self._fps_seg, value)
        fps = int(value)
        self._target_fps = fps
        self._preset_120 = (fps == 120 and self._q_seg.get() in ("Auto", "Turbo"))
        self._fps_sub.configure(text=f"Objetivo {fps}")
        if self._state is not None:
            self._state.set_target_fps(fps)

    def _action_codec_seg(self, value: str):
        self._style_segmented_text(self._codec_seg, value)
        want_h264 = (value == "Compacto")
        if want_h264 and not (self._h264_available or host.check_ffmpeg_h264_usable()):
            self._codec_seg.set("Rápido")
            self._style_segmented_text(self._codec_seg, "Rápido")
            self._guide_lbl.configure(
                text="El modo Compacto necesita ffmpeg instalado. Usando modo Rápido.",
                text_color=C_AMBER,
            )
            return
        if want_h264:
            self._h264_available = True
        new_codec = "H264" if want_h264 else "MJPEG"
        if new_codec != self._codec_name:
            self._codec_name = new_codec
            if self._state is not None:
                self._state.request_codec_toggle()

    def _action_mode_seg(self, value: str):
        mapping = {"Cable USB": "adb", "Wi-Fi / Red": "tcp", "USB Directo": "aoa"}
        self._mode = mapping.get(value, "adb")
        if self._mode == "tcp":
            self._net_row.pack(fill="x", padx=12, pady=(0, 6), before=self._adv_row2)
        else:
            self._net_row.pack_forget()
        self._update_window_height()

    def _action_quality_seg(self, value: str):
        q_map = {"Auto": None, "Turbo": 38, "Media": 52, "Alta": 75}
        self._quality_override = q_map.get(value)
        self._preset_120 = (value == "Turbo" and self._target_fps == 120)
        if self._state is not None:
            self._state.set_quality_override(self._quality_override)

    def _toggle_advanced(self):
        self._adv_open = not self._adv_open
        if self._adv_open:
            self._adv_btn.configure(text="▾  Opciones avanzadas", text_color=C_CYAN_TEXT)
            self._adv_panel.pack(fill="x", pady=(8, 0))
        else:
            self._adv_btn.configure(text="▸  Opciones avanzadas", text_color=C_MUTED)
            self._adv_panel.pack_forget()
        self._update_window_height()

    def _update_window_height(self):
        extra = 0
        if self._adv_open:
            extra = self.ADV_EXTRA_HEIGHT if self._mode == "tcp" else (self.ADV_EXTRA_HEIGHT - 34)
        h = self.BASE_HEIGHT + extra
        self.geometry(f"590x{h}")

    def _open_log_dialog(self):
        if self._log_window is not None and self._log_window.winfo_exists():
            self._log_window.focus()
            return
        win = ctk.CTkToplevel(self, fg_color=C_BG)
        win.title("Historial técnico — Screendroid")
        win.geometry("620x360")
        _apply_windows_dark_titlebar(win)
        self._log_window = win

        box = ctk.CTkTextbox(
            win,
            fg_color="#050A0F",
            text_color="#B8D4E8",
            font=(FONT_MONO, 11),
            corner_radius=12,
        )
        box.pack(fill="both", expand=True, padx=14, pady=(14, 8))
        box.insert("1.0", "\n".join(self._logs) if self._logs else "Sin eventos registrados todavía.")
        box.configure(state="disabled")

        bar = ctk.CTkFrame(win, fg_color="transparent")
        bar.pack(fill="x", padx=14, pady=(0, 12))

        def _copy():
            self.clipboard_clear()
            self.clipboard_append("\n".join(self._logs))

        def _refresh():
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", "\n".join(self._logs) if self._logs else "Sin eventos registrados.")
            box.see("end")
            box.configure(state="disabled")

        ctk.CTkButton(bar, text="Copiar", width=90, height=30, fg_color=C_CYAN, text_color=C_DARK_TEXT, hover_color=C_CYAN_HOVER, command=_copy).pack(side="right", padx=(6, 0))
        ctk.CTkButton(bar, text="Actualizar", width=95, height=30, fg_color=C_CARD_INNER, hover_color="#1E3247", command=_refresh).pack(side="right")

    # ---- Clean close ----
    def _on_close(self):
        if self._closing:
            return
        self._closing = True
        if self._state is not None:
            self._state.stop_requested = True
        self._guide_lbl.configure(text="Cerrando y restaurando tu pantalla...", text_color=C_AMBER)
        self._wait_shutdown(time.monotonic() + 2.5)

    def _wait_shutdown(self, deadline: float):
        if self._worker is not None and self._worker.is_alive() and time.monotonic() < deadline:
            self.after(80, lambda: self._wait_shutdown(deadline))
            return
        sys.stdout = self._orig_stdout
        sys.stderr = self._orig_stderr
        try:
            self.destroy()
        except Exception:
            pass


def _run_smoke_test(out_path: str) -> int:
    adb_bin = host.find_adb_executable()
    help_text = host.build_arg_parser().format_help()
    result = {
        "ok": True,
        "version": APP_VERSION,
        "ctk_version": getattr(ctk, "__version__", None),
        "tkinter_version": getattr(tk, "TkVersion", None),
        "adb_found": bool(adb_bin),
        "has_preset_120": "--preset-120" in help_text,
        "frozen": bool(getattr(sys, "frozen", False)),
    }
    if not result["has_preset_120"] or not result["ctk_version"] or result["tkinter_version"] is None:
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
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("dark-blue")
    app = ScreendroidDesktopApp(auto_start=auto_start)
    app.mainloop()


if __name__ == "__main__":
    main()
