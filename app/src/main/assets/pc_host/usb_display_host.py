#!/usr/bin/env python3
"""
Screendroid Host v1.2 (Isolated USB + Multi-Core Turbo + WASAPI Audio Edition)
Autor    : KorCore Sym
Licencia : GNU General Public License v3.0 (GPLv3)
Repo     : https://github.com/korporl350-cell/Screendroid

Transmite el Monitor 2 (por defecto) a tablets Android 4.1/4.2 (API 16+) por cable USB.

Caracteristicas clave:
  - Pipeline de video en 3 etapas paralelas (Captura -> Codificacion multi-hilo -> Envio USB)
    con soporte automatico para PyTurboJPEG SIMD, OpenCV o Pillow multi-hilo (y H.264 ffmpeg).
  - Audio PC -> Tablet robusto (WASAPI Loopback Float32/Int16 + volumen/mute nativo Windows
    activable en vivo + resampling a 44100 Hz para Android 4.1/4.2 + teclas [A] y [W]).
  - Microfono Tablet -> PC hacia VB-Cable (CABLE Input), altavoces (--mic-out speaker) o .wav.
  - Dibuja el puntero del mouse de Windows sobre la 2.a pantalla y ajusta resolucion/aspecto.

Dependencias PC:
  pip install mss pillow pynput pyaudiowpatch
Opcionales maxima velocidad:
  pip install PyTurboJPEG   (o opencv-python-headless / ffmpeg en PATH)
"""

import argparse
import array
from collections import deque
import ctypes
from ctypes import wintypes
import io
import os
import queue
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import wave

MAGIC = b"USB2"
TYPE_CONFIG = 0x01
TYPE_H264_NAL = 0x02
TYPE_MJPEG_FRAME = 0x03
TYPE_PING = 0x04
TYPE_PONG = 0x05
TYPE_AUDIO_CONFIG = 0x06
TYPE_AUDIO_PCM = 0x07
TYPE_TOUCH = 0x10
TYPE_DISPLAY_INFO = 0x11
TYPE_MIC_CONFIG = 0x12
TYPE_MIC_PCM = 0x13
TYPE_AUDIO_CTRL = 0x14
TYPE_VIDEO_CTRL = 0x15
TYPE_DISCONNECT = 0x7F

FLAG_CODEC_CONFIG = 0x01
FLAG_KEYFRAME = 0x02
FLAG_FLUSH_DECODER = 0x04

TOUCH_DOWN = 0
TOUCH_MOVE = 1
TOUCH_UP = 2
TOUCH_RIGHT_CLICK = 3
TOUCH_SCROLL = 4

TARGET_ANDROID_AUDIO_RATE = 44100

# Crisp 12x17 arrow cursor bitmap: '.' = transparent, 'B' = black outline, 'W' = white fill
CURSOR_ARROW = [
    "B...........",
    "BB..........",
    "BWB.........",
    "BWWB........",
    "BWWWB.......",
    "BWWWWB......",
    "BWWWWWB.....",
    "BWWWWWWB....",
    "BWWWWWWWB...",
    "BWWWWWWWWB..",
    "BWWWWWWBBBB.",
    "BWWBWWB.....",
    "BWB.BWWB....",
    "BB..BWWB....",
    "B....BWWB...",
    ".....BWWB...",
    "......BB....",
]


def enable_windows_dpi_awareness():
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class WindowsHighResTimer:
    """Enables 1ms sleep precision on Windows (fixes ~15.6ms default tick jitter at 60 FPS)."""

    def __init__(self, period_ms: int = 1):
        self.period_ms = period_ms
        self.active = False

    def __enter__(self):
        if sys.platform == "win32":
            try:
                if ctypes.windll.winmm.timeBeginPeriod(self.period_ms) == 0:
                    self.active = True
            except Exception:
                pass
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.active and sys.platform == "win32":
            try:
                ctypes.windll.winmm.timeEndPeriod(self.period_ms)
            except Exception:
                pass
            self.active = False


class WindowsStreamPriority:
    """
    Prevents Windows from throttling Screendroid when minimized to the system tray
    or unfocused (sets ABOVE_NORMAL priority, disables EcoQoS power throttling,
    and lowers Python GIL switch interval to 1ms for smoother multi-thread A/V).
    """

    ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
    PROCESS_POWER_THROTTLING = 4
    POWER_THROTTLING_CURRENT_VERSION = 1
    POWER_THROTTLING_EXECUTION_SPEED = 0x1

    def __init__(self, switch_interval: float = 0.001):
        self.switch_interval = float(switch_interval)
        self._prev_switch_interval = None
        self._prev_priority = None
        self._throttling_disabled = False

    def __enter__(self):
        try:
            self._prev_switch_interval = sys.getswitchinterval()
            if self.switch_interval < self._prev_switch_interval:
                sys.setswitchinterval(self.switch_interval)
        except Exception:
            self._prev_switch_interval = None

        if sys.platform == "win32":
            try:
                k32 = ctypes.windll.kernel32
                handle = k32.GetCurrentProcess()
                prev = k32.GetPriorityClass(handle)
                if prev and prev != self.ABOVE_NORMAL_PRIORITY_CLASS:
                    if k32.SetPriorityClass(handle, self.ABOVE_NORMAL_PRIORITY_CLASS):
                        self._prev_priority = prev
            except Exception:
                pass
            try:
                class _POWER_THROTTLING_STATE(ctypes.Structure):
                    _fields_ = [
                        ("Version", wintypes.DWORD),
                        ("ControlMask", wintypes.DWORD),
                        ("StateMask", wintypes.DWORD),
                    ]

                state = _POWER_THROTTLING_STATE(
                    self.POWER_THROTTLING_CURRENT_VERSION,
                    self.POWER_THROTTLING_EXECUTION_SPEED,
                    0,  # StateMask=0 disables execution-speed throttling / EcoQoS
                )
                k32 = ctypes.windll.kernel32
                if k32.SetProcessInformation(
                    k32.GetCurrentProcess(),
                    self.PROCESS_POWER_THROTTLING,
                    ctypes.byref(state),
                    ctypes.sizeof(state),
                ):
                    self._throttling_disabled = True
            except Exception:
                pass
        return self

    def __exit__(self, exc_type, exc, tb):
        if sys.platform == "win32":
            if self._throttling_disabled:
                try:
                    class _POWER_THROTTLING_STATE(ctypes.Structure):
                        _fields_ = [
                            ("Version", wintypes.DWORD),
                            ("ControlMask", wintypes.DWORD),
                            ("StateMask", wintypes.DWORD),
                        ]

                    restore = _POWER_THROTTLING_STATE(
                        self.POWER_THROTTLING_CURRENT_VERSION,
                        0,
                        0,
                    )
                    k32 = ctypes.windll.kernel32
                    k32.SetProcessInformation(
                        k32.GetCurrentProcess(),
                        self.PROCESS_POWER_THROTTLING,
                        ctypes.byref(restore),
                        ctypes.sizeof(restore),
                    )
                except Exception:
                    pass
                self._throttling_disabled = False
            if self._prev_priority:
                try:
                    k32 = ctypes.windll.kernel32
                    k32.SetPriorityClass(k32.GetCurrentProcess(), self._prev_priority)
                except Exception:
                    pass
                self._prev_priority = None

        if self._prev_switch_interval is not None:
            try:
                sys.setswitchinterval(self._prev_switch_interval)
            except Exception:
                pass
            self._prev_switch_interval = None


# --- Windows Cursor & Display Mode Helpers ---

if sys.platform == "win32":
    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _CURSORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hCursor", ctypes.c_void_p),
            ("ptScreenPos", _POINT),
        ]

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class _MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", wintypes.WCHAR * 32),
        ]

    class _DEVMODEW(ctypes.Structure):
        _fields_ = [
            ("dmDeviceName", wintypes.WCHAR * 32),
            ("dmSpecVersion", wintypes.WORD),
            ("dmDriverVersion", wintypes.WORD),
            ("dmSize", wintypes.WORD),
            ("dmDriverExtra", wintypes.WORD),
            ("dmFields", wintypes.DWORD),
            ("dmPositionX", ctypes.c_long),
            ("dmPositionY", ctypes.c_long),
            ("dmDisplayOrientation", wintypes.DWORD),
            ("dmDisplayFixedOutput", wintypes.DWORD),
            ("dmColor", ctypes.c_short),
            ("dmDuplex", ctypes.c_short),
            ("dmYResolution", ctypes.c_short),
            ("dmTTOption", ctypes.c_short),
            ("dmCollate", ctypes.c_short),
            ("dmFormName", wintypes.WCHAR * 32),
            ("dmLogPixels", wintypes.WORD),
            ("dmBitsPerPel", wintypes.DWORD),
            ("dmPelsWidth", wintypes.DWORD),
            ("dmPelsHeight", wintypes.DWORD),
            ("dmDisplayFlags", wintypes.DWORD),
            ("dmDisplayFrequency", wintypes.DWORD),
            ("dmICMMethod", wintypes.DWORD),
            ("dmICMIntent", wintypes.DWORD),
            ("dmMediaType", wintypes.DWORD),
            ("dmDitherType", wintypes.DWORD),
            ("dmReserved1", wintypes.DWORD),
            ("dmReserved2", wintypes.DWORD),
            ("dmPanningWidth", wintypes.DWORD),
            ("dmPanningHeight", wintypes.DWORD),
        ]


def get_cursor_in_monitor(monitor_rect: dict):
    """Returns (rel_x, rel_y, is_pressed) if mouse pointer is inside monitor_rect, else None."""
    if sys.platform != "win32":
        return None
    try:
        cx = None
        cy = None
        ci = _CURSORINFO()
        ci.cbSize = ctypes.sizeof(_CURSORINFO)
        if ctypes.windll.user32.GetCursorInfo(ctypes.byref(ci)) and (ci.flags & 1) != 0:
            cx = ci.ptScreenPos.x
            cy = ci.ptScreenPos.y
        else:
            pt = _POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                cx = pt.x
                cy = pt.y
        if cx is None:
            return None
        left = monitor_rect["left"]
        top = monitor_rect["top"]
        w = monitor_rect["width"]
        h = monitor_rect["height"]
        if left <= cx < left + w and top <= cy < top + h:
            pressed = (ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000) != 0
            return (cx - left, cy - top, pressed)
    except Exception:
        pass
    return None


def paint_cursor_on_bgra(bgra_buf: bytearray, width: int, height: int, cx: int, cy: int, pressed: bool, scale: int = 1):
    """Paints a sharp pointer arrow directly into a BGRX/BGRA buffer in <0.05ms."""
    s = max(1, scale)
    for row_idx, row_str in enumerate(CURSOR_ARROW):
        for col_idx, ch in enumerate(row_str):
            if ch == ".":
                continue
            color = (0, 0, 0, 255) if ch == "B" else ((255, 229, 0, 255) if pressed else (255, 255, 255, 255))
            b, g, r, a = color
            for dy in range(s):
                py = cy + row_idx * s + dy
                if py < 0 or py >= height:
                    continue
                row_base = py * width * 4
                for dx in range(s):
                    px = cx + col_idx * s + dx
                    if px < 0 or px >= width:
                        continue
                    off = row_base + px * 4
                    bgra_buf[off] = b
                    bgra_buf[off + 1] = g
                    bgra_buf[off + 2] = r
                    bgra_buf[off + 3] = a


def paint_cursor_on_pil_rgb(img, cx: int, cy: int, pressed: bool, scale: int = 1):
    """Paints arrow cursor directly onto a small resized RGB PIL Image in <0.05ms."""
    w, h = img.size
    px_map = img.load()
    s = max(1, scale)
    fill = (0, 229, 255) if pressed else (255, 255, 255)
    for row_idx, row_str in enumerate(CURSOR_ARROW):
        for col_idx, ch in enumerate(row_str):
            if ch == ".":
                continue
            rgb = (0, 0, 0) if ch == "B" else fill
            for dy in range(s):
                py = cy + row_idx * s + dy
                if py < 0 or py >= h:
                    continue
                for dx in range(s):
                    px = cx + col_idx * s + dx
                    if 0 <= px < w:
                        px_map[px, py] = rgb


def compute_cursor_scale(src_w: int, target_w: int, pre_resize: bool = False) -> int:
    """Keeps cursor crisp and compact (~12x17px at tablet view scale) instead of bloating to 2x at 1080p."""
    eff_target_w = max(1, target_w)
    if eff_target_w >= 2560:
        return 2
    if pre_resize:
        ratio = src_w / float(eff_target_w)
        if ratio >= 1.85:
            return 2
    return 1


def paint_cursor_on_bgr_numpy(arr, cx: int, cy: int, pressed: bool, scale: int = 1):
    """Paints arrow cursor onto an HxWx3+ BGR NumPy view in <0.05ms."""
    h, w = arr.shape[:2]
    s = max(1, scale)
    fill = (255, 229, 0) if pressed else (255, 255, 255)
    for row_idx, row_str in enumerate(CURSOR_ARROW):
        for col_idx, ch in enumerate(row_str):
            if ch == ".":
                continue
            b, g, r = (0, 0, 0) if ch == "B" else fill
            for dy in range(s):
                py = cy + row_idx * s + dy
                if py < 0 or py >= h:
                    continue
                for dx in range(s):
                    px = cx + col_idx * s + dx
                    if 0 <= px < w:
                        arr[py, px, 0] = b
                        arr[py, px, 1] = g
                        arr[py, px, 2] = r


def find_windows_device_name(monitor_rect: dict):
    """Maps an mss monitor rect to its Windows GDI device name (e.g. \\\\.\\DISPLAY2)."""
    if sys.platform != "win32":
        return None
    matched_name = [None]
    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_RECT), wintypes.LPARAM
    )

    def callback(hMonitor, hdcMonitor, lprcMonitor, dwData):
        info = _MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if ctypes.windll.user32.GetMonitorInfoW(hMonitor, ctypes.byref(info)):
            r = info.rcMonitor
            if (r.left == monitor_rect["left"] and r.top == monitor_rect["top"] and
                    (r.right - r.left) == monitor_rect["width"] and
                    (r.bottom - r.top) == monitor_rect["height"]):
                matched_name[0] = info.szDevice
                return False
        return True

    ctypes.windll.user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(callback), 0)
    return matched_name[0]


def try_match_windows_monitor_resolution(monitor_rect: dict, tablet_w: int, tablet_h: int, target_fps: int = 60):
    """
    On Windows 10/11, attempts to switch Monitor 2's resolution (and refresh rate when
    target_fps > 60) to match the tablet's aspect ratio / high-refresh goal.
    Returns (device_name, original_devmode) if changed, else None.
    """
    if sys.platform != "win32" or tablet_w <= 0 or tablet_h <= 0:
        return None
    if monitor_rect["left"] == 0 and monitor_rect["top"] == 0:
        return None

    dev_name = find_windows_device_name(monitor_rect)
    if not dev_name:
        return None

    ENUM_CURRENT_SETTINGS = -1
    orig_dm = _DEVMODEW()
    orig_dm.dmSize = ctypes.sizeof(_DEVMODEW)
    if not ctypes.windll.user32.EnumDisplaySettingsW(dev_name, ENUM_CURRENT_SETTINGS, ctypes.byref(orig_dm)):
        return None

    want_high_hz = target_fps > 60
    cur_hz = int(orig_dm.dmDisplayFrequency) if orig_dm.dmDisplayFrequency else 60
    cur_ratio = orig_dm.dmPelsWidth / float(max(1, orig_dm.dmPelsHeight))
    tab_ratio = tablet_w / float(max(1, tablet_h))
    ratio_ok = abs(cur_ratio - tab_ratio) <= 0.03 and orig_dm.dmPelsWidth <= 1366
    if ratio_ok and (not want_high_hz or cur_hz >= target_fps - 2):
        return None

    best_dm = None
    best_score = 1e9
    cur_diff = abs(cur_ratio - tab_ratio)
    mode_idx = 0
    dm = _DEVMODEW()
    dm.dmSize = ctypes.sizeof(_DEVMODEW)
    pref_w = max(tablet_w, 800)
    pref_h = max(tablet_h, 480)
    while ctypes.windll.user32.EnumDisplaySettingsW(dev_name, mode_idx, ctypes.byref(dm)):
        mode_idx += 1
        if dm.dmBitsPerPel < 24 or dm.dmPelsWidth < 800 or dm.dmPelsHeight < 480:
            continue
        ratio = dm.dmPelsWidth / float(dm.dmPelsHeight)
        diff = abs(ratio - tab_ratio)
        if diff > 0.18:
            continue
        if diff > cur_diff + 0.01 and not (dm.dmPelsWidth == tablet_w and dm.dmPelsHeight == tablet_h):
            continue
        size_penalty = abs(int(dm.dmPelsWidth) - pref_w) + abs(int(dm.dmPelsHeight) - pref_h)
        mode_hz = int(dm.dmDisplayFrequency) if dm.dmDisplayFrequency else 60
        if want_high_hz:
            # Prefer refresh rates meeting or closest below target_fps without bloating resolution
            hz_penalty = abs(mode_hz - target_fps) * 18.0 if mode_hz >= target_fps else (target_fps - mode_hz) * 45.0
        else:
            hz_penalty = 0.0 if mode_hz >= 59 else (60 - mode_hz) * 15.0
        score = diff * 10000.0 + size_penalty * 0.25 + hz_penalty
        if score < best_score:
            best_score = score
            best_dm = _DEVMODEW()
            ctypes.memmove(ctypes.byref(best_dm), ctypes.byref(dm), ctypes.sizeof(_DEVMODEW))

    if best_dm is None:
        return None
    best_hz = int(best_dm.dmDisplayFrequency) if best_dm.dmDisplayFrequency else cur_hz
    same_res = (best_dm.dmPelsWidth == orig_dm.dmPelsWidth and best_dm.dmPelsHeight == orig_dm.dmPelsHeight)
    same_hz = (best_hz == cur_hz)
    if same_res and (not want_high_hz or same_hz or best_hz <= cur_hz):
        return None

    DM_PELSWIDTH = 0x00080000
    DM_PELSHEIGHT = 0x00100000
    DM_DISPLAYFREQUENCY = 0x00400000
    best_dm.dmFields |= (DM_PELSWIDTH | DM_PELSHEIGHT)
    if want_high_hz and best_dm.dmDisplayFrequency >= 60:
        best_dm.dmFields |= DM_DISPLAYFREQUENCY
    res = ctypes.windll.user32.ChangeDisplaySettingsExW(dev_name, ctypes.byref(best_dm), None, 0, None)
    if res == 0:
        hz_txt = f" @ {best_hz}Hz" if best_hz > 0 else ""
        print(f"\n-> Monitor secundario ajustado en Windows a {best_dm.dmPelsWidth}x{best_dm.dmPelsHeight}{hz_txt} (para tablet {tablet_w}x{tablet_h}).")
        return (dev_name, orig_dm)
    return None


def restore_windows_monitor_resolution(saved):
    if sys.platform != "win32" or not saved:
        return
    dev_name, orig_dm = saved
    try:
        ctypes.windll.user32.ChangeDisplaySettingsExW(dev_name, ctypes.byref(orig_dm), None, 0, None)
        print(f"\n-> Resolucion original de {dev_name} restaurada ({orig_dm.dmPelsWidth}x{orig_dm.dmPelsHeight}).")
    except Exception:
        pass


# --- Protocol & Helpers ---

def pack_packet(pkt_type: int, flags: int = 0, payload: bytes = b"") -> bytes:
    ts_lo16 = int(time.time() * 1000) & 0xFFFF
    header = struct.pack(">4sBBHI", MAGIC, pkt_type, flags, ts_lo16, len(payload))
    return header + payload


def pack_config(codec_id: int, width: int, height: int, fps: int, flush_decoder: bool = False) -> bytes:
    payload = struct.pack(">BHHBH", codec_id, width, height, fps, 0)
    flags = FLAG_FLUSH_DECODER if flush_decoder else 0
    return pack_packet(TYPE_CONFIG, flags, payload)


def pack_audio_config(sample_rate: int, channels: int, bits: int = 16) -> bytes:
    payload = struct.pack(">IBB", sample_rate, channels, bits)
    return pack_packet(TYPE_AUDIO_CONFIG, 0, payload)


def compute_target_size(src_w: int, src_h: int, max_w: int, max_h: int) -> tuple:
    if max_w <= 0 or max_h <= 0 or (src_w <= max_w and src_h <= max_h):
        return (src_w - (src_w % 2), src_h - (src_h % 2))
    scale = min(max_w / float(src_w), max_h / float(src_h))
    w = max(2, int(src_w * scale) & ~1)
    h = max(2, int(src_h * scale) & ~1)
    return (w, h)


def parse_resolution(res_str: str) -> tuple:
    val = (res_str or "").strip().lower()
    if val in ("native", "nativa", "full"):
        return (0, 0)
    if val in ("auto", "tablet", ""):
        return (-1, -1)
    parts = val.split("x")
    if len(parts) != 2:
        print(f"[Aviso] Resolucion '{res_str}' invalida; usando 'auto'.")
        return (-1, -1)
    try:
        w = int(parts[0].strip())
        h = int(parts[1].strip())
        if w <= 0 or h <= 0:
            raise ValueError("dimensiones <= 0")
        return (w, h)
    except ValueError:
        print(f"[Aviso] Resolucion '{res_str}' invalida; usando 'auto'.")
        return (-1, -1)


