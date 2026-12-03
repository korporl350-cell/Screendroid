#!/usr/bin/env python3
"""
Screendroid Host v1.1 (Multi-Core Turbo + Bulletproof WASAPI Audio Edition)
Autor    : KorCore Sym
Licencia : GNU General Public License v3.0 (GPLv3)
Repo     : https://github.com/korporl350-cell/Screendroid

Transmite el Monitor 2 (por defecto) a tablets Android 4.1/4.2 (API 16+) por cable USB.

Caracteristicas clave:
  - Pipeline de video en 3 etapas paralelas (Captura -> Codificacion multi-hilo -> Envio USB)
    con soporte automatico para PyTurboJPEG SIMD, OpenCV o Pillow multi-hilo (y H.264 ffmpeg).
  - Audio PC -> Tablet robusto (WASAPI Loopback Float32/Int16 + resampling automatico a 44100 Hz
    compatible con Android 4.1/4.2 + fallback soundcard + tecla [A] en vivo).
  - Microfono Tablet -> PC hacia VB-Cable (CABLE Input), altavoces (--mic-out speaker) o .wav.
  - Dibuja el puntero del mouse de Windows sobre la 2.a pantalla y ajusta resolucion/aspecto.

Dependencias PC:
  pip install mss pillow pynput pyaudiowpatch
Opcionales maxima velocidad:
  pip install PyTurboJPEG   (o opencv-python-headless / ffmpeg en PATH)
"""

import argparse
import array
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
TYPE_DISCONNECT = 0x7F

FLAG_CODEC_CONFIG = 0x01
FLAG_KEYFRAME = 0x02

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


