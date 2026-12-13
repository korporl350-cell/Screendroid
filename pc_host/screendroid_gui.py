#!/usr/bin/env python3
"""
Screendroid Host GUI v1.2 (Beta estable) — Autor: KorCore Sym (GNU GPLv3)
Aplicacion grafica simple y moderna para Windows (sin ventana CMD).
Incluye:
  - Panel superior en vivo: FPS | Resolucion | Mbps | Latencia (RTT ms) + onda FPS
  - Boton de reinicio rapido del bufer H.264/MJPEG ([B]) junto a Conectar/Detener
  - Selector aislado de dispositivo Android (actua solo con -s SERIAL elegido)
  - Limpieza de forward al detener y `adb kill-server` garantizado al cerrar
  - Autoajuste dinamico por DPI, redimensionado, scroll y atajos (1-9, A, W, C, F, B, R)
"""

import atexit
from collections import deque
import ctypes
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback

import customtkinter as ctk

try:
    import pystray
except Exception:
    pystray = None

# Locate usb_display_host.py both from source tree and inside PyInstaller bundle
_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ASSETS_HOST = os.path.abspath(
    os.path.join(_HERE, "..", "app", "src", "main", "assets", "pc_host")
)
for _cand in (_REPO_ASSETS_HOST, _HERE):
    if os.path.isdir(_cand) and _cand not in sys.path:
        sys.path.insert(0, _cand)

import usb_display_host as host  # noqa: E402

APP_VERSION = "1.2"
GUI_CHANNEL_LABEL = "Beta · Estable"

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
C_BETA_BG = "#0C2D36"
C_BETA_BORDER = "#1E7989"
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

_NO_DEVICES_LABEL = "Ningún dispositivo Android detectado"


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


def _round_image_corners(pil_img, radius: int):
    """Applies a smooth anti-aliased rounded alpha mask so the logo blends into C_BG."""
    from PIL import Image, ImageDraw
    size = pil_img.size
    scale = 4
    big = (size[0] * scale, size[1] * scale)
    mask = Image.new("L", big, 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, big[0] - 1, big[1] - 1), radius=radius * scale, fill=255)
    mask = mask.resize(size, Image.LANCZOS)
    out = pil_img.convert("RGBA")
    existing_alpha = out.getchannel("A")
    combined = Image.composite(existing_alpha, Image.new("L", size, 0), mask)
    out.putalpha(combined)
    return out


def _build_tray_pil_image():
    """Loads the app icon for the Windows notification area, with a crisp vector fallback."""
    from PIL import Image, ImageDraw
    ico_path = _find_asset("screendroid.ico")
    if ico_path:
        try:
            with Image.open(ico_path) as im:
                return im.convert("RGBA").resize((64, 64), Image.LANCZOS)
        except Exception:
            pass
    img = Image.new("RGBA", (64, 64), (7, 12, 18, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 4, 59, 59), radius=14, fill=(10, 32, 46, 255), outline=(0, 229, 255, 255), width=4)
    draw.rounded_rectangle((14, 18, 49, 44), radius=5, fill=(0, 229, 255, 255))
    draw.rectangle((26, 46, 37, 51), fill=(34, 229, 139, 255))
    return img


def _acquire_single_instance_mutex(name: str = "Local\\ScreendroidHost_SingleInstance_v1"):
    """Returns (handle, already_running). Keeps Windows from launching duplicate GUI hosts."""
    if sys.platform != "win32":
        return (None, False)
    try:
        k32 = ctypes.windll.kernel32
        k32.SetLastError(0)
        handle = k32.CreateMutexW(None, False, name)
        last_err = k32.GetLastError()
        if not handle:
            return (None, False)
        return (handle, last_err == 183)  # ERROR_ALREADY_EXISTS
    except Exception:
        return (None, False)


def _release_single_instance_mutex(handle):
    if sys.platform != "win32" or not handle:
        return
    try:
        ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


def _humanize_wait_message(raw: str, mode: str) -> str:
    """Translates technical ADB / socket messages into plain, friendly Spanish."""
    low = (raw or "").lower()
    if mode == "adb":
        if "unauthorized" in low or "sin autorizacion" in low:
            return "Acepta 'Permitir depuración USB' en el dispositivo seleccionado."
        if "offline" in low:
            return "El dispositivo elegido no responde (offline). Reconecta su cable USB."
        if "no detectado" in low:
            return "El dispositivo elegido no está conectado por USB en este momento."
        if "no devices" in low or "not found" in low or "sin dispositivo" in low:
            return "Conecta tu tablet por cable USB y activa la depuración USB."
        if "more than one" in low:
            return "Hay varios Android conectados. Elige tu tablet en 'Dispositivo Android'."
        if "no se encontro 'adb'" in low:
            return "Falta el controlador USB (adb). Usa modo Wi-Fi o reinstala la app."
        if "tardo mas" in low or "timed out" in low or "timeout" in low:
            return "Esperando respuesta del dispositivo elegido por cable USB..."
        if (
            "refused" in low
            or "rechaz" in low
            or "10061" in low
            or "closed" in low
            or "reset" in low
            or "interrumpida" in low
        ):
            return "Cable listo. Abre Screendroid en tu dispositivo elegido para iniciar."
        return "Buscando el dispositivo elegido por cable USB..."
    if mode in ("tcp", "udp"):
        if "refused" in low or "10061" in low:
            return "Abre Screendroid en tu tablet y verifica que la IP sea correcta."
        if "timed out" in low or "timeout" in low or "unreachable" in low:
            return "No se alcanza la tablet. Revisa que estén en la misma red o IP."
        return "Conectando con la tablet por red..."
    return "Buscando dispositivo seleccionado por USB directo..."


def _format_latency_badge(latency_ms, dropped: int = 0) -> tuple:
    """Returns (value_text, subtitle_text, color) for the live Latency KPI card."""
    if latency_ms is None:
        return ("--", "USB / red", C_CYAN)
    val = max(0.1, float(latency_ms))
    val_txt = f"{val:.1f} ms" if val < 10.0 else f"{val:.0f} ms"
    if val < 15.0:
        col, tier = C_GREEN, "Óptima"
    elif val < 35.0:
        col, tier = C_CYAN, "Fluida"
    elif val < 75.0:
        col, tier = C_AMBER, "Media"
    else:
        col, tier = C_RED, "Alta"
    sub = f"Desc: {dropped}" if dropped > 0 else tier
    return (val_txt, sub, col)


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
    """Clean, subtle live FPS wave graph with safe DPI padding and +30% vertical headroom."""

    def __init__(self, parent, height: int = 38):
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

    def push(self, fps: float, target: float, redraw: bool = True):
        self._samples.append(max(0.0, float(fps)))
        self._target = max(15.0, float(target))
        if redraw:
            self.redraw()

    def clear(self, target: float = None):
        self._samples.clear()
        if target is not None:
            self._target = max(15.0, float(target))
        self.redraw()

    def redraw(self):
        self.delete("all")
        w = max(20, self.winfo_width())
        h = max(16, self.winfo_height())
        pad_l = 6
        pad_r = 10
        pad_t = 9
        pad_b = 5
        plot_w = max(4, w - pad_l - pad_r)
        plot_h = max(4, h - pad_t - pad_b)
        base_y = h - pad_b

        if len(self._samples) < 2:
            mid_y = pad_t + plot_h * 0.62
            self.create_line(pad_l, mid_y, w - pad_r, mid_y, fill="#113143", width=1, dash=(4, 4))
            return

        peak = max(self._samples)
        max_v = max(self._target * 1.30, peak * 1.18, 30.0)
        ty = base_y - (self._target / max_v) * plot_h
        ty = max(pad_t, min(base_y, ty))
        self.create_line(pad_l, ty, w - pad_r, ty, fill="#184C61", dash=(3, 4))

        step = plot_w / max(1, self._samples.maxlen - 1)
        x0 = (w - pad_r) - step * (len(self._samples) - 1)
        pts = []
        for i, val in enumerate(self._samples):
            x = max(pad_l, min(w - pad_r, x0 + i * step))
            y = base_y - (val / max_v) * plot_h
            y = max(pad_t, min(base_y, y))
            pts.append((x, y))

        poly = [(pts[0][0], base_y)] + pts + [(pts[-1][0], base_y)]
        self.create_polygon([c for p in poly for c in p], fill="#0B3546", outline="")
        self.create_line([c for p in pts for c in p], fill=C_CYAN, width=2, smooth=False)
        lx, ly = pts[-1]
        r = 3.5
        self.create_oval(lx - r, ly - r, lx + r, ly + r, fill=C_GREEN, outline=C_HERO, width=1)