_WIN_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _safe_stdout_flush():
    if sys.stdout is not None:
        try:
            sys.stdout.flush()
        except Exception:
            pass


def detect_monitors_summary() -> list:
    """Returns a quick list of active OS monitors for UI previews without opening a stream."""
    try:
        import mss
        sct = create_mss(mss)
        try:
            raw = sct.monitors[1:] if len(sct.monitors) > 1 else sct.monitors
            out = []
            for idx, m in enumerate(raw, start=1):
                role = "Principal" if (m["left"] == 0 and m["top"] == 0) else "Secundario"
                out.append({
                    "index": idx,
                    "width": int(m["width"]),
                    "height": int(m["height"]),
                    "left": int(m["left"]),
                    "top": int(m["top"]),
                    "role": role,
                })
            return out
        finally:
            try:
                sct.close()
            except Exception:
                pass
    except Exception:
        return []


def normalize_usb_port(raw) -> str:
    """Normalizes a physical USB port token (`1-3.2`, `usb:1-3.2`, `336592896X`) to canonical `usb:<path>`."""
    s = str(raw or "").strip()
    if not s:
        return ""
    if s.lower().startswith("usb:"):
        rest = s[4:].strip()
        return f"usb:{rest}" if rest else ""
    return f"usb:{s}"


class MonitorState:
    """Tracks active monitor selection, tablet dimensions, codec/FPS toggles, latency, buffer flush, isolated device serial/USB port, and optional GUI telemetry bridge."""
    def __init__(
        self,
        initial_idx: int,
        local_audio_enabled: bool = True,
        local_win_volume_enabled: bool = True,
        initial_fps: int = 60,
        telemetry_callback=None,
        initial_quality=None,
        target_serial=None,
        target_usb_port=None,
    ):
        self.lock = threading.Lock()
        self.requested_idx = initial_idx
        self.rescan_requested = False
        self.codec_toggle_requested = False
        self.decoder_reset_requested = False
        self.target_fps = max(1, min(240, int(initial_fps)))
        self.fps_change_requested = False
        self.quality_override = None if initial_quality is None else max(10, min(95, int(initial_quality)))
        self.target_serial = (target_serial or "").strip() or None
        self.target_usb_port = normalize_usb_port(target_usb_port) or None
        self.tablet_w = 1280
        self.tablet_h = 800
        self.tablet_info_updated = False
        self.local_audio_enabled = local_audio_enabled
        self.remote_audio_enabled = True
        self.local_win_volume_enabled = local_win_volume_enabled
        self.remote_win_volume_enabled = True
        self.remote_mic_enabled = False
        self.audio_out_status = "Inicializando..." if local_audio_enabled else "Desactivado (--no-audio)"
        self.mic_in_status = "En espera (activa 'Micrófono' en tablet)"
        self.rtt_ms = None
        self.raw_rtt_ms = None
        self.last_pong_mono = 0.0
        self.stop_requested = False
        self.telemetry_callback = telemetry_callback

    def emit_telemetry(self, event_type: str, **data):
        cb = self.telemetry_callback
        if cb is not None:
            try:
                cb(event_type, data)
            except Exception:
                pass

    def _emit_audio_snapshot(self):
        with self.lock:
            payload = {
                "audio_on": self.local_audio_enabled and self.remote_audio_enabled,
                "local_audio": self.local_audio_enabled,
                "remote_audio": self.remote_audio_enabled,
                "win_vol_sync": self.local_win_volume_enabled and self.remote_win_volume_enabled,
                "local_win_vol": self.local_win_volume_enabled,
                "mic_on": self.remote_mic_enabled,
                "audio_status": self.audio_out_status,
                "mic_status": self.mic_in_status,
            }
        self.emit_telemetry("audio", **payload)

    def get_index(self) -> int:
        with self.lock:
            return self.requested_idx

    def set_index(self, idx: int):
        with self.lock:
            self.requested_idx = idx
        self.emit_telemetry("monitor_selected", index=idx)

    def get_target_serial(self):
        with self.lock:
            return self.target_serial

    def set_target_serial(self, serial):
        clean = (serial or "").strip() or None
        with self.lock:
            self.target_serial = clean

    def get_target_usb_port(self):
        with self.lock:
            return self.target_usb_port

    def set_target_usb_port(self, usb_port):
        clean = normalize_usb_port(usb_port) or None
        with self.lock:
            self.target_usb_port = clean

    def request_rescan(self):
        with self.lock:
            self.rescan_requested = True

    def consume_rescan(self) -> bool:
        with self.lock:
            flag = self.rescan_requested
            self.rescan_requested = False
            return flag

    def request_codec_toggle(self):
        with self.lock:
            self.codec_toggle_requested = True

    def consume_codec_toggle(self) -> bool:
        with self.lock:
            flag = self.codec_toggle_requested
            self.codec_toggle_requested = False
            return flag

    def request_decoder_reset(self):
        with self.lock:
            self.decoder_reset_requested = True

    def consume_decoder_reset(self) -> bool:
        with self.lock:
            flag = self.decoder_reset_requested
            self.decoder_reset_requested = False
            return flag

    def record_rtt_ms(self, rtt_ms: float):
        sample = max(0.1, float(rtt_ms))
        with self.lock:
            if self.rtt_ms is None:
                self.rtt_ms = sample
            else:
                self.rtt_ms = (self.rtt_ms * 0.65) + (sample * 0.35)
            self.raw_rtt_ms = sample
            self.last_pong_mono = time.monotonic()
            smoothed = self.rtt_ms
        self.emit_telemetry("latency", latency_ms=smoothed, raw_latency_ms=sample)

    def get_latency_ms(self):
        with self.lock:
            if self.rtt_ms is None or self.last_pong_mono <= 0.0:
                return None
            if (time.monotonic() - self.last_pong_mono) > 4.0:
                return None
            return self.rtt_ms

    def get_target_fps(self) -> int:
        with self.lock:
            return self.target_fps

    def set_target_fps(self, fps: int) -> bool:
        clamped = max(15, min(240, int(fps)))
        changed = False
        with self.lock:
            if clamped != self.target_fps:
                self.target_fps = clamped
                self.fps_change_requested = True
                changed = True
        if changed:
            self.emit_telemetry("target_fps", target_fps=clamped)
        return changed

    def cycle_target_fps(self) -> int:
        with self.lock:
            nxt = 90 if self.target_fps < 85 else (120 if self.target_fps < 115 else 60)
            self.target_fps = nxt
            self.fps_change_requested = True
        self.emit_telemetry("target_fps", target_fps=nxt)
        return nxt

    def get_quality_override(self):
        with self.lock:
            return self.quality_override

    def set_quality_override(self, quality) -> bool:
        val = None if quality is None else max(10, min(95, int(quality)))
        changed = False
        with self.lock:
            if val != self.quality_override:
                self.quality_override = val
                self.fps_change_requested = True
                changed = True
        if changed:
            self.emit_telemetry("quality", quality=val)
        return changed

    def consume_fps_change(self) -> bool:
        with self.lock:
            flag = self.fps_change_requested
            self.fps_change_requested = False
            return flag

    def toggle_local_audio(self) -> bool:
        with self.lock:
            self.local_audio_enabled = not self.local_audio_enabled
            val = self.local_audio_enabled
        self._emit_audio_snapshot()
        return val

    def toggle_local_win_volume(self) -> bool:
        with self.lock:
            self.local_win_volume_enabled = not self.local_win_volume_enabled
            val = self.local_win_volume_enabled
        self._emit_audio_snapshot()
        return val

    def is_audio_out_active(self) -> bool:
        with self.lock:
            return self.local_audio_enabled and self.remote_audio_enabled

    def is_win_volume_sync_active(self) -> bool:
        with self.lock:
            return self.local_win_volume_enabled and self.remote_win_volume_enabled

    def set_remote_audio_ctrl(self, speaker_on: bool, mic_on: bool, win_vol_sync=None):
        with self.lock:
            self.remote_audio_enabled = speaker_on
            self.remote_mic_enabled = mic_on
            if win_vol_sync is not None:
                self.remote_win_volume_enabled = bool(win_vol_sync)
        self._emit_audio_snapshot()

    def set_audio_status(self, text: str):
        with self.lock:
            self.audio_out_status = text
        self._emit_audio_snapshot()

    def set_mic_status(self, text: str):
        with self.lock:
            self.mic_in_status = text
        self._emit_audio_snapshot()

    def get_audio_summary(self) -> tuple:
        with self.lock:
            return (self.audio_out_status, self.mic_in_status)

    def update_tablet_size(self, w: int, h: int):
        with self.lock:
            if w > 0 and h > 0 and (w != self.tablet_w or h != self.tablet_h):
                self.tablet_w = w
                self.tablet_h = h
                self.tablet_info_updated = True

    def consume_tablet_size(self) -> tuple:
        with self.lock:
            updated = self.tablet_info_updated
            self.tablet_info_updated = False
            return (self.tablet_w, self.tablet_h, updated)


def print_monitors_banner(monitors: list, active_idx: int, tablet_w: int, tablet_h: int, state: MonitorState):
    audio_out_status, mic_in_status = state.get_audio_summary()
    win_vol_txt = "Sync" if state.is_win_volume_sync_active() else "Fijo 100%"
    mon_summary = []
    print("\n" + "=" * 72)
    print(f"  USB DISPLAY HOST | Tablet detectada: {tablet_w}x{tablet_h}")
    print("=" * 72)
    for idx, m in enumerate(monitors, start=1):
        role = "Principal" if (m["left"] == 0 and m["top"] == 0) else "Secundario extendido"
        tag = "  <-- ACTIVO" if idx == active_idx else ""
        print(f"  [{idx}] Monitor {idx}: {m['width']}x{m['height']} en ({m['left']}, {m['top']}) [{role}]{tag}")
        mon_summary.append({
            "index": idx,
            "width": int(m["width"]),
            "height": int(m["height"]),
            "left": int(m["left"]),
            "top": int(m["top"]),
            "role": "Principal" if (m["left"] == 0 and m["top"] == 0) else "Secundario",
        })
    print("-" * 72)
    print(f"  Audio PC -> Tablet : {audio_out_status} | Vol.Win: {win_vol_txt}")
    print(f"  Mic Tablet -> PC   : {mic_in_status}")
    print(f"  Objetivo FPS       : {state.get_target_fps()} FPS" + (" (Experimental alta tasa)" if state.get_target_fps() > 60 else ""))
    if len(monitors) == 1:
        print("\n  [AVISO] Windows solo detecta 1 monitor activo (usando Monitor 1).")
        print("  Pulsa Win + P -> 'Extender' y luego pulsa [R] aqui para activar Monitor 2.")
    else:
        print(f"\n  Transmitiendo Monitor {active_idx} con puntero visible.")
        print(f"  Teclas: [1..{len(monitors)}] monitor | [F] fps | [C] codec | [B] reiniciar bufer | [A] audio | [W] vol.Windows | [R] reescanear | [Q] salir.")
    state.emit_telemetry(
        "monitors",
        monitors=mon_summary,
        active=active_idx,
        tablet_w=tablet_w,
        tablet_h=tablet_h,
    )


def start_live_key_listener(state: MonitorState):
    def handle_key(ch: str) -> bool:
        if ch == "q":
            state.stop_requested = True
            return True
        if ch.isdigit():
            num = int(ch)
            if num >= 1:
                state.set_index(num)
        elif ch == "r":
            state.set_index(2)
            state.request_rescan()
        elif ch == "f":
            nxt = state.cycle_target_fps()
            print(f"\n-> Cambiando objetivo a {nxt} FPS...")
        elif ch == "c":
            state.request_codec_toggle()
            print("\n-> Cambiando codec de video (MJPEG <-> H.264)...")
        elif ch == "b":
            state.request_decoder_reset()
            print("\n-> Reiniciando bufer del decodificador...")
        elif ch == "a":
            on = state.toggle_local_audio()
            print(f"\n-> Audio PC -> Tablet: {'ACTIVO' if on else 'SILENCIADO'}")
        elif ch == "w":
            on = state.toggle_local_win_volume()
            print(f"\n-> Volumen nativo Windows: {'SINCRONIZADO' if on else 'FIJO (100%)'}")
        return False

    def loop():
        while not state.stop_requested:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    if msvcrt.kbhit():
                        raw_ch = msvcrt.getwch()
                        if raw_ch in ("\x00", "\xe0"):
                            if msvcrt.kbhit():
                                msvcrt.getwch()
                            continue
                        if handle_key(raw_ch.strip().lower()):
                            break
                    time.sleep(0.08)
                else:
                    import select
                    r, _, _ = select.select([sys.stdin], [], [], 0.25)
                    if r:
                        line = sys.stdin.readline().strip().lower()
                        if handle_key(line):
                            break
            except Exception:
                time.sleep(0.2)

    threading.Thread(target=loop, daemon=True).start()


class TouchInjector:
    def __init__(self, monitor_rect: dict):
        self.lock = threading.Lock()
        self.rect = dict(monitor_rect)
        self.mouse = None
        self.button = None
        self._last_pos = None
        self._use_win_cursor_pos = (sys.platform == "win32")
        try:
            from pynput.mouse import Button, Controller
            self.mouse = Controller()
            self.button = Button
        except Exception:
            pass

    def update_rect(self, monitor_rect: dict):
        with self.lock:
            self.rect = dict(monitor_rect)

    def _move_cursor(self, x: int, y: int, force: bool = False):
        if not force and self._last_pos == (x, y):
            return
        self._last_pos = (x, y)
        if self._use_win_cursor_pos:
            try:
                if ctypes.windll.user32.SetCursorPos(int(x), int(y)):
                    return
            except Exception:
                pass
        if self.mouse is not None:
            self.mouse.position = (x, y)

    def handle_touch(self, payload: bytes):
        if (not self.mouse and not self._use_win_cursor_pos) or len(payload) < 8:
            return
        try:
            action, _pid, x_u16, y_u16, extra = struct.unpack(">BBHHh", payload[:8])
            with self.lock:
                rect = self.rect
            max_x_off = max(0, rect["width"] - 1)
            max_y_off = max(0, rect["height"] - 1)
            x = int(round(rect["left"] + (x_u16 / 65535.0) * max_x_off))
            y = int(round(rect["top"] + (y_u16 / 65535.0) * max_y_off))
            self._move_cursor(x, y, force=(action != TOUCH_MOVE))
            if self.mouse is None or self.button is None:
                return
            if action == TOUCH_DOWN:
                self.mouse.press(self.button.left)
            elif action == TOUCH_UP:
                self.mouse.release(self.button.left)
            elif action == TOUCH_RIGHT_CLICK:
                self.mouse.click(self.button.right, 1)
            elif action == TOUCH_SCROLL and extra != 0:
                self.mouse.scroll(0, -1 if extra > 0 else 1)
        except Exception:
            pass