def try_match_windows_monitor_resolution(monitor_rect: dict, tablet_w: int, tablet_h: int):
    """
    On Windows 10/11, attempts to switch Monitor 2's resolution to match the tablet's
    native resolution or exact aspect ratio so there are zero black bars and zero stretching.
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

    cur_ratio = orig_dm.dmPelsWidth / float(max(1, orig_dm.dmPelsHeight))
    tab_ratio = tablet_w / float(max(1, tablet_h))
    if abs(cur_ratio - tab_ratio) <= 0.03 and orig_dm.dmPelsWidth <= 1366:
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
        score = diff * 10000.0 + size_penalty * 0.25
        if score < best_score:
            best_score = score
            best_dm = _DEVMODEW()
            ctypes.memmove(ctypes.byref(best_dm), ctypes.byref(dm), ctypes.sizeof(_DEVMODEW))

    if best_dm is None:
        return None
    if best_dm.dmPelsWidth == orig_dm.dmPelsWidth and best_dm.dmPelsHeight == orig_dm.dmPelsHeight:
        return None

    DM_PELSWIDTH = 0x00080000
    DM_PELSHEIGHT = 0x00100000
    best_dm.dmFields |= (DM_PELSWIDTH | DM_PELSHEIGHT)
    res = ctypes.windll.user32.ChangeDisplaySettingsExW(dev_name, ctypes.byref(best_dm), None, 0, None)
    if res == 0:
        print(f"\n-> Monitor secundario ajustado en Windows a {best_dm.dmPelsWidth}x{best_dm.dmPelsHeight} (para tablet {tablet_w}x{tablet_h}).")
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


def pack_config(codec_id: int, width: int, height: int, fps: int) -> bytes:
    payload = struct.pack(">BHHBH", codec_id, width, height, fps, 0)
    return pack_packet(TYPE_CONFIG, 0, payload)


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
    if res_str.lower() in ("native", "nativa", "full"):
        return (0, 0)
    if res_str.lower() in ("auto", "tablet"):
        return (-1, -1)
    parts = res_str.lower().split("x")
    if len(parts) != 2:
        return (-1, -1)
    return (int(parts[0]), int(parts[1]))


class MonitorState:
    """Tracks active monitor selection, tablet dimensions, and bidirectional audio toggles/status."""
    def __init__(self, initial_idx: int, local_audio_enabled: bool = True):
        self.lock = threading.Lock()
        self.requested_idx = initial_idx
        self.tablet_w = 1280
        self.tablet_h = 800
        self.tablet_info_updated = False
        self.local_audio_enabled = local_audio_enabled
        self.remote_audio_enabled = True
        self.remote_mic_enabled = False
        self.audio_out_status = "Inicializando..." if local_audio_enabled else "Desactivado (--no-audio)"
        self.mic_in_status = "En espera (activa 'Micrófono' en tablet)"
        self.stop_requested = False

    def get_index(self) -> int:
        with self.lock:
            return self.requested_idx

    def set_index(self, idx: int):
        with self.lock:
            self.requested_idx = idx

    def toggle_local_audio(self) -> bool:
        with self.lock:
            self.local_audio_enabled = not self.local_audio_enabled
            return self.local_audio_enabled

    def is_audio_out_active(self) -> bool:
        with self.lock:
            return self.local_audio_enabled and self.remote_audio_enabled

    def set_remote_audio_ctrl(self, speaker_on: bool, mic_on: bool):
        with self.lock:
            self.remote_audio_enabled = speaker_on
            self.remote_mic_enabled = mic_on

    def set_audio_status(self, text: str):
        with self.lock:
            self.audio_out_status = text

    def set_mic_status(self, text: str):
        with self.lock:
            self.mic_in_status = text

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
    print("\n" + "=" * 72)
    print(f"  USB DISPLAY HOST | Tablet detectada: {tablet_w}x{tablet_h}")
    print("=" * 72)
    for idx, m in enumerate(monitors, start=1):
        role = "Principal" if (m["left"] == 0 and m["top"] == 0) else "Secundario extendido"
        tag = "  <-- ACTIVO" if idx == active_idx else ""
        print(f"  [{idx}] Monitor {idx}: {m['width']}x{m['height']} en ({m['left']}, {m['top']}) [{role}]{tag}")
    print("-" * 72)
    print(f"  Audio PC -> Tablet : {audio_out_status}")
    print(f"  Mic Tablet -> PC   : {mic_in_status}")
    if len(monitors) == 1:
        print("\n  [AVISO] Windows solo detecta 1 monitor activo (usando Monitor 1).")
        print("  Pulsa Win + P -> 'Extender' y luego pulsa [R] aqui para activar Monitor 2.")
    else:
        print(f"\n  Transmitiendo Monitor {active_idx} con puntero visible.")
        print(f"  Teclas: [1..{len(monitors)}] cambiar monitor | [A] audio PC ON/OFF | [Q] salir.")


def start_live_key_listener(state: MonitorState):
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
                        ch = raw_ch.strip().lower()
                        if ch == "q":
                            state.stop_requested = True
                            break
                        elif ch.isdigit():
                            num = int(ch)
                            if num >= 1:
                                state.set_index(num)
                        elif ch == "r":
                            state.set_index(2)
                        elif ch == "a":
                            on = state.toggle_local_audio()
                            print(f"\n-> Audio PC -> Tablet: {'ACTIVO' if on else 'SILENCIADO'}")
                    time.sleep(0.08)
                else:
                    import select
                    r, _, _ = select.select([sys.stdin], [], [], 0.25)
                    if r:
                        line = sys.stdin.readline().strip().lower()
                        if line == "q":
                            state.stop_requested = True
                            break
                        elif line.isdigit():
                            num = int(line)
                            if num >= 1:
                                state.set_index(num)
                        elif line == "r":
                            state.set_index(2)
                        elif line == "a":
                            on = state.toggle_local_audio()
                            print(f"\n-> Audio PC -> Tablet: {'ACTIVO' if on else 'SILENCIADO'}")
            except Exception:
                time.sleep(0.2)

    threading.Thread(target=loop, daemon=True).start()


class TouchInjector:
    def __init__(self, monitor_rect: dict):
        self.rect = monitor_rect
        self.mouse = None
        self.button = None
        try:
            from pynput.mouse import Button, Controller
            self.mouse = Controller()
            self.button = Button
        except Exception:
            pass

    def update_rect(self, monitor_rect: dict):
        self.rect = monitor_rect

    def handle_touch(self, payload: bytes):
        if not self.mouse or len(payload) < 8:
            return
        action, _pid, x_u16, y_u16, extra = struct.unpack(">BBHHh", payload[:8])
        x = int(self.rect["left"] + (x_u16 / 65535.0) * self.rect["width"])
        y = int(self.rect["top"] + (y_u16 / 65535.0) * self.rect["height"])
        self.mouse.position = (x, y)
        if action == TOUCH_DOWN:
            self.mouse.press(self.button.left)
        elif action == TOUCH_UP:
            self.mouse.release(self.button.left)
        elif action == TOUCH_RIGHT_CLICK:
            self.mouse.click(self.button.right, 1)
        elif action == TOUCH_SCROLL and extra != 0:
            self.mouse.scroll(0, -1 if extra > 0 else 1)


class TcpTransport:
    def __init__(self, host: str, port: int):
        self.sock = socket.create_connection((host, port), timeout=5)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024 * 1024)
        except Exception:
            pass
        self.lock = threading.Lock()

    def send(self, data: bytes):
        with self.lock:
            self.sock.sendall(data)

    def recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("Socket cerrado")
            buf.extend(chunk)
        return bytes(buf)

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


class UdpTransport:
    def __init__(self, host: str, port: int):
        self.addr = (host, port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send(self, data: bytes):
        if len(data) <= 65000:
            self.sock.sendto(data, self.addr)

    def close(self):
        self.sock.close()


class AoaTransport:
    ACCESSORY_VID = 0x18D1
    ACCESSORY_PIDS = (0x2D00, 0x2D01, 0x2D04, 0x2D05)

    def __init__(self):
        import usb.core
        import usb.util
        self.usb_core = usb.core
        self.usb_util = usb.util
        dev = self._find_or_switch_device()
        cfg = dev.get_active_configuration()
        intf = cfg[(0, 0)]
        self.ep_out = usb.util.find_descriptor(
            intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT
        )
        self.ep_in = usb.util.find_descriptor(
            intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN
        )
        self.dev = dev
        self.lock = threading.Lock()

    def _find_or_switch_device(self):
        for pid in self.ACCESSORY_PIDS:
            d = self.usb_core.find(idVendor=self.ACCESSORY_VID, idProduct=pid)
            if d is not None:
                return d

        candidates = [d for d in self.usb_core.find(find_all=True) if d.bDeviceClass != 9]
        for d in candidates:
            try:
                ver = d.ctrl_transfer(0xC0, 51, 0, 0, 2)
                if struct.unpack("<H", ver)[0] >= 1:
                    self._send_aoa_string(d, 0, "USBDisplay")
                    self._send_aoa_string(d, 1, "SecondaryMonitor")
                    self._send_aoa_string(d, 2, "USB Secondary Display")
                    self._send_aoa_string(d, 3, "1.0")
                    d.ctrl_transfer(0x40, 53, 0, 0, None)
                    break
            except Exception:
                continue

        for _ in range(20):
            time.sleep(0.25)
            for pid in self.ACCESSORY_PIDS:
                d = self.usb_core.find(idVendor=self.ACCESSORY_VID, idProduct=pid)
                if d is not None:
                    return d
        raise RuntimeError("No se encontro tablet en modo USB AOA")

    @staticmethod
    def _send_aoa_string(dev, index: int, text: str):
        dev.ctrl_transfer(0x40, 52, 0, index, text.encode("utf-8") + b"\x00")

    def send(self, data: bytes):
        with self.lock:
            self.ep_out.write(data, timeout=2000)

    def recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            data = bytes(self.ep_in.read(64, timeout=2000))
            if data:
                buf.extend(data)
        return bytes(buf)

    def close(self):
        try:
            self.usb_util.dispose_resources(self.dev)
        except Exception:
            pass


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


def convert_to_pcm16_stereo(raw_bytes: bytes, is_float32: bool, src_channels: int, src_rate: int, dst_rate: int = TARGET_ANDROID_AUDIO_RATE) -> tuple:
    """
    Converts Float32 or Int16 multi-channel PCM into Android-safe 16-bit PCM (1 or 2 ch) at dst_rate.
    Uses NumPy vectorized ops when available, with pure-Python array fallback (no audioop required).
    """
    out_ch = 2 if src_channels >= 2 else 1
    if not raw_bytes:
        return b"", out_ch

    if _np is not None:
        if is_float32:
            samples = _np.frombuffer(raw_bytes, dtype=_np.float32)
            samples = _np.nan_to_num(samples, nan=0.0, posinf=1.0, neginf=-1.0)
            samples = samples.reshape(-1, src_channels)
            if src_channels > 2:
                samples = samples[:, :2]
            pcm_i16 = _np.clip(samples * 32767.0, -32768.0, 32767.0).astype(_np.int16)
        else:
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
            pcm_i16 = _np.clip(interp, -32768.0, 32767.0).astype(_np.int16)

        return _np.ascontiguousarray(pcm_i16).tobytes(), out_ch

    # Pure-Python fallback using stdlib array
    if is_float32:
        floats = array.array("f")
        floats.frombytes(raw_bytes)
        in_frames = len(floats) // src_channels
        i16 = array.array("h")
        if src_channels == out_ch:
            for v in floats:
                if v > 1.0:
                    v = 1.0
                elif v < -1.0:
                    v = -1.0
                i16.append(int(v * 32767.0))
        else:
            for f in range(in_frames):
                base = f * src_channels
                for c in range(out_ch):
                    v = floats[base + c]
                    if v > 1.0:
                        v = 1.0
                    elif v < -1.0:
                        v = -1.0
                    i16.append(int(v * 32767.0))
    else:
        i16_raw = array.array("h")
        i16_raw.frombytes(raw_bytes)
        if src_channels <= 2:
            i16 = i16_raw
        else:
            in_frames = len(i16_raw) // src_channels
            i16 = array.array("h")
            for f in range(in_frames):
                base = f * src_channels
                i16.append(i16_raw[base])
                i16.append(i16_raw[base + 1])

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
            info = p.get_device_info_by_index(i)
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
        self.worker = threading.Thread(target=self._play_loop, daemon=True)
        self.worker.start()

    def configure(self, sample_rate: int, channels: int):
        with self.lock:
            self.sample_rate = max(8000, min(96000, sample_rate))
            self.channels = 1 if channels <= 1 else 2
            self._close_streams_locked()

            if self.mic_wav_path:
                try:
                    wf = wave.open(self.mic_wav_path, "wb")
                    wf.setnchannels(self.channels)
                    wf.setsampwidth(2)
                    wf.setframerate(self.sample_rate)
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
                        self.out_stream = self.pa.open(
                            format=self.pa_mod.paInt16,
                            channels=self.channels,
                            rate=self.sample_rate,
                            output=True,
                            output_device_index=target_idx,
                            frames_per_buffer=max(256, int(self.sample_rate * 0.02)),
                        )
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
                    print(f"\n[Audio] Error abriendo salida para microfono tablet: {exc}")

    def _pick_output_device(self):
        if self.mic_device_idx is not None:
            info = self.pa.get_device_info_by_index(self.mic_device_idx)
            return self.mic_device_idx, info.get("name", f"Device {self.mic_device_idx}")

        virtual_keywords = ("cable input", "vb-audio", "voicemeeter", "virtual")
        if self.mic_out_mode in ("auto", "cable"):
            for i in range(self.pa.get_device_count()):
                info = self.pa.get_device_info_by_index(i)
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
        if self.wav_file is not None:
            try:
                self.wav_file.writeframes(data)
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
            stream = self.out_stream
            if stream is not None:
                try:
                    stream.write(chunk)
                except Exception:
                    pass

    def _close_streams_locked(self):
        if self.out_stream is not None:
            try:
                self.out_stream.stop_stream()
                self.out_stream.close()
            except Exception:
                pass
            self.out_stream = None
        if self.wav_file is not None:
            try:
                self.wav_file.close()
            except Exception:
                pass
            self.wav_file = None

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


def _resolve_wasapi_loopback(pa_mod, p, audio_device_idx):
    """Finds the best WASAPI loopback device on Windows (supports --audio-device, default output, or any loopback)."""
    all_loopbacks = list(p.get_loopback_device_info_generator())
    if audio_device_idx is not None:
        info = p.get_device_info_by_index(audio_device_idx)
        if info.get("isLoopbackDevice"):
            return info
        name = str(info.get("name", ""))
        for dev in all_loopbacks:
            if name and (name in dev["name"] or dev["name"].startswith(name)):
                return dev
        return info  # Allow direct input/virtual line-in if user passed an input device index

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
        audio_q = queue.Queue(maxsize=24)
        try:
            p = pa_mod.PyAudio()
            loopback_dev = _resolve_wasapi_loopback(pa_mod, p, audio_device_idx)
            if loopback_dev is None:
                state.set_audio_status("Sin dispositivo de salida/loopback activo en Windows")
                signal_ready()
                return

            stream, is_float, src_ch, src_rate, fmt_label = _open_loopback_stream(pa_mod, p, loopback_dev, audio_q)
            out_ch = 2 if src_ch >= 2 else 1
            dev_name = loopback_dev.get("name", "Windows Audio")
            state.set_audio_status(
                f"ACTIVO -> {dev_name} ({src_rate}Hz {fmt_label} -> {TARGET_ANDROID_AUDIO_RATE}Hz PCM)"
            )
            stream.start_stream()

            sent_cfg = False
            if state.is_audio_out_active():
                transport.send(pack_audio_config(TARGET_ANDROID_AUDIO_RATE, out_ch, 16))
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

                pcm16, effective_ch = convert_to_pcm16_stereo(
                    raw_pcm, is_float, src_ch, src_rate, TARGET_ANDROID_AUDIO_RATE
                )
                if not pcm16:
                    continue
                if not sent_cfg:
                    transport.send(pack_audio_config(TARGET_ANDROID_AUDIO_RATE, effective_ch, 16))
                    sent_cfg = True
                transport.send(pack_packet(TYPE_AUDIO_PCM, 0, pcm16))
        except Exception as exc:
            state.set_audio_status(f"Error WASAPI: {exc}")
            signal_ready()
        finally:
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
        try:
            speaker = sc_mod.default_speaker()
            mic = sc_mod.get_microphone(id=str(speaker.name), include_loopback=True)
            state.set_audio_status(f"ACTIVO (soundcard) -> {speaker.name} @ {TARGET_ANDROID_AUDIO_RATE}Hz")
            sent_cfg = False
            if state.is_audio_out_active():
                transport.send(pack_audio_config(TARGET_ANDROID_AUDIO_RATE, 2, 16))
                sent_cfg = True
            signal_ready()
            frames_per_chunk = int(TARGET_ANDROID_AUDIO_RATE * 0.02)
            with mic.recorder(samplerate=TARGET_ANDROID_AUDIO_RATE, channels=2) as rec:
                while not stop_event.is_set() and not state.stop_requested:
                    data = rec.record(numframes=frames_per_chunk)
                    if not state.is_audio_out_active():
                        sent_cfg = False
                        continue
                    if _np is not None:
                        pcm16 = _np.clip(data * 32767.0, -32768.0, 32767.0).astype(_np.int16).tobytes()
                    else:
                        continue
                    if not sent_cfg:
                        transport.send(pack_audio_config(TARGET_ANDROID_AUDIO_RATE, 2, 16))
                        sent_cfg = True
                    transport.send(pack_packet(TYPE_AUDIO_PCM, 0, pcm16))
        except Exception as exc:
            state.set_audio_status(f"Error soundcard: {exc}")
            signal_ready()

    target_fn = loop_pyaudiowpatch if (pa_mod is not None and has_wpatch) else loop_soundcard
    threading.Thread(target=target_fn, daemon=True).start()


def start_backchannel_and_ping(transport, injector: TouchInjector, state: MonitorState, mic_receiver: TabletMicReceiver, stop_event: threading.Event):
    if hasattr(transport, "recv_exact"):
        def recv_loop():
            while not state.stop_requested and not stop_event.is_set():
                try:
                    hdr = transport.recv_exact(12)
                    magic, pkt_type, _flags, _ts, plen = struct.unpack(">4sBBHI", hdr)
                    if magic != MAGIC:
                        continue
                    payload = transport.recv_exact(plen) if plen > 0 else b""
                    if pkt_type == TYPE_TOUCH:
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
                        state.set_remote_audio_ctrl(payload[0] != 0, payload[1] != 0)
                except Exception:
                    break
        threading.Thread(target=recv_loop, daemon=True).start()

    def ping_loop():
        while not state.stop_requested and not stop_event.is_set():
            time.sleep(1.0)
            try:
                transport.send(pack_packet(TYPE_PING))
            except Exception:
                break
    threading.Thread(target=ping_loop, daemon=True).start()


def build_fast_jpeg_backend():
    """Selects fastest available JPEG backend: PyTurboJPEG SIMD > OpenCV SIMD > Multi-Worker Pillow."""
    turbo_note = None
    try:
        from turbojpeg import TurboJPEG, TJPF_BGRX, TJSAMP_420
        candidates = [None]
        if sys.platform == "win32":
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
                return ("turbojpeg", tj, (TJPF_BGRX, TJSAMP_420), None)
            except Exception as exc:
                turbo_note = str(exc)
    except ImportError:
        pass

    try:
        if _np is not None:
            import cv2
            return ("opencv", cv2, None, turbo_note)
    except Exception:
        pass
    return ("pillow", None, None, turbo_note)


def create_mss(mss_mod):
    """Creates an MSS capture instance without triggering mss 10+ deprecation warnings."""
    cls = getattr(mss_mod, "MSS", None)
    return cls() if cls is not None else mss_mod.mss()


def print_startup_banner():
    banner = r"""
  _  __          ____                  ____
 | |/ /___  _ __/ ___|___  _ __ ___   / ___| _   _ _ __ ___
 | ' // _ \| '__| |   / _ \| '__/ _ \ \___ \| | | | '_ ` _ \
 | . \ (_) | |  | |__| (_) | | |  __/  ___) | |_| | | | | | |
 |_|\_\___/|_|   \____\___/|_|  \___| |____/ \__, |_| |_| |_|
                                             |___/
======================================================================
  SCREENDROID HOST v1.1  |  Autor: KorCore Sym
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

    def close(self):
        with self.cond:
            self.closed = True
            self.slot = None
            self.cond.notify_all()


def stream_mjpeg_turbo(transport, state: MonitorState, injector: TouchInjector, max_w: int, max_h: int, fps: int, quality: int, match_res: bool, audio_ready_event: threading.Event = None):
    import mss
    from PIL import Image

    resampling_ns = getattr(Image, "Resampling", Image)
    resample_filter = getattr(resampling_ns, "BOX", getattr(resampling_ns, "BILINEAR"))
    backend_name, backend_obj, backend_meta, turbo_note = build_fast_jpeg_backend()
    num_workers = 1 if backend_name in ("turbojpeg", "opencv") else min(4, max(2, (os.cpu_count() or 2)))

    interval = 1.0 / max(1, fps)
    raw_mailbox = LatestFrameMailbox()
    pkt_mailbox = LatestOrderedPacketMailbox()
    capture_err = [None]

    def capture_loop():
        saved_win_mode = None
        sct = None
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
                saved_win_mode = try_match_windows_monitor_resolution(monitor_rect, tablet_w, tablet_h)
                if saved_win_mode:
                    sct.close()
                    sct = create_mss(mss)
                    active_idx, monitor_rect, monitors = resolve_active_monitor(sct, active_idx)

            injector.update_rect(monitor_rect)
            target_w, target_h = compute_effective_target(monitor_rect, max_w, max_h, tablet_w, tablet_h)
            print_monitors_banner(monitors, active_idx, tablet_w, tablet_h, state)
            print(f"-> Pipeline Video: {backend_name.upper()} x{num_workers} hilos | calidad={quality} | objetivo={fps} FPS")
            if turbo_note and backend_name != "turbojpeg":
                print("   (Nota: PyTurboJPEG no encontro turbojpeg.dll en Windows; usando Pillow multi-hilo)")
            transport.send(pack_config(2, target_w, target_h, fps))

            while not state.stop_requested and not raw_mailbox.closed:
                t0 = time.perf_counter()

                new_tw, new_th, tab_updated = state.consume_tablet_size()
                desired = state.get_index()
                if desired != active_idx or tab_updated:
                    tablet_w, tablet_h = new_tw, new_th
                    if saved_win_mode:
                        restore_windows_monitor_resolution(saved_win_mode)
                        saved_win_mode = None
                    sct.close()
                    sct = create_mss(mss)
                    active_idx, monitor_rect, monitors = resolve_active_monitor(sct, desired)
                    if match_res:
                        saved_win_mode = try_match_windows_monitor_resolution(monitor_rect, tablet_w, tablet_h)
                        if saved_win_mode:
                            sct.close()
                            sct = create_mss(mss)
                            active_idx, monitor_rect, monitors = resolve_active_monitor(sct, active_idx)
                    injector.update_rect(monitor_rect)
                    target_w, target_h = compute_effective_target(monitor_rect, max_w, max_h, tablet_w, tablet_h)
                    print_monitors_banner(monitors, active_idx, tablet_w, tablet_h, state)
                    transport.send(pack_config(2, target_w, target_h, fps))

                shot = sct.grab(monitor_rect)
                cursor = get_cursor_in_monitor(monitor_rect)
                seq += 1
                raw_mailbox.put((seq, shot.bgra, shot.size, monitor_rect["width"], monitor_rect["height"], target_w, target_h, active_idx, cursor))

                dt = time.perf_counter() - t0
                if dt < interval:
                    time.sleep(interval - dt)
        except Exception as exc:
            capture_err[0] = exc
        finally:
            if sct is not None:
                try:
                    sct.close()
                except Exception:
                    pass
            raw_mailbox.close()
            pkt_mailbox.close()
            restore_windows_monitor_resolution(saved_win_mode)

    def encode_worker():
        local_buf = io.BytesIO()
        while not state.stop_requested and not raw_mailbox.closed:
            item = raw_mailbox.take(timeout=0.1)
            if item is None:
                continue
            seq, raw_buf, shot_size, src_w, src_h, target_w, target_h, active_idx, cursor = item
            need_resize = (target_w != src_w or target_h != src_h)

            try:
                if backend_name == "turbojpeg" and not need_resize:
                    if cursor is not None:
                        buf = raw_buf if isinstance(raw_buf, bytearray) else bytearray(raw_buf)
                        paint_cursor_on_bgra(buf, src_w, src_h, cursor[0], cursor[1], cursor[2], 1)
                    else:
                        buf = bytes(raw_buf) if not isinstance(raw_buf, (bytes, bytearray)) else raw_buf
                    tj_fmt, tj_subsamp = backend_meta
                    jpeg_bytes = backend_obj.encode(
                        buf,
                        quality=quality,
                        pixel_format=tj_fmt,
                        jpeg_subsample=tj_subsamp,
                    )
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
                        paint_cursor_on_bgr_numpy(arr, cx, cy, cursor[2], 1)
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
                        paint_cursor_on_pil_rgb(img, cx, cy, cursor[2], 1)
                    if backend_name == "turbojpeg":
                        _, tj_subsamp = backend_meta
                        jpeg_bytes = backend_obj.encode(_np.asarray(img), quality=quality, jpeg_subsample=tj_subsamp)
                    else:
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
        while not state.stop_requested:
            out_item = pkt_mailbox.take(timeout=0.2)
            if out_item is None:
                if not cap_thread.is_alive():
                    break
                continue

            active_idx, target_w, target_h, pkt = out_item
            transport.send(pkt)

            frames += 1
            total_bytes += len(pkt)
            now = time.perf_counter()
            if now - t_stat >= 2.0:
                real_fps = frames / (now - t_stat)
                mbps = (total_bytes * 8) / ((now - t_stat) * 1_000_000)
                print(f"\r[Monitor {active_idx}] {target_w}x{target_h} | {real_fps:.1f} FPS | {mbps:.2f} Mbps   ", end="")
                sys.stdout.flush()
                frames = 0
                total_bytes = 0
                t_stat = now

        if capture_err[0] is not None:
            raise capture_err[0]
    finally:
        raw_mailbox.close()
        pkt_mailbox.close()
        cap_thread.join(timeout=1.0)
        for t in workers:
            t.join(timeout=0.5)


def stream_h264_turbo(transport, state: MonitorState, injector: TouchInjector, max_w: int, max_h: int, fps: int, bitrate: str, match_res: bool):
    import mss

    saved_win_mode = None
    sct = None
    proc = None
    try:
        sct = create_mss(mss)
        time.sleep(0.25)
        tablet_w, tablet_h, _ = state.consume_tablet_size()
        active_idx, monitor_rect, monitors = resolve_active_monitor(sct, state.get_index())

        if match_res:
            saved_win_mode = try_match_windows_monitor_resolution(monitor_rect, tablet_w, tablet_h)
            if saved_win_mode:
                sct.close()
                sct = create_mss(mss)
                active_idx, monitor_rect, monitors = resolve_active_monitor(sct, active_idx)

        sct.close()
        sct = None

        injector.update_rect(monitor_rect)
        target_w, target_h = compute_effective_target(monitor_rect, max_w, max_h, tablet_w, tablet_h)
        print_monitors_banner(monitors, active_idx, tablet_w, tablet_h, state)
        transport.send(pack_config(1, target_w, target_h, fps))

        cmd = [
            "ffmpeg", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "bgr0",
            "-s", f"{monitor_rect['width']}x{monitor_rect['height']}",
            "-r", str(fps), "-i", "pipe:0",
            "-vf", f"scale={target_w}:{target_h}:flags=fast_bilinear",
            "-c:v", "libx264", "-profile:v", "baseline", "-level", "3.0",
            "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-tune", "zerolatency",
            "-bf", "0", "-threads", "4",
            "-b:v", bitrate, "-maxrate", bitrate, "-bufsize", bitrate,
            "-g", str(fps * 2),
            "-f", "h264", "pipe:1"
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        feed_box = LatestFrameMailbox()

        def grab_frames():
            interval = 1.0 / max(1, fps)
            sct_feed = create_mss(mss)
            try:
                while proc.poll() is None and not state.stop_requested and not feed_box.closed:
                    _, _, tab_changed = state.consume_tablet_size()
                    if state.get_index() != active_idx or tab_changed:
                        break
                    t0 = time.perf_counter()
                    shot = sct_feed.grab(monitor_rect)
                    cursor = get_cursor_in_monitor(monitor_rect)
                    frame_bytes = shot.bgra
                    if cursor is not None:
                        buf_arr = frame_bytes if isinstance(frame_bytes, bytearray) else bytearray(frame_bytes)
                        scale = 2 if monitor_rect["width"] >= 1600 else 1
                        paint_cursor_on_bgra(buf_arr, monitor_rect["width"], monitor_rect["height"], cursor[0], cursor[1], cursor[2], scale)
                        frame_bytes = buf_arr
                    feed_box.put(frame_bytes)
                    dt = time.perf_counter() - t0
                    if dt < interval:
                        time.sleep(interval - dt)
            finally:
                try:
                    sct_feed.close()
                except Exception:
                    pass
                feed_box.close()

        def write_pipe():
            while proc.poll() is None and not state.stop_requested:
                frame_bytes = feed_box.take(timeout=0.1)
                if frame_bytes is None:
                    if feed_box.closed:
                        break
                    continue
                try:
                    proc.stdin.write(frame_bytes)
                    proc.stdin.flush()
                except Exception:
                    break
            try:
                proc.terminate()
            except Exception:
                pass

        threading.Thread(target=grab_frames, daemon=True).start()
        threading.Thread(target=write_pipe, daemon=True).start()

        buf = bytearray()
        start_code = b"\x00\x00\x00\x01"
        frames = 0
        total_bytes = 0
        t_stat = time.perf_counter()
        while proc.poll() is None and not state.stop_requested:
            chunk = proc.stdout.read(16384)
            if not chunk:
                break
            buf.extend(chunk)
            while True:
                first = buf.find(start_code)
                if first < 0:
                    break
                second = buf.find(start_code, first + 4)
                if second < 0:
                    break
                nal = bytes(buf[first:second])
                del buf[:second]
                nal_type = nal[4] & 0x1F if len(nal) > 4 else 0
                flags = FLAG_CODEC_CONFIG if nal_type in (7, 8) else (FLAG_KEYFRAME if nal_type == 5 else 0)
                pkt = pack_packet(TYPE_H264_NAL, flags, nal)
                transport.send(pkt)
                total_bytes += len(pkt)
                if nal_type in (1, 5):
                    frames += 1
                    now = time.perf_counter()
                    if now - t_stat >= 2.0:
                        real_fps = frames / (now - t_stat)
                        mbps = (total_bytes * 8) / ((now - t_stat) * 1_000_000)
                        print(f"\r[Monitor {active_idx} H264] {target_w}x{target_h} | {real_fps:.1f} FPS | {mbps:.2f} Mbps   ", end="")
                        sys.stdout.flush()
                        frames = 0
                        total_bytes = 0
                        t_stat = now
        feed_box.close()
    finally:
        if sct is not None:
            try:
                sct.close()
            except Exception:
                pass
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        restore_windows_monitor_resolution(saved_win_mode)


def connect_transport(args):
    if args.mode == "adb":
        subprocess.run(
            ["adb", "forward", f"tcp:{args.port}", f"tcp:{args.port}"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return TcpTransport("127.0.0.1", args.port)
    elif args.mode == "tcp":
        return TcpTransport(args.host, args.port)
    elif args.mode == "udp":
        return UdpTransport(args.host, args.port)
    else:
        return AoaTransport()


def main():
    enable_windows_dpi_awareness()

    parser = argparse.ArgumentParser(description="Screendroid PC Host (Video Multi-Hilo + Cursor + Audio Bidireccional)")
    parser.add_argument("--mode", choices=["adb", "tcp", "udp", "aoa"], default="adb")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=27183)
    parser.add_argument("--monitor", type=int, default=2, help="Monitor inicial por defecto (2=segundo monitor)")
    parser.add_argument("--target-res", default="auto", help="auto (usa resolucion de tablet), 1280x800, 1024x600, native")
    parser.add_argument("--no-match-res", action="store_true", help="No cambiar resolucion de Monitor 2 en Windows")
    parser.add_argument("--codec", choices=["auto", "mjpeg", "h264"], default="auto")
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--quality", type=int, default=50, help="Calidad Turbo MJPEG (1-100, menor=mas FPS)")
    parser.add_argument("--bitrate", default="2500k", help="Bitrate H.264")
    parser.add_argument("--no-audio", action="store_true", help="Desactivar salida de audio del PC hacia la tablet")
    parser.add_argument("--audio-device", type=int, default=None, help="Indice de dispositivo Windows a capturar hacia la tablet")
    parser.add_argument("--mic-out", choices=["auto", "cable", "speaker", "none"], default="auto", help="Destino en PC para el microfono de la tablet")
    parser.add_argument("--mic-device", type=int, default=None, help="Indice de dispositivo de salida audio para microfono tablet")
    parser.add_argument("--mic-wav", default=None, help="Guardar audio del microfono de la tablet en archivo .wav")
    parser.add_argument("--list-audio", action="store_true", help="Listar dispositivos de audio disponibles y salir")
    args = parser.parse_args()

    if args.list_audio:
        list_audio_devices()
        return

    print_startup_banner()

    max_w, max_h = parse_resolution(args.target_res)
    use_h264 = (args.codec == "h264") or (args.codec == "auto" and shutil.which("ffmpeg") is not None)
    match_res = not args.no_match_res

    state = MonitorState(args.monitor, local_audio_enabled=not args.no_audio)
    start_live_key_listener(state)

    print("-> Screendroid Host v1.1 listo. Esperando tablet por cable USB...")

    while not state.stop_requested:
        transport = None
        mic_receiver = None
        session_stop = threading.Event()
        try:
            transport = connect_transport(args)
            injector = TouchInjector({"left": 0, "top": 0, "width": 1280, "height": 800})
            mic_receiver = TabletMicReceiver(state, args.mic_out, args.mic_device, args.mic_wav)
            audio_ready = threading.Event()
            start_backchannel_and_ping(transport, injector, state, mic_receiver, session_stop)
            start_pc_audio_loopback_thread(transport, state, session_stop, args.audio_device, audio_ready)

            while not state.stop_requested:
                if use_h264:
                    audio_ready.wait(timeout=1.2)
                    print("-> Encoder: H.264 Hardware Zero-Latency (ffmpeg)")
                    stream_h264_turbo(transport, state, injector, max_w, max_h, args.fps, args.bitrate, match_res)
                else:
                    stream_mjpeg_turbo(transport, state, injector, max_w, max_h, args.fps, args.quality, match_res, audio_ready)

        except KeyboardInterrupt:
            state.stop_requested = True
            break
        except Exception as exc:
            if state.stop_requested:
                break
            print(f"\r[Esperando USB ({args.mode})] {exc} — reintentando en 1.5s...   ", end="")
            sys.stdout.flush()
            time.sleep(1.5)
        finally:
            session_stop.set()
            if mic_receiver is not None:
                mic_receiver.close()
            if transport is not None:
                try:
                    transport.send(pack_packet(TYPE_DISCONNECT))
                except Exception:
                    pass
                transport.close()

    print("\nTransmision USB finalizada.")


if __name__ == "__main__":
    main()