class ScreendroidDesktopApp(ctk.CTk):
    DEFAULT_WIDTH = 648
    MIN_WIDTH = 550
    MIN_HEIGHT = 510

    def __init__(self, auto_start: bool = False):
        super().__init__(fg_color=C_BG)
        self.title(f"Screendroid v{APP_VERSION} ({GUI_CHANNEL_LABEL})")
        self.resizable(True, True)
        self.minsize(self.MIN_WIDTH, self.MIN_HEIGHT)

        self._events = queue.Queue(maxsize=320)
        self._logs = deque(maxlen=400)
        self._orig_stdout = sys.stdout
        self._orig_stderr = sys.stderr
        sys.stdout = _SilentLogCapture(self._logs)
        sys.stderr = _SilentLogCapture(self._logs)

        self._state = None
        self._worker = None
        self._running = False
        self._closing = False
        self._adb_cleaned = False
        self._in_tray = False
        self._tray_icon = None
        self._tray_notified = False
        self._suppress_tray_until = 0.0
        self._last_tray_title = ""
        self._latest_stats = None
        self._last_kpi_cache = {}
        self._last_status_fps = 0.0
        self._poll_job = None
        self._pulse_job = None
        self._scan_job = None
        self._status_code = "idle"  # idle | waiting | connecting | reconnecting | live
        self._pulse = True
        self._adv_open = False
        self._log_window = None
        self._logo_img = None
        self._scrollable = False
        self._has_centered = False

        # App & isolated device state
        self._mode = "adb"
        self._selected_monitor = 2
        self._active_monitor = 2
        self._last_banner_monitor = -1
        self._monitors = []
        self._tablet_size = (0, 0)
        self._target_fps = 60
        self._codec_name = "MJPEG"
        self._h264_available = False
        self._quality_override = None
        self._preset_120 = False
        self._last_dropped = 0
        self._last_latency_ms = None

        self._host_cfg = host.load_host_config()
        self._adb_server_port = host.resolve_private_adb_port(
            self._host_cfg.get("preferred_adb_port", host.DEFAULT_PRIVATE_ADB_PORT)
        )
        self._pinned_serial = self._host_cfg.get("pinned_serial")
        self._pinned_model = self._host_cfg.get("pinned_model")
        self._pinned_usb_port = self._host_cfg.get("pinned_usb_port")
        self._local_forward_port = None
        self._bound_usb_port = ""
        self._last_transport_id = ""
        self._adb_devices = []
        self._dev_label_to_serial = {}
        self._selected_serial = self._pinned_serial
        self._bound_adb = None  # (adb_bin, serial, local_port, adb_server_port)
        self._dev_scan_inflight = False
        self._adb_restart_inflight = False
        self._dev_scan_thread = None
        self._adb_restart_thread = None
        self._initial_autostart_pending = auto_start

        self._audio_var = ctk.BooleanVar(value=True)
        self._win_vol_var = ctk.BooleanVar(value=True)
        self._match_res_var = ctk.BooleanVar(value=True)
        self._ip_var = ctk.StringVar(value="192.168.42.129")
        self._port_var = ctk.StringVar(value="27183")

        self._load_icon()
        self._build_ui()
        self._bind_shortcuts()
        _apply_windows_dark_titlebar(self)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if pystray is not None and sys.platform == "win32":
            self.bind("<Unmap>", self._on_window_unmap)
        atexit.register(self._atexit_kill_adb)

        # Quick initial hardware + isolated ADB device scan
        self._refresh_monitors(initial=True)
        self._h264_available = host.check_ffmpeg_h264_usable()
        self._trigger_adb_scan_async(initial_scan=True)

        # Fit accurately after Tk computes real DPI-scaled widget heights
        self._fit_window_to_content(center=True)
        self.after(60, lambda: self._fit_window_to_content(center=False))

        self._poll_job = self.after(120, self._poll_events)
        self._pulse_job = self.after(750, self._tick_pulse)
        self._scan_job = self.after(3000, self._periodic_device_scan)

    def _window_scaling(self) -> float:
        try:
            s = float(self._get_window_scaling())
            return s if s > 0.2 else 1.0
        except Exception:
            return 1.0

    def _fit_window_to_content(self, center: bool = False):
        """Auto-fits window height to rendered content across all Windows DPI levels."""
        if self._closing:
            return
        try:
            self.update_idletasks()
            scale = self._window_scaling()
            req_h_phys = self._content.winfo_reqheight()
            req_h_log = int((req_h_phys / scale) + 12)

            screen_w_log = int(self.winfo_screenwidth() / scale)
            screen_h_log = int(self.winfo_screenheight() / scale)
            max_h_log = max(self.MIN_HEIGHT, screen_h_log - 84)
            target_h = max(self.MIN_HEIGHT, min(req_h_log, max_h_log))

            cur_w_phys = self.winfo_width()
            cur_w_log = int(cur_w_phys / scale) if cur_w_phys > 100 else self.DEFAULT_WIDTH
            target_w = max(self.MIN_WIDTH, cur_w_log if self._has_centered else self.DEFAULT_WIDTH)
            target_w = min(target_w, max(self.MIN_WIDTH, screen_w_log - 40))

            if center or not self._has_centered:
                x = max(0, (screen_w_log - target_w) // 2)
                y = max(0, (screen_h_log - target_h) // 2 - 18)
                self.geometry(f"{target_w}x{target_h}+{x}+{y}")
                self._has_centered = True
            else:
                self.geometry(f"{target_w}x{target_h}")
            self._update_scroll_visibility()
        except Exception:
            pass

    def _update_scroll_visibility(self):
        """Shows a sleek vertical scrollbar only when the window is shorter than content."""
        if self._closing:
            return
        try:
            canvas_h = self._canvas.winfo_height()
            content_h = self._content.winfo_reqheight()
            self._canvas.configure(scrollregion=(0, 0, self._canvas.winfo_width(), content_h))
            need_scroll = (canvas_h > 40) and (content_h > canvas_h + 2)
            self._scrollable = need_scroll
            if need_scroll:
                if not self._scrollbar.winfo_ismapped():
                    self._scrollbar.pack(side="right", fill="y", pady=6, padx=(0, 3))
            else:
                if self._scrollbar.winfo_ismapped():
                    self._scrollbar.pack_forget()
                self._canvas.yview_moveto(0.0)
        except Exception:
            pass

    def _on_canvas_configure(self, event):
        self._canvas.itemconfigure(self._canvas_win, width=event.width)
        self._update_scroll_visibility()

    def _on_mousewheel(self, event):
        if not self._scrollable or self._closing:
            return
        delta = getattr(event, "delta", 0)
        if delta != 0:
            step = -1 if delta > 0 else 1
            self._canvas.yview_scroll(step * 2, "units")

    def _load_icon(self):
        ico = _find_asset("screendroid.ico")
        if ico and sys.platform == "win32":
            try:
                self.iconbitmap(ico)
            except Exception:
                pass
        try:
            from PIL import Image
            img_path = _find_asset("usb_display_icon_1796215405553.jpg") or ico
            if img_path:
                pil_img = Image.open(img_path).convert("RGBA").resize((128, 128), Image.LANCZOS)
                rounded = _round_image_corners(pil_img, radius=28)
                self._logo_img = ctk.CTkImage(light_image=rounded, dark_image=rounded, size=(40, 40))
        except Exception:
            self._logo_img = None

    def _build_ui(self):
        shell = ctk.CTkFrame(self, fg_color=C_BG, corner_radius=0)
        shell.pack(fill="both", expand=True)

        self._scrollbar = ctk.CTkScrollbar(
            shell,
            orientation="vertical",
            width=10,
            fg_color=C_BG,
            button_color="#20354A",
            button_hover_color="#2E4C68",
        )
        self._canvas = tk.Canvas(shell, bg=C_BG, highlightthickness=0, bd=0)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._scrollbar.configure(command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=self._scrollbar.set)

        self._content = ctk.CTkFrame(self._canvas, fg_color=C_BG, corner_radius=0)
        self._canvas_win = self._canvas.create_window((0, 0), window=self._content, anchor="nw")
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._content.bind("<Configure>", lambda _e: self._update_scroll_visibility())
        self.bind_all("<MouseWheel>", self._on_mousewheel)

        root = ctk.CTkFrame(self._content, fg_color="transparent")
        root.pack(fill="both", expand=True, padx=20, pady=15)

        # ---- 1. Header ----
        hdr = ctk.CTkFrame(root, fg_color="transparent")
        hdr.pack(fill="x", pady=(0, 11))

        left = ctk.CTkFrame(hdr, fg_color="transparent")
        left.pack(side="left")
        if self._logo_img is not None:
            ctk.CTkLabel(left, text="", image=self._logo_img, fg_color="transparent").pack(
                side="left", padx=(0, 11)
            )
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

        beta_pill = ctk.CTkFrame(
            t_row,
            fg_color=C_BETA_BG,
            border_color=C_BETA_BORDER,
            border_width=1,
            corner_radius=6,
        )
        beta_pill.pack(side="left", padx=(6, 0), pady=(2, 0))
        ctk.CTkLabel(
            beta_pill,
            text=GUI_CHANNEL_LABEL,
            font=(FONT_UI, 9, "bold"),
            text_color=C_CYAN_TEXT,
            height=18,
            padx=6,
        ).pack(padx=1, pady=0)

        ctk.CTkLabel(
            titles,
            text="Usa tu tablet como segunda pantalla",
            font=(FONT_UI, 11),
            text_color=C_MUTED,
        ).pack(anchor="w", pady=(1, 0))

        self._status_pill = ctk.CTkFrame(
            hdr,
            fg_color=C_CARD,
            border_color=C_BORDER,
            border_width=1,
            corner_radius=18,
            height=32,
        )
        self._status_pill.pack(side="right", pady=4)
        self._status_dot = ctk.CTkLabel(
            self._status_pill,
            text="●",
            font=(FONT_UI, 10),
            text_color=C_MUTED,
            width=10,
            height=20,
        )
        self._status_dot.pack(side="left", padx=(11, 5), pady=5)
        self._status_text = ctk.CTkLabel(
            self._status_pill,
            text="Listo",
            font=(FONT_UI, 11, "bold"),
            text_color=C_MUTED,
            height=20,
        )
        self._status_text.pack(side="left", padx=(0, 12), pady=5)

        # ---- 2. Top Live Telemetry Screen (FPS | Resolución | Mbps | Latencia) ----
        self._hero = ctk.CTkFrame(
            root,
            fg_color=C_HERO,
            border_color=C_BORDER_IDLE,
            border_width=2,
            corner_radius=18,
        )
        self._hero.pack(fill="x", pady=(0, 12))

        self._guide_lbl = ctk.CTkLabel(
            self._hero,
            text="Elige tu dispositivo Android y pulsa Conectar.",
            font=(FONT_UI, 12),
            text_color=C_CYAN_TEXT,
            anchor="w",
        )
        self._guide_lbl.pack(fill="x", padx=16, pady=(11, 8))

        tiles = ctk.CTkFrame(self._hero, fg_color="transparent")
        tiles.pack(fill="x", padx=14, pady=(0, 9))
        tiles.grid_columnconfigure((0, 1, 2, 3), weight=1, uniform="tile")

        self._fps_val, self._fps_sub = self._make_kpi_tile(tiles, 0, "FPS", "--", "Objetivo 60", C_CYAN)
        self._res_val, self._res_sub = self._make_kpi_tile(tiles, 1, "RESOLUCIÓN", "--", "Sin señal", C_TEXT)
        self._mbps_val, self._mbps_sub = self._make_kpi_tile(tiles, 2, "MBPS", "--", "Velocidad", C_GREEN)
        self._lat_val, self._lat_sub = self._make_kpi_tile(tiles, 3, "LATENCIA", "--", "USB / red", C_CYAN)

        wave_wrap = ctk.CTkFrame(self._hero, fg_color="#06141E", corner_radius=10)
        wave_wrap.pack(fill="x", padx=14, pady=(0, 11))
        self._wave = MiniFpsWave(wave_wrap, height=36)
        self._wave.pack(fill="x", padx=6, pady=4)

        # ---- 3. Main Action Row: Conectar/Detener + Reiniciar búfer [B] ----
        action_row = ctk.CTkFrame(root, fg_color="transparent")
        action_row.pack(fill="x", pady=(0, 12))
        action_row.grid_columnconfigure(0, weight=1)
        action_row.grid_columnconfigure(1, weight=0)

        self._main_btn = ctk.CTkButton(
            action_row,
            text="▶   Conectar tablet",
            font=(FONT_UI, 15, "bold"),
            height=46,
            corner_radius=14,
            fg_color=C_CYAN,
            hover_color=C_CYAN_HOVER,
            text_color=C_DARK_TEXT,
            command=self.toggle_streaming,
        )
        self._main_btn.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self._flush_btn = ctk.CTkButton(
            action_row,
            text="↺  Reiniciar búfer",
            font=(FONT_UI, 12, "bold"),
            width=162,
            height=46,
            corner_radius=14,
            fg_color=C_CARD_INNER,
            hover_color="#1A3548",
            border_color=C_BORDER,
            border_width=1,
            text_color=C_MUTED,
            state="disabled",
            command=self._action_reset_buffer,
        )
        self._flush_btn.grid(row=0, column=1, sticky="e")

        # ---- 4. Isolated Android Device Selector (Always visible) ----
        dev_card = ctk.CTkFrame(
            root, fg_color=C_CARD, border_color=C_BORDER, border_width=1, corner_radius=16
        )
        dev_card.pack(fill="x", pady=(0, 11))

        dev_hdr = ctk.CTkFrame(dev_card, fg_color="transparent")
        dev_hdr.pack(fill="x", padx=14, pady=(10, 6))

        dev_title_wrap = ctk.CTkFrame(dev_hdr, fg_color="transparent")
        dev_title_wrap.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            dev_title_wrap,
            text="Dispositivo Android",
            font=(FONT_UI, 12, "bold"),
            text_color=C_TEXT,
        ).pack(side="left")

        self._dev_badge = ctk.CTkLabel(
            dev_title_wrap,
            text="Buscando USB...",
            font=(FONT_UI, 10, "bold"),
            text_color=C_MUTED,
            fg_color=C_CARD_INNER,
            corner_radius=6,
            height=20,
            padx=8,
        )
        self._dev_badge.pack(side="left", padx=(8, 0))

        self._adb_port_chip = ctk.CTkLabel(
            dev_title_wrap,
            text=f"ADB :{self._adb_server_port}",
            font=(FONT_MONO, 10),
            text_color=C_CYAN_TEXT,
            fg_color=C_BETA_BG,
            corner_radius=6,
            height=20,
            padx=7,
        )
        self._adb_port_chip.pack(side="left", padx=(6, 0))

        self._dev_scan_btn = ctk.CTkButton(
            dev_hdr,
            text="↻ Detectar",
            font=(FONT_UI, 11),
            width=90,
            height=26,
            corner_radius=8,
            fg_color=C_CARD_INNER,
            hover_color="#1E3247",
            text_color=C_CYAN_TEXT,
            command=lambda: self._trigger_adb_scan_async(initial_scan=False),
        )
        self._dev_scan_btn.pack(side="right")

        self._dev_forget_btn = ctk.CTkButton(
            dev_hdr,
            text="Olvidar",
            font=(FONT_UI, 11),
            width=66,
            height=26,
            corner_radius=8,
            fg_color=C_CARD_INNER,
            hover_color="#3A1D24",
            text_color=C_MUTED,
            state=("normal" if self._pinned_serial else "disabled"),
            command=self._action_forget_device,
        )
        self._dev_forget_btn.pack(side="right", padx=(0, 6))

        dev_body = ctk.CTkFrame(dev_card, fg_color="transparent")
        dev_body.pack(fill="x", padx=12, pady=(0, 10))
        self._dev_menu = ctk.CTkOptionMenu(
            dev_body,
            values=[_NO_DEVICES_LABEL],
            font=(FONT_UI, 12),
            dropdown_font=(FONT_UI, 11),
            height=34,
            corner_radius=10,
            fg_color=C_CARD_INNER,
            button_color="#183246",
            button_hover_color="#224762",
            dropdown_fg_color=C_CARD,
            dropdown_hover_color=C_CYAN_SOFT,
            dropdown_text_color=C_TEXT,
            text_color=C_TEXT,
            anchor="w",
            command=self._action_select_device,
        )
        self._dev_menu.set(_NO_DEVICES_LABEL)
        self._dev_menu.pack(fill="x")

        # ---- 5. Screen / Monitor Selector ----
        mon_card = ctk.CTkFrame(
            root, fg_color=C_CARD, border_color=C_BORDER, border_width=1, corner_radius=16
        )
        mon_card.pack(fill="x", pady=(0, 11))

        mon_hdr = ctk.CTkFrame(mon_card, fg_color="transparent")
        mon_hdr.pack(fill="x", padx=14, pady=(10, 6))
        ctk.CTkLabel(
            mon_hdr, text="Pantalla a compartir", font=(FONT_UI, 12, "bold"), text_color=C_TEXT
        ).pack(side="left")
        ctk.CTkButton(
            mon_hdr,
            text="↻ Actualizar",
            font=(FONT_UI, 11),
            width=94,
            height=26,
            corner_radius=8,
            fg_color=C_CARD_INNER,
            hover_color="#1E3247",
            text_color=C_CYAN_TEXT,
            command=self._action_rescan,
        ).pack(side="right")

        self._mon_row = ctk.CTkFrame(mon_card, fg_color="transparent")
        self._mon_row.pack(fill="x", padx=12, pady=(0, 11))

        # ---- 6. Quick Friendly Controls (2x2) ----
        ctrl_card = ctk.CTkFrame(
            root, fg_color=C_CARD, border_color=C_BORDER, border_width=1, corner_radius=16
        )
        ctrl_card.pack(fill="x", pady=(0, 10))

        grid = ctk.CTkFrame(ctrl_card, fg_color="transparent")
        grid.pack(fill="x", padx=12, pady=12)
        grid.grid_columnconfigure((0, 1), weight=1, uniform="ctrl")

        # Audio switch tile
        a_tile = ctk.CTkFrame(grid, fg_color=C_CARD_INNER, corner_radius=12, height=60)
        a_tile.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 8))
        a_tile.grid_columnconfigure(0, weight=1)
        a_tile.grid_rowconfigure(0, weight=1)
        a_left = ctk.CTkFrame(a_tile, fg_color="transparent")
        a_left.grid(row=0, column=0, sticky="w", padx=(12, 6), pady=9)
        ctk.CTkLabel(
            a_left, text="Sonido del PC", font=(FONT_UI, 12, "bold"), text_color=C_TEXT, anchor="w"
        ).pack(anchor="w")
        self._audio_sub = ctk.CTkLabel(
            a_left, text="Se escucha en la tablet", font=(FONT_UI, 10), text_color=C_MUTED, anchor="w"
        )
        self._audio_sub.pack(anchor="w")
        self._audio_sw = ctk.CTkSwitch(
            a_tile,
            text="",
            width=44,
            switch_width=40,
            switch_height=22,
            variable=self._audio_var,
            progress_color=C_GREEN,
            button_color="#FFFFFF",
            button_hover_color="#E5F7FF",
            fg_color="#25384B",
            command=self._action_toggle_audio,
        )
        self._audio_sw.grid(row=0, column=1, sticky="e", padx=(0, 10), pady=9)

        # Windows volume sync switch tile
        v_tile = ctk.CTkFrame(grid, fg_color=C_CARD_INNER, corner_radius=12, height=60)
        v_tile.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 8))
        v_tile.grid_columnconfigure(0, weight=1)
        v_tile.grid_rowconfigure(0, weight=1)
        v_left = ctk.CTkFrame(v_tile, fg_color="transparent")
        v_left.grid(row=0, column=0, sticky="w", padx=(12, 6), pady=9)
        ctk.CTkLabel(
            v_left, text="Volumen Windows", font=(FONT_UI, 12, "bold"), text_color=C_TEXT, anchor="w"
        ).pack(anchor="w")
        self._vol_sub = ctk.CTkLabel(
            v_left, text="Sincronizado con el PC", font=(FONT_UI, 10), text_color=C_MUTED, anchor="w"
        )
        self._vol_sub.pack(anchor="w")
        self._vol_sw = ctk.CTkSwitch(
            v_tile,
            text="",
            width=44,
            switch_width=40,
            switch_height=22,
            variable=self._win_vol_var,
            progress_color=C_CYAN,
            button_color="#FFFFFF",
            button_hover_color="#E5F7FF",
            fg_color="#25384B",
            command=self._action_toggle_win_vol,
        )
        self._vol_sw.grid(row=0, column=1, sticky="e", padx=(0, 10), pady=9)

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

        # ---- 7. Subtle Footer + Collapsible Advanced Options ----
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

        self._footer_default_text = "Interfaz Windows Beta (estable) · KorCore Sym"
        self._mic_lbl = ctk.CTkLabel(
            footer,
            text=self._footer_default_text,
            font=(FONT_UI, 10),
            text_color="#537086",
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
        self._ip_entry = ctk.CTkEntry(
            self._net_row,
            textvariable=self._ip_var,
            width=155,
            height=28,
            corner_radius=8,
            fg_color="#0A131D",
            border_color=C_BORDER,
            font=(FONT_MONO, 11),
        )
        self._ip_entry.pack(side="left", padx=(0, 12))
        ctk.CTkLabel(self._net_row, text="Puerto:", font=(FONT_UI, 11), text_color=C_MUTED).pack(
            side="left", padx=(0, 6)
        )
        self._port_entry = ctk.CTkEntry(
            self._net_row,
            textvariable=self._port_var,
            width=80,
            height=28,
            corner_radius=8,
            fg_color="#0A131D",
            border_color=C_BORDER,
            font=(FONT_MONO, 11),
        )
        self._port_entry.pack(side="left")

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
        adv_row3.pack(fill="x", padx=12, pady=(4, 6))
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
            width=138,
            corner_radius=8,
            fg_color=C_CARD_INNER,
            hover_color="#1E3247",
            text_color=C_MUTED,
            command=self._open_log_dialog,
        ).pack(side="right")

        iso_row = ctk.CTkFrame(self._adv_panel, fg_color="#0A131D", corner_radius=8)
        iso_row.pack(fill="x", padx=12, pady=(2, 6))
        self._iso_status_lbl = ctk.CTkLabel(
            iso_row,
            text=self._format_isolation_summary(),
            font=(FONT_MONO, 10),
            text_color=C_CYAN_TEXT,
            anchor="w",
        )
        self._iso_status_lbl.pack(side="left", padx=10, pady=6)
        self._restart_adb_btn = ctk.CTkButton(
            iso_row,
            text="↻ Reiniciar ADB privado",
            font=(FONT_UI, 10, "bold"),
            height=24,
            width=154,
            corner_radius=7,
            fg_color=C_CARD_INNER,
            hover_color="#1E3247",
            text_color=C_CYAN_TEXT,
            command=self._action_restart_private_adb,
        )
        self._restart_adb_btn.pack(side="right", padx=6, pady=4)

        ctk.CTkLabel(
            self._adv_panel,
            text="Atajos: 1–9 pantalla · A sonido · W volumen · C video · F FPS · B búfer · R actualizar",
            font=(FONT_UI, 10),
            text_color="#4E6B82",
            anchor="w",
        ).pack(fill="x", padx=12, pady=(0, 9))

    def _make_kpi_tile(self, parent, col: int, title: str, value: str, sub: str, color: str):
        tile = ctk.CTkFrame(parent, fg_color=C_HERO_TILE, corner_radius=14)
        padx = (0, 4) if col == 0 else ((4, 0) if col == 3 else (2, 2))
        tile.grid(row=0, column=col, sticky="nsew", padx=padx)

        ctk.CTkLabel(
            tile, text=title, font=(FONT_UI, 10, "bold"), text_color="#6EA0B6"
        ).pack(pady=(9, 0))
        val_lbl = ctk.CTkLabel(
            tile, text=value, font=(FONT_NUM, 22, "bold"), text_color=color
        )
        val_lbl.pack(pady=(2, 0))
        sub_lbl = ctk.CTkLabel(
            tile, text=sub, font=(FONT_UI, 10), text_color=C_MUTED
        )
        sub_lbl.pack(pady=(0, 9))
        return val_lbl, sub_lbl

    def _style_segmented_text(self, seg: ctk.CTkSegmentedButton, selected_value: str):
        """Ensures dark readable text on the bright cyan active pill."""
        try:
            for val, btn in seg._buttons_dict.items():
                btn.configure(text_color=C_DARK_TEXT if val == selected_value else C_TEXT)
        except Exception:
            pass

    # ---- Discrete Keyboard Shortcuts (1-9, A, W, C, F, B, R) ----
    def _bind_shortcuts(self):
        self.bind("<KeyPress>", self._on_key_press)
        self.bind("<Control-q>", lambda _e: self._on_close())

    def _is_typing_in_entry(self) -> bool:
        try:
            focused = self.focus_get()
            if focused is None:
                return False
            cls = focused.winfo_class()
            return cls in ("Entry", "Text", "TEntry")
        except Exception:
            return False

    def _on_key_press(self, event):
        if self._closing or self._is_typing_in_entry():
            return
        ch = (event.char or "").lower()
        if not ch:
            return
        if ch.isdigit() and ch != "0":
            idx = int(ch)
            if 1 <= idx <= len(self._monitors):
                self._action_select_monitor(idx)
        elif ch == "a":
            self._audio_var.set(not self._audio_var.get())
            self._action_toggle_audio()
        elif ch == "w":
            self._win_vol_var.set(not self._win_vol_var.get())
            self._action_toggle_win_vol()
        elif ch == "c":
            nxt = "Compacto" if self._codec_name != "H264" else "Rápido"
            self._codec_seg.set(nxt)
            self._action_codec_seg(nxt)
        elif ch == "f":
            nxt = "90" if self._target_fps < 85 else ("120" if self._target_fps < 115 else "60")
            self._fps_seg.set(nxt)
            self._action_fps_seg(nxt)
        elif ch == "b":
            self._action_reset_buffer()
        elif ch == "r":
            self._action_rescan()

    def _format_isolation_summary(self) -> str:
        usb_port = self._bound_usb_port or self._pinned_usb_port or ""
        port_part = f" · USB {usb_port}" if usb_port else ""
        tunnel = f" · Túnel :{self._local_forward_port}" if self._local_forward_port else ""
        return f"ADB :{self._adb_server_port}{port_part}{tunnel} · AOA protege ESP32/UART"

    def _refresh_isolation_ui(self):
        try:
            self._adb_port_chip.configure(text=f"ADB :{self._adb_server_port}")
            self._iso_status_lbl.configure(text=self._format_isolation_summary())
            self._dev_forget_btn.configure(
                state=("normal" if (self._pinned_serial and not self._running) else "disabled"),
                text_color=(C_AMBER if (self._pinned_serial and not self._running) else C_MUTED),
            )
        except Exception:
            pass

    def _action_forget_device(self):
        if self._running:
            return
        self._pinned_serial = None
        self._pinned_model = None
        self._pinned_usb_port = None
        self._bound_usb_port = ""
        self._selected_serial = None
        host.clear_pinned_device()
        self._refresh_isolation_ui()
        self._guide_lbl.configure(
            text="Dispositivo fijado borrado. Elige manualmente tu tablet en la lista.",
            text_color=C_CYAN_TEXT,
        )
        self._apply_adb_devices(self._adb_devices, initial_scan=False)

    def _action_restart_private_adb(self):
        if self._closing or self._adb_restart_inflight:
            return
        if self._running:
            self._guide_lbl.configure(
                text="Detén la transmisión antes de reiniciar el servidor ADB privado.",
                text_color=C_AMBER,
            )
            return
        self._adb_restart_inflight = True
        self._restart_adb_btn.configure(text="Reiniciando...", state="disabled")
        self._dev_badge.configure(text="Reiniciando ADB", text_color=C_AMBER, fg_color=C_AMBER_SOFT)

        def _worker():
            ok = False
            try:
                if not self._closing and not host.is_adb_shutting_down():
                    ok = host.restart_private_adb_server(adb_server_port=self._adb_server_port)
            except Exception:
                ok = False
            if not self._closing:
                self._push_event("adb_restarted", {"ok": ok})

        self._adb_restart_thread = threading.Thread(target=_worker, daemon=True)
        self._adb_restart_thread.start()

    # ---- Isolated ADB Device Scanning & Selection ----
    def _trigger_adb_scan_async(self, initial_scan: bool = False):
        if self._closing or self._dev_scan_inflight or host.is_adb_shutting_down():
            return
        self._dev_scan_inflight = True
        if not self._running:
            self._dev_badge.configure(text="Buscando...", text_color=C_CYAN, fg_color=C_CYAN_SOFT)

        srv_port = self._adb_server_port

        def _worker():
            devices = []
            try:
                if not self._closing and not host.is_adb_shutting_down():
                    devices = host.scan_adb_devices(timeout=6.0, adb_server_port=srv_port)
            except Exception:
                devices = []
            finally:
                if not self._closing:
                    self._push_event("adb_devices", {"devices": devices, "initial": initial_scan})

        self._dev_scan_thread = threading.Thread(target=_worker, daemon=True)
        self._dev_scan_thread.start()

    def _periodic_device_scan(self):
        self._scan_job = None
        if self._closing:
            return
        if not self._running and not self._dev_scan_inflight:
            self._trigger_adb_scan_async(initial_scan=False)
        if not self._closing:
            interval = 6000 if self._in_tray else 2500
            self._scan_job = self.after(interval, self._periodic_device_scan)

    def _apply_adb_devices(self, devices: list, initial_scan: bool):
        self._dev_scan_inflight = False
        self._adb_devices = list(devices or [])
        self._dev_label_to_serial = {}

        if not self._adb_devices:
            if self._pinned_serial:
                label = f"Fijado: {self._pinned_model or 'Tablet'} · {self._pinned_serial} [Desconectado]"
                self._dev_menu.configure(values=[label])
                self._dev_menu.set(label)
                if not self._running:
                    self._selected_serial = self._pinned_serial
                self._dev_badge.configure(text="Fijado · Sin USB", text_color=C_AMBER, fg_color=C_AMBER_SOFT)
                if not self._running:
                    self._guide_lbl.configure(
                        text=f"Tablet fijada ({self._pinned_model or self._pinned_serial}) desconectada. Conecta su cable USB.",
                        text_color=C_AMBER,
                    )
            else:
                self._dev_menu.configure(values=[_NO_DEVICES_LABEL])
                self._dev_menu.set(_NO_DEVICES_LABEL)
                if not self._running:
                    self._selected_serial = None
                self._dev_badge.configure(text="Sin USB", text_color=C_MUTED, fg_color=C_CARD_INNER)
                if not self._running:
                    self._guide_lbl.configure(
                        text="Conecta tu tablet por cable USB y activa la depuración USB.",
                        text_color=C_CYAN_TEXT,
                    )
            self._refresh_isolation_ui()
            self._initial_autostart_pending = False
            return

        labels = []
        for d in self._adb_devices:
            pin_mark = "★ " if (self._pinned_serial and d["serial"] == self._pinned_serial) else ""
            lbl = f"{pin_mark}{d['model']} · {d['serial']}  [{d['status_label']}]"
            # Avoid accidental duplicate strings in option menu
            if lbl in self._dev_label_to_serial:
                extra = d.get("usb_port") or d.get("transport_id", "")
                lbl = f"{pin_mark}{d['model']} · {d['serial']} ({extra})  [{d['status_label']}]"
            self._dev_label_to_serial[lbl] = d["serial"]
            labels.append(lbl)

        self._dev_menu.configure(values=labels)

        # Strict isolation: when a device is pinned, NEVER silently switch to another Android phone!
        target_pin = self._pinned_serial or self._selected_serial
        matches = [d for d in self._adb_devices if target_pin and d["serial"] == target_pin]
        current_match = None
        if matches:
            if self._pinned_usb_port and len(matches) > 1:
                current_match = next(
                    (d for d in matches if (d.get("usb_port") or "").strip() == self._pinned_usb_port),
                    None,
                )
            if current_match is None:
                current_match = matches[0]

        if self._pinned_serial and current_match is None and not self._running:
            missing_lbl = f"Falta fijado: {self._pinned_model or self._pinned_serial} (otros ignorados)"
            self._dev_menu.configure(values=[missing_lbl] + labels)
            self._dev_menu.set(missing_lbl)
            self._selected_serial = self._pinned_serial
            self._dev_badge.configure(text="Falta fijado", text_color=C_AMBER, fg_color=C_AMBER_SOFT)
            self._guide_lbl.configure(
                text=f"Tu tablet fijada no está conectada. Se ignoraron los otros {len(self._adb_devices)} equipo(s).",
                text_color=C_AMBER,
            )
            self._refresh_isolation_ui()
            self._initial_autostart_pending = False
            return

        if current_match is None and not self._running and not self._pinned_serial:
            ready_devs = [d for d in self._adb_devices if d.get("ready")]
            if len(ready_devs) == 1 and len(self._adb_devices) == 1:
                current_match = ready_devs[0]
                self._selected_serial = current_match["serial"]
            elif len(self._adb_devices) == 1:
                current_match = self._adb_devices[0]
                self._selected_serial = current_match["serial"]
            else:
                # Multiple devices and no pinned favorite: force explicit user selection
                self._selected_serial = None

        if current_match is not None:
            chosen_lbl = next(
                (lbl for lbl, ser in self._dev_label_to_serial.items() if ser == current_match["serial"]),
                labels[0],
            )
            self._dev_menu.set(chosen_lbl)
            self._update_device_badge(current_match)
            if not self._running:
                if current_match.get("ready"):
                    tag = "fijada y lista" if current_match["serial"] == self._pinned_serial else "lista"
                    self._guide_lbl.configure(
                        text=f"Dispositivo {current_match['model']} ({tag}). Pulsa Conectar tablet para iniciar.",
                        text_color=C_GREEN,
                    )
                else:
                    self._guide_lbl.configure(
                        text=f"{current_match['model']}: {current_match['status_label']}. Revisa la pantalla de la tablet.",
                        text_color=C_AMBER,
                    )
        else:
            prompt_lbl = f"Elige 1 de {len(self._adb_devices)} dispositivos detectados..."
            self._dev_menu.configure(values=[prompt_lbl] + labels)
            self._dev_menu.set(prompt_lbl)
            self._dev_badge.configure(
                text=f"{len(self._adb_devices)} equipos", text_color=C_AMBER, fg_color=C_AMBER_SOFT
            )
            if not self._running:
                self._guide_lbl.configure(
                    text="Varios Android detectados: selecciona en la lista cuál usar y pulsa Conectar.",
                    text_color=C_AMBER,
                )

        self._refresh_isolation_ui()
        if initial_scan and self._initial_autostart_pending:
            self._initial_autostart_pending = False
            if self._selected_serial is not None and current_match is not None and current_match.get("ready"):
                self.after(150, self.start_streaming)

    def _update_device_badge(self, dev: dict):
        st = (dev or {}).get("state", "")
        is_pinned = bool(self._pinned_serial and (dev or {}).get("serial") == self._pinned_serial)
        if st == "device":
            txt = "Fijado · Listo" if is_pinned else "Aislado · Listo"
            self._dev_badge.configure(text=txt, text_color=C_GREEN, fg_color=C_GREEN_SOFT)
        elif st == "unauthorized":
            self._dev_badge.configure(text="Autorizar USB", text_color=C_AMBER, fg_color=C_AMBER_SOFT)
        elif st == "offline":
            self._dev_badge.configure(text="Sin respuesta", text_color=C_RED, fg_color="#3A121D")
        else:
            self._dev_badge.configure(
                text=dev.get("status_label", "Desconocido"), text_color=C_MUTED, fg_color=C_CARD_INNER
            )

    def _action_select_device(self, label: str):
        serial = self._dev_label_to_serial.get(label)
        if not serial:
            return
        self._selected_serial = serial
        self._pinned_serial = serial
        self._bound_usb_port = ""
        dev = next((d for d in self._adb_devices if d["serial"] == serial), None)
        if dev is not None:
            self._pinned_model = dev.get("model")
            usb_port = (dev.get("usb_port") or "").strip() or None
            self._pinned_usb_port = usb_port
            host.update_host_config(
                pinned_serial=self._pinned_serial,
                pinned_model=self._pinned_model,
                pinned_usb_port=self._pinned_usb_port,
                preferred_adb_port=self._adb_server_port,
            )
            self._update_device_badge(dev)
            port_hint = f" · {usb_port}" if usb_port else ""
            if dev.get("ready"):
                self._guide_lbl.configure(
                    text=f"Fijado: {dev['model']} ({serial}{port_hint}). Pulsa Conectar tablet para iniciar.",
                    text_color=C_CYAN_TEXT,
                )
            elif dev.get("state") == "unauthorized":
                self._guide_lbl.configure(
                    text=f"Acepta 'Permitir depuración USB' en {dev['model']} ({serial}) y pulsa Conectar.",
                    text_color=C_AMBER,
                )
        else:
            self._pinned_usb_port = None
            host.update_host_config(pinned_serial=self._pinned_serial, pinned_usb_port=None)
        self._refresh_isolation_ui()

    # ---- Monitor buttons (auto 2-col grid for 3+ screens) ----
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

        cols = 1 if count == 1 else 2
        for c in range(2):
            self._mon_row.grid_columnconfigure(c, weight=(1 if c < cols else 0), uniform=("mon" if c < cols else ""))

        rows = (count + cols - 1) // cols
        for i, m in enumerate(self._monitors):
            idx = m["index"]
            r = i // cols
            c = i % cols
            active = (idx == self._selected_monitor)
            role = "Principal" if m["role"] == "Principal" else "Secundaria"
            label = f"Pantalla {idx}  ·  {role}\n{m['width']} × {m['height']}"
            btn = ctk.CTkButton(
                self._mon_row,
                text=label,
                font=(FONT_UI, 12, "bold" if active else "normal"),
                height=48,
                corner_radius=12,
                fg_color=C_CYAN_SOFT if active else C_CARD_INNER,
                hover_color="#114C61" if active else "#1B2E42",
                border_color=C_CYAN if active else C_BORDER,
                border_width=2 if active else 1,
                text_color=C_CYAN if active else C_TEXT,
                command=lambda n=idx: self._action_select_monitor(n),
            )
            pad_l = 0 if c == 0 else 5
            pad_r = 0 if (c == cols - 1) else 5
            pad_b = 0 if (r == rows - 1) else 8
            colspan = 2 if (cols == 2 and i == count - 1 and c == 0) else 1
            if colspan == 2:
                pad_r = 0
            btn.grid(row=r, column=c, columnspan=colspan, sticky="ew", padx=(pad_l, pad_r), pady=(0, pad_b))

        if self._has_centered:
            self._fit_window_to_content(center=False)

    # ---- Streaming lifecycle ----
    def toggle_streaming(self):
        if self._running:
            self.stop_streaming()
        else:
            self.start_streaming()

    def _set_connection_controls_enabled(self, enabled: bool):
        st = "normal" if enabled else "disabled"
        self._mode_seg.configure(state=st)
        self._match_chk.configure(state=st)
        self._ip_entry.configure(state=st)
        self._port_entry.configure(state=st)
        self._dev_menu.configure(state=st)
        self._dev_scan_btn.configure(state=st)

    def _set_flush_enabled(self, enabled: bool):
        if enabled:
            self._flush_btn.configure(
                state="normal",
                fg_color="#112938",
                hover_color="#183C52",
                border_color=C_CYAN,
                text_color=C_CYAN_TEXT,
            )
        else:
            self._flush_btn.configure(
                state="disabled",
                fg_color=C_CARD_INNER,
                hover_color=C_CARD_INNER,
                border_color=C_BORDER,
                text_color=C_MUTED,
            )

    def start_streaming(self):
        if self._running or self._closing:
            return
        if self._mode == "adb":
            if not self._adb_devices:
                self._guide_lbl.configure(
                    text="No se detectó ningún dispositivo Android USB. Conecta el cable y pulsa Detectar.",
                    text_color=C_AMBER,
                )
                self._trigger_adb_scan_async(initial_scan=False)
                return
            if len(self._adb_devices) > 1 and not self._selected_serial:
                self._guide_lbl.configure(
                    text="Selecciona tu dispositivo específico en la lista antes de conectar.",
                    text_color=C_AMBER,
                )
                return

        try:
            port = int(self._port_var.get().strip() or "27183")
            if not (1 <= port <= 65535):
                raise ValueError
        except ValueError:
            self._guide_lbl.configure(text="El puerto debe ser un número entre 1 y 65535.", text_color=C_RED)
            return

        ip = self._ip_var.get().strip() or "127.0.0.1"
        cli = [
            "--mode", self._mode,
            "--host", ip,
            "--port", str(port),
            "--adb-port", str(self._adb_server_port),
            "--monitor", str(self._selected_monitor),
            "--fps", str(self._target_fps),
            "--codec", "h264" if self._codec_name == "H264" else "auto",
        ]
        selected_dev = next((d for d in self._adb_devices if d["serial"] == self._selected_serial), None)
        selected_usb_port = (
            ((selected_dev.get("usb_port") or "").strip() if selected_dev else "")
            or (self._pinned_usb_port if self._selected_serial == self._pinned_serial else "")
            or ""
        )
        if self._selected_serial:
            cli.extend(["--serial", self._selected_serial])
        if selected_usb_port:
            cli.extend(["--usb-port", selected_usb_port])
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
            target_serial=self._selected_serial,
            target_usb_port=selected_usb_port or None,
        )
        self._running = True
        self._bound_adb = None
        self._bound_usb_port = selected_usb_port
        self._last_banner_monitor = -1
        self._set_status("waiting", _humanize_wait_message("", self._mode))
        self._wave.clear(self._target_fps)
        self._sync_main_button()
        self._set_connection_controls_enabled(False)
        self._set_flush_enabled(False)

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
        self._set_flush_enabled(False)
        self._guide_lbl.configure(text="Limpiando túnel USB y restaurando tu pantalla...", text_color=C_AMBER)

    def _push_event(self, ev_type: str, data: dict):
        try:
            self._events.put_nowait((ev_type, data))
        except queue.Full:
            if ev_type in ("stats", "latency"):
                return
            try:
                self._events.get_nowait()
                self._events.put_nowait((ev_type, data))
            except Exception:
                pass

    def _poll_events(self):
        self._poll_job = None
        if self._closing:
            return
        for _ in range(36):
            try:
                ev_type, data = self._events.get_nowait()
            except queue.Empty:
                break
            self._handle_event(ev_type, data)
        if not self._closing:
            interval = 250 if self._in_tray else (100 if self._running else 180)
            self._poll_job = self.after(interval, self._poll_events)

    def _format_res_subtitle(self, mon: int, stream_w: int, stream_h: int) -> str:
        tw, th = self._tablet_size
        if tw > 0 and th > 0 and (tw != stream_w or th != stream_h):
            return f"Pantalla {mon} · {tw}×{th}"
        return f"Pantalla {mon}"

    def _apply_latency_tile(self, latency_ms, dropped: int = 0):
        self._last_latency_ms = latency_ms
        if self._in_tray:
            return
        val_txt, sub_txt, col = _format_latency_badge(latency_ms, dropped=dropped)
        key = (val_txt, sub_txt, col)
        if self._last_kpi_cache.get("lat") == key:
            return
        self._last_kpi_cache["lat"] = key
        self._lat_val.configure(text=val_txt, text_color=col)
        self._lat_sub.configure(text=sub_txt)

    def _render_stats_tiles(self, data: dict, redraw_wave: bool = True):
        fps = float(data.get("fps", 0.0))
        mbps = float(data.get("mbps", 0.0))
        w = int(data.get("width", 0))
        h = int(data.get("height", 0))
        mon = int(data.get("monitor", self._active_monitor))
        target = int(data.get("target_fps", self._target_fps))
        codec = data.get("codec", self._codec_name)
        dropped = int(data.get("dropped", 0))

        fps_col = C_GREEN if fps >= target * 0.85 else (C_CYAN if fps >= target * 0.6 else C_AMBER)
        fps_txt = f"{fps:.1f}"
        fps_sub_txt = f"Objetivo {target}"
        if self._last_kpi_cache.get("fps") != (fps_txt, fps_col, fps_sub_txt):
            self._last_kpi_cache["fps"] = (fps_txt, fps_col, fps_sub_txt)
            self._fps_val.configure(text=fps_txt, text_color=fps_col)
            self._fps_sub.configure(text=fps_sub_txt)

        res_txt = f"{w}×{h}"
        res_sub_txt = self._format_res_subtitle(mon, w, h)
        if self._last_kpi_cache.get("res") != (res_txt, res_sub_txt):
            self._last_kpi_cache["res"] = (res_txt, res_sub_txt)
            self._res_val.configure(text=res_txt)
            self._res_sub.configure(text=res_sub_txt)

        mbps_txt = f"{mbps:.1f}"
        mbps_sub_txt = "Compacto" if codec == "H264" else "Rápido"
        if self._last_kpi_cache.get("mbps") != (mbps_txt, mbps_sub_txt):
            self._last_kpi_cache["mbps"] = (mbps_txt, mbps_sub_txt)
            self._mbps_val.configure(text=mbps_txt)
            self._mbps_sub.configure(text=mbps_sub_txt)

        if "latency_ms" in data:
            self._apply_latency_tile(data.get("latency_ms"), dropped=dropped)
        if redraw_wave:
            self._wave.redraw()

    def _tray_status_label(self) -> str:
        if self._status_code == "live":
            return f"Conectado · {self._last_status_fps:.0f} FPS"
        if self._status_code == "reconnecting":
            return "Reconectando señal USB..."
        if self._status_code == "connecting":
            return "Iniciando transmisión..."
        if self._status_code == "waiting":
            return "Buscando tablet..."
        return "Listo (en reposo)"

    def _update_tray_tooltip(self):
        icon = self._tray_icon
        if icon is None or not self._in_tray:
            return
        title = f"Screendroid v{APP_VERSION} — {self._tray_status_label()}"
        if title != self._last_tray_title:
            self._last_tray_title = title
            try:
                icon.title = title[:127]
            except Exception:
                pass

    def _ensure_tray_icon(self):
        if pystray is None or sys.platform != "win32":
            return None
        if self._tray_icon is not None:
            return self._tray_icon
        try:
            menu = pystray.Menu(
                pystray.MenuItem(
                    "Abrir Screendroid",
                    lambda _icon, _item: self.after(0, self._restore_from_tray),
                    default=True,
                ),
                pystray.MenuItem(lambda _item: self._tray_status_label(), None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    lambda _item: "Detener" if self._running else "Conectar tablet",
                    lambda _icon, _item: self.after(
                        0, self.stop_streaming if self._running else self.start_streaming
                    ),
                ),
                pystray.MenuItem(
                    "Reiniciar búfer",
                    lambda _icon, _item: self.after(0, self._action_reset_buffer),
                    enabled=lambda _item: self._running and self._status_code in ("live", "connecting"),
                ),
                pystray.MenuItem(
                    "Audio PC",
                    lambda _icon, _item: self.after(0, self._tray_toggle_audio),
                    checked=lambda _item: bool(self._audio_var.get()),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Salir",
                    lambda _icon, _item: self.after(0, self._on_close),
                ),
            )
            icon = pystray.Icon(
                "ScreendroidHost",
                _build_tray_pil_image(),
                f"Screendroid v{APP_VERSION}",
                menu,
            )
            icon.run_detached()
            self._tray_icon = icon
            return icon
        except Exception:
            return None

    def _tray_toggle_audio(self):
        self._audio_var.set(not bool(self._audio_var.get()))
        self._action_toggle_audio()

    def _stop_tray_icon(self):
        icon = self._tray_icon
        self._tray_icon = None
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass

    def _on_window_unmap(self, event):
        if (
            self._closing
            or self._in_tray
            or event.widget is not self
            or time.monotonic() < self._suppress_tray_until
        ):
            return
        try:
            if self.state() == "iconic":
                self._hide_to_tray()
        except Exception:
            pass

    def _hide_to_tray(self):
        if self._closing or self._in_tray:
            return
        icon = self._ensure_tray_icon()
        if icon is None:
            return
        self._in_tray = True
        try:
            self.withdraw()
        except Exception:
            self._in_tray = False
            return
        try:
            icon.visible = True
        except Exception:
            pass
        self._update_tray_tooltip()
        if not self._tray_notified:
            self._tray_notified = True
            try:
                icon.notify(
                    "Screendroid sigue en segundo plano junto al reloj. Haz clic en el icono para restaurar.",
                    f"Screendroid v{APP_VERSION}",
                )
            except Exception:
                pass

    def _restore_from_tray(self):
        if self._closing:
            return
        self._suppress_tray_until = time.monotonic() + 0.35
        self._in_tray = False
        icon = self._tray_icon
        if icon is not None:
            try:
                icon.visible = False
            except Exception:
                pass
        try:
            self.deiconify()
            self.state("normal")
            self.lift()
            self.focus_force()
            _apply_windows_dark_titlebar(self)
        except Exception:
            pass
        if self._latest_stats is not None and self._running:
            self._last_kpi_cache.clear()
            self._render_stats_tiles(self._latest_stats, redraw_wave=True)
        else:
            self._wave.redraw()
        self._set_status(self._status_code, self._guide_lbl.cget("text"))

    def _handle_event(self, ev_type: str, data: dict):
        if ev_type == "adb_devices":
            self._apply_adb_devices(data.get("devices", []), bool(data.get("initial", False)))

        elif ev_type == "adb_bound":
            ser = data.get("serial")
            port = int(data.get("port", 27183))
            adb_bin = data.get("adb_bin")
            srv_port = int(data.get("adb_server_port", self._adb_server_port))
            usb_port = str(data.get("usb_port", "") or "").strip()
            tid = str(data.get("transport_id", "") or "").strip()
            self._adb_server_port = srv_port
            self._local_forward_port = port
            self._bound_usb_port = usb_port
            self._last_transport_id = tid
            if ser:
                self._selected_serial = ser
                self._bound_adb = (adb_bin, ser, port, srv_port)
                if usb_port and self._pinned_serial and ser == self._pinned_serial:
                    self._pinned_usb_port = usb_port
                    host.update_host_config(pinned_usb_port=usb_port)
            self._logs.append(
                f"[USB Fijado] Puerto físico {usb_port or 'N/D'} | transport_id={tid or 'N/D'} "
                f"| serial={ser or 'N/D'} | ADB :{srv_port} -> local :{port}"
            )
            self._refresh_isolation_ui()

        elif ev_type == "usb_bound":
            usb_port = str(data.get("usb_port", "") or "").strip()
            ser = str(data.get("serial", "") or "").strip()
            mode = str(data.get("mode", "aoa") or "aoa").upper()
            if usb_port:
                self._bound_usb_port = usb_port
                if self._pinned_serial and (not ser or ser == self._pinned_serial):
                    self._pinned_usb_port = usb_port
                    host.update_host_config(pinned_usb_port=usb_port)
            self._logs.append(
                f"[USB Fijado {mode}] Puerto físico {usb_port or 'N/D'} | serial={ser or 'auto'}"
            )
            self._refresh_isolation_ui()

        elif ev_type == "adb_restarted":
            self._adb_restart_inflight = False
            ok = bool(data.get("ok", False))
            self._restart_adb_btn.configure(text="↻ Reiniciar ADB privado", state="normal")
            if ok:
                self._guide_lbl.configure(
                    text=f"Servidor ADB privado (:{self._adb_server_port}) reiniciado sin tocar otros equipos.",
                    text_color=C_GREEN,
                )
            else:
                self._guide_lbl.configure(
                    text=f"No se pudo reiniciar ADB privado (:{self._adb_server_port}).",
                    text_color=C_AMBER,
                )
            self._trigger_adb_scan_async(initial_scan=False)

        elif ev_type == "aoa_blocked":
            msg = str(data.get("message", "")).strip()
            if msg:
                self._logs.append(msg)

        elif ev_type == "latency":
            self._apply_latency_tile(data.get("latency_ms"), dropped=self._last_dropped)

        elif ev_type == "stats":
            fps = float(data.get("fps", 0.0))
            mon = int(data.get("monitor", self._active_monitor))
            target = int(data.get("target_fps", self._target_fps))
            codec = data.get("codec", self._codec_name)
            dropped = int(data.get("dropped", 0))
            self._last_dropped = dropped
            self._last_status_fps = fps
            self._latest_stats = dict(data)
            self._active_monitor = mon

            # Always record waveform sample, but skip expensive Tk canvas redraws while hidden in tray
            self._wave.push(fps, target, redraw=not self._in_tray)
            if not self._in_tray:
                self._render_stats_tiles(data, redraw_wave=False)

            if codec != self._codec_name:
                self._codec_name = codec
                lbl = "Compacto" if codec == "H264" else "Rápido"
                self._codec_seg.set(lbl)
                self._style_segmented_text(self._codec_seg, lbl)
            if self._status_code != "live" or self._last_banner_monitor != mon:
                self._last_banner_monitor = mon
                self._set_status("live", f"Transmitiendo Pantalla {mon} en tu tablet.")
            else:
                self._update_tray_tooltip()
            self._set_flush_enabled(True)

        elif ev_type == "buffer_reset":
            codec = data.get("codec", self._codec_name)
            flushed = int(data.get("flushed", 0))
            extra = f" ({flushed} en cola)" if flushed > 0 else ""
            self._guide_lbl.configure(
                text=f"Búfer {codec} reiniciado{extra}. Sincronizando imagen fresca...",
                text_color=C_GREEN,
            )

        elif ev_type == "pipeline":
            w = int(data.get("width", 0))
            h = int(data.get("height", 0))
            mon = int(data.get("monitor", self._active_monitor))
            target = int(data.get("target_fps", self._target_fps))
            codec = data.get("codec", self._codec_name)
            self._active_monitor = mon
            self._target_fps = target
            self._codec_name = codec
            if w > 0 and h > 0:
                self._res_val.configure(text=f"{w}×{h}")
                self._res_sub.configure(text=self._format_res_subtitle(mon, w, h))
            self._fps_sub.configure(text=f"Objetivo {target}")
            lbl = "Compacto" if codec == "H264" else "Rápido"
            self._codec_seg.set(lbl)
            self._style_segmented_text(self._codec_seg, lbl)
            if str(target) in ("60", "90", "120"):
                self._fps_seg.set(str(target))
                self._style_segmented_text(self._fps_seg, str(target))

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
            self._audio_sub.configure(
                text=(short if audio_on and short else ("Se escucha en la tablet" if audio_on else "Silenciado"))
            )
            self._vol_sub.configure(text="Sincronizado con el PC" if win_sync else "Volumen fijo al 100%")
            if mic_on:
                self._mic_lbl.configure(text="● Micrófono de tablet activo", text_color=C_GREEN)
            else:
                self._mic_lbl.configure(text=self._footer_default_text, text_color="#537086")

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
                self._last_banner_monitor = -1
                self._reset_tiles()
                self._set_flush_enabled(False)
                self._set_status("waiting", _humanize_wait_message(raw_msg, self._mode))
            elif st == "reconnecting":
                attempt = int(data.get("attempt", 1))
                dev_name = self._pinned_model or self._selected_serial or "tablet"
                usb_port = str(data.get("usb_port") or self._bound_usb_port or "").strip()
                port_txt = f" ({usb_port})" if usb_port else ""
                self._set_flush_enabled(False)
                self._set_status(
                    "reconnecting",
                    f"Micro-corte USB · reconectando con {dev_name}{port_txt} (intento #{attempt})...",
                )
            elif st == "connected":
                self._last_banner_monitor = -1
                self._set_status("connecting", "Dispositivo conectado. Iniciando imagen...")
                self._set_flush_enabled(True)
            elif st == "stopped":
                self._last_banner_monitor = -1
                self._local_forward_port = None
                self._bound_usb_port = ""
                self._reset_tiles()
                self._set_flush_enabled(False)
                self._refresh_isolation_ui()
                self._set_status("idle", "Desconectado. Pulsa Conectar cuando quieras volver.")

        elif ev_type == "error":
            self._guide_lbl.configure(
                text="Ocurrió un problema de conexión. Revisa el cable e intenta de nuevo.",
                text_color=C_RED,
            )

        elif ev_type == "worker_exit":
            self._running = False
            self._state = None
            self._bound_adb = None
            self._local_forward_port = None
            self._bound_usb_port = ""
            self._last_banner_monitor = -1
            self._reset_tiles()
            self._set_flush_enabled(False)
            self._refresh_isolation_ui()
            self._set_status("idle", "Desconectado. Pulsa Conectar tablet para iniciar.")
            self._sync_main_button()
            self._set_connection_controls_enabled(True)
            self._refresh_isolation_ui()
            self._trigger_adb_scan_async(initial_scan=False)

    def _reset_tiles(self):
        self._last_dropped = 0
        self._last_status_fps = 0.0
        self._latest_stats = None
        self._last_kpi_cache.clear()
        self._fps_val.configure(text="--", text_color=C_CYAN)
        self._fps_sub.configure(text=f"Objetivo {self._target_fps}")
        self._res_val.configure(text="--")
        self._res_sub.configure(text="Sin señal")
        self._mbps_val.configure(text="--")
        self._mbps_sub.configure(text="Velocidad")
        self._apply_latency_tile(None)
        self._wave.clear(self._target_fps)

    def _set_status(self, code: str, message: str):
        self._status_code = code
        if code == "live":
            self._status_pill.configure(fg_color=C_GREEN_SOFT, border_color=C_GREEN)
            self._status_dot.configure(text_color=C_GREEN)
            self._status_text.configure(text="Conectado", text_color=C_GREEN)
            self._hero.configure(border_color=C_CYAN)
            self._guide_lbl.configure(text=message, text_color=C_CYAN_TEXT)
        elif code == "connecting":
            self._status_pill.configure(fg_color=C_CYAN_SOFT, border_color=C_CYAN)
            self._status_dot.configure(text_color=C_CYAN)
            self._status_text.configure(text="Iniciando...", text_color=C_CYAN)
            self._hero.configure(border_color=C_CYAN)
            self._guide_lbl.configure(text=message, text_color=C_CYAN_TEXT)
        elif code == "reconnecting":
            self._status_pill.configure(fg_color=C_AMBER_SOFT, border_color=C_AMBER)
            self._status_dot.configure(text_color=C_AMBER)
            self._status_text.configure(text="Reconectando", text_color=C_AMBER)
            self._hero.configure(border_color=C_AMBER)
            self._guide_lbl.configure(text=message, text_color=C_AMBER)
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
        self._update_tray_tooltip()

    def _tick_pulse(self):
        self._pulse_job = None
        if self._closing:
            return
        if not self._in_tray:
            self._pulse = not self._pulse
            if self._status_code == "live":
                self._status_dot.configure(text_color=C_GREEN if self._pulse else "#0D6A42")
            elif self._status_code == "connecting":
                self._status_dot.configure(text_color=C_CYAN if self._pulse else "#0E6B7D")
            elif self._status_code == "reconnecting":
                self._status_dot.configure(text_color=C_AMBER if self._pulse else "#7A520B")
            elif self._status_code == "waiting":
                self._status_dot.configure(text_color=C_AMBER if self._pulse else "#75520F")
        interval = 1500 if self._in_tray else 750
        self._pulse_job = self.after(interval, self._tick_pulse)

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
    def _action_reset_buffer(self):
        if self._state is None or not self._running or self._status_code not in ("live", "connecting"):
            return
        self._state.request_decoder_reset()
        self._last_banner_monitor = -1
        self._guide_lbl.configure(
            text=f"Reiniciando búfer del decodificador ({self._codec_name})...",
            text_color=C_CYAN_TEXT,
        )

    def _action_select_monitor(self, idx: int):
        self._selected_monitor = idx
        self._active_monitor = idx
        if self._state is not None:
            self._state.set_index(idx)
            self._last_banner_monitor = -1
            self._guide_lbl.configure(text=f"Cambiando a Pantalla {idx}...", text_color=C_CYAN_TEXT)
        self._render_monitors()

    def _action_rescan(self):
        if self._state is not None:
            self._state.request_rescan()
        self._refresh_monitors(initial=False)
        if not self._running:
            self._trigger_adb_scan_async(initial_scan=False)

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
        self._fit_window_to_content(center=False)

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
        self._fit_window_to_content(center=False)

    def _open_log_dialog(self):
        if self._log_window is not None and self._log_window.winfo_exists():
            self._log_window.focus()
            return
        win = ctk.CTkToplevel(self, fg_color=C_BG)
        win.title("Historial técnico — Screendroid")
        win.geometry("620x360")
        ico = _find_asset("screendroid.ico")
        if ico and sys.platform == "win32":
            try:
                win.after(200, lambda: win.iconbitmap(ico))
            except Exception:
                pass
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
            if not box.winfo_exists():
                return
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", "\n".join(self._logs) if self._logs else "Sin eventos registrados.")
            box.see("end")
            box.configure(state="disabled")

        def _clear():
            self._logs.clear()
            _refresh()

        ctk.CTkButton(
            bar, text="Copiar", width=90, height=30, fg_color=C_CYAN, text_color=C_DARK_TEXT,
            hover_color=C_CYAN_HOVER, command=_copy
        ).pack(side="right", padx=(6, 0))
        ctk.CTkButton(
            bar, text="Actualizar", width=95, height=30, fg_color=C_CARD_INNER,
            hover_color="#1E3247", command=_refresh
        ).pack(side="right", padx=(6, 0))
        ctk.CTkButton(
            bar, text="Limpiar", width=82, height=30, fg_color=C_CARD_INNER,
            hover_color="#1E3247", text_color=C_MUTED, command=_clear
        ).pack(side="left")

    # ---- Clean close + kill ONLY Screendroid's private ADB server & child processes ----
    def _atexit_kill_adb(self):
        if not self._adb_cleaned:
            self._adb_cleaned = True
            try:
                host.cleanup_owned_processes(
                    adb_server_port=self._adb_server_port,
                    bound_adb=self._bound_adb,
                )
                self._bound_adb = None
            except Exception:
                pass

    def _cancel_scheduled_jobs(self):
        for attr in ("_poll_job", "_pulse_job", "_scan_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _on_close(self):
        if self._closing:
            return
        self._closing = True
        # Immediately block any background scan/reconnect thread from respawning adb.exe
        host.begin_adb_shutdown()
        self._cancel_scheduled_jobs()
        self._stop_tray_icon()
        if self._state is not None:
            self._state.stop_requested = True
        try:
            if not self._in_tray:
                self._guide_lbl.configure(
                    text=f"Cerrando Screendroid y matando ADB/procesos propios (:{self._adb_server_port})...",
                    text_color=C_AMBER,
                )
                self._main_btn.configure(state="disabled")
                self._set_flush_enabled(False)
        except Exception:
            pass
        self._wait_shutdown(time.monotonic() + 2.5)

    def _wait_shutdown(self, deadline: float):
        alive_threads = [
            th for th in (self._worker, self._dev_scan_thread, self._adb_restart_thread)
            if th is not None and th.is_alive()
        ]
        if alive_threads and time.monotonic() < deadline:
            try:
                self.after(80, lambda: self._wait_shutdown(deadline))
                return
            except Exception:
                pass
        self._stop_tray_icon()
        if not self._adb_cleaned:
            self._adb_cleaned = True
            try:
                host.cleanup_owned_processes(
                    adb_server_port=self._adb_server_port,
                    bound_adb=self._bound_adb,
                )
                self._bound_adb = None
            except Exception:
                pass
        sys.stdout = self._orig_stdout
        sys.stderr = self._orig_stderr
        try:
            self.destroy()
        except Exception:
            pass


def _ensure_windows_console_for_cli():
    """Attaches or allocates a Windows console when --cli is invoked from the --windowed .exe."""
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        attached = bool(kernel32.AttachConsole(-1))
        if not attached and not kernel32.GetConsoleWindow():
            kernel32.AllocConsole()
        if sys.stdout is None or getattr(sys.stdout, "closed", False):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        if sys.stderr is None or getattr(sys.stderr, "closed", False):
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        if sys.stdin is None or getattr(sys.stdin, "closed", False):
            sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
    except Exception:
        pass


def _show_fatal_startup_error(exc: Exception):
    """Logs unexpected startup failures and notifies Windows users without needing CMD."""
    err_details = traceback.format_exc()
    log_dir = os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
        "Screendroid",
    )
    log_path = os.path.join(log_dir, "screendroid_gui_error.log")
    try:
        os.makedirs(log_dir, exist_ok=True)
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(f"Screendroid v{APP_VERSION} startup failure\n{err_details}")
    except Exception:
        log_path = None
    msg = f"No se pudo iniciar Screendroid v{APP_VERSION}.\n\nDetalle: {exc}"
    if log_path:
        msg += f"\n\nRegistro guardado en:\n{log_path}"
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, msg, f"Screendroid v{APP_VERSION} - Error", 0x10)
            return
        except Exception:
            pass
    sys.stderr.write(msg + "\n")