class TcpTransport:
    def __init__(self, host: str, port: int, send_timeout: float = 6.0):
        self.sock = socket.create_connection((host, port), timeout=5)
        # Keep bounded recv timeout so idle periods don't kill recv_loop and shutdown stays responsive
        self.sock.settimeout(2.0)
        self.send_timeout = max(2.0, float(send_timeout))
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024 * 1024)
        except Exception:
            pass
        self.lock = threading.Lock()

    def send(self, data: bytes):
        view = memoryview(data)
        total = len(view)
        sent = 0
        with self.lock:
            last_progress = time.monotonic()
            while sent < total:
                try:
                    n = self.sock.send(view[sent:])
                    if n <= 0:
                        raise EOFError("Socket cerrado durante envio")
                    sent += n
                    last_progress = time.monotonic()
                except socket.timeout:
                    # Survive brief ESP32/PnP USB driver stalls up to send_timeout without killing stream
                    if (time.monotonic() - last_progress) >= self.send_timeout:
                        raise
                except BlockingIOError:
                    if (time.monotonic() - last_progress) >= self.send_timeout:
                        raise
                    time.sleep(0.01)

    def recv_exact(self, n: int, stop_event: threading.Event = None) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            if stop_event is not None and stop_event.is_set():
                raise EOFError("Sesion detenida")
            try:
                chunk = self.sock.recv(n - len(buf))
            except socket.timeout:
                continue
            if not chunk:
                raise EOFError("Socket cerrado")
            buf.extend(chunk)
        return bytes(buf)

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class UdpTransport:
    def __init__(self, host: str, port: int):
        self.addr = (host, port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.lock = threading.Lock()

    def send(self, data: bytes):
        if len(data) <= 65000:
            with self.lock:
                self.sock.sendto(data, self.addr)

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


# Strict USB safety filters so AOA probing never touches ESP32, UART bridges, or non-Android peripherals
AOA_DENY_VIDS = {
    0x303A: "Espressif ESP32",
    0x10C4: "Silicon Labs CP210x",
    0x1A86: "WCH CH340/CH9102",
    0x0403: "FTDI USB-UART",
    0x067B: "Prolific PL2303",
    0x2341: "Arduino",
    0x2A03: "Arduino",
    0x0483: "STMicroelectronics STM32",
    0x16C0: "Teensy / V-USB",
    0x2E8A: "Raspberry Pi Pico",
    0x1915: "Nordic Semiconductor",
    0x0D28: "ARM CMSIS-DAP",
}

AOA_DENY_CLASSES = (0x01, 0x02, 0x03, 0x08, 0x09, 0x0A, 0x0E)

AOA_ALLOW_ANDROID_VIDS = {
    0x18D1,  # Google
    0x04E8,  # Samsung
    0x22B8,  # Motorola
    0x0BB4,  # HTC
    0x0FCE,  # Sony
    0x1004,  # LG
    0x12D1,  # Huawei
    0x2717,  # Xiaomi
    0x2A70,  # OnePlus
    0x22D9,  # Oppo / Realme
    0x2D95,  # Vivo
    0x0B05,  # Asus
    0x17EF,  # Lenovo
    0x0502,  # Acer
    0x19D2,  # ZTE
    0x0421,  # Nokia / HMD
    0x1949,  # Amazon
    0x0E8D,  # MediaTek
    0x1782,  # Spreadtrum / Unisoc
    0x1F3A,  # Allwinner
    0x2207,  # Rockchip
    0x0955,  # Nvidia
    0x2FB0,  # Nothing
    0x05C6,  # Qualcomm
}


def is_safe_aoa_probe_candidate(
    vid: int,
    pid: int,
    dev_class: int = 0,
    iface_classes=(),
    serial: str = None,
    target_serial: str = None,
) -> tuple:
    """
    Pure safety predicate deciding whether a USB device may receive AOA control transfers.
    Returns (allowed: bool, reason: str). Never allows probing ESP32 / UART / HID / Hub devices.
    """
    vid = int(vid or 0)
    pid = int(pid or 0)
    dev_class = int(dev_class or 0)
    if vid == AoaTransport.ACCESSORY_VID and pid in AoaTransport.ACCESSORY_PIDS:
        if target_serial and (serial or "").strip() != target_serial.strip():
            return False, f"Accesorio AOA con otro serial ({serial or 'desconocido'})"
        return True, "already_aoa"

    if vid in AOA_DENY_VIDS:
        return False, f"Bloqueado VID 0x{vid:04X} ({AOA_DENY_VIDS[vid]})"

    if dev_class in AOA_DENY_CLASSES:
        return False, f"Bloqueada clase USB 0x{dev_class:02X}"

    clean_ifaces = [int(c) for c in (iface_classes or ()) if c is not None]
    if clean_ifaces and all(c in AOA_DENY_CLASSES for c in clean_ifaces):
        return False, "Todas las interfaces USB son periféricos no-Android"

    if target_serial:
        if not serial or serial.strip() != target_serial.strip():
            return False, "Serial USB no coincide con el equipo fijado"
        return True, "pinned_serial_match"

    if vid in AOA_ALLOW_ANDROID_VIDS:
        return True, "android_vid_allowlist"

    return False, f"VID 0x{vid:04X} fuera de la lista segura Android"


def format_usb_port_path(bus, port_numbers) -> str:
    """Formats a physical USB topology path as `usb:<bus>-<p1>.<p2>` (matching ADB conventions)."""
    try:
        if bus is None or not port_numbers:
            return ""
        ports = ".".join(str(int(p)) for p in port_numbers if p is not None)
        if not ports:
            return ""
        return f"usb:{int(bus)}-{ports}"
    except Exception:
        return ""


def get_usb_port_path(dev) -> str:
    return format_usb_port_path(getattr(dev, "bus", None), getattr(dev, "port_numbers", None))


def is_usb_timeout_error(exc: Exception, usb_timeout_cls=None) -> bool:
    if usb_timeout_cls is not None and isinstance(exc, usb_timeout_cls):
        return True
    errno_val = getattr(exc, "errno", None)
    msg = str(exc).lower()
    return errno_val in (110, 60) or "timed out" in msg or "timeout" in msg


class AoaTransport:
    ACCESSORY_VID = 0x18D1
    ACCESSORY_PIDS = (0x2D00, 0x2D01, 0x2D04, 0x2D05)

    def __init__(
        self,
        target_serial: str = None,
        blocked_log_callback=None,
        target_usb_port: str = None,
        send_timeout: float = 6.0,
    ):
        import usb.core
        import usb.util
        self.usb_core = usb.core
        self.usb_util = usb.util
        self.target_serial = (target_serial or "").strip() or None
        self.target_usb_port = normalize_usb_port(target_usb_port) or None
        self.send_timeout = max(2.0, float(send_timeout))
        self._blocked_log_callback = blocked_log_callback
        dev = self._find_or_switch_device()
        self.dev = dev
        self.usb_port_path = get_usb_port_path(dev)
        if sys.platform != "win32":
            try:
                if dev.is_kernel_driver_active(0):
                    dev.detach_kernel_driver(0)
            except Exception:
                pass
        cfg = dev.get_active_configuration()
        intf = cfg[(0, 0)]
        self.ep_out = usb.util.find_descriptor(
            intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT
        )
        self.ep_in = usb.util.find_descriptor(
            intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN
        )
        if self.ep_out is None or self.ep_in is None:
            self.close()
            raise RuntimeError("Endpoints USB AOA no encontrados en el dispositivo")
        self.lock = threading.Lock()

    def _safe_read_serial(self, dev):
        try:
            idx = getattr(dev, "iSerialNumber", 0)
            if not idx:
                return None
            serial = self.usb_util.get_string(dev, idx)
            return serial.strip() if serial else None
        except Exception:
            return None

    def _extract_iface_classes(self, dev) -> list:
        classes = []
        try:
            cfg = dev.get_active_configuration()
            for intf in cfg:
                classes.append(getattr(intf, "bInterfaceClass", None))
        except Exception:
            pass
        return classes

    def _matches_target_serial(self, dev) -> bool:
        if not self.target_serial:
            return True
        serial = self._safe_read_serial(dev)
        return bool(serial and serial == self.target_serial)

    def _matches_target_port(self, dev) -> bool:
        if not self.target_usb_port:
            return True
        port_path = get_usb_port_path(dev)
        return bool(port_path and port_path == self.target_usb_port)

    def _log_blocked(self, vid: int, pid: int, reason: str):
        msg = f"[AOA Seguro] Ignorado dispositivo USB 0x{vid:04X}:0x{pid:04X} ({reason})"
        if self._blocked_log_callback is not None:
            try:
                self._blocked_log_callback(msg)
            except Exception:
                pass
        else:
            print(msg)

    def _find_existing_aoa(self):
        # 1a. Strict fast path: match locked physical USB port first (never disturbs other ports)
        if self.target_usb_port:
            for pid in self.ACCESSORY_PIDS:
                devs = list(self.usb_core.find(find_all=True, idVendor=self.ACCESSORY_VID, idProduct=pid))
                for d in devs:
                    if self._matches_target_port(d) and self._matches_target_serial(d):
                        return d
        # 1b. Serial fast path (if port changed physically or no port was locked yet)
        for pid in self.ACCESSORY_PIDS:
            devs = list(self.usb_core.find(find_all=True, idVendor=self.ACCESSORY_VID, idProduct=pid))
            for d in devs:
                if self._matches_target_serial(d):
                    return d
        return None

    def _collect_safe_candidates(self, restrict_to_port: bool) -> list:
        candidates = []
        for d in self.usb_core.find(find_all=True):
            vid = getattr(d, "idVendor", 0) or 0
            pid = getattr(d, "idProduct", 0) or 0
            dev_class = getattr(d, "bDeviceClass", 0) or 0
            if dev_class == 9:
                continue
            # Filter VID/class BEFORE reading descriptors from USB-UART / ESP32 chips
            if vid in AOA_DENY_VIDS or dev_class in AOA_DENY_CLASSES:
                self._log_blocked(vid, pid, AOA_DENY_VIDS.get(vid, f"clase USB 0x{dev_class:02X}"))
                continue
            # When locked to a physical USB port, skip unrelated devices without calling get_active_configuration()
            if restrict_to_port and self.target_usb_port and not self._matches_target_port(d):
                continue
            iface_classes = self._extract_iface_classes(d)
            serial = self._safe_read_serial(d) if self.target_serial else None
            allowed, reason = is_safe_aoa_probe_candidate(
                vid=vid,
                pid=pid,
                dev_class=dev_class,
                iface_classes=iface_classes,
                serial=serial,
                target_serial=self.target_serial,
            )
            if not allowed:
                if vid in AOA_DENY_VIDS or reason.startswith("Todas las interfaces"):
                    self._log_blocked(vid, pid, reason)
                continue
            candidates.append(d)
        return candidates

    def _find_or_switch_device(self):
        existing = self._find_existing_aoa()
        if existing is not None:
            return existing

        # 2. Safe probe: NEVER touch ESP32, UART, HID, audio, hubs, or unrelated ports when locked
        candidates = self._collect_safe_candidates(restrict_to_port=bool(self.target_usb_port))
        if not candidates and self.target_usb_port and self.target_serial:
            # Cable may have been moved to another USB port; still strictly restricted to target_serial
            candidates = self._collect_safe_candidates(restrict_to_port=False)

        for d in candidates:
            try:
                ver = d.ctrl_transfer(0xC0, 51, 0, 0, 2)
                if len(ver) >= 2 and struct.unpack("<H", ver[:2])[0] >= 1:
                    self._send_aoa_string(d, 0, "USBDisplay")
                    self._send_aoa_string(d, 1, "SecondaryMonitor")
                    self._send_aoa_string(d, 2, "USB Secondary Display")
                    self._send_aoa_string(d, 3, "1.1")
                    d.ctrl_transfer(0x40, 53, 0, 0, None)
                    break
            except Exception:
                continue

        for _ in range(20):
            time.sleep(0.25)
            existing = self._find_existing_aoa()
            if existing is not None:
                return existing
        if self.target_serial:
            raise RuntimeError(f"No se encontro el dispositivo ({self.target_serial}) en modo USB AOA")
        raise RuntimeError("No se encontro tablet en modo USB AOA")

    @staticmethod
    def _send_aoa_string(dev, index: int, text: str):
        dev.ctrl_transfer(0x40, 52, 0, index, text.encode("utf-8") + b"\x00")

    def send(self, data: bytes):
        usb_timeout_cls = getattr(self.usb_core, "USBTimeoutError", None)
        view = memoryview(data)
        total = len(view)
        sent = 0
        with self.lock:
            last_progress = time.monotonic()
            while sent < total:
                try:
                    written = self.ep_out.write(view[sent:], timeout=2000)
                    if written is None:
                        sent = total
                    elif written > 0:
                        sent += int(written)
                        last_progress = time.monotonic()
                    else:
                        if (time.monotonic() - last_progress) >= self.send_timeout:
                            raise TimeoutError("Tiempo de escritura USB AOA agotado")
                        time.sleep(0.01)
                except Exception as exc:
                    if is_usb_timeout_error(exc, usb_timeout_cls) and (time.monotonic() - last_progress) < self.send_timeout:
                        continue
                    raise

    def recv_exact(self, n: int, stop_event: threading.Event = None) -> bytes:
        buf = bytearray()
        usb_timeout_cls = getattr(self.usb_core, "USBTimeoutError", None)
        while len(buf) < n:
            if stop_event is not None and stop_event.is_set():
                raise EOFError("Sesion AOA detenida")
            try:
                data = bytes(self.ep_in.read(64, timeout=1000))
                if data:
                    buf.extend(data)
            except Exception as exc:
                if is_usb_timeout_error(exc, usb_timeout_cls):
                    continue
                raise
        return bytes(buf)

    def close(self):
        try:
            self.usb_util.dispose_resources(self.dev)
        except Exception:
            pass


class PrioritizedTransport:
    """
    Decouples USB/socket writes from producers so PC->tablet audio and control packets
    always preempt video frames, and stale MJPEG frames are dropped under USB congestion.
    """

    def __init__(self, inner, stop_event: threading.Event = None):
        self.inner = inner
        self.stop_event = stop_event
        self.cond = threading.Condition()
        self.ctrl_q = deque()
        self.audio_q = deque(maxlen=48)
        self.mjpeg_slot = None
        self.h264_q = deque()
        self.h264_drop_until_keyframe = False
        self.dropped_video = 0
        self.closed = False
        self.broken_err = None
        if hasattr(inner, "recv_exact"):
            self.recv_exact = inner.recv_exact
        self.writer_thread = threading.Thread(target=self._write_loop, daemon=True)
        self.writer_thread.start()

    def is_broken(self) -> bool:
        return self.broken_err is not None

    def raise_if_broken(self):
        if self.broken_err is not None:
            raise self.broken_err

    def consume_dropped_video(self) -> int:
        with self.cond:
            d = self.dropped_video
            self.dropped_video = 0
            return d

    def flush_video_buffers(self) -> int:
        """Discards pending queued video frames immediately while preserving control/codec config packets."""
        with self.cond:
            flushed = 0
            if self.mjpeg_slot is not None:
                self.mjpeg_slot = None
                flushed += 1
            if self.h264_q:
                kept = deque(item for item in self.h264_q if item[0])
                flushed += len(self.h264_q) - len(kept)
                self.h264_q = kept
            self.h264_drop_until_keyframe = False
            self.cond.notify_all()
            return flushed

    def send(self, data: bytes):
        self.send_control(data)

    def send_control(self, data: bytes):
        with self.cond:
            if self.broken_err is not None:
                raise self.broken_err
            if self.closed:
                return
            self.ctrl_q.append(data)
            self.cond.notify()

    def send_audio(self, data: bytes):
        with self.cond:
            if self.broken_err is not None:
                raise self.broken_err
            if self.closed:
                return
            self.audio_q.append(data)
            self.cond.notify()

    def send_mjpeg(self, data: bytes):
        with self.cond:
            if self.broken_err is not None:
                raise self.broken_err
            if self.closed:
                return
            if self.mjpeg_slot is not None:
                self.dropped_video += 1
            self.mjpeg_slot = data
            self.cond.notify()

    def send_h264(self, data: bytes, is_config: bool = False, is_keyframe: bool = False):
        with self.cond:
            if self.broken_err is not None:
                raise self.broken_err
            if self.closed:
                return
            if is_config:
                self.h264_q.append((True, data))
                self.cond.notify()
                return
            if is_keyframe:
                # Fresh IDR resets delta-drop state and flushes older queued frames safely
                dropped = len(self.h264_q)
                if dropped > 0:
                    kept = deque(item for item in self.h264_q if item[0])
                    self.dropped_video += (dropped - len(kept))
                    self.h264_q = kept
                self.h264_drop_until_keyframe = False
                self.h264_q.append((False, data))
                self.cond.notify()
                return
            if self.h264_drop_until_keyframe or len(self.h264_q) >= 60:
                self.h264_drop_until_keyframe = True
                self.dropped_video += 1
                return
            self.h264_q.append((False, data))
            self.cond.notify()

    def _next_packet_locked(self):
        if self.ctrl_q:
            return self.ctrl_q.popleft()
        if self.audio_q:
            return self.audio_q.popleft()
        if self.mjpeg_slot is not None:
            pkt = self.mjpeg_slot
            self.mjpeg_slot = None
            return pkt
        if self.h264_q:
            return self.h264_q.popleft()[1]
        return None

    def _write_loop(self):
        while True:
            with self.cond:
                pkt = self._next_packet_locked()
                while pkt is None and not self.closed:
                    self.cond.wait(timeout=0.2)
                    pkt = self._next_packet_locked()
                if pkt is None and self.closed:
                    break
            try:
                self.inner.send(pkt)
            except Exception as exc:
                with self.cond:
                    if self.broken_err is None:
                        self.broken_err = exc
                    self.closed = True
                    self.ctrl_q.clear()
                    self.audio_q.clear()
                    self.mjpeg_slot = None
                    self.h264_q.clear()
                    self.cond.notify_all()
                if self.stop_event is not None:
                    self.stop_event.set()
                break

    def send_disconnect_best_effort(self, pkt: bytes):
        with self.cond:
            broken = self.broken_err is not None
        if not broken:
            try:
                self.inner.send(pkt)
            except Exception:
                pass

    def close(self):
        with self.cond:
            self.closed = True
            self.ctrl_q.clear()
            self.audio_q.clear()
            self.mjpeg_slot = None
            self.h264_q.clear()
            self.cond.notify_all()
        self.writer_thread.join(timeout=0.8)
        self.inner.close()


# --- Audio Helpers (Windows WASAPI Float32/Int16 + 44100 Hz Resampler) ---

try:
    import numpy as _np
except ImportError:
    _np = None


def _load_pyaudio():
    try:
        import pyaudiowpatch as pa
        return pa, True
    except ImportError:
        try:
            import pyaudio as pa
            return pa, False
        except ImportError:
            return None, False


class WindowsEndpointVolumeReader:
    """
    Lightweight pure-ctypes Windows Core Audio reader (IAudioEndpointVolume).
    Polls master speaker volume & mute at most every 80ms with zero external dependencies
    and negligible (<0.003%) CPU impact. Safe no-op on non-Windows platforms.
    """

    def __init__(self, enabled: bool = True, poll_interval: float = 0.08):
        self.enabled = bool(enabled and sys.platform == "win32")
        self.poll_interval = max(0.02, poll_interval)
        self.available = False
        self._initialized = False
        self._ole32 = None
        self._co_uninit = False
        self._enum_ptr = None
        self._vol_ptr = None
        self._release_fn = None
        self._get_default_fn = None
        self._get_db_fn = None
        self._get_scalar_fn = None
        self._get_mute_fn = None
        self._last_poll = 0.0
        self._last_rebind = 0.0
        self._cached_gain = 1.0
        if self.enabled:
            self._ensure_initialized()

    def _ensure_initialized(self) -> bool:
        if sys.platform != "win32":
            return False
        if not self._initialized:
            self._initialized = True
            self._init_com()
        return self.available

    def _init_com(self):
        try:
            class _GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            self._guid_cls = _GUID
            self._clsid_mm_enum = _GUID(
                0xBCDE0395, 0xE52F, 0x467C,
                (ctypes.c_ubyte * 8)(0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E),
            )
            self._iid_mm_enum = _GUID(
                0xA95664D2, 0x9614, 0x4F35,
                (ctypes.c_ubyte * 8)(0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6),
            )
            self._iid_endpoint_vol = _GUID(
                0x5CDF2C82, 0x841E, 0x4546,
                (ctypes.c_ubyte * 8)(0x97, 0x22, 0x0C, 0xF7, 0x40, 0x78, 0x22, 0x9A),
            )

            ole32 = ctypes.windll.ole32
            ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            ole32.CoInitializeEx.restype = ctypes.c_long
            ole32.CoCreateInstance.argtypes = [
                ctypes.POINTER(_GUID),
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            ]
            ole32.CoCreateInstance.restype = ctypes.c_long
            self._ole32 = ole32

            hr = ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
            if hr in (0, 1):
                self._co_uninit = True
            elif hr != -2147417850:  # RPC_E_CHANGED_MODE (0x80010106)
                return

            enum_ptr = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(
                ctypes.byref(self._clsid_mm_enum),
                None,
                23,  # CLSCTX_ALL
                ctypes.byref(self._iid_mm_enum),
                ctypes.byref(enum_ptr),
            )
            if hr < 0 or not enum_ptr.value:
                return
            self._enum_ptr = enum_ptr

            enum_vtbl = ctypes.cast(
                ctypes.cast(enum_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                ctypes.POINTER(ctypes.c_void_p),
            )
            self._release_fn = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(enum_vtbl[2])
            self._get_default_fn = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(enum_vtbl[4])

            self.available = self._bind_default_endpoint()
        except Exception:
            self.available = False

    def _bind_default_endpoint(self) -> bool:
        if self._enum_ptr is None or self._get_default_fn is None:
            return False
        dev_ptr = ctypes.c_void_p()
        vol_ptr = ctypes.c_void_p()
        try:
            hr = self._get_default_fn(self._enum_ptr, 0, 0, ctypes.byref(dev_ptr))  # eRender, eConsole
            if hr < 0 or not dev_ptr.value:
                return False
            dev_vtbl = ctypes.cast(
                ctypes.cast(dev_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                ctypes.POINTER(ctypes.c_void_p),
            )
            activate_fn = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(self._guid_cls),
                wintypes.DWORD,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(dev_vtbl[3])
            hr = activate_fn(dev_ptr, ctypes.byref(self._iid_endpoint_vol), 23, None, ctypes.byref(vol_ptr))
            if hr < 0 or not vol_ptr.value:
                return False

            vol_vtbl = ctypes.cast(
                ctypes.cast(vol_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                ctypes.POINTER(ctypes.c_void_p),
            )
            self._get_db_fn = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float)
            )(vol_vtbl[8])
            self._get_scalar_fn = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float)
            )(vol_vtbl[9])
            self._get_mute_fn = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL)
            )(vol_vtbl[15])

            if self._vol_ptr is not None and self._vol_ptr.value:
                try:
                    self._release_fn(self._vol_ptr)
                except Exception:
                    pass
            self._vol_ptr = vol_ptr
            vol_ptr = ctypes.c_void_p()
            self._last_rebind = time.perf_counter()
            return True
        except Exception:
            return False
        finally:
            if dev_ptr.value and self._release_fn is not None:
                try:
                    self._release_fn(dev_ptr)
                except Exception:
                    pass
            if vol_ptr.value and self._release_fn is not None:
                try:
                    self._release_fn(vol_ptr)
                except Exception:
                    pass

    @staticmethod
    def scalar_and_db_to_gain(muted: bool, scalar: float, level_db: float = None) -> float:
        if muted or scalar <= 0.001:
            return 0.0
        if scalar >= 0.999:
            return 1.0
        if level_db is not None and -120.0 <= level_db <= 0.0:
            return max(0.0, min(1.0, 10.0 ** (level_db / 20.0)))
        return max(0.0, min(1.0, float(scalar) ** 1.6))

    def get_gain(self) -> float:
        if sys.platform != "win32":
            return 1.0
        if not self._ensure_initialized():
            return 1.0
        now = time.perf_counter()
        if (now - self._last_poll) < self.poll_interval:
            return self._cached_gain
        self._last_poll = now

        if (now - self._last_rebind) >= 3.0 or self._vol_ptr is None:
            self._bind_default_endpoint()

        if self._vol_ptr is None or not self._vol_ptr.value:
            return self._cached_gain

        try:
            muted = wintypes.BOOL(0)
            hr_m = self._get_mute_fn(self._vol_ptr, ctypes.byref(muted))
            if hr_m < 0:
                if self._bind_default_endpoint():
                    hr_m = self._get_mute_fn(self._vol_ptr, ctypes.byref(muted))
                if hr_m < 0:
                    return self._cached_gain

            scalar = ctypes.c_float(1.0)
            hr_s = self._get_scalar_fn(self._vol_ptr, ctypes.byref(scalar))
            if hr_s < 0:
                return self._cached_gain

            level_db = None
            db_val = ctypes.c_float(0.0)
            if self._get_db_fn(self._vol_ptr, ctypes.byref(db_val)) >= 0:
                level_db = float(db_val.value)

            self._cached_gain = self.scalar_and_db_to_gain(bool(muted.value), float(scalar.value), level_db)
        except Exception:
            pass
        return self._cached_gain

    def close(self):
        self.available = False
        if self._vol_ptr is not None and self._vol_ptr.value and self._release_fn is not None:
            try:
                self._release_fn(self._vol_ptr)
            except Exception:
                pass
        self._vol_ptr = None
        if self._enum_ptr is not None and self._enum_ptr.value and self._release_fn is not None:
            try:
                self._release_fn(self._enum_ptr)
            except Exception:
                pass
        self._enum_ptr = None
        if self._co_uninit and self._ole32 is not None:
            try:
                self._ole32.CoUninitialize()
            except Exception:
                pass
            self._co_uninit = False


def convert_to_pcm16_stereo(raw_bytes: bytes, is_float32: bool, src_channels: int, src_rate: int, dst_rate: int = TARGET_ANDROID_AUDIO_RATE, gain: float = 1.0) -> tuple:
    """
    Converts Float32 or Int16 multi-channel PCM into Android-safe 16-bit PCM (1 or 2 ch) at dst_rate.
    Uses NumPy vectorized ops when available, with pure-Python array fallback (no audioop required).
    """
    gain = max(0.0, min(1.0, float(gain)))
    src_channels = max(1, int(src_channels))
    out_ch = 2 if src_channels >= 2 else 1
    if not raw_bytes:
        return b"", out_ch

    sample_bytes = 4 if is_float32 else 2
    frame_bytes = src_channels * sample_bytes
    usable_len = (len(raw_bytes) // frame_bytes) * frame_bytes
    if usable_len <= 0:
        return b"", out_ch
    if usable_len != len(raw_bytes):
        raw_bytes = raw_bytes[:usable_len]

    if gain <= 0.0:
        in_frames = usable_len // frame_bytes
        if in_frames > 1 and src_rate != dst_rate and src_rate > 0 and dst_rate > 0:
            out_frames = max(1, int(round(in_frames * (dst_rate / float(src_rate)))))
        else:
            out_frames = in_frames
        return b"\x00" * (out_frames * out_ch * 2), out_ch

    if _np is not None:
        if is_float32:
            samples = _np.frombuffer(raw_bytes, dtype=_np.float32)
            samples = _np.nan_to_num(samples, nan=0.0, posinf=1.0, neginf=-1.0)
            samples = samples.reshape(-1, src_channels)
            if src_channels > 2:
                samples = samples[:, :2]
            in_frames = samples.shape[0]
            if in_frames > 1 and src_rate != dst_rate and src_rate > 0 and dst_rate > 0:
                out_frames = max(1, int(round(in_frames * (dst_rate / float(src_rate)))))
                pos = _np.linspace(0.0, in_frames - 1, out_frames)
                idx0 = _np.floor(pos).astype(_np.int32)
                idx1 = _np.minimum(idx0 + 1, in_frames - 1)
                frac = (pos - idx0).astype(_np.float32)[:, None]
                samples = samples[idx0] * (1.0 - frac) + samples[idx1] * frac
            pcm_i16 = _np.clip(samples * (32767.0 * gain), -32768.0, 32767.0).astype(_np.int16)
            return _np.ascontiguousarray(pcm_i16).tobytes(), out_ch

        pcm_i16 = _np.frombuffer(raw_bytes, dtype=_np.int16).reshape(-1, src_channels)
        if src_channels > 2:
            pcm_i16 = pcm_i16[:, :2]

        in_frames = pcm_i16.shape[0]
        if in_frames > 1 and src_rate != dst_rate and src_rate > 0 and dst_rate > 0:
            out_frames = max(1, int(round(in_frames * (dst_rate / float(src_rate)))))
            pos = _np.linspace(0.0, in_frames - 1, out_frames)
            idx0 = _np.floor(pos).astype(_np.int32)
            idx1 = _np.minimum(idx0 + 1, in_frames - 1)
            frac = (pos - idx0)[:, None]
            interp = pcm_i16[idx0] * (1.0 - frac) + pcm_i16[idx1] * frac
            if gain < 0.9999:
                interp = interp * gain
            pcm_i16 = _np.clip(interp, -32768.0, 32767.0).astype(_np.int16)
        elif gain < 0.9999:
            pcm_i16 = _np.clip(pcm_i16.astype(_np.float32) * gain, -32768.0, 32767.0).astype(_np.int16)

        return _np.ascontiguousarray(pcm_i16).tobytes(), out_ch

    # Pure-Python fallback using stdlib array
    if is_float32:
        scale_f = 32767.0 * gain
        floats = array.array("f")
        floats.frombytes(raw_bytes)
        in_frames = len(floats) // src_channels
        i16 = array.array("h")
        if src_channels == out_ch:
            for v in floats:
                if v != v:
                    v = 0.0
                elif v > 1.0:
                    v = 1.0
                elif v < -1.0:
                    v = -1.0
                i16.append(int(v * scale_f))
        else:
            for f in range(in_frames):
                base = f * src_channels
                for c in range(out_ch):
                    v = floats[base + c]
                    if v != v:
                        v = 0.0
                    elif v > 1.0:
                        v = 1.0
                    elif v < -1.0:
                        v = -1.0
                    i16.append(int(v * scale_f))
    else:
        i16_raw = array.array("h")
        i16_raw.frombytes(raw_bytes)
        if src_channels <= 2:
            if gain < 0.9999:
                i16 = array.array("h", (int(s * gain) for s in i16_raw))
            else:
                i16 = i16_raw
        else:
            in_frames = len(i16_raw) // src_channels
            i16 = array.array("h")
            for f in range(in_frames):
                base = f * src_channels
                s0 = i16_raw[base]
                s1 = i16_raw[base + 1]
                if gain < 0.9999:
                    s0 = int(s0 * gain)
                    s1 = int(s1 * gain)
                i16.append(s0)
                i16.append(s1)

    if src_rate != dst_rate and src_rate > 0 and dst_rate > 0:
        in_frames = len(i16) // out_ch
        if in_frames > 1:
            out_frames = max(1, int(round(in_frames * (dst_rate / float(src_rate)))))
            res = array.array("h")
            step = (in_frames - 1) / float(max(1, out_frames - 1))
            for i in range(out_frames):
                p = i * step
                i0 = int(p)
                i1 = min(i0 + 1, in_frames - 1)
                frac = p - i0
                b0 = i0 * out_ch
                b1 = i1 * out_ch
                for c in range(out_ch):
                    s0 = i16[b0 + c]
                    s1 = i16[b1 + c]
                    res.append(int(s0 + (s1 - s0) * frac))
            i16 = res

    return i16.tobytes(), out_ch


def list_audio_devices():
    pa_mod, has_wpatch = _load_pyaudio()
    if pa_mod is None:
        print("Instala pyaudiowpatch (Windows) o pyaudio para listar dispositivos: pip install pyaudiowpatch")
        return
    p = pa_mod.PyAudio()
    try:
        print(f"\nDispositivos de audio ({'PyAudioWPatch WASAPI' if has_wpatch else 'PyAudio'}):")
        default_out_idx = None
        try:
            default_out_idx = p.get_default_output_device_info().get("index")
        except Exception:
            pass
        for i in range(p.get_device_count()):
            try:
                info = p.get_device_info_by_index(i)
            except Exception:
                continue
            flags = []
            if info.get("maxInputChannels", 0) > 0:
                flags.append(f"IN:{info['maxInputChannels']}")
            if info.get("maxOutputChannels", 0) > 0:
                flags.append(f"OUT:{info['maxOutputChannels']}")
            if info.get("isLoopbackDevice"):
                flags.append("LOOPBACK")
            if i == default_out_idx:
                flags.append("DEFAULT_OUT")
            print(f"  [{i}] {info.get('name')} ({', '.join(flags)}) @ {int(info.get('defaultSampleRate', 0))}Hz")
    finally:
        p.terminate()


class TabletMicReceiver:
    """Receives TYPE_MIC_CONFIG and TYPE_MIC_PCM from the tablet and routes to VB-Cable / speakers / WAV."""

    def __init__(self, state: MonitorState, mic_out_mode: str = "auto", mic_device_idx=None, mic_wav_path: str = None):
        self.state = state
        self.mic_out_mode = mic_out_mode
        self.mic_device_idx = mic_device_idx
        self.mic_wav_path = mic_wav_path
        self.sample_rate = 44100
        self.channels = 1
        self.pa_mod, _ = _load_pyaudio()
        self.pa = None
        self.out_stream = None
        self.wav_file = None
        self.notice_printed = False
        self.pcm_q = queue.Queue(maxsize=32)
        self.closed = False
        self.lock = threading.Lock()
        self.wav_lock = threading.Lock()
        self.stream_lock = threading.Lock()
        self.worker = threading.Thread(target=self._play_loop, daemon=True)
        self.worker.start()

    def configure(self, sample_rate: int, channels: int):
        with self.lock:
            if self.closed:
                return
            self.sample_rate = max(8000, min(96000, sample_rate))
            self.channels = 1 if channels <= 1 else 2
            self._close_streams_locked()

            if self.mic_wav_path:
                try:
                    wf = wave.open(self.mic_wav_path, "wb")
                    wf.setnchannels(self.channels)
                    wf.setsampwidth(2)
                    wf.setframerate(self.sample_rate)
                    with self.wav_lock:
                        self.wav_file = wf
                    self.state.set_mic_status(f"Grabando WAV: {self.mic_wav_path} ({self.sample_rate}Hz)")
                    print(f"\n-> Grabando microfono de tablet en: {self.mic_wav_path} ({self.sample_rate}Hz)")
                except Exception as exc:
                    print(f"\n[Audio] No se pudo abrir archivo WAV {self.mic_wav_path}: {exc}")

            if self.mic_out_mode != "none" and self.pa_mod is not None:
                try:
                    if self.pa is None:
                        self.pa = self.pa_mod.PyAudio()
                    target_idx, target_name = self._pick_output_device()
                    if target_idx is not None:
                        stream = self.pa.open(
                            format=self.pa_mod.paInt16,
                            channels=self.channels,
                            rate=self.sample_rate,
                            output=True,
                            output_device_index=target_idx,
                            frames_per_buffer=max(256, int(self.sample_rate * 0.02)),
                        )
                        with self.stream_lock:
                            self.out_stream = stream
                        self.state.set_mic_status(f"ACTIVO -> {target_name} ({self.sample_rate}Hz)")
                        print(f"\n-> Microfono de tablet enrutado a: {target_name} ({self.sample_rate}Hz)")
                    elif not self.notice_printed:
                        self.notice_printed = True
                        self.state.set_mic_status("Recibido (instala VB-Cable o usa --mic-out speaker)")
                        print(
                            "\n-> Microfono tablet recibido. Instala VB-Audio Virtual Cable (CABLE Input) "
                            "para usarlo en Windows/Discord, o usa --mic-out speaker / --mic-wav mic.wav"
                        )
                except Exception as exc:
                    self.state.set_mic_status(f"Error salida mic: {exc}")
                    print(f"\n[Audio] Error abriendo salida para microfono tablet: {exc}")

    def _pick_output_device(self):
        if self.mic_device_idx is not None:
            info = self.pa.get_device_info_by_index(self.mic_device_idx)
            if info.get("maxOutputChannels", 0) < 1:
                raise RuntimeError(f"Dispositivo --mic-device {self.mic_device_idx} sin canales de salida")
            return self.mic_device_idx, info.get("name", f"Device {self.mic_device_idx}")

        virtual_keywords = ("cable input", "vb-audio", "voicemeeter", "virtual")
        if self.mic_out_mode in ("auto", "cable"):
            for i in range(self.pa.get_device_count()):
                try:
                    info = self.pa.get_device_info_by_index(i)
                except Exception:
                    continue
                name = str(info.get("name", ""))
                if info.get("maxOutputChannels", 0) >= self.channels and any(k in name.lower() for k in virtual_keywords):
                    return i, name

        if self.mic_out_mode == "speaker":
            info = self.pa.get_default_output_device_info()
            return info["index"], info.get("name", "Altavoces por defecto")
        return None, None

    def enqueue_pcm(self, data: bytes):
        if self.closed or not data:
            return
        with self.wav_lock:
            wf = self.wav_file
            if wf is not None:
                try:
                    wf.writeframes(data)
                except Exception:
                    pass
        if self.out_stream is None:
            return
        try:
            self.pcm_q.put_nowait(data)
        except queue.Full:
            try:
                self.pcm_q.get_nowait()
                self.pcm_q.put_nowait(data)
            except Exception:
                pass

    def _play_loop(self):
        while not self.closed:
            try:
                chunk = self.pcm_q.get(timeout=0.2)
            except queue.Empty:
                continue
            with self.stream_lock:
                stream = self.out_stream
                if stream is not None:
                    try:
                        stream.write(chunk)
                    except Exception:
                        pass

    def _close_streams_locked(self):
        with self.stream_lock:
            stream = self.out_stream
            self.out_stream = None
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
        with self.wav_lock:
            wf = self.wav_file
            self.wav_file = None
            if wf is not None:
                try:
                    wf.close()
                except Exception:
                    pass

    def close(self):
        self.closed = True
        with self.lock:
            self._close_streams_locked()
            if self.pa is not None:
                try:
                    self.pa.terminate()
                except Exception:
                    pass
                self.pa = None
        self.worker.join(timeout=0.8)


def _resolve_wasapi_loopback(pa_mod, p, audio_device_idx):
    """Finds the best WASAPI loopback device on Windows (supports --audio-device, default output, or any loopback)."""
    all_loopbacks = []
    if hasattr(p, "get_loopback_device_info_generator"):
        try:
            all_loopbacks = list(p.get_loopback_device_info_generator())
        except Exception:
            all_loopbacks = []

    if audio_device_idx is not None:
        info = p.get_device_info_by_index(audio_device_idx)
        if info.get("isLoopbackDevice"):
            return info
        name = str(info.get("name", ""))
        for dev in all_loopbacks:
            if name and (name in dev["name"] or dev["name"].startswith(name)):
                return dev
        return info  # Allow direct input/virtual line-in if user passed an input device index

    if hasattr(p, "get_default_wasapi_loopback"):
        try:
            dev = p.get_default_wasapi_loopback()
            if dev is not None:
                return dev
        except Exception:
            pass

    try:
        wasapi_info = p.get_host_api_info_by_type(pa_mod.paWASAPI)
        default_out = p.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
        for dev in all_loopbacks:
            if default_out["name"] in dev["name"]:
                return dev
    except Exception:
        pass

    for dev in all_loopbacks:
        if dev.get("maxInputChannels", 0) > 0:
            return dev
    return None


def _open_loopback_stream(pa_mod, p, dev, pcm_queue: queue.Queue):
    """Probes Float32/Int16 and sample rates cleanly on Windows WASAPI loopback."""
    dev_rate = int(dev.get("defaultSampleRate", 48000)) or 48000
    dev_ch = max(1, int(dev.get("maxInputChannels", 2)))

    rates = []
    for r in (dev_rate, 48000, 44100):
        if r not in rates:
            rates.append(r)

    channels_list = []
    for c in (dev_ch, 2, 1):
        if c not in channels_list:
            channels_list.append(c)

    # Prefer Float32 first on WASAPI loopback because Windows mixer native format is IEEE Float32
    formats = [
        (pa_mod.paFloat32, True, "Float32"),
        (pa_mod.paInt16, False, "Int16"),
    ]

    last_err = None
    for fmt, is_float, fmt_label in formats:
        for ch in channels_list:
            for rate in rates:
                def on_audio(in_data, _frame_count, _time_info, _status_flags):
                    if in_data:
                        try:
                            pcm_queue.put_nowait(in_data)
                        except queue.Full:
                            try:
                                pcm_queue.get_nowait()
                                pcm_queue.put_nowait(in_data)
                            except Exception:
                                pass
                    return (None, pa_mod.paContinue)

                try:
                    stream = p.open(
                        format=fmt,
                        channels=ch,
                        rate=rate,
                        frames_per_buffer=max(256, int(rate * 0.02)),
                        input=True,
                        input_device_index=dev["index"],
                        stream_callback=on_audio,
                    )
                    return stream, is_float, ch, rate, fmt_label
                except Exception as exc:
                    last_err = exc
    raise RuntimeError(last_err or "No se pudo abrir flujo WASAPI loopback")


def _send_ctrl(transport, pkt: bytes):
    fn = getattr(transport, "send_control", None)
    if fn is not None:
        fn(pkt)
    else:
        transport.send(pkt)


def _send_audio(transport, pkt: bytes):
    fn = getattr(transport, "send_audio", None)
    if fn is not None:
        fn(pkt)
    else:
        transport.send(pkt)


def start_pc_audio_loopback_thread(transport, state: MonitorState, stop_event: threading.Event, audio_device_idx=None, ready_event: threading.Event = None):
    """Captures Windows system audio (WASAPI loopback or soundcard) and streams 44100Hz Int16 PCM to tablet."""
    def signal_ready():
        if ready_event is not None:
            ready_event.set()

    if not state.local_audio_enabled:
        state.set_audio_status("Desactivado (--no-audio)")
        signal_ready()
        return

    pa_mod, has_wpatch = _load_pyaudio()
    sc_mod = None
    if pa_mod is None or not has_wpatch:
        try:
            import soundcard as sc_mod
        except ImportError:
            sc_mod = None

    if (pa_mod is None or not has_wpatch) and sc_mod is None:
        state.set_audio_status("INACTIVO -> Instala: pip install pyaudiowpatch")
        signal_ready()
        return

    def loop_pyaudiowpatch():
        p = None
        stream = None
        vol_reader = None
        audio_q = queue.Queue(maxsize=24)
        try:
            p = pa_mod.PyAudio()
            loopback_dev = _resolve_wasapi_loopback(pa_mod, p, audio_device_idx)
            if loopback_dev is None:
                state.set_audio_status("Sin dispositivo de salida/loopback activo en Windows")
                signal_ready()
                return

            stream, is_float, src_ch, src_rate, fmt_label = _open_loopback_stream(pa_mod, p, loopback_dev, audio_q)
            vol_reader = WindowsEndpointVolumeReader(enabled=state.is_win_volume_sync_active())
            out_ch = 2 if src_ch >= 2 else 1
            dev_name = loopback_dev.get("name", "Windows Audio")
            state.set_audio_status(
                f"ACTIVO -> {dev_name} ({src_rate}Hz {fmt_label} -> {TARGET_ANDROID_AUDIO_RATE}Hz PCM)"
            )
            stream.start_stream()

            sent_cfg = False
            if state.is_audio_out_active():
                _send_ctrl(transport, pack_audio_config(TARGET_ANDROID_AUDIO_RATE, out_ch, 16))
                sent_cfg = True
            signal_ready()

            while not stop_event.is_set() and not state.stop_requested:
                try:
                    raw_pcm = audio_q.get(timeout=0.2)
                except queue.Empty:
                    continue
                if not state.is_audio_out_active():
                    sent_cfg = False
                    continue

                gain = vol_reader.get_gain() if state.is_win_volume_sync_active() else 1.0
                pcm16, effective_ch = convert_to_pcm16_stereo(
                    raw_pcm, is_float, src_ch, src_rate, TARGET_ANDROID_AUDIO_RATE, gain=gain
                )
                if not pcm16:
                    continue
                if not sent_cfg:
                    _send_ctrl(transport, pack_audio_config(TARGET_ANDROID_AUDIO_RATE, effective_ch, 16))
                    sent_cfg = True
                _send_audio(transport, pack_packet(TYPE_AUDIO_PCM, 0, pcm16))
        except Exception as exc:
            state.set_audio_status(f"Error WASAPI: {exc}")
            signal_ready()
        finally:
            if vol_reader is not None:
                vol_reader.close()
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            if p is not None:
                try:
                    p.terminate()
                except Exception:
                    pass

    def loop_soundcard():
        vol_reader = None
        try:
            speaker = sc_mod.default_speaker()
            mic = sc_mod.get_microphone(id=str(speaker.name), include_loopback=True)
            vol_reader = WindowsEndpointVolumeReader(enabled=state.is_win_volume_sync_active())
            state.set_audio_status(f"ACTIVO (soundcard) -> {speaker.name} @ {TARGET_ANDROID_AUDIO_RATE}Hz")
            sent_cfg = False
            if state.is_audio_out_active():
                _send_ctrl(transport, pack_audio_config(TARGET_ANDROID_AUDIO_RATE, 2, 16))
                sent_cfg = True
            signal_ready()
            frames_per_chunk = int(TARGET_ANDROID_AUDIO_RATE * 0.02)
            silent_chunk = b"\x00" * (frames_per_chunk * 4)
            with mic.recorder(samplerate=TARGET_ANDROID_AUDIO_RATE, channels=2) as rec:
                while not stop_event.is_set() and not state.stop_requested:
                    data = rec.record(numframes=frames_per_chunk)
                    if not state.is_audio_out_active():
                        sent_cfg = False
                        continue
                    gain = vol_reader.get_gain() if state.is_win_volume_sync_active() else 1.0
                    if gain <= 0.0:
                        pcm16 = silent_chunk
                    elif _np is not None:
                        pcm16 = _np.clip(data * (32767.0 * gain), -32768.0, 32767.0).astype(_np.int16).tobytes()
                    else:
                        continue
                    if not sent_cfg:
                        _send_ctrl(transport, pack_audio_config(TARGET_ANDROID_AUDIO_RATE, 2, 16))
                        sent_cfg = True
                    _send_audio(transport, pack_packet(TYPE_AUDIO_PCM, 0, pcm16))
        except Exception as exc:
            state.set_audio_status(f"Error soundcard: {exc}")
            signal_ready()
        finally:
            if vol_reader is not None:
                vol_reader.close()

    target_fn = loop_pyaudiowpatch if (pa_mod is not None and has_wpatch) else loop_soundcard
    threading.Thread(target=target_fn, daemon=True).start()


def start_backchannel_and_ping(transport, injector: TouchInjector, state: MonitorState, mic_receiver: TabletMicReceiver, stop_event: threading.Event):
    ping_lock = threading.Lock()
    pending_pings = {}

    if hasattr(transport, "recv_exact"):
        def _call_recv(n: int) -> bytes:
            try:
                return transport.recv_exact(n, stop_event=stop_event)
            except TypeError:
                return transport.recv_exact(n)

        def recv_loop():
            try:
                while not state.stop_requested and not stop_event.is_set():
                    hdr = _call_recv(12)
                    magic, pkt_type, _flags, ts_lo16, plen = struct.unpack(">4sBBHI", hdr)
                    if magic != MAGIC:
                        continue
                    if plen > 4 * 1024 * 1024:
                        raise EOFError(f"Paquete entrante invalido: {plen} bytes")
                    payload = _call_recv(plen) if plen > 0 else b""
                    try:
                        if pkt_type == TYPE_PONG:
                            with ping_lock:
                                sent_mono = pending_pings.pop(ts_lo16, None)
                            if sent_mono is not None:
                                rtt_ms = max(0.1, (time.perf_counter() - sent_mono) * 1000.0)
                                state.record_rtt_ms(rtt_ms)
                        elif pkt_type == TYPE_TOUCH:
                            injector.handle_touch(payload)
                        elif pkt_type == TYPE_DISPLAY_INFO and len(payload) >= 4:
                            tw, th = struct.unpack(">HH", payload[:4])
                            state.update_tablet_size(tw, th)
                        elif pkt_type == TYPE_MIC_CONFIG and len(payload) >= 6:
                            sr, ch, _bits = struct.unpack(">IBB", payload[:6])
                            mic_receiver.configure(sr, ch)
                        elif pkt_type == TYPE_MIC_PCM:
                            mic_receiver.enqueue_pcm(payload)
                        elif pkt_type == TYPE_AUDIO_CTRL and len(payload) >= 2:
                            win_vol = (payload[2] != 0) if len(payload) >= 3 else None
                            state.set_remote_audio_ctrl(payload[0] != 0, payload[1] != 0, win_vol)
                        elif pkt_type == TYPE_VIDEO_CTRL and len(payload) >= 1:
                            req_fps = int(payload[0])
                            if 15 <= req_fps <= 240 and state.set_target_fps(req_fps):
                                print(f"\n-> Tablet solicito objetivo de {req_fps} FPS; reconfigurando pipeline...")
                    except Exception:
                        # Isolate non-fatal handler error so touch/mic backchannel stays alive
                        continue
            except Exception:
                stop_event.set()
        threading.Thread(target=recv_loop, daemon=True).start()

    def ping_loop():
        session_start_mono = time.perf_counter()
        while not state.stop_requested and not stop_event.is_set():
            time.sleep(0.5)
            if stop_event.is_set() or state.stop_requested:
                break
            try:
                now_mono = time.perf_counter()
                with state.lock:
                    last_pong = state.last_pong_mono
                if last_pong >= session_start_mono and (now_mono - last_pong) > 8.0:
                    print("[USB Aislado] Sin respuesta PONG por 8.0s; reconectando al mismo puerto/serial...")
                    stop_event.set()
                    break
                ts_lo16 = int(time.time() * 1000) & 0xFFFF
                with ping_lock:
                    while ts_lo16 in pending_pings:
                        ts_lo16 = (ts_lo16 + 1) & 0xFFFF
                    if len(pending_pings) > 32:
                        oldest = next(iter(pending_pings))
                        pending_pings.pop(oldest, None)
                    pending_pings[ts_lo16] = now_mono
                pkt = struct.pack(">4sBBHI", MAGIC, TYPE_PING, 0, ts_lo16, 0)
                _send_ctrl(transport, pkt)
            except Exception:
                stop_event.set()
                break
    threading.Thread(target=ping_loop, daemon=True).start()


def build_fast_jpeg_backend():
    """Selects fastest available JPEG backend: PyTurboJPEG SIMD > OpenCV SIMD > Multi-Worker Pillow."""
    turbo_note = None
    cv2_mod = None
    try:
        if _np is not None:
            import cv2 as _cv2
            cv2_mod = _cv2
    except Exception:
        cv2_mod = None

    try:
        from turbojpeg import TurboJPEG, TJPF_BGRX, TJPF_RGB, TJSAMP_420
        candidates = [None]
        if sys.platform == "win32":
            meipass = getattr(sys, "_MEIPASS", None)
            exe_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
            if exe_dir:
                candidates.append(os.path.join(exe_dir, "turbojpeg.dll"))
            if meipass:
                candidates.append(os.path.join(meipass, "turbojpeg.dll"))
            candidates.extend([
                r"C:\libjpeg-turbo64\bin\turbojpeg.dll",
                r"C:\libjpeg-turbo-gcc64\bin\turbojpeg.dll",
                r"C:\msys64\mingw64\bin\turbojpeg.dll",
                os.path.join(sys.prefix, "Library", "bin", "turbojpeg.dll"),
                shutil.which("turbojpeg.dll"),
            ])
        for lib_path in candidates:
            if lib_path is not None and not os.path.exists(lib_path):
                continue
            try:
                tj = TurboJPEG(lib_path) if lib_path else TurboJPEG()
                return ("turbojpeg", tj, (TJPF_BGRX, TJPF_RGB, TJSAMP_420, lib_path, TurboJPEG, cv2_mod), None)
            except Exception as exc:
                turbo_note = str(exc)
    except ImportError:
        pass

    if cv2_mod is not None:
        return ("opencv", cv2_mod, None, turbo_note)
    return ("pillow", None, None, turbo_note)


class _CapturedFrame:
    __slots__ = ("bgra", "size")

    def __init__(self, bgra, size: tuple):
        self.bgra = bgra
        self.size = size


class WindowsFastGdiCapturer:
    """
    Zero-flicker Windows GDI BitBlt capturer using SRCCOPY only (omits CAPTUREBLT so
    the desktop hardware mouse cursor on Monitor 1 never blinks at 60 FPS) and reuses
    one DIBSection per monitor resolution. Safe no-op/fallback on non-Windows.
    """

    SRCCOPY = 0x00CC0020

    def __init__(self):
        self.enabled = (sys.platform == "win32")
        self._user32 = None
        self._gdi32 = None
        self._srcdc = None
        self._memdc = None
        self._hbmp = None
        self._old_obj = None
        self._bits_ptr = None
        self._buf_size = 0
        self._w = 0
        self._h = 0
        self._fail_streak = 0
        if self.enabled:
            self._setup_api()

    def _setup_api(self):
        try:
            class _BITMAPINFOHEADER(ctypes.Structure):
                _fields_ = [
                    ("biSize", wintypes.DWORD),
                    ("biWidth", ctypes.c_long),
                    ("biHeight", ctypes.c_long),
                    ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long),
                    ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD),
                ]

            self._bmi_cls = _BITMAPINFOHEADER
            self._user32 = ctypes.windll.user32
            self._gdi32 = ctypes.windll.gdi32
            self._user32.GetDC.argtypes = [ctypes.c_void_p]
            self._user32.GetDC.restype = ctypes.c_void_p
            self._user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            self._user32.ReleaseDC.restype = ctypes.c_int
            self._gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
            self._gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
            self._gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
            self._gdi32.DeleteDC.restype = wintypes.BOOL
            self._gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            self._gdi32.SelectObject.restype = ctypes.c_void_p
            self._gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
            self._gdi32.DeleteObject.restype = wintypes.BOOL
            self._gdi32.CreateDIBSection.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(_BITMAPINFOHEADER),
                wintypes.UINT,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_void_p,
                wintypes.DWORD,
            ]
            self._gdi32.CreateDIBSection.restype = ctypes.c_void_p
            self._gdi32.BitBlt.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
            ]
            self._gdi32.BitBlt.restype = wintypes.BOOL
        except Exception:
            self.enabled = False

    def _ensure_surface(self, w: int, h: int) -> bool:
        if not self.enabled or w <= 0 or h <= 0:
            return False
        if self._srcdc is None:
            self._srcdc = self._user32.GetDC(None)
            if not self._srcdc:
                self._srcdc = None
                return False
        if self._memdc is None:
            self._memdc = self._gdi32.CreateCompatibleDC(self._srcdc)
            if not self._memdc:
                self._memdc = None
                return False
        if self._hbmp is not None and self._w == w and self._h == h and self._bits_ptr:
            return True

        self._release_bitmap()
        bmi = self._bmi_cls()
        bmi.biSize = ctypes.sizeof(self._bmi_cls)
        bmi.biWidth = w
        bmi.biHeight = -h  # Top-down BGRA
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB
        bmi.biSizeImage = w * h * 4

        bits_ptr = ctypes.c_void_p()
        hbmp = self._gdi32.CreateDIBSection(
            self._memdc, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0
        )
        if not hbmp or not bits_ptr.value:
            if hbmp:
                self._gdi32.DeleteObject(hbmp)
            return False

        self._old_obj = self._gdi32.SelectObject(self._memdc, hbmp)
        self._hbmp = hbmp
        self._bits_ptr = bits_ptr.value
        self._buf_size = w * h * 4
        self._w = w
        self._h = h
        return True

    def _release_bitmap(self):
        if self._memdc is not None and self._old_obj is not None:
            try:
                self._gdi32.SelectObject(self._memdc, self._old_obj)
            except Exception:
                pass
            self._old_obj = None
        if self._hbmp is not None:
            try:
                self._gdi32.DeleteObject(self._hbmp)
            except Exception:
                pass
            self._hbmp = None
        self._bits_ptr = None
        self._buf_size = 0
        self._w = 0
        self._h = 0

    def grab(self, rect: dict):
        if not self.enabled:
            return None
        w = int(rect["width"])
        h = int(rect["height"])
        left = int(rect["left"])
        top = int(rect["top"])
        if not self._ensure_surface(w, h):
            return None
        ok = self._gdi32.BitBlt(
            self._memdc, 0, 0, w, h, self._srcdc, left, top, self.SRCCOPY
        )
        if not ok:
            self._fail_streak += 1
            self.reset()
            if self._fail_streak >= 5:
                self.enabled = False
            return None
        self._fail_streak = 0
        raw_bytes = ctypes.string_at(self._bits_ptr, self._buf_size)
        return _CapturedFrame(raw_bytes, (w, h))

    def reset(self):
        self._release_bitmap()
        if self._memdc is not None and self._gdi32 is not None:
            try:
                self._gdi32.DeleteDC(self._memdc)
            except Exception:
                pass
            self._memdc = None
        if self._srcdc is not None and self._user32 is not None:
            try:
                self._user32.ReleaseDC(None, self._srcdc)
            except Exception:
                pass
            self._srcdc = None

    def close(self):
        self.reset()