def _run_smoke_test(out_path: str) -> int:
    is_frozen = bool(getattr(sys, "frozen", False))
    adb_bin = host.find_adb_executable(prefer_bundled=True)
    adb_version_ok = False
    adb_version_text = ""
    if adb_bin and os.path.isfile(adb_bin):
        try:
            proc = subprocess.run(
                [adb_bin, "version"],
                capture_output=True,
                text=True,
                timeout=8.0,
                cwd=os.path.dirname(adb_bin) or None,
                creationflags=getattr(host, "_WIN_SUBPROCESS_FLAGS", 0),
            )
            adb_version_text = (proc.stdout or proc.stderr or "").strip().splitlines()[0] if (proc.stdout or proc.stderr) else ""
            adb_version_ok = (proc.returncode == 0 and "android debug bridge" in (proc.stdout or "").lower())
        except Exception as exc:
            adb_version_text = str(exc)

    adb_bundled_ok = True
    if is_frozen and sys.platform == "win32":
        adb_low = (adb_bin or "").lower()
        adb_bundled_ok = bool(adb_bin) and (
            "screendroid" in adb_low
            or (getattr(sys, "_MEIPASS", "").lower() in adb_low if getattr(sys, "_MEIPASS", None) else False)
            or os.path.dirname(sys.executable).lower() in adb_low
        )

    icon_asset = _find_asset("screendroid.ico")
    icon_found = bool(icon_asset) if is_frozen else True

    pil_ok = False
    try:
        from PIL import Image, ImageDraw, ImageTk  # noqa: F401
        sample_img = Image.new("RGBA", (32, 32), (0, 229, 255, 255))
        rounded = _round_image_corners(sample_img, 8)
        pil_ok = (rounded.size == (32, 32))
    except Exception:
        pil_ok = False

    help_text = host.build_arg_parser().format_help()
    unauth_msg = _humanize_wait_message("error: device unauthorized", "adb").lower()
    multi_msg = _humanize_wait_message("more than one device/emulator", "adb").lower()
    offline_msg = _humanize_wait_message("error: device offline", "adb").lower()
    human_ok = (
        ("permitir" in unauth_msg or "permiso" in unauth_msg or "autoriz" in unauth_msg or "depuración usb" in unauth_msg)
        and "varios" in multi_msg
        and "offline" in offline_msg
    )

    parsed_multi = host.parse_adb_devices_output(
        "List of devices attached\n"
        "SERIAL_OK\tdevice product:tab model:Galaxy_Tab_S transport_id:1\n"
        "SERIAL_BAD\tunauthorized usb:1-2 transport_id:2\n"
    )
    multi_ok = (
        len(parsed_multi) == 2
        and parsed_multi[0]["serial"] == "SERIAL_OK"
        and parsed_multi[0]["ready"] is True
        and parsed_multi[1]["serial"] == "SERIAL_BAD"
        and parsed_multi[1]["ready"] is False
    )

    lat_ok = _format_latency_badge(8.4) == ("8.4 ms", "Óptima", C_GREEN)
    protocol_ok = False
    try:
        st = host.MonitorState(2)
        st.record_rtt_ms(12.0)
        st.request_decoder_reset()
        cfg = host.pack_config(1, 1280, 800, 60, flush_decoder=True)
        protocol_ok = (
            st.get_latency_ms() is not None
            and st.consume_decoder_reset() is True
            and (cfg[5] & host.FLAG_FLUSH_DECODER) != 0
        )
    except Exception:
        protocol_ok = False

    esp_blocked = not host.is_safe_aoa_probe_candidate(0x303A, 0x1001, 0)[0]
    cp210x_blocked = not host.is_safe_aoa_probe_candidate(0x10C4, 0xEA60, 0)[0]
    ch340_blocked = not host.is_safe_aoa_probe_candidate(0x1A86, 0x7523, 0)[0]
    aoa_filter_ok = esp_blocked and cp210x_blocked and ch340_blocked
    private_adb_ok = host.resolve_private_adb_port() != 5037 and ("--adb-port" in help_text)
    adb_env = host.build_adb_env(5041)
    adb_t_cmd = host.build_adb_cmd("adb", "devices", adb_server_port=5041, serial="SER", transport_id="7")
    usb_pin_ok = (
        "--usb-port" in help_text
        and parsed_multi[1].get("usb_port") == "usb:1-2"
        and adb_t_cmd[:4] == ["adb", "-P", "5041", "-t"]
        and adb_t_cmd[4] == "7"
        and adb_env.get("ADB_MDNS") == "0"
        and adb_env.get("ADB_MDNS_AUTO_CONNECT") == ""
        and host.format_usb_port_path(1, (3, 2)) == "usb:1-3.2"
    )
    pystray_ok = (pystray is not None) if (is_frozen and sys.platform == "win32") else True
    stream_priority_ok = False
    try:
        with host.WindowsStreamPriority():
            stream_priority_ok = True
    except Exception:
        stream_priority_ok = False

    checks = {
        "has_ctk": bool(getattr(ctk, "__version__", None)),
        "has_tkinter": getattr(tk, "TkVersion", None) is not None,
        "adb_found": bool(adb_bin),
        "adb_bundled_ok": adb_bundled_ok,
        "adb_version_ok": adb_version_ok if (is_frozen or bool(adb_bin)) else True,
        "icon_found": icon_found,
        "pil_ok": pil_ok,
        "has_preset_120": "--preset-120" in help_text,
        "has_serial_flag": "--serial" in help_text,
        "private_adb_ok": private_adb_ok,
        "usb_pin_ok": usb_pin_ok,
        "aoa_filter_ok": aoa_filter_ok,
        "pystray_ok": pystray_ok,
        "stream_priority_ok": stream_priority_ok,
        "humanizer_ok": human_ok,
        "adb_parser_ok": multi_ok,
        "latency_ok": lat_ok,
        "protocol_ok": protocol_ok,
    }
    failed_checks = [name for name, passed in checks.items() if not passed]

    result = {
        "ok": len(failed_checks) == 0,
        "failed_checks": failed_checks,
        "version": APP_VERSION,
        "channel": GUI_CHANNEL_LABEL,
        "ctk_version": getattr(ctk, "__version__", None),
        "tkinter_version": getattr(tk, "TkVersion", None),
        "adb_path": adb_bin,
        "adb_version": adb_version_text,
        "icon_path": icon_asset,
        "frozen": is_frozen,
        **checks,
    }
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
        _ensure_windows_console_for_cli()
        sys.argv = [sys.argv[0]] + [a for a in argv if a != "--cli"]
        host.main()
        return

    auto_start = "--autostart" in argv
    mutex_handle, already_running = _acquire_single_instance_mutex()
    if already_running:
        msg = (
            "Screendroid ya está ejecutándose en segundo plano.\n\n"
            "Busca su icono en la bandeja del sistema (al lado de la hora) para volver a abrirlo."
        )
        if sys.platform == "win32":
            try:
                ctypes.windll.user32.MessageBoxW(0, msg, f"Screendroid v{APP_VERSION}", 0x40)
            except Exception:
                pass
        _release_single_instance_mutex(mutex_handle)
        return
    try:
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        app = ScreendroidDesktopApp(auto_start=auto_start)
        app.mainloop()
    except Exception as exc:
        _show_fatal_startup_error(exc)
        sys.exit(1)
    finally:
        _release_single_instance_mutex(mutex_handle)


if __name__ == "__main__":
    main()