def create_mss(mss_mod):
    """Creates an MSS capture instance without deprecation warnings and without CAPTUREBLT flicker."""
    if sys.platform == "win32":
        try:
            import mss.windows as _mss_win
            if hasattr(_mss_win, "CAPTUREBLT"):
                _mss_win.CAPTUREBLT = 0
        except Exception:
            pass
    cls = getattr(mss_mod, "MSS", None)
    sct = cls() if cls is not None else mss_mod.mss()
    if sys.platform == "win32" and hasattr(sct, "with_cursor"):
        try:
            sct.with_cursor = False
        except Exception:
            pass
    return sct


def print_startup_banner():
    banner = r"""
  _  __          ____                  ____
 | |/ /___  _ __/ ___|___  _ __ ___   / ___| _   _ _ __ ___
 | ' // _ \| '__| |   / _ \| '__/ _ \ \___ \| | | | '_ ` _ \
 | . \ (_) | |  | |__| (_) | | |  __/  ___) | |_| | | | | | |
 |_|\_\___/|_|   \____\___/|_|  \___| |____/ \__, |_| |_| |_|
                                             |___/
======================================================================
  SCREENDROID HOST v1.2  |  Autor: KorCore Sym
  Licencia : GNU General Public License v3.0 (GPLv3)
  Repo     : https://github.com/korporl350-cell/Screendroid
======================================================================
"""
    print(banner)


def resolve_active_monitor(sct, requested_idx: int) -> tuple:
    monitors = sct.monitors[1:]
    if not monitors:
        raise RuntimeError("No se encontraron monitores")
    idx = min(max(1, requested_idx), len(monitors))
    return idx, monitors[idx - 1], monitors


def compute_effective_target(monitor_rect: dict, max_w: int, max_h: int, tablet_w: int, tablet_h: int) -> tuple:
    if max_w == -1 or max_h == -1:
        cap_w = min(tablet_w, 1280)
        cap_h = min(tablet_h, 800)
        return compute_target_size(monitor_rect["width"], monitor_rect["height"], cap_w, cap_h)
    return compute_target_size(monitor_rect["width"], monitor_rect["height"], max_w, max_h)


class LatestFrameMailbox:
    """Single-slot conflating mailbox overlapping screen capture with parallel JPEG encoding."""
    def __init__(self):
        self.cond = threading.Condition()
        self.slot = None
        self.closed = False

    def put(self, item):
        with self.cond:
            self.slot = item
            self.cond.notify()

    def take(self, timeout: float = 0.1):
        with self.cond:
            if self.slot is None and not self.closed:
                self.cond.wait(timeout)
            item = self.slot
            self.slot = None
            return item

    def clear(self):
        with self.cond:
            self.slot = None

    def close(self):
        with self.cond:
            self.closed = True
            self.slot = None
            self.cond.notify_all()


class LatestOrderedPacketMailbox:
    """Holds only the newest encoded packet (highest monotonic seq) for the dedicated USB sender."""
    def __init__(self):
        self.cond = threading.Condition()
        self.slot = None
        self.max_seq = 0
        self.closed = False

    def put(self, seq: int, item):
        with self.cond:
            if seq > self.max_seq:
                self.max_seq = seq
                self.slot = item
                self.cond.notify()

    def take(self, timeout: float = 0.1):
        with self.cond:
            if self.slot is None and not self.closed:
                self.cond.wait(timeout)
            item = self.slot
            self.slot = None
            return item

    def clear(self):
        with self.cond:
            self.slot = None

    def close(self):
        with self.cond:
            self.closed = True
            self.slot = None
            self.cond.notify_all()


def _send_mjpeg_pkt(transport, pkt: bytes):
    fn = getattr(transport, "send_mjpeg", None)
    if fn is not None:
        fn(pkt)
    else:
        transport.send(pkt)


def _send_h264_pkt(transport, pkt: bytes, is_config: bool = False, is_keyframe: bool = False):
    fn = getattr(transport, "send_h264", None)
    if fn is not None:
        fn(pkt, is_config=is_config, is_keyframe=is_keyframe)
    else:
        transport.send(pkt)


def sleep_until_deadline(next_frame_t: float, interval: float, high_fps: bool) -> float:
    """
    Precise frame pacer. For >60 FPS uses hybrid sleep + brief spin-wait on the last
    1.6ms to eliminate Windows timer wake jitter (allowing steady 90/120 FPS).
    """
    now = time.perf_counter()
    remaining = next_frame_t - now
    if remaining > 0:
        if high_fps:
            coarse = remaining - 0.0016
            if coarse > 0:
                time.sleep(coarse)
            while time.perf_counter() < next_frame_t:
                pass
        else:
            time.sleep(remaining)
    elif remaining < -interval * 2.0:
        return now
    return next_frame_t


def select_h264_level(width: int, height: int, fps: int) -> str:
    """Keeps Baseline 3.0 for legacy API 16 <=60 FPS; raises to 4.2 for >60 FPS or >720p."""
    if fps > 60 or (width * height) > (1280 * 720):
        return "4.2"
    return "3.0"


def resolve_effective_quality_and_bitrate(fps: int, user_quality, user_bitrate, preset_120: bool) -> tuple:
    """Chooses balanced MJPEG quality and H.264 bitrate when not overridden explicitly on CLI."""
    if user_quality is not None:
        q = max(1, min(100, int(user_quality)))
    elif preset_120 or fps >= 115:
        q = 38
    elif fps >= 85:
        q = 44
    else:
        q = 50

    if user_bitrate is not None:
        br = str(user_bitrate)
    elif preset_120 or fps >= 115:
        br = "6000k"
    elif fps >= 85:
        br = "4500k"
    else:
        br = "2500k"
    return (q, br)


def stream_mjpeg_turbo(transport, state: MonitorState, injector: TouchInjector, max_w: int, max_h: int, fps: int, quality: int, match_res: bool, audio_ready_event: threading.Event = None, stop_event: threading.Event = None):
    import mss
    from PIL import Image

    resampling_ns = getattr(Image, "Resampling", Image)
    resample_filter = getattr(resampling_ns, "BILINEAR", getattr(resampling_ns, "BOX"))
    backend_name, backend_obj, backend_meta, turbo_note = build_fast_jpeg_backend()
    cpu_cnt = os.cpu_count() or 2
    high_fps = fps > 60
    # Scale worker count at >60 FPS so SIMD JPEG encoding overlaps 8.3ms capture budget
    if backend_name == "turbojpeg":
        num_workers = min(4, max(2, cpu_cnt)) if high_fps else 2
    elif backend_name == "opencv":
        num_workers = 2 if high_fps else 1
    else:
        num_workers = min(6 if high_fps else 4, max(2, cpu_cnt))
    thread_local = threading.local()

    interval = 1.0 / max(1, fps)
    raw_mailbox = LatestFrameMailbox()
    pkt_mailbox = LatestOrderedPacketMailbox()
    capture_err = [None]
    codec_switch_requested = [False]
    reconfigure_requested = [False]

    def _is_stopped() -> bool:
        return state.stop_requested or (stop_event is not None and stop_event.is_set())

    def _grab_with_recovery(sct_cur, gdi_cap, monitor_rect_cur, desired_idx):
        if gdi_cap is not None and gdi_cap.enabled:
            fast_shot = gdi_cap.grab(monitor_rect_cur)
            if fast_shot is not None:
                return sct_cur, monitor_rect_cur, fast_shot
        for attempt in range(5):
            try:
                return sct_cur, monitor_rect_cur, sct_cur.grab(monitor_rect_cur)
            except Exception:
                if _is_stopped() or attempt == 4:
                    raise
                time.sleep(0.12)
                try:
                    sct_cur.close()
                except Exception:
                    pass
                sct_cur = create_mss(mss)
                _, monitor_rect_cur, _ = resolve_active_monitor(sct_cur, desired_idx)
        raise RuntimeError("Fallo persistente capturando pantalla")

    def capture_loop():
        saved_win_mode = None
        sct = None
        gdi_cap = WindowsFastGdiCapturer() if sys.platform == "win32" else None
        seq = 0
        try:
            sct = create_mss(mss)
            if audio_ready_event is not None:
                audio_ready_event.wait(timeout=1.2)
            else:
                time.sleep(0.25)
            tablet_w, tablet_h, _ = state.consume_tablet_size()
            active_idx, monitor_rect, monitors = resolve_active_monitor(sct, state.get_index())

            if match_res:
                saved_win_mode = try_match_windows_monitor_resolution(monitor_rect, tablet_w, tablet_h, target_fps=fps)
                if saved_win_mode:
                    time.sleep(0.18)
                    sct.close()
                    sct = create_mss(mss)
                    active_idx, monitor_rect, monitors = resolve_active_monitor(sct, active_idx)

            injector.update_rect(monitor_rect)
            target_w, target_h = compute_effective_target(monitor_rect, max_w, max_h, tablet_w, tablet_h)
            print_monitors_banner(monitors, active_idx, tablet_w, tablet_h, state)
            print(f"-> Pipeline Video: {backend_name.upper()} x{num_workers} hilos | calidad={quality} | objetivo={fps} FPS")
            state.emit_telemetry(
                "pipeline",
                codec="MJPEG",
                detail=f"MJPEG {backend_name.upper()} x{num_workers}",
                quality=quality,
                workers=num_workers,
                target_fps=fps,
                width=target_w,
                height=target_h,
                monitor=active_idx,
            )
            if turbo_note and backend_name != "turbojpeg":
                print("   (Nota: PyTurboJPEG no encontro turbojpeg.dll en Windows; usando respaldo rapido)")
            _send_ctrl(transport, pack_config(2, target_w, target_h, fps))

            next_frame_t = time.perf_counter()
            while not _is_stopped() and not raw_mailbox.closed:
                if state.consume_codec_toggle():
                    codec_switch_requested[0] = True
                    break
                if state.consume_fps_change():
                    reconfigure_requested[0] = True
                    break
                if state.consume_decoder_reset():
                    raw_mailbox.clear()
                    pkt_mailbox.clear()
                    flushed = transport.flush_video_buffers() if hasattr(transport, "flush_video_buffers") else 0
                    _send_ctrl(transport, pack_config(2, target_w, target_h, fps, flush_decoder=True))
                    next_frame_t = time.perf_counter()
                    state.emit_telemetry("buffer_reset", codec="MJPEG", flushed=flushed)
                    print(f"\n-> Bufer MJPEG reiniciado (descartados={flushed}).")
                new_tw, new_th, tab_updated = state.consume_tablet_size()
                desired = state.get_index()
                rescan = state.consume_rescan()
                if desired != active_idx or tab_updated or rescan:
                    tablet_w, tablet_h = new_tw, new_th
                    if saved_win_mode:
                        restore_windows_monitor_resolution(saved_win_mode)
                        saved_win_mode = None
                    sct.close()
                    sct = create_mss(mss)
                    active_idx, monitor_rect, monitors = resolve_active_monitor(sct, desired)
                    if match_res:
                        saved_win_mode = try_match_windows_monitor_resolution(monitor_rect, tablet_w, tablet_h, target_fps=fps)
                        if saved_win_mode:
                            time.sleep(0.18)
                            sct.close()
                            sct = create_mss(mss)
                            active_idx, monitor_rect, monitors = resolve_active_monitor(sct, active_idx)
                    injector.update_rect(monitor_rect)
                    target_w, target_h = compute_effective_target(monitor_rect, max_w, max_h, tablet_w, tablet_h)
                    print_monitors_banner(monitors, active_idx, tablet_w, tablet_h, state)
                    _send_ctrl(transport, pack_config(2, target_w, target_h, fps))
                    next_frame_t = time.perf_counter()

                sct, monitor_rect, shot = _grab_with_recovery(sct, gdi_cap, monitor_rect, active_idx)
                cursor = get_cursor_in_monitor(monitor_rect)
                seq += 1
                raw_mailbox.put((seq, shot.bgra, shot.size, monitor_rect["width"], monitor_rect["height"], target_w, target_h, active_idx, cursor))

                next_frame_t += interval
                next_frame_t = sleep_until_deadline(next_frame_t, interval, high_fps)
        except Exception as exc:
            capture_err[0] = exc
        finally:
            if gdi_cap is not None:
                gdi_cap.close()
            if sct is not None:
                try:
                    sct.close()
                except Exception:
                    pass
            raw_mailbox.close()
            pkt_mailbox.close()
            restore_windows_monitor_resolution(saved_win_mode)

    def _get_worker_tj():
        tj = getattr(thread_local, "tj", None)
        if tj is None:
            lib_path = backend_meta[3]
            tj_cls = backend_meta[4]
            tj = tj_cls(lib_path) if lib_path else tj_cls()
            thread_local.tj = tj
        return tj

    def encode_worker():
        local_buf = io.BytesIO()
        while not _is_stopped() and not raw_mailbox.closed:
            item = raw_mailbox.take(timeout=0.1)
            if item is None:
                continue
            seq, raw_buf, shot_size, src_w, src_h, target_w, target_h, active_idx, cursor = item
            need_resize = (target_w != src_w or target_h != src_h)

            try:
                if backend_name == "turbojpeg":
                    tj_bgrx, tj_rgb, tj_subsamp, _lib_path, _tj_cls, cv2_mod = backend_meta
                    tj = _get_worker_tj()
                    if not need_resize:
                        if cursor is not None:
                            buf = raw_buf if isinstance(raw_buf, bytearray) else bytearray(raw_buf)
                            c_scale = compute_cursor_scale(src_w, target_w, pre_resize=False)
                            paint_cursor_on_bgra(buf, src_w, src_h, cursor[0], cursor[1], cursor[2], c_scale)
                        else:
                            buf = raw_buf if isinstance(raw_buf, (bytes, bytearray)) else bytes(raw_buf)
                        jpeg_bytes = tj.encode(
                            buf,
                            quality=quality,
                            pixel_format=tj_bgrx,
                            jpeg_subsample=tj_subsamp,
                        )
                    elif cv2_mod is not None and _np is not None:
                        arr = _np.frombuffer(raw_buf, dtype=_np.uint8).reshape((src_h, src_w, 4))
                        resized = cv2_mod.resize(arr, (target_w, target_h), interpolation=cv2_mod.INTER_LINEAR)
                        if cursor is not None:
                            cx = int(cursor[0] * (target_w / float(max(1, src_w))))
                            cy = int(cursor[1] * (target_h / float(max(1, src_h))))
                            c_scale = compute_cursor_scale(src_w, target_w, pre_resize=False)
                            paint_cursor_on_bgr_numpy(resized, cx, cy, cursor[2], c_scale)
                        jpeg_bytes = tj.encode(
                            resized,
                            quality=quality,
                            pixel_format=tj_bgrx,
                            jpeg_subsample=tj_subsamp,
                        )
                    else:
                        img = Image.frombuffer("RGB", shot_size, raw_buf, "raw", "BGRX", 0, 1)
                        img = img.resize((target_w, target_h), resample_filter)
                        if cursor is not None:
                            cx = int(cursor[0] * (target_w / float(max(1, src_w))))
                            cy = int(cursor[1] * (target_h / float(max(1, src_h))))
                            c_scale = compute_cursor_scale(src_w, target_w, pre_resize=False)
                            paint_cursor_on_pil_rgb(img, cx, cy, cursor[2], c_scale)
                        if _np is not None:
                            jpeg_bytes = tj.encode(
                                _np.asarray(img),
                                quality=quality,
                                pixel_format=tj_rgb,
                                jpeg_subsample=tj_subsamp,
                            )
                        else:
                            local_buf.seek(0)
                            local_buf.truncate(0)
                            img.save(local_buf, format="JPEG", quality=quality, subsampling=2, optimize=False)
                            jpeg_bytes = local_buf.getvalue()
                elif backend_name == "opencv":
                    cv2 = backend_obj
                    arr = _np.frombuffer(raw_buf, dtype=_np.uint8).reshape((src_h, src_w, 4))
                    if need_resize:
                        arr = cv2.resize(arr, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
                    else:
                        arr = arr.copy() if cursor is not None else arr
                    if cursor is not None:
                        cx = int(cursor[0] * (target_w / float(max(1, src_w))))
                        cy = int(cursor[1] * (target_h / float(max(1, src_h))))
                        c_scale = compute_cursor_scale(src_w, target_w, pre_resize=False)
                        paint_cursor_on_bgr_numpy(arr, cx, cy, cursor[2], c_scale)
                    ok, enc = cv2.imencode(".jpg", arr[:, :, :3], [int(cv2.IMWRITE_JPEG_QUALITY), quality])
                    if not ok:
                        continue
                    jpeg_bytes = enc.tobytes()
                else:
                    img = Image.frombuffer("RGB", shot_size, raw_buf, "raw", "BGRX", 0, 1)
                    if need_resize:
                        img = img.resize((target_w, target_h), resample_filter)
                    elif cursor is not None:
                        img = img.copy()
                    if cursor is not None:
                        cx = int(cursor[0] * (target_w / float(max(1, src_w))))
                        cy = int(cursor[1] * (target_h / float(max(1, src_h))))
                        c_scale = compute_cursor_scale(src_w, target_w, pre_resize=False)
                        paint_cursor_on_pil_rgb(img, cx, cy, cursor[2], c_scale)
                    local_buf.seek(0)
                    local_buf.truncate(0)
                    img.save(local_buf, format="JPEG", quality=quality, subsampling=2, optimize=False)
                    jpeg_bytes = local_buf.getvalue()

                pkt = pack_packet(TYPE_MJPEG_FRAME, FLAG_KEYFRAME, jpeg_bytes)
                pkt_mailbox.put(seq, (active_idx, target_w, target_h, pkt))
            except Exception:
                continue

    cap_thread = threading.Thread(target=capture_loop, daemon=True)
    cap_thread.start()
    workers = []
    for _ in range(num_workers):
        t = threading.Thread(target=encode_worker, daemon=True)
        t.start()
        workers.append(t)

    frames = 0
    total_bytes = 0
    t_stat = time.perf_counter()

    try:
        while not _is_stopped():
            if hasattr(transport, "raise_if_broken"):
                transport.raise_if_broken()
            out_item = pkt_mailbox.take(timeout=0.2)
            if out_item is None:
                if not cap_thread.is_alive():
                    break
                continue

            active_idx, target_w, target_h, pkt = out_item
            _send_mjpeg_pkt(transport, pkt)

            frames += 1
            total_bytes += len(pkt)
            now = time.perf_counter()
            stat_interval = 0.5 if state.telemetry_callback is not None else 2.0
            if now - t_stat >= stat_interval:
                dt = max(1e-6, now - t_stat)
                real_fps = frames / dt
                mbps = (total_bytes * 8) / (dt * 1_000_000)
                dropped = transport.consume_dropped_video() if hasattr(transport, "consume_dropped_video") else 0
                latency_ms = state.get_latency_ms()
                if state.telemetry_callback is not None:
                    state.emit_telemetry(
                        "stats",
                        fps=real_fps,
                        mbps=mbps,
                        width=target_w,
                        height=target_h,
                        monitor=active_idx,
                        dropped=dropped,
                        latency_ms=latency_ms,
                        codec="MJPEG",
                        detail=f"MJPEG {backend_name.upper()} · Q{quality}",
                        target_fps=fps,
                    )
                else:
                    drop_txt = f" | descartados={dropped}" if dropped > 0 else ""
                    lat_txt = f" | {latency_ms:.1f}ms" if latency_ms is not None else ""
                    print(f"\r[Monitor {active_idx}] {target_w}x{target_h} | {real_fps:.1f} FPS | {mbps:.2f} Mbps{lat_txt}{drop_txt}   ", end="")
                    _safe_stdout_flush()
                frames = 0
                total_bytes = 0
                t_stat = now

        if capture_err[0] is not None:
            raise capture_err[0]
        if hasattr(transport, "raise_if_broken"):
            transport.raise_if_broken()
        if codec_switch_requested[0]:
            return "switch_codec"
        if reconfigure_requested[0]:
            return "reconfigure"
        return "stopped"
    finally:
        raw_mailbox.close()
        pkt_mailbox.close()
        cap_thread.join(timeout=1.0)
        for t in workers:
            t.join(timeout=0.5)


def check_ffmpeg_h264_usable() -> bool:
    """Verifies that ffmpeg exists and supports libx264 encoding cleanly."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return False
    try:
        res = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=_WIN_SUBPROCESS_FLAGS,
        )
        return res.returncode == 0 and ("libx264" in res.stdout or "h264" in res.stdout)
    except Exception:
        return False


def _find_annexb_start(buf: bytearray, pos: int = 0):
    """Finds next 4-byte (00 00 00 01) or 3-byte (00 00 01) Annex-B start code."""
    n = len(buf)
    i = pos
    while i <= n - 3:
        idx = buf.find(b"\x00\x00", i)
        if idx < 0 or idx > n - 3:
            return -1, 0
        if idx + 3 < n and buf[idx + 2] == 0 and buf[idx + 3] == 1:
            return idx, 4
        if buf[idx + 2] == 1:
            return idx, 3
        i = idx + 1
    return -1, 0


class H264AccessUnitAssembler:
    """
    Reassembles Annex-B H.264 NAL units into complete Access Units (1 full frame per packet)
    and pairs SPS+PPS into a single codec-config packet. Prevents multi-slice encoders from
    inflating FPS (e.g. 4 slices x 60fps = 240fps) or causing PrioritizedTransport to drop
    earlier slices of the same IDR keyframe.
    """

    def __init__(self, single_slice: bool = True):
        self.single_slice = single_slice
        self._pending_sps = None
        self._pending_pps = None
        self._au_buf = bytearray()
        self._au_is_idr = False

    def _flush_au(self, out: list):
        if self._au_buf:
            out.append(("frame", self._au_is_idr, bytes(self._au_buf)))
            self._au_buf.clear()
            self._au_is_idr = False

    def _flush_pending_csd(self, out: list):
        if self._pending_sps and self._pending_pps:
            out.append(("csd", self._pending_sps + self._pending_pps))
            self._pending_sps = None
            self._pending_pps = None
        elif self._pending_sps:
            out.append(("csd", self._pending_sps))
            self._pending_sps = None
        elif self._pending_pps:
            out.append(("csd", self._pending_pps))
            self._pending_pps = None

    def push_nal(self, raw_nal: bytes) -> list:
        out = []
        if len(raw_nal) <= 4:
            return out
        nal_type = raw_nal[4] & 0x1F
        if nal_type in (6, 12):
            # Skip SEI and filler NAL units (saves bandwidth and avoids Android 4.x MediaCodec quirks)
            return out
        if nal_type == 9:
            # Access Unit Delimiter marks end of previous frame
            self._flush_au(out)
            return out
        if nal_type == 7:
            self._flush_au(out)
            self._pending_sps = raw_nal
            self._pending_pps = None
            return out
        if nal_type == 8:
            self._flush_au(out)
            self._pending_pps = raw_nal
            if self._pending_sps is not None:
                self._flush_pending_csd(out)
            return out
        if nal_type in (1, 5):
            # In H.264 slice_header, first_mb_in_slice is ue(v); MSB=1 means value 0 (first slice of frame)
            is_first_slice = (len(raw_nal) > 5) and ((raw_nal[5] & 0x80) != 0)
            if not is_first_slice:
                self.single_slice = False
            if self._pending_sps or self._pending_pps:
                self._flush_au(out)
                self._flush_pending_csd(out)
            if self.single_slice and is_first_slice:
                self._flush_au(out)
                out.append(("frame", nal_type == 5, raw_nal))
                return out
            if is_first_slice and self._au_buf:
                self._flush_au(out)
            self._au_buf.extend(raw_nal)
            if nal_type == 5:
                self._au_is_idr = True
            return out
        return out

    def flush(self) -> list:
        out = []
        self._flush_pending_csd(out)
        self._flush_au(out)
        return out


def align_h264_dimensions(width: int, height: int) -> tuple:
    """Aligns dimensions to 16-pixel macroblock boundaries for legacy Android MediaCodec stability."""
    w = max(16, int(width) & ~15)
    h = max(16, int(height) & ~15)
    return (w, h)


def stream_h264_turbo(transport, state: MonitorState, injector: TouchInjector, max_w: int, max_h: int, fps: int, bitrate: str, match_res: bool, stop_event: threading.Event = None) -> str:
    """
    Streams zero-latency single-slice H.264 via ffmpeg piped rawvideo -> Annex-B Access Unit
    assembler -> tablet MediaCodec.
    Returns: 'reconfigure', 'switch_codec', 'stopped', 'encoder_failed', or 'transport_error'.
    """
    import mss

    saved_win_mode = None
    sct = None
    proc = None
    stderr_lines = deque(maxlen=6)

    def _is_stopped() -> bool:
        return state.stop_requested or (stop_event is not None and stop_event.is_set())

    try:
        sct = create_mss(mss)
        time.sleep(0.15)
        tablet_w, tablet_h, _ = state.consume_tablet_size()
        active_idx, monitor_rect, monitors = resolve_active_monitor(sct, state.get_index())

        if match_res:
            saved_win_mode = try_match_windows_monitor_resolution(monitor_rect, tablet_w, tablet_h, target_fps=fps)
            if saved_win_mode:
                time.sleep(0.18)
                sct.close()
                sct = create_mss(mss)
                active_idx, monitor_rect, monitors = resolve_active_monitor(sct, active_idx)

        sct.close()
        sct = None

        injector.update_rect(monitor_rect)
        raw_tw, raw_th = compute_effective_target(monitor_rect, max_w, max_h, tablet_w, tablet_h)
        target_w, target_h = align_h264_dimensions(raw_tw, raw_th)
        print_monitors_banner(monitors, active_idx, tablet_w, tablet_h, state)
        _send_ctrl(transport, pack_config(1, target_w, target_h, fps))

        ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
        gop_size = str(max(15, fps))
        h264_level = select_h264_level(target_w, target_h, fps)
        x264_params = "slices=1:sliced-threads=0:repeat-headers=1:annexb=1:aud=0:scenecut=0:rc-lookahead=0:sync-lookahead=0"
        cmd = [
            ffmpeg_bin, "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "bgr0",
            "-s", f"{monitor_rect['width']}x{monitor_rect['height']}",
            "-r", str(fps), "-i", "pipe:0",
            "-vf", f"scale={target_w}:{target_h}:flags=fast_bilinear",
            "-c:v", "libx264", "-profile:v", "baseline", "-level", h264_level,
            "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-tune", "zerolatency",
            "-x264-params", x264_params,
            "-bf", "0", "-threads", "1",
            "-b:v", bitrate, "-maxrate", bitrate, "-bufsize", bitrate,
            "-g", gop_size, "-keyint_min", gop_size,
            "-flush_packets", "1",
            "-f", "h264", "pipe:1"
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=_WIN_SUBPROCESS_FLAGS,
        )
        _register_child_proc(proc)
        state.emit_telemetry(
            "pipeline",
            codec="H264",
            detail=f"H.264 ffmpeg · {bitrate}",
            bitrate=bitrate,
            target_fps=fps,
            width=target_w,
            height=target_h,
            monitor=active_idx,
        )
        feed_box = LatestFrameMailbox()
        reconfigure_requested = [False]
        codec_switch_requested = [False]
        decoder_reset_requested = [False]
        grab_failed = [False]

        def drain_stderr():
            try:
                while proc.stderr is not None:
                    line = proc.stderr.readline()
                    if not line:
                        break
                    txt = line.decode("utf-8", errors="replace").strip()
                    if txt:
                        stderr_lines.append(txt)
            except Exception:
                pass

        def grab_frames():
            interval = 1.0 / max(1, fps)
            sct_feed = create_mss(mss)
            gdi_cap = WindowsFastGdiCapturer() if sys.platform == "win32" else None
            cur_rect = dict(monitor_rect)
            next_frame_t = time.perf_counter()
            fail_streak = 0
            try:
                while proc.poll() is None and not _is_stopped() and not feed_box.closed:
                    if state.consume_codec_toggle():
                        codec_switch_requested[0] = True
                        break
                    if state.consume_decoder_reset():
                        decoder_reset_requested[0] = True
                        break
                    if state.consume_fps_change():
                        reconfigure_requested[0] = True
                        break
                    _, _, tab_changed = state.consume_tablet_size()
                    rescan = state.consume_rescan()
                    if state.get_index() != active_idx or tab_changed or rescan:
                        reconfigure_requested[0] = True
                        break
                    shot = gdi_cap.grab(cur_rect) if (gdi_cap is not None and gdi_cap.enabled) else None
                    if shot is None:
                        try:
                            shot = sct_feed.grab(cur_rect)
                            fail_streak = 0
                        except Exception:
                            fail_streak += 1
                            if fail_streak >= 5:
                                grab_failed[0] = True
                                break
                            if _is_stopped():
                                break
                            time.sleep(0.12)
                            try:
                                sct_feed.close()
                            except Exception:
                                pass
                            sct_feed = create_mss(mss)
                            _, cur_rect, _ = resolve_active_monitor(sct_feed, active_idx)
                            continue
                    else:
                        fail_streak = 0

                    cursor = get_cursor_in_monitor(cur_rect)
                    frame_bytes = shot.bgra
                    if cursor is not None:
                        buf_arr = frame_bytes if isinstance(frame_bytes, bytearray) else bytearray(frame_bytes)
                        scale = compute_cursor_scale(cur_rect["width"], target_w, pre_resize=True)
                        paint_cursor_on_bgra(buf_arr, cur_rect["width"], cur_rect["height"], cursor[0], cursor[1], cursor[2], scale)
                        frame_bytes = buf_arr
                    feed_box.put(frame_bytes)

                    next_frame_t += interval
                    next_frame_t = sleep_until_deadline(next_frame_t, interval, fps > 60)
            except Exception as exc:
                stderr_lines.append(f"captura: {exc}")
                grab_failed[0] = True
            finally:
                if gdi_cap is not None:
                    gdi_cap.close()
                try:
                    sct_feed.close()
                except Exception:
                    pass
                feed_box.close()

        def write_pipe():
            try:
                while proc.poll() is None and not _is_stopped():
                    frame_bytes = feed_box.take(timeout=0.1)
                    if frame_bytes is None:
                        if feed_box.closed:
                            break
                        continue
                    proc.stdin.write(frame_bytes)
                    proc.stdin.flush()
            except Exception:
                pass
            finally:
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                except Exception:
                    pass

        err_thread = threading.Thread(target=drain_stderr, daemon=True)
        grab_thread = threading.Thread(target=grab_frames, daemon=True)
        write_thread = threading.Thread(target=write_pipe, daemon=True)
        err_thread.start()
        grab_thread.start()
        write_thread.start()

        buf = bytearray()
        assembler = H264AccessUnitAssembler(single_slice=True)
        frames = 0
        total_sent_frames = 0
        total_bytes = 0
        t_stat = time.perf_counter()

        def _dispatch_events(events: list):
            nonlocal frames, total_sent_frames, total_bytes, t_stat
            for ev in events:
                if ev[0] == "csd":
                    pkt = pack_packet(TYPE_H264_NAL, FLAG_CODEC_CONFIG, ev[1])
                    _send_h264_pkt(transport, pkt, is_config=True)
                    total_bytes += len(pkt)
                else:
                    is_kf, au_bytes = ev[1], ev[2]
                    flags = FLAG_KEYFRAME if is_kf else 0
                    pkt = pack_packet(TYPE_H264_NAL, flags, au_bytes)
                    _send_h264_pkt(transport, pkt, is_keyframe=is_kf)
                    total_bytes += len(pkt)
                    frames += 1
                    total_sent_frames += 1
                    now = time.perf_counter()
                    stat_interval = 0.5 if state.telemetry_callback is not None else 2.0
                    if now - t_stat >= stat_interval:
                        dt = max(1e-6, now - t_stat)
                        real_fps = frames / dt
                        mbps = (total_bytes * 8) / (dt * 1_000_000)
                        dropped = transport.consume_dropped_video() if hasattr(transport, "consume_dropped_video") else 0
                        latency_ms = state.get_latency_ms()
                        if state.telemetry_callback is not None:
                            state.emit_telemetry(
                                "stats",
                                fps=real_fps,
                                mbps=mbps,
                                width=target_w,
                                height=target_h,
                                monitor=active_idx,
                                dropped=dropped,
                                latency_ms=latency_ms,
                                codec="H264",
                                detail=f"H.264 ffmpeg · {bitrate}",
                                target_fps=fps,
                            )
                        else:
                            drop_txt = f" | omitidos={dropped}" if dropped > 0 else ""
                            lat_txt = f" | {latency_ms:.1f}ms" if latency_ms is not None else ""
                            print(f"\r[Monitor {active_idx} H264] {target_w}x{target_h} | {real_fps:.1f} FPS | {mbps:.2f} Mbps{lat_txt}{drop_txt}   ", end="")
                            _safe_stdout_flush()
                        frames = 0
                        total_bytes = 0
                        t_stat = now

        read_stdout = getattr(proc.stdout, "read1", proc.stdout.read)
        while not _is_stopped() and not decoder_reset_requested[0]:
            if hasattr(transport, "raise_if_broken"):
                transport.raise_if_broken()
            chunk = read_stdout(65536)
            if not chunk or decoder_reset_requested[0]:
                break
            buf.extend(chunk)
            while True:
                first, sc_len1 = _find_annexb_start(buf, 0)
                if first < 0:
                    break
                second, _sc_len2 = _find_annexb_start(buf, first + sc_len1)
                if second < 0:
                    break
                nal_body = bytes(buf[first + sc_len1:second])
                del buf[:second]
                if nal_body:
                    _dispatch_events(assembler.push_nal(b"\x00\x00\x00\x01" + nal_body))

        if not decoder_reset_requested[0]:
            # Flush trailing NAL if EOF reached cleanly
            first, sc_len1 = _find_annexb_start(buf, 0)
            if first >= 0 and len(buf) > first + sc_len1:
                _dispatch_events(assembler.push_nal(b"\x00\x00\x00\x01" + bytes(buf[first + sc_len1:])))
            _dispatch_events(assembler.flush())

        feed_box.close()
        grab_thread.join(timeout=0.8)
        write_thread.join(timeout=0.8)
        err_thread.join(timeout=0.3)
        if hasattr(transport, "is_broken") and transport.is_broken():
            return "transport_error"
        if _is_stopped():
            return "stopped"
        if decoder_reset_requested[0]:
            if proc is not None:
                terminate_child_proc(proc, timeout=1.2)
                proc = None
            flushed = transport.flush_video_buffers() if hasattr(transport, "flush_video_buffers") else 0
            _send_ctrl(transport, pack_config(1, target_w, target_h, fps, flush_decoder=True))
            state.emit_telemetry("buffer_reset", codec="H264", flushed=flushed)
            print(f"\n-> Bufer H.264 reiniciado (descartados={flushed}).")
            return "reconfigure"
        if codec_switch_requested[0]:
            return "switch_codec"
        if reconfigure_requested[0]:
            return "reconfigure"
        if grab_failed[0] or total_sent_frames == 0 or (proc.poll() is not None and proc.returncode != 0):
            if stderr_lines:
                print(f"\n[H.264] ffmpeg reporto: {' | '.join(stderr_lines)}")
            return "encoder_failed"
        return "reconfigure"
    except Exception as exc:
        if hasattr(transport, "is_broken") and transport.is_broken():
            return "transport_error"
        print(f"\n[H.264] Error inesperado en encoder: {exc}")
        return "encoder_failed"
    finally:
        if sct is not None:
            try:
                sct.close()
            except Exception:
                pass
        if proc is not None:
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            terminate_child_proc(proc, timeout=1.5)
        restore_windows_monitor_resolution(saved_win_mode)


def _stage_bundled_platform_tools(src_dir: str):
    """
    Copies bundled adb.exe + WinUSB DLLs from PyInstaller's temporary _MEIPASS folder
    into a persistent %LOCALAPPDATA%\\Screendroid\\platform-tools cache so the background
    adb daemon never locks _MEIxxxx cleanup when ScreendroidHost.exe exits.
    """
    src_adb = os.path.join(src_dir, "adb.exe")
    if not os.path.isfile(src_adb):
        return None
    local_app = os.environ.get("LOCALAPPDATA", "")
    if not local_app:
        return src_adb
    cache_dir = os.path.join(local_app, "Screendroid", "platform-tools")
    cached_adb = os.path.join(cache_dir, "adb.exe")
    try:
        os.makedirs(cache_dir, exist_ok=True)
        for fname in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll"):
            src_f = os.path.join(src_dir, fname)
            dst_f = os.path.join(cache_dir, fname)
            if not os.path.isfile(src_f):
                continue
            if os.path.isfile(dst_f) and os.path.getsize(dst_f) == os.path.getsize(src_f):
                continue
            try:
                shutil.copy2(src_f, dst_f)
            except PermissionError:
                # Existing adb.exe daemon is already running from cache_dir — keep using it.
                pass
        if os.path.isfile(cached_adb) and os.path.isfile(os.path.join(cache_dir, "AdbWinApi.dll")):
            return cached_adb
    except Exception:
        pass
    return src_adb


def find_adb_executable(prefer_bundled: bool = True):
    """
    Finds adb reliably. In frozen ScreendroidHost.exe (or prefer_bundled=True),
    prefers the bundled Google platform-tools binary first so outdated PATH adb.exe
    installations never conflict with Screendroid.
    """
    is_frozen = bool(getattr(sys, "frozen", False))
    if sys.platform == "win32" and (is_frozen or prefer_bundled):
        exe_dir = os.path.dirname(sys.executable) if is_frozen else os.path.dirname(os.path.abspath(__file__))
        local_candidates = [
            os.path.join(exe_dir, "adb.exe"),
            os.path.join(exe_dir, "platform-tools", "adb.exe"),
        ]
        for cand in local_candidates:
            if cand and os.path.isfile(cand):
                return cand

        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            for sub in (os.path.join(meipass, "platform-tools"), meipass):
                staged = _stage_bundled_platform_tools(sub)
                if staged:
                    return staged

    found = shutil.which("adb")
    if found:
        return found
    if sys.platform == "win32":
        exe_dir = os.path.dirname(sys.executable) if is_frozen else os.path.dirname(os.path.abspath(__file__))
        local_candidates = [
            os.path.join(exe_dir, "adb.exe"),
            os.path.join(exe_dir, "platform-tools", "adb.exe"),
        ]
        for cand in local_candidates:
            if cand and os.path.isfile(cand):
                return cand

        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            for sub in (os.path.join(meipass, "platform-tools"), meipass):
                staged = _stage_bundled_platform_tools(sub)
                if staged:
                    return staged

        local_app = os.environ.get("LOCALAPPDATA", "")
        user_prof = os.environ.get("USERPROFILE", "")
        candidates = [
            os.path.join(local_app, "Screendroid", "platform-tools", "adb.exe"),
            os.path.join(local_app, "Android", "Sdk", "platform-tools", "adb.exe"),
            os.path.join(user_prof, "AppData", "Local", "Android", "Sdk", "platform-tools", "adb.exe"),
            r"C:\Android\platform-tools\adb.exe",
            r"C:\platform-tools\adb.exe",
        ]
        for cand in candidates:
            if cand and os.path.isfile(cand):
                return cand
    return None


def parse_adb_devices_output(raw_text: str) -> list:
    """Parses `adb devices -l` into structured entries without touching unrelated devices."""
    devices = []
    for raw_line in (raw_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0].strip()
        state = parts[1].strip().lower()
        if state == "no" and len(parts) > 2 and parts[2].lower() == "permissions":
            state = "no permissions"
            parts = [parts[0], state] + parts[3:]
        meta = {}
        for tok in parts[2:]:
            if ":" in tok:
                k, v = tok.split(":", 1)
                meta[k.strip()] = v.strip()
        raw_model = meta.get("model") or meta.get("device") or meta.get("product") or ""
        clean_model = raw_model.replace("_", " ").strip() or "Android"
        status_map = {
            "device": "Listo",
            "unauthorized": "Autorizar USB en pantalla",
            "offline": "Sin respuesta (offline)",
            "authorizing": "Autorizando USB...",
            "no permissions": "Sin permisos USB",
            "recovery": "Modo Recovery",
            "sideload": "Modo Sideload",
        }
        status_label = status_map.get(state, state or "Desconocido")
        devices.append({
            "serial": serial,
            "state": state,
            "ready": (state == "device"),
            "model": clean_model,
            "product": meta.get("product", ""),
            "usb_port": normalize_usb_port(meta.get("usb", "")),
            "transport_id": meta.get("transport_id", ""),
            "status_label": status_label,
            "display_label": f"{clean_model} · {serial}",
        })
    return devices


# ---- Persistent Local Host Config & Private ADB Server Isolation ----
DEFAULT_PRIVATE_ADB_PORT = 5039
PRIVATE_ADB_PORT_RANGE = tuple(range(5039, 5050))
RECONNECT_BACKOFF_SECONDS = (0.25, 0.5, 1.0, 1.5)

_active_adb_server_port = None
_adb_port_lock = threading.Lock()
_adb_shutdown_event = threading.Event()
_child_procs_lock = threading.Lock()
_active_child_procs = set()


def begin_adb_shutdown():
    """Prevents any background scan or reconnect thread from spawning a new ADB daemon during shutdown."""
    _adb_shutdown_event.set()


def reset_adb_shutdown():
    _adb_shutdown_event.clear()


def is_adb_shutting_down() -> bool:
    return _adb_shutdown_event.is_set()


def _register_child_proc(proc):
    if proc is None:
        return
    with _child_procs_lock:
        _active_child_procs.add(proc)


def _unregister_child_proc(proc):
    if proc is None:
        return
    with _child_procs_lock:
        _active_child_procs.discard(proc)


def terminate_child_proc(proc, timeout: float = 1.2):
    """Gracefully terminates a tracked subprocess, falling back to force kill if it lingers."""
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=0.8)
                except Exception:
                    pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    finally:
        _unregister_child_proc(proc)


def kill_all_child_procs(timeout: float = 1.0) -> int:
    """Terminates and force-kills every tracked child process (e.g. ffmpeg) opened by Screendroid."""
    with _child_procs_lock:
        procs = list(_active_child_procs)
    count = 0
    for proc in procs:
        terminate_child_proc(proc, timeout=timeout)
        count += 1
    return count


def parse_netstat_listening_pids(output: str, port: int) -> list:
    """Parses `netstat -ano -p TCP` output and returns unique PIDs listening on `port`."""
    target_port = int(port)
    if target_port == 5037 or target_port <= 0:
        return []
    suffix = f":{target_port}"
    pids = []
    seen = set()
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line or not line.upper().startswith("TCP"):
            continue
        parts = line.split()
        if len(parts) < 5:
            continue
        local_addr = parts[1].strip()
        foreign_addr = parts[2].strip()
        state = parts[3].strip().upper()
        pid_str = parts[4].strip()
        is_listening = (state in ("LISTENING", "ESCUCHANDO") or foreign_addr.endswith(":0"))
        if not is_listening or not local_addr.endswith(suffix):
            continue
        # Guard against matching e.g. :50390 when searching for :5039
        if not pid_str.isdigit():
            continue
        pid = int(pid_str)
        if pid > 0 and pid not in seen:
            seen.add(pid)
            pids.append(pid)
    return pids


def find_listening_pids_for_port(port: int) -> list:
    """Finds PIDs listening on Screendroid's private TCP port (never 5037) on Windows."""
    target_port = int(port)
    if target_port == 5037 or sys.platform != "win32":
        return []
    try:
        res = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True,
            text=True,
            timeout=3.0,
            creationflags=_WIN_SUBPROCESS_FLAGS,
        )
        if res.returncode == 0:
            return parse_netstat_listening_pids(res.stdout, target_port)
    except Exception:
        pass
    return []


def _get_screendroid_owned_adb_paths(adb_exe: str = None) -> list:
    """Returns canonical paths of ADB binaries owned exclusively by Screendroid (never system SDK paths)."""
    paths = []
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            paths.append(os.path.join(local_app, "Screendroid", "platform-tools", "adb.exe"))
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            paths.append(os.path.join(meipass, "platform-tools", "adb.exe"))
            paths.append(os.path.join(meipass, "adb.exe"))
        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(sys.executable)
            paths.append(os.path.join(exe_dir, "platform-tools", "adb.exe"))
            paths.append(os.path.join(exe_dir, "adb.exe"))
    if adb_exe:
        low = os.path.normpath(adb_exe).lower()
        if "screendroid" in low:
            paths.append(adb_exe)
    unique = []
    seen = set()
    for p in paths:
        norm = os.path.normcase(os.path.normpath(p))
        if norm not in seen:
            seen.add(norm)
            unique.append(os.path.normpath(p))
    return unique


def _force_kill_pid_windows(pid: int) -> bool:
    if sys.platform != "win32" or int(pid) <= 0:
        return False
    try:
        res = subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(int(pid))],
            capture_output=True,
            text=True,
            timeout=3.0,
            creationflags=_WIN_SUBPROCESS_FLAGS,
        )
        return res.returncode == 0
    except Exception:
        return False


def _kill_screendroid_bundled_adb_windows(adb_exe: str = None) -> int:
    """Force-stops only adb.exe instances launched from Screendroid's own staged/bundled folder."""
    if sys.platform != "win32":
        return 0
    owned_paths = _get_screendroid_owned_adb_paths(adb_exe=adb_exe)
    if not owned_paths:
        return 0
    quoted = ",".join("'" + p.replace("'", "''") + "'" for p in owned_paths)
    ps_cmd = (
        f"$targets = @({quoted}); "
        "$killed = 0; "
        "Get-Process -Name 'adb' -ErrorAction SilentlyContinue | ForEach-Object { "
        "  try { "
        "    if ($_.Path -and ($targets -contains $_.Path)) { "
        "      Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue; "
        "      $killed++ "
        "    } "
        "  } catch {} "
        "}; "
        "Write-Output $killed"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=4.0,
            creationflags=_WIN_SUBPROCESS_FLAGS,
        )
        if res.returncode == 0:
            txt = (res.stdout or "").strip().splitlines()
            if txt and txt[-1].strip().isdigit():
                return int(txt[-1].strip())
    except Exception:
        pass
    return 0


def get_host_config_path() -> str:
    """Returns the per-user persistent config path for Screendroid host preferences."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("USERPROFILE") or os.path.expanduser("~")
        return os.path.join(base, "Screendroid", "host_config.json")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "screendroid", "host_config.json")


def load_host_config(path: str = None) -> dict:
    import json as _json
    cfg_path = path or get_host_config_path()
    defaults = {
        "pinned_serial": None,
        "pinned_model": None,
        "pinned_usb_port": None,
        "preferred_adb_port": DEFAULT_PRIVATE_ADB_PORT,
        "preferred_mode": "adb",
    }
    try:
        if os.path.isfile(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as fh:
                raw = _json.load(fh)
            if isinstance(raw, dict):
                pinned = raw.get("pinned_serial")
                defaults["pinned_serial"] = (str(pinned).strip() or None) if pinned else None
                model = raw.get("pinned_model")
                defaults["pinned_model"] = (str(model).strip() or None) if model else None
                usb_port = raw.get("pinned_usb_port")
                defaults["pinned_usb_port"] = normalize_usb_port(usb_port) or None
                try:
                    p = int(raw.get("preferred_adb_port", DEFAULT_PRIVATE_ADB_PORT))
                    if 1024 <= p <= 65535 and p != 5037:
                        defaults["preferred_adb_port"] = p
                except Exception:
                    pass
                mode = str(raw.get("preferred_mode", "adb")).strip().lower()
                if mode in ("adb", "tcp", "udp", "aoa"):
                    defaults["preferred_mode"] = mode
    except Exception:
        pass
    return defaults


def save_host_config(config: dict, path: str = None) -> bool:
    import json as _json
    cfg_path = path or get_host_config_path()
    try:
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        payload = {
            "pinned_serial": (str(config.get("pinned_serial") or "").strip() or None),
            "pinned_model": (str(config.get("pinned_model") or "").strip() or None),
            "pinned_usb_port": normalize_usb_port(config.get("pinned_usb_port")) or None,
            "preferred_adb_port": int(config.get("preferred_adb_port") or DEFAULT_PRIVATE_ADB_PORT),
            "preferred_mode": str(config.get("preferred_mode") or "adb").strip().lower(),
        }
        tmp_path = cfg_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as fh:
            _json.dump(payload, fh, indent=2, ensure_ascii=False)
        os.replace(tmp_path, cfg_path)
        return True
    except Exception:
        return False


def update_host_config(path: str = None, **kwargs) -> dict:
    cfg = load_host_config(path=path)
    cfg.update(kwargs)
    save_host_config(cfg, path=path)
    return cfg


def clear_pinned_device(path: str = None) -> dict:
    return update_host_config(path=path, pinned_serial=None, pinned_model=None, pinned_usb_port=None)


def _is_tcp_port_free(port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except Exception:
            pass


def set_active_adb_server_port(port: int):
    global _active_adb_server_port
    p = int(port)
    if p == 5037:
        raise ValueError("El puerto 5037 esta reservado al servidor ADB global; usa un puerto privado.")
    with _adb_port_lock:
        _active_adb_server_port = p


def get_active_adb_server_port(preferred_port: int = None) -> int:
    global _active_adb_server_port
    with _adb_port_lock:
        if preferred_port is not None:
            p = int(preferred_port)
            if p != 5037 and 1024 <= p <= 65535:
                _active_adb_server_port = p
                return p
        if _active_adb_server_port is not None and _active_adb_server_port != 5037:
            return _active_adb_server_port
    return resolve_private_adb_port(preferred_port=preferred_port or DEFAULT_PRIVATE_ADB_PORT)


def resolve_private_adb_port(preferred_port: int = DEFAULT_PRIVATE_ADB_PORT) -> int:
    """
    Selects a dedicated private ADB server port (never global 5037) so IDEs and other
    Android tools can never restart or kill Screendroid's tunnel.
    """
    global _active_adb_server_port
    with _adb_port_lock:
        if _active_adb_server_port is not None and _active_adb_server_port != 5037:
            return _active_adb_server_port
        candidates = []
        try:
            pref = int(preferred_port)
            if 1024 <= pref <= 65535 and pref != 5037:
                candidates.append(pref)
        except Exception:
            pass
        for p in PRIVATE_ADB_PORT_RANGE:
            if p not in candidates and p != 5037:
                candidates.append(p)
        for p in candidates:
            if _is_tcp_port_free(p):
                _active_adb_server_port = p
                return p
        fallback = DEFAULT_PRIVATE_ADB_PORT
        _active_adb_server_port = fallback
        return fallback


def find_free_local_port(preferred: int = 0) -> int:
    """Allocates a free ephemeral localhost TCP port for isolated `adb forward` bindings."""
    if preferred and 1024 <= int(preferred) <= 65535 and _is_tcp_port_free(int(preferred)):
        return int(preferred)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        try:
            sock.close()
        except Exception:
            pass


def build_adb_env(adb_server_port: int = None) -> dict:
    """Builds an isolated environment preserving user ~/.android keys while pinning private ADB port and disabling mDNS/emulator scans."""
    port = int(adb_server_port or get_active_adb_server_port())
    env = os.environ.copy()
    env["ANDROID_ADB_SERVER_PORT"] = str(port)
    env["ADB_LOCAL_TRANSPORT_MAX_PORT"] = "0"
    env["ADB_MDNS"] = "0"
    env["ADB_MDNS_AUTO_CONNECT"] = ""
    return env


def build_adb_cmd(
    adb_bin: str,
    *args,
    adb_server_port: int = None,
    serial: str = None,
    transport_id: str = None,
) -> list:
    """Constructs an ADB CLI invocation strictly isolated to Screendroid's private port and transport_id (preferred) or serial."""
    port = int(adb_server_port or get_active_adb_server_port())
    cmd = [adb_bin, "-P", str(port)]
    tid = (str(transport_id).strip() if transport_id is not None else "")
    if tid:
        cmd.extend(["-t", tid])
    elif serial:
        cmd.extend(["-s", str(serial)])
    cmd.extend([str(a) for a in args])
    return cmd


def scan_adb_devices(adb_bin: str = None, timeout: float = 6.0, adb_server_port: int = None) -> list:
    """Queries connected ADB devices on Screendroid's private ADB server with cold-start auto-retry."""
    if is_adb_shutting_down():
        return []
    adb_exe = adb_bin or find_adb_executable(prefer_bundled=True)
    if not adb_exe:
        return []
    port = int(adb_server_port or get_active_adb_server_port())
    adb_dir = os.path.dirname(adb_exe) or None
    cmd = build_adb_cmd(adb_exe, "devices", "-l", adb_server_port=port)
    env = build_adb_env(port)
    for attempt in (1, 2):
        if is_adb_shutting_down():
            return []
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout if attempt == 1 else 3.5,
                cwd=adb_dir,
                env=env,
                creationflags=_WIN_SUBPROCESS_FLAGS,
            )
            if res.returncode == 0:
                return parse_adb_devices_output(res.stdout)
            time.sleep(0.35)
        except subprocess.TimeoutExpired:
            time.sleep(0.35)
        except Exception:
            break
    return []


def resolve_adb_target(
    adb_bin: str,
    selected_serial: str = None,
    adb_server_port: int = None,
    preferred_usb_port: str = None,
) -> tuple:
    """
    Strictly resolves the target serial and physical USB port for ADB operations.
    When selected_serial is provided, NEVER falls back to or touches other devices.
    When duplicate serials exist, prefers the one on preferred_usb_port.
    """
    devices = scan_adb_devices(adb_bin=adb_bin, adb_server_port=adb_server_port)
    target = (selected_serial or "").strip() or None
    pref_port = normalize_usb_port(preferred_usb_port) or None

    if target:
        matches = [d for d in devices if d["serial"] == target]
        if not matches:
            raise RuntimeError(f"Dispositivo elegido ({target}) no detectado por USB")
        match = None
        if pref_port and len(matches) > 1:
            match = next((d for d in matches if (d.get("usb_port") or "").strip() == pref_port), None)
        if match is None:
            match = next((d for d in matches if d.get("ready")), matches[0])
        if match["state"] == "unauthorized":
            raise RuntimeError(
                f"Dispositivo '{match['model']}' ({target}) sin autorizacion: unauthorized"
            )
        if match["state"] == "offline":
            raise RuntimeError(
                f"Dispositivo '{match['model']}' ({target}) sin respuesta: offline"
            )
        if not match["ready"]:
            raise RuntimeError(
                f"Dispositivo '{match['model']}' ({target}) no disponible ({match['state']})"
            )
        return target, match

    if not devices:
        raise RuntimeError("no devices/emulators found")
    if len(devices) == 1:
        only = devices[0]
        if only["state"] == "unauthorized":
            raise RuntimeError("device unauthorized")
        if only["state"] == "offline":
            raise RuntimeError("device offline")
        if not only["ready"]:
            raise RuntimeError(f"device {only['state']}")
        return only["serial"], only

    if pref_port:
        port_matches = [d for d in devices if (d.get("usb_port") or "").strip() == pref_port]
        if len(port_matches) == 1:
            only = port_matches[0]
            if only["state"] == "unauthorized":
                raise RuntimeError("device unauthorized")
            if only["state"] == "offline":
                raise RuntimeError("device offline")
            if not only["ready"]:
                raise RuntimeError(f"device {only['state']}")
            return only["serial"], only

    raise RuntimeError(
        "more than one device/emulator (selecciona un dispositivo especifico o usa --serial)"
    )


def remove_adb_forward(
    port: int,
    serial: str = None,
    adb_bin: str = None,
    adb_server_port: int = None,
) -> bool:
    """Removes the TCP forward rule strictly on `serial` inside Screendroid's private ADB server."""
    if not serial:
        return False
    adb_exe = adb_bin or find_adb_executable(prefer_bundled=True)
    if not adb_exe:
        return False
    srv_port = int(adb_server_port or get_active_adb_server_port())
    try:
        adb_dir = os.path.dirname(adb_exe) or None
        cmd = build_adb_cmd(
            adb_exe, "forward", "--remove", f"tcp:{int(port)}",
            adb_server_port=srv_port, serial=serial,
        )
        subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=3.0,
            cwd=adb_dir,
            env=build_adb_env(srv_port),
            creationflags=_WIN_SUBPROCESS_FLAGS,
        )
        return True
    except Exception:
        return False


def kill_adb_server(
    adb_bin: str = None,
    timeout: float = 3.5,
    adb_server_port: int = None,
    force_fallback: bool = True,
) -> bool:
    """
    Terminates ONLY Screendroid's private ADB server (never system port 5037).
    On Windows, verifies the private port is released and force-kills any lingering
    PID listening on that port or running from Screendroid's staged platform-tools folder.
    """
    adb_exe = adb_bin or find_adb_executable(prefer_bundled=True)
    srv_port = int(adb_server_port or get_active_adb_server_port())
    if srv_port == 5037:
        return False
    killed_gracefully = False
    if adb_exe:
        try:
            adb_dir = os.path.dirname(adb_exe) or None
            cmd = build_adb_cmd(adb_exe, "kill-server", adb_server_port=srv_port)
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=adb_dir,
                env=build_adb_env(srv_port),
                creationflags=_WIN_SUBPROCESS_FLAGS,
            )
            killed_gracefully = (res.returncode == 0)
        except Exception:
            killed_gracefully = False

    if not force_fallback:
        return killed_gracefully

    # Brief wait for OS socket release
    for _ in range(5):
        if _is_tcp_port_free(srv_port):
            break
        time.sleep(0.08)

    # Force-kill any PID still holding Screendroid's private ADB port (never 5037)
    if not _is_tcp_port_free(srv_port):
        for pid in find_listening_pids_for_port(srv_port):
            _force_kill_pid_windows(pid)
        for _ in range(5):
            if _is_tcp_port_free(srv_port):
                break
            time.sleep(0.08)

    # Final Windows safety sweep strictly for Screendroid's own staged/bundled adb.exe
    if sys.platform == "win32":
        _kill_screendroid_bundled_adb_windows(adb_exe=adb_exe)

    return killed_gracefully or _is_tcp_port_free(srv_port)


def cleanup_owned_processes(adb_bin: str = None, adb_server_port: int = None, bound_adb=None) -> bool:
    """Blocks respawns, terminates tracked child processes (ffmpeg), removes our forward rule, and kills private ADB."""
    begin_adb_shutdown()
    kill_all_child_procs(timeout=1.0)
    srv_port = int(adb_server_port or get_active_adb_server_port())
    if bound_adb is not None:
        try:
            b_adb, b_serial, b_port = bound_adb[:3]
            b_srv = bound_adb[3] if len(bound_adb) >= 4 else srv_port
            remove_adb_forward(b_port, serial=b_serial, adb_bin=b_adb, adb_server_port=b_srv)
        except Exception:
            pass
    return kill_adb_server(adb_bin=adb_bin, timeout=2.5, adb_server_port=srv_port, force_fallback=True)


def restart_private_adb_server(adb_bin: str = None, adb_server_port: int = None, timeout: float = 5.0) -> bool:
    """Cleanly restarts ONLY Screendroid's private ADB daemon without touching IDEs or ESP32 serial ports."""
    if is_adb_shutting_down():
        return False
    adb_exe = adb_bin or find_adb_executable(prefer_bundled=True)
    if not adb_exe:
        return False
    srv_port = int(adb_server_port or get_active_adb_server_port())
    kill_adb_server(adb_bin=adb_exe, timeout=3.0, adb_server_port=srv_port, force_fallback=True)
    if is_adb_shutting_down():
        return False
    time.sleep(0.25)
    try:
        adb_dir = os.path.dirname(adb_exe) or None
        cmd = build_adb_cmd(adb_exe, "start-server", adb_server_port=srv_port)
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=adb_dir,
            env=build_adb_env(srv_port),
            creationflags=_WIN_SUBPROCESS_FLAGS,
        )
        return res.returncode == 0
    except Exception:
        return False


def _run_adb_forward_strict(
    adb_bin: str,
    local_port: int,
    device_port: int,
    adb_srv_port: int,
    target_serial: str,
    transport_id: str = "",
):
    """Binds `adb forward` using `-t <transport_id>` when available, falling back to `-s <serial>` if unsupported."""
    adb_dir = os.path.dirname(adb_bin) or None
    env = build_adb_env(adb_srv_port)
    attempts = []
    if transport_id:
        attempts.append(build_adb_cmd(
            adb_bin, "forward", f"tcp:{local_port}", f"tcp:{device_port}",
            adb_server_port=adb_srv_port, transport_id=transport_id,
        ))
    attempts.append(build_adb_cmd(
        adb_bin, "forward", f"tcp:{local_port}", f"tcp:{device_port}",
        adb_server_port=adb_srv_port, serial=target_serial,
    ))
    last_exc = None
    for idx, fwd_cmd in enumerate(attempts):
        try:
            subprocess.run(
                fwd_cmd,
                check=True,
                timeout=12,
                capture_output=True,
                text=True,
                cwd=adb_dir,
                env=env,
                creationflags=_WIN_SUBPROCESS_FLAGS,
            )
            return
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"adb forward tardo mas de 12s en responder ({target_serial})")
        except subprocess.CalledProcessError as exc:
            last_exc = exc
            detail = (exc.stderr or exc.stdout or "").strip().lower()
            can_fallback = (
                idx == 0
                and len(attempts) > 1
                and any(k in detail for k in ("unknown option", "invalid option", "unrecognized", "transport"))
            )
            if can_fallback:
                continue
            break
    detail = ((last_exc.stderr or last_exc.stdout or "").strip() if last_exc else "") or "sin dispositivo ADB autorizado"
    raise RuntimeError(f"adb forward fallo en {target_serial} ({detail})")


def connect_transport(args, state: MonitorState = None):
    if args.mode == "adb":
        if is_adb_shutting_down():
            raise EOFError("Cerrando Screendroid")
        adb_bin = find_adb_executable(prefer_bundled=True)
        if not adb_bin:
            raise RuntimeError("No se encontro 'adb' en PATH ni incluido en platform-tools (instala Android Platform-Tools)")

        adb_srv_port = get_active_adb_server_port(getattr(args, "adb_port", None))
        requested_serial = state.get_target_serial() if state is not None else getattr(args, "serial", None)
        requested_usb_port = state.get_target_usb_port() if state is not None else getattr(args, "usb_port", None)
        target_serial, dev_info = resolve_adb_target(
            adb_bin,
            requested_serial,
            adb_server_port=adb_srv_port,
            preferred_usb_port=requested_usb_port,
        )
        usb_port = (dev_info.get("usb_port") or "").strip()
        transport_id = (dev_info.get("transport_id") or "").strip()
        device_port = int(args.port)
        local_port = find_free_local_port()

        # Bind a brand-new ephemeral localhost port strictly to transport_id/serial inside our private ADB server
        _run_adb_forward_strict(
            adb_bin=adb_bin,
            local_port=local_port,
            device_port=device_port,
            adb_srv_port=adb_srv_port,
            target_serial=target_serial,
            transport_id=transport_id,
        )

        if state is not None:
            state.set_target_serial(target_serial)
            if usb_port:
                state.set_target_usb_port(usb_port)
            state.emit_telemetry(
                "adb_bound",
                serial=target_serial,
                port=local_port,
                device_port=device_port,
                adb_bin=adb_bin,
                adb_server_port=adb_srv_port,
                transport_id=transport_id,
                usb_port=usb_port,
            )
        print(
            f"[USB Fijado] Puerto fisico {usb_port or 'N/D'} | transport_id={transport_id or 'N/D'} "
            f"| serial={target_serial} | ADB :{adb_srv_port} -> local :{local_port}"
        )
        return TcpTransport("127.0.0.1", local_port), (adb_bin, target_serial, local_port, adb_srv_port)
    elif args.mode == "tcp":
        return TcpTransport(args.host, args.port), None
    elif args.mode == "udp":
        return UdpTransport(args.host, args.port), None
    else:
        requested_serial = state.get_target_serial() if state is not None else getattr(args, "serial", None)
        requested_usb_port = state.get_target_usb_port() if state is not None else getattr(args, "usb_port", None)
        blocked_cb = (
            (lambda msg: state.emit_telemetry("aoa_blocked", message=msg))
            if state is not None
            else None
        )
        aoa = AoaTransport(
            target_serial=requested_serial,
            blocked_log_callback=blocked_cb,
            target_usb_port=requested_usb_port,
        )
        if state is not None and aoa.usb_port_path:
            state.set_target_usb_port(aoa.usb_port_path)
        if state is not None:
            state.emit_telemetry(
                "usb_bound",
                serial=requested_serial or "",
                usb_port=aoa.usb_port_path,
                mode="aoa",
            )
        print(f"[USB Fijado AOA] Puerto fisico {aoa.usb_port_path or 'N/D'} | serial={requested_serial or 'auto'}")
        return aoa, None


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Screendroid PC Host (Video Multi-Hilo + Cursor + Audio Bidireccional)")
    parser.add_argument("--mode", choices=["adb", "tcp", "udp", "aoa"], default="adb")
    parser.add_argument("--serial", default=None, help="Serial exacto del dispositivo Android para aislar ADB/AOA")
    parser.add_argument("--usb-port", default=None, help="Puerto USB fisico exacto (ej. usb:1-3.2) para fijar la tablet")
    parser.add_argument("--adb-port", type=int, default=None, help="Puerto privado para el servidor ADB aislado (por defecto 5039)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=27183)
    parser.add_argument("--monitor", type=int, default=2, help="Monitor inicial por defecto (2=segundo monitor)")
    parser.add_argument("--target-res", default="auto", help="auto (usa resolucion de tablet), 1280x800, 1024x600, native")
    parser.add_argument("--no-match-res", action="store_true", help="No cambiar resolucion de Monitor 2 en Windows")
    parser.add_argument("--codec", choices=["auto", "mjpeg", "h264"], default="auto")
    parser.add_argument("--fps", type=int, default=60, help="Objetivo de FPS (15-240; prueba 90 o 120 en modo experimental)")
    parser.add_argument("--preset-120", action="store_true", help="Activa perfil experimental 120 FPS (calidad MJPEG 38 / H.264 6000k)")
    parser.add_argument("--quality", type=int, default=None, help="Calidad Turbo MJPEG (1-100, menor=mas FPS; por defecto 50 o 38 en 120 FPS)")
    parser.add_argument("--bitrate", default=None, help="Bitrate H.264 (por defecto 2500k o 6000k en 120 FPS)")
    parser.add_argument("--no-audio", action="store_true", help="Desactivar salida de audio del PC hacia la tablet")
    parser.add_argument("--no-win-volume", action="store_true", help="Ignorar control de volumen/mute nativo de Windows (siempre 100%%)")
    parser.add_argument("--audio-device", type=int, default=None, help="Indice de dispositivo Windows a capturar hacia la tablet")
    parser.add_argument("--mic-out", choices=["auto", "cable", "speaker", "none"], default="auto", help="Destino en PC para el microfono de la tablet")
    parser.add_argument("--mic-device", type=int, default=None, help="Indice de dispositivo de salida audio para microfono tablet")
    parser.add_argument("--mic-wav", default=None, help="Guardar audio del microfono de la tablet en archivo .wav")
    parser.add_argument("--list-audio", action="store_true", help="Listar dispositivos de audio disponibles y salir")
    return parser


def run_host(
    args,
    state: MonitorState = None,
    enable_key_listener: bool = True,
    show_banner: bool = True,
    cleanup_adb_on_exit: bool = False,
):
    if show_banner:
        print_startup_banner()

    adb_srv_port = get_active_adb_server_port(getattr(args, "adb_port", None)) if args.mode == "adb" else None
    initial_fps = 120 if args.preset_120 else max(15, min(240, int(args.fps)))
    max_w, max_h = parse_resolution(args.target_res)
    h264_available = check_ffmpeg_h264_usable()
    # --codec auto defaults to MJPEG Turbo for universal Android 4.1+ compatibility and lowest latency;
    # users can opt into H.264 via --codec h264 or toggle live ([C] / GUI button).
    use_h264_default = (args.codec == "h264")
    if args.codec == "h264" and not h264_available:
        print("[Aviso] --codec h264 solicitado pero ffmpeg con libx264 no responde; usando MJPEG Turbo si falla.")
    match_res = not args.no_match_res

    if state is None:
        state = MonitorState(
            args.monitor,
            local_audio_enabled=not args.no_audio,
            local_win_volume_enabled=not args.no_win_volume,
            initial_fps=initial_fps,
            initial_quality=args.quality,
            target_serial=getattr(args, "serial", None),
            target_usb_port=getattr(args, "usb_port", None),
        )
    if enable_key_listener:
        start_live_key_listener(state)

    state.emit_telemetry(
        "capabilities",
        h264_available=h264_available,
        mode=args.mode,
        port=args.port,
        host=args.host,
        adb_server_port=adb_srv_port,
    )
    state.emit_telemetry("status", state="waiting", message=f"Esperando tablet ({args.mode.upper()})...")
    if args.mode == "adb":
        print(f"-> Screendroid Host v1.2 listo | ADB privado :{adb_srv_port} | Esperando tablet...")
    else:
        print(f"-> Screendroid Host v1.2 listo. Esperando tablet ({args.mode.upper()})...")

    last_wait_msg = None
    ever_connected = False
    reconnect_attempt = 0
    with WindowsHighResTimer(1), WindowsStreamPriority():
        while not state.stop_requested:
            raw_transport = None
            adb_binding = None
            transport = None
            mic_receiver = None
            session_stop = threading.Event()
            try:
                raw_transport, adb_binding = connect_transport(args, state=state)
                last_wait_msg = None
                ever_connected = True
                reconnect_attempt = 0
                state.emit_telemetry("status", state="connected", message=f"Conectado por {args.mode.upper()}")
                transport = PrioritizedTransport(raw_transport, stop_event=session_stop)
                injector = TouchInjector({"left": 0, "top": 0, "width": 1280, "height": 800})
                mic_receiver = TabletMicReceiver(state, args.mic_out, args.mic_device, args.mic_wav)
                audio_ready = threading.Event()
                start_backchannel_and_ping(transport, injector, state, mic_receiver, session_stop)
                start_pc_audio_loopback_thread(
                    transport,
                    state,
                    session_stop,
                    args.audio_device,
                    audio_ready,
                )

                use_h264 = use_h264_default
                h264_failures = 0
                while not state.stop_requested and not session_stop.is_set():
                    cur_fps = state.get_target_fps()
                    user_q = state.get_quality_override()
                    if user_q is None:
                        user_q = args.quality
                    eff_quality, eff_bitrate = resolve_effective_quality_and_bitrate(
                        cur_fps, user_q, args.bitrate, args.preset_120
                    )
                    if use_h264:
                        audio_ready.wait(timeout=1.2)
                        print(f"-> Encoder: H.264 Single-Slice Zero-Latency (ffmpeg | {cur_fps} FPS | {eff_bitrate})")
                        reason = stream_h264_turbo(
                            transport, state, injector, max_w, max_h, cur_fps, eff_bitrate, match_res, session_stop
                        )
                        if reason == "switch_codec":
                            use_h264 = False
                        elif reason == "encoder_failed":
                            h264_failures += 1
                            if args.codec == "auto" or h264_failures >= 2:
                                print("\n-> Respaldo automatico a MJPEG Turbo para asegurar imagen fluida...")
                                use_h264 = False
                        elif reason == "transport_error":
                            transport.raise_if_broken()
                            raise EOFError("Conexion USB interrumpida")
                        elif reason == "stopped":
                            break
                    else:
                        reason = stream_mjpeg_turbo(
                            transport, state, injector, max_w, max_h, cur_fps, eff_quality, match_res, audio_ready, session_stop
                        )
                        if reason == "switch_codec":
                            if h264_available or check_ffmpeg_h264_usable():
                                h264_available = True
                                h264_failures = 0
                                use_h264 = True
                                state.emit_telemetry("capabilities", h264_available=True, mode=args.mode, port=args.port, host=args.host)
                            else:
                                print("\n[Aviso] ffmpeg con libx264 no disponible en PATH; permaneciendo en MJPEG Turbo.")
                                state.emit_telemetry("notice", message="ffmpeg (libx264) no esta instalado; continuando en MJPEG Turbo.")
                        elif reason == "reconfigure":
                            continue
                        elif reason == "stopped":
                            break

                # Unexpected drop (e.g., ESP32 hub hiccup / cable blip) -> trigger fast reconnect
                if not state.stop_requested and session_stop.is_set() and ever_connected:
                    raise EOFError("Micro-corte USB detectado; reconectando al mismo serial")

            except KeyboardInterrupt:
                state.stop_requested = True
                break
            except Exception as exc:
                if state.stop_requested:
                    break
                msg = str(exc)
                delay = RECONNECT_BACKOFF_SECONDS[min(reconnect_attempt, len(RECONNECT_BACKOFF_SECONDS) - 1)]
                reconnect_attempt += 1
                if ever_connected:
                    state.emit_telemetry(
                        "status",
                        state="reconnecting",
                        attempt=reconnect_attempt,
                        serial=state.get_target_serial(),
                        usb_port=state.get_target_usb_port(),
                        backoff=delay,
                        message=msg,
                    )
                else:
                    state.emit_telemetry("status", state="waiting", message=f"Esperando ({args.mode.upper()}): {msg}")
                if state.telemetry_callback is not None:
                    if msg != last_wait_msg:
                        tag = "Reconectando" if ever_connected else "Esperando"
                        print(f"[{tag} ({args.mode.upper()})] {msg} — reintento #{reconnect_attempt} en {delay:.2f}s...")
                        last_wait_msg = msg
                else:
                    print(f"\r[Esperando USB ({args.mode})] {msg} — reintentando en {delay:.2f}s...   ", end="")
                    _safe_stdout_flush()
                steps = max(1, int(round(delay / 0.05)))
                for _ in range(steps):
                    if state.stop_requested:
                        break
                    time.sleep(0.05)
            finally:
                session_stop.set()
                if mic_receiver is not None:
                    mic_receiver.close()
                if transport is not None:
                    transport.send_disconnect_best_effort(pack_packet(TYPE_DISCONNECT))
                    transport.close()
                elif raw_transport is not None:
                    raw_transport.close()
                if adb_binding is not None:
                    b_adb, b_serial, b_port = adb_binding[:3]
                    b_srv = adb_binding[3] if len(adb_binding) >= 4 else adb_srv_port
                    remove_adb_forward(b_port, serial=b_serial, adb_bin=b_adb, adb_server_port=b_srv)

    kill_all_child_procs(timeout=1.0)
    if cleanup_adb_on_exit and adb_srv_port is not None:
        cleanup_owned_processes(adb_server_port=adb_srv_port)
    state.emit_telemetry("status", state="stopped", message="Transmision detenida")
    print("\nTransmision USB finalizada.")


def main():
    enable_windows_dpi_awareness()
    parser = build_arg_parser()
    args = parser.parse_args()

    if args.list_audio:
        list_audio_devices()
        return

    import atexit as _atexit
    srv_port = get_active_adb_server_port(getattr(args, "adb_port", None)) if args.mode == "adb" else None
    if srv_port is not None:
        _atexit.register(lambda p=srv_port: cleanup_owned_processes(adb_server_port=p))
    try:
        run_host(args, cleanup_adb_on_exit=True)
    finally:
        if srv_port is not None:
            cleanup_owned_processes(adb_server_port=srv_port)


if __name__ == "__main__":
    try:
        main()
    except Exception as _fatal_exc:
        print(f"\n[ERROR] {_fatal_exc}")
        if getattr(sys, "frozen", False) and sys.stdin is not None and sys.stdin.isatty():
            try:
                input("\nPulsa ENTER para cerrar...")
            except EOFError:
                pass
        sys.exit(1)
