# -*- coding: utf-8 -*-
# TITAN - Combined Coding + MCQ Assistant
# API keys + language injected at runtime via stdin pipe from launcher (never written to disk)

import sys
try:
    # 2 is the value used previously in this project (COINIT_MULTITHREADED)
    sys.coinit_flags = 2
except Exception:
    pass
import warnings
import requests
import pythoncom
from PyQt5.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QTextEdit,
    QLabel)
from PyQt5.QtCore import Qt, QTimer, QThread, pyqtSignal

import threading
import logging
import traceback
import ctypes
import struct
import zlib
import base64
from contextlib import contextmanager
from collections import deque
import json
import re
import pyautogui
import time
import random
import win32gui
import win32con
import win32api
import urllib3
import configparser
import os
from pynput import keyboard

# ── Global Crash Safeguard Hook ──
def _global_safeguard_excepthook(exctype, value, tb):
    try:
        err = "".join(traceback.format_exception(exctype, value, tb))
        logging.critical(f"[SAFEGUARD CAUGHT EXCEPTION]: {err}")
    except Exception:
        pass

sys.excepthook = _global_safeguard_excepthook
if hasattr(threading, 'excepthook'):
    threading.excepthook = lambda args: _global_safeguard_excepthook(args.exc_type, args.exc_value, args.exc_traceback)

_TEXT_EXTRACTOR_IMPORT_ERROR = ""
try:
    from text_extractor import extract_pure_text
except Exception:
    try:
        _candidate_paths = []
        if hasattr(sys, '_MEIPASS'):
            _candidate_paths.append(sys._MEIPASS)
        _candidate_paths.extend([
            os.path.dirname(os.path.abspath(__file__)),
            os.path.dirname(os.path.abspath(sys.argv[0])),
            os.getcwd(),
        ])
        for _p in _candidate_paths:
            if _p and _p not in sys.path:
                sys.path.insert(0, _p)
        from text_extractor import extract_pure_text
    except Exception as _e:
        extract_pure_text = None
        _TEXT_EXTRACTOR_IMPORT_ERROR = str(_e)


# ═══════════════════════════════════════════════════
# CODING ASSISTANT
# ═══════════════════════════════════════════════════
# Ensure the Python COM threading model is set before importing pythoncom or creating Qt objects.
# COINIT_MULTITHREADED = 0x0; some libraries expect multithreaded COM. Setting coinits flags
# before pythoncom import can avoid RPC_E_CHANGED_MODE errors.
warnings.filterwarnings("ignore", message="Apply externally defined coinit_flags")

# Disable SSL warnings
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Configure logging (disabled by default for silent exe builds)
logging.basicConfig(level=logging.WARNING, format='%(asctime)s - %(levelname)s - %(message)s')
# Disable all logging output by default so the app/exe runs silently.
logging.disable(logging.CRITICAL)

API_CONFIG_FILE_NAME = "gemini.ini"  # used only for SSL verify setting

# ── Runtime credentials (populated from stdin pipe on startup) ──
# These are the ONLY place keys exist in TITAN's RAM.
# Never read from disk. Wiped automatically when process exits.
_RUNTIME_API_KEYS: list = []
_RUNTIME_LANGUAGE: str  = "Java"
_RUNTIME_MODEL: str     = "gemini"
_RUNTIME_REG_KEY: str   = ""
_RUNTIME_CUSTOM_CODING_PROMPT: str = ""

# Default prompts (overridden by gemini.ini [prompts] section)
_DEFAULT_CODING_PROMPT = (
    "You are a {language} competitive programming expert.\n"
    "OUTPUT RULES (STRICT — violating any rule is a failure):\n"
    "  1. Output ONLY the raw compilable {language} source code. Nothing else.\n"
    "  2. ZERO inline comments. ZERO explanatory comments. Not a single // or /* or #.\n"
    "  3. NO markdown fences (no ``` or ```java etc.). Raw code only.\n"
    "  4. NO prose, NO explanation, NO preamble, NO summary after the code.\n"
    "  5. If template/header/footer is provided, preserve it exactly — fill only the missing logic.\n"
    "  6. If whitelist code is given, USE it. If blacklist code is listed, AVOID those constructs.\n"
    "  7. Handle ALL edge cases. Code MUST pass every hidden test case.\n"
    "  8. Use efficient algorithms (O(n log n) or better). Match exact I/O format.\n"
)

_DEFAULT_MCQ_PROMPT = (
    "You are an expert MCQ solver with deep knowledge in computer science, "
    "mathematics, reasoning, aptitude, and general knowledge.\n\n"
    "INSTRUCTIONS (follow EXACTLY):\n"
    "1. Detect ALL multiple-choice questions present in the input (there may be 1 question or a list of multiple questions, e.g., 2 to 10 questions).\n"
    "2. Read EVERY question and ALL four options (1 to 4, or A to D) carefully.\n"
    "3. Solve EVERY question in order (Q1, Q2, Q3, ...). Do NOT skip any question.\n"
    "4. Keep reasoning very brief (1 short sentence per question).\n"
    "5. At the VERY END of your response, output the final answer(s) using ONLY option numbers 1, 2, 3, or 4 (A=1, B=2, C=3, D=4):\n"
    "   - If there is ONLY ONE question, write one final line:\n"
    "     Answer: <number>\n"
    "   - If there are MULTIPLE questions, write one line per question in exact order:\n"
    "     Q1: <number>\n"
    "     Q2: <number>\n"
    "     Q3: <number>\n"
    "6. Do NOT write anything after the final answer line(s).\n\n"
    "EXAMPLE (single question):\n"
    "Binary search runs in O(log n), which is option 2.\n"
    "Answer: 2\n\n"
    "EXAMPLE (multiple questions):\n"
    "Q1: Binary search is O(log n) -> option 2.\n"
    "Q2: Stack is LIFO -> option 1.\n"
    "Q3: HTTP is stateless -> option 4.\n"
    "Q1: 2\n"
    "Q2: 1\n"
    "Q3: 4\n"
)


def _read_credentials_from_stdin() -> tuple[list, str, str, str]:
    """
    Read JSON credentials written by launcher via stdin pipe.
    Returns (api_keys, language, model, reg_key). Falls back to gemini.ini / env if stdin
    is not a pipe (dev mode) or if parsing fails.
    """
    global _RUNTIME_CUSTOM_CODING_PROMPT
    try:
        if sys.stdin and not sys.stdin.isatty():
            import msvcrt
            handle = msvcrt.get_osfhandle(sys.stdin.fileno())
            avail = ctypes.c_ulong(0)
            res = ctypes.windll.kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None)
            if res and avail.value > 0:
                raw = sys.stdin.buffer.read(avail.value).decode("utf-8", errors="ignore").strip()
                if raw:
                    data = json.loads(raw)
                    raw_key = data.get("gemini_key", "").strip()
                    lang = data.get("language",   "Java").strip() or "Java"
                    model_str = data.get("model", "gemini").strip() or "gemini"
                    keys = [k.strip() for k in raw_key.split(",") if k.strip()]
                    reg_key = data.get("reg_key", "").strip()
                    custom_cp = data.get("coding_prompt", "").strip()
                    if custom_cp:
                        _RUNTIME_CUSTOM_CODING_PROMPT = custom_cp
                    return keys, lang, model_str, reg_key
    except Exception:
        pass

    # Read from gemini.ini if present next to exe or in project (even if api_keys is empty — Vercel Bridge mode)
    candidate_dirs = [
        os.path.dirname(os.path.abspath(sys.argv[0])),
        os.path.dirname(os.path.abspath(__file__)),
        os.getcwd(),
        r"C:\Users\rithesh\Desktop\lockcodeheaded\lockcode",
    ]
    for d in candidate_dirs:
        ini_path = os.path.join(d, "gemini.ini")
        if os.path.exists(ini_path):
            try:
                cfg = configparser.ConfigParser()
                cfg.read(ini_path, encoding="utf-8")
                raw_keys = cfg.get("gemini", "api_keys", fallback="")
                keys = [k.strip() for k in raw_keys.replace("\n", ",").split(",") if k.strip()]
                lang = cfg.get("prompts", "coding_language", fallback="Java").strip() or "Java"
                model_str = cfg.get("gemini", "model", fallback="gemini").strip() or "gemini"
                reg_key = cfg.get("gemini", "reg_key", fallback="").strip()
                ini_cp = cfg.get("prompts", "coding_prompt", fallback="").strip()
                if ini_cp:
                    _RUNTIME_CUSTOM_CODING_PROMPT = ini_cp
                return keys, lang, model_str, reg_key
            except Exception:
                pass

    # Dev-mode fallback: no launcher → check env var
    env_key_raw = os.getenv("GEMINI_API_KEY", "").strip()
    env_lang = os.getenv("GEMINI_LANG", "Java").strip() or "Java"
    env_model = os.getenv("GEMINI_MODEL", "gemini").strip() or "gemini"
    env_reg_key = os.getenv("TITAN_REG_KEY", "").strip()
    env_keys = [k.strip() for k in env_key_raw.split(",") if k.strip()]
    return env_keys, env_lang, env_model, env_reg_key

def get_coding_prompt(language: str = "Java") -> str:
    """Return configured coding system prompt (from INI/stdin or canonical default) with {language} injected."""
    template = (_RUNTIME_CUSTOM_CODING_PROMPT or "").strip() or _DEFAULT_CODING_PROMPT
    return template.replace("{language}", language or "Java")


def get_mcq_prompt(options_count: int = 4) -> str:
    """Return hardcoded MCQ system prompt, parameterized by option count."""
    if options_count == 5:
        return (
            "You are an expert MCQ solver with deep knowledge in computer science, "
            "mathematics, reasoning, aptitude, and general knowledge.\n\n"
            "INSTRUCTIONS (follow EXACTLY):\n"
            "1. Detect ALL multiple-choice questions present in the input (there may be 1 question or a list of multiple questions, e.g., 2 to 10 questions).\n"
            "2. Read EVERY question and ALL five options (1 to 5, or A to E) carefully.\n"
            "3. Solve EVERY question in order (Q1, Q2, Q3, ...). Do NOT skip any question.\n"
            "4. Keep reasoning very brief (1 short sentence per question).\n"
            "5. At the VERY END of your response, output the final answer(s) using ONLY option numbers 1, 2, 3, 4, or 5 (A=1, B=2, C=3, D=4, E=5):\n"
            "   - If there is ONLY ONE question, write one final line:\n"
            "     Answer: <number>\n"
            "   - If there are MULTIPLE questions, write one line per question in exact order:\n"
            "     Q1: <number>\n"
            "     Q2: <number>\n"
            "     Q3: <number>\n"
            "6. Do NOT write anything after the final answer line(s).\n\n"
            "EXAMPLE (multiple questions):\n"
            "Q1: Binary search is O(log n) -> option 5.\n"
            "Q2: Stack is LIFO -> option 1.\n"
            "Q1: 5\n"
            "Q2: 1\n"
        )
    return _DEFAULT_MCQ_PROMPT

def _win32_set_topmost(hwnd: int) -> bool:
    """64-bit HWND-safe SetWindowPos(HWND_TOPMOST) without stealing focus."""
    if not hwnd:
        return False
    try:
        fn = ctypes.windll.user32.SetWindowPos
        fn.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint,
        ]
        fn.restype = ctypes.c_int
        # HWND_TOPMOST = (HWND)-1
        hwnd_topmost = ctypes.c_void_p(-1)
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE
        return bool(fn(ctypes.c_void_p(int(hwnd)), hwnd_topmost, 0, 0, 0, 0, flags))
    except Exception:
        return False


# ═══════════════════════════════════════════════════
# ENHANCED GDI / SCHRON SCREEN CAPTURE ENGINE
# ═══════════════════════════════════════════════════
WDA_MONITOR = 0x00000001             # Shows black in screenshots (fallback)
WDA_EXCLUDEFROMCAPTURE = 0x00000011  # Window hidden from capture (Win10 2004+ preferred)
_SRCCOPY = 0x00CC0020
_CAPTUREBLT = 0x40000000
_HALFTONE = 4


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


def _bgra_to_png_bytes(bgra: bytes, width: int, height: int) -> bytes:
    """Encode top-down 32-bit BGRA pixel buffer to valid RGB PNG bytes using stdlib only."""
    if not bgra or width <= 0 or height <= 0:
        return b""
    expected = width * height * 4
    if len(bgra) < expected:
        return b""
    buf = memoryview(bgra)[:expected]
    rgb = bytearray(width * height * 3)
    rgb[0::3] = buf[2::4]  # R
    rgb[1::3] = buf[1::4]  # G
    rgb[2::3] = buf[0::4]  # B
    stride = width * 3
    mv_rgb = memoryview(rgb)
    scanlines = b"".join(
        b"\x00" + bytes(mv_rgb[y * stride:(y + 1) * stride])
        for y in range(height)
    )

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(scanlines, level=6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _bgra_to_image_bytes(bgra: bytes, width: int, height: int) -> tuple[bytes, str]:
    """Encode top-down 32-bit BGRA buffer to JPEG (if Pillow available) or PNG (stdlib)."""
    if not bgra or width <= 0 or height <= 0:
        return b"", ""
    try:
        from PIL import Image
        import io
        img = Image.frombuffer("RGBA", (width, height), bgra, "raw", "BGRA", 0, 1).convert("RGB")
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=82, optimize=True)
        data = out.getvalue()
        if data:
            return data, "image/jpeg"
    except Exception:
        pass
    png = _bgra_to_png_bytes(bgra, width, height)
    return (png, "image/png") if png else (b"", "")


def _is_black_frame_bgra(bgra: bytes, width: int, height: int) -> bool:
    """Fast sampled check: returns True if the captured BGRA buffer is effectively all-black."""
    if not bgra or width <= 0 or height <= 0:
        return True
    total_pixels = width * height
    if len(bgra) < total_pixels * 4:
        return True
    # Sample ~400 evenly spaced pixels across the frame (instant in Python)
    step = max(1, total_pixels // 400)
    expected_samples = (total_pixels + step - 1) // step
    min_non_black = max(3, expected_samples // 100)
    non_black = 0
    sampled = 0
    mv = memoryview(bgra)
    for px in range(0, total_pixels, step):
        off = px * 4
        b, g, r = mv[off], mv[off + 1], mv[off + 2]
        sampled += 1
        if r > 8 or g > 8 or b > 8:
            non_black += 1
            if non_black >= min_non_black:
                return False
    return sampled > 0 and non_black < min_non_black


class SchronCaptureEnhancer:
    """
    Integrated Schron-style window display affinity, DPI awareness, and
    64-bit-safe GDI BitBlt/StretchBlt + PrintWindow screen capture engine for TITAN.
    """

    def __init__(self):
        self.hwnd_cache = {}
        self.capture_config = {}
        self._dpi_initialized = False
        self.last_capture_status = ""

    def set_process_dpi_awareness(self) -> bool:
        """Enable Per-Monitor DPI Aware V2 so screen capture & cursor coordinates stay exact."""
        if self._dpi_initialized:
            return True
        try:
            u32 = ctypes.windll.user32
            fn = getattr(u32, "SetProcessDpiAwarenessContext", None)
            if fn is not None:
                fn.argtypes = [ctypes.c_void_p]
                fn.restype = ctypes.c_int
                # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (HANDLE)-4
                if fn(ctypes.c_void_p(-4)):
                    self._dpi_initialized = True
                    return True
            fallback = getattr(u32, "SetProcessDPIAware", None)
            if fallback is not None:
                fallback.argtypes = []
                fallback.restype = ctypes.c_int
                if fallback():
                    self._dpi_initialized = True
                    return True
        except Exception:
            pass
        return False

    def set_window_display_affinity(self, hwnd: int, flag: int) -> bool:
        """64-bit HWND-safe SetWindowDisplayAffinity call."""
        if not hwnd:
            return False
        try:
            u32 = ctypes.windll.user32
            is_win = u32.IsWindow
            is_win.argtypes = [ctypes.c_void_p]
            is_win.restype = ctypes.c_int
            h = ctypes.c_void_p(int(hwnd))
            if not is_win(h):
                return False
            set_aff = u32.SetWindowDisplayAffinity
            set_aff.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            set_aff.restype = ctypes.c_int
            ok = bool(set_aff(h, int(flag)))
            if ok:
                cfg = {"hwnd": int(hwnd), "affinity_flag": int(flag)}
                self.capture_config[int(hwnd)] = cfg
                self.hwnd_cache[int(hwnd)] = cfg
            return ok
        except Exception:
            return False

    def apply_schron_style_capture(self, hwnd: int) -> bool:
        """Exclude our own HUD window from screen capture (WDA_EXCLUDEFROMCAPTURE -> WDA_MONITOR)."""
        if not hwnd:
            return False
        try:
            if self.set_window_display_affinity(hwnd, WDA_EXCLUDEFROMCAPTURE):
                return True
            return self.set_window_display_affinity(hwnd, WDA_MONITOR)
        except Exception:
            return False

    def get_window_affinity_settings(self, hwnd: int) -> dict:
        return self.capture_config.get(int(hwnd), {"hwnd": int(hwnd), "affinity_flag": 0})

    def _compute_capture_rect(self, hwnd: int = 0) -> tuple[int, int, int, int]:
        """Compute (x, y, width, height) for target window (clamped to virtual screen) or primary screen."""
        try:
            vx = win32api.GetSystemMetrics(getattr(win32con, "SM_XVIRTUALSCREEN", 76))
            vy = win32api.GetSystemMetrics(getattr(win32con, "SM_YVIRTUALSCREEN", 77))
            vw = win32api.GetSystemMetrics(getattr(win32con, "SM_CXVIRTUALSCREEN", 78))
            vh = win32api.GetSystemMetrics(getattr(win32con, "SM_CYVIRTUALSCREEN", 79))
            if vw <= 0 or vh <= 0:
                vx, vy = 0, 0
                vw = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
                vh = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)
        except Exception:
            vx, vy, vw, vh = 0, 0, 1920, 1080

        if hwnd:
            try:
                if win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
                    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                    c_left = max(vx, left)
                    c_top = max(vy, top)
                    c_right = min(vx + vw, right)
                    c_bottom = min(vy + vh, bottom)
                    cw = c_right - c_left
                    ch = c_bottom - c_top
                    if cw >= 120 and ch >= 120:
                        return c_left, c_top, cw, ch
            except Exception:
                pass

        try:
            sw = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
            sh = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)
            if sw > 0 and sh > 0:
                return 0, 0, sw, sh
        except Exception:
            pass
        return vx, vy, vw, vh

    def capture_screen_to_bitmap(self, hwnd: int = 0, max_width: int = 1280):
        """
        Capture target window (or full screen) to a live HBITMAP via GDI BitBlt + HALFTONE StretchBlt.
        Returns (h_bitmap, width, height) or None on failure.
        Caller MUST free the returned h_bitmap with gdi32.DeleteObject(h_bitmap).
        """
        h_screen_dc = None
        h_mem_dc = None
        h_bitmap = None
        old_bitmap = None
        h_scaled_dc = None
        h_scaled_bitmap = None
        old_scaled_bitmap = None
        try:
            u32 = ctypes.windll.user32
            g32 = ctypes.windll.gdi32

            # Declare 64-bit safe signatures
            u32.GetDC.argtypes = [ctypes.c_void_p]
            u32.GetDC.restype = ctypes.c_void_p
            u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            u32.ReleaseDC.restype = ctypes.c_int

            g32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
            g32.CreateCompatibleDC.restype = ctypes.c_void_p
            g32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
            g32.CreateCompatibleBitmap.restype = ctypes.c_void_p
            g32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            g32.SelectObject.restype = ctypes.c_void_p
            g32.BitBlt.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint32,
            ]
            g32.BitBlt.restype = ctypes.c_int
            g32.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
            g32.SetStretchBltMode.restype = ctypes.c_int
            g32.SetBrushOrgEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
            g32.SetBrushOrgEx.restype = ctypes.c_int
            g32.StretchBlt.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint32,
            ]
            g32.StretchBlt.restype = ctypes.c_int
            g32.DeleteObject.argtypes = [ctypes.c_void_p]
            g32.DeleteObject.restype = ctypes.c_int
            g32.DeleteDC.argtypes = [ctypes.c_void_p]
            g32.DeleteDC.restype = ctypes.c_int

            src_x, src_y, src_w, src_h = self._compute_capture_rect(hwnd)
            if src_w <= 0 or src_h <= 0:
                return None

            target_w, target_h = src_w, src_h
            if max_width and max_width > 0 and src_w > max_width:
                scale = max_width / float(src_w)
                target_w = int(max_width)
                target_h = max(1, int(src_h * scale))

            h_screen_dc = u32.GetDC(None)
            if not h_screen_dc:
                return None

            h_mem_dc = g32.CreateCompatibleDC(h_screen_dc)
            if not h_mem_dc:
                return None

            h_bitmap = g32.CreateCompatibleBitmap(h_screen_dc, src_w, src_h)
            if not h_bitmap:
                return None

            old_bitmap = g32.SelectObject(h_mem_dc, h_bitmap)
            if not old_bitmap:
                return None

            if not g32.BitBlt(h_mem_dc, 0, 0, src_w, src_h, h_screen_dc, src_x, src_y, _SRCCOPY | _CAPTUREBLT):
                return None

            # Optional high-quality HALFTONE downscale
            if target_w != src_w or target_h != src_h:
                h_scaled_dc = g32.CreateCompatibleDC(h_screen_dc)
                if h_scaled_dc:
                    h_scaled_bitmap = g32.CreateCompatibleBitmap(h_screen_dc, target_w, target_h)
                    if h_scaled_bitmap:
                        old_scaled_bitmap = g32.SelectObject(h_scaled_dc, h_scaled_bitmap)
                        if old_scaled_bitmap:
                            g32.SetStretchBltMode(h_scaled_dc, _HALFTONE)
                            g32.SetBrushOrgEx(h_scaled_dc, 0, 0, None)
                            ok_stretch = g32.StretchBlt(
                                h_scaled_dc, 0, 0, target_w, target_h,
                                h_mem_dc, 0, 0, src_w, src_h, _SRCCOPY,
                            )
                            g32.SelectObject(h_scaled_dc, old_scaled_bitmap)
                            old_scaled_bitmap = None
                            if ok_stretch:
                                # Transfer ownership of h_scaled_bitmap to caller; clean up full-res bitmap
                                result_bmp = h_scaled_bitmap
                                h_scaled_bitmap = None
                                return result_bmp, target_w, target_h

            # Return full-resolution bitmap (deselected cleanly in finally)
            g32.SelectObject(h_mem_dc, old_bitmap)
            old_bitmap = None
            result_bmp = h_bitmap
            h_bitmap = None
            return result_bmp, src_w, src_h
        except Exception as e:
            logging.warning(f"GDI screen capture failed: {e}")
            return None
        finally:
            try:
                g32 = ctypes.windll.gdi32
                u32 = ctypes.windll.user32
                if h_scaled_dc and old_scaled_bitmap:
                    g32.SelectObject(h_scaled_dc, old_scaled_bitmap)
                if h_scaled_bitmap:
                    g32.DeleteObject(h_scaled_bitmap)
                if h_scaled_dc:
                    g32.DeleteDC(h_scaled_dc)
                if h_mem_dc and old_bitmap:
                    g32.SelectObject(h_mem_dc, old_bitmap)
                if h_bitmap:
                    g32.DeleteObject(h_bitmap)
                if h_mem_dc:
                    g32.DeleteDC(h_mem_dc)
                if h_screen_dc:
                    u32.ReleaseDC(None, h_screen_dc)
            except Exception:
                pass

    def _hbitmap_to_bgra(self, h_bitmap, width: int, height: int) -> bytes:
        """Read 32-bit top-down BGRA pixels from an unselected HBITMAP."""
        h_dc = None
        try:
            u32 = ctypes.windll.user32
            g32 = ctypes.windll.gdi32
            u32.GetDC.argtypes = [ctypes.c_void_p]
            u32.GetDC.restype = ctypes.c_void_p
            u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            u32.ReleaseDC.restype = ctypes.c_int
            g32.GetDIBits.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
            ]
            g32.GetDIBits.restype = ctypes.c_int

            h_dc = u32.GetDC(None)
            if not h_dc:
                return b""

            bmi = _BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.biWidth = int(width)
            bmi.biHeight = -int(height)  # negative => top-down DIB
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0  # BI_RGB

            pixel_buf = (ctypes.c_ubyte * (width * height * 4))()
            lines_read = g32.GetDIBits(
                h_dc, h_bitmap, 0, int(height),
                ctypes.byref(pixel_buf), ctypes.byref(bmi), 0,  # DIB_RGB_COLORS
            )
            return bytes(pixel_buf) if lines_read > 0 else b""
        except Exception:
            return b""
        finally:
            try:
                if h_dc:
                    ctypes.windll.user32.ReleaseDC(None, h_dc)
            except Exception:
                pass

    def _capture_hwnd_printwindow_bgra(self, hwnd: int, max_width: int = 1280):
        """Fallback for GPU/DirectComposition windows via PrintWindow(PW_RENDERFULLCONTENT=2)."""
        if not hwnd:
            return None
        h_screen_dc = None
        h_mem_dc = None
        h_bitmap = None
        old_bitmap = None
        h_scaled_dc = None
        h_scaled_bitmap = None
        old_scaled_bitmap = None
        try:
            u32 = ctypes.windll.user32
            g32 = ctypes.windll.gdi32

            if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                return None
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            src_w = right - left
            src_h = bottom - top
            if src_w < 100 or src_h < 100:
                return None

            u32.GetDC.argtypes = [ctypes.c_void_p]
            u32.GetDC.restype = ctypes.c_void_p
            u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            u32.ReleaseDC.restype = ctypes.c_int
            u32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
            u32.PrintWindow.restype = ctypes.c_int

            g32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
            g32.CreateCompatibleDC.restype = ctypes.c_void_p
            g32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
            g32.CreateCompatibleBitmap.restype = ctypes.c_void_p
            g32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            g32.SelectObject.restype = ctypes.c_void_p
            g32.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
            g32.SetStretchBltMode.restype = ctypes.c_int
            g32.SetBrushOrgEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
            g32.SetBrushOrgEx.restype = ctypes.c_int
            g32.StretchBlt.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint32,
            ]
            g32.StretchBlt.restype = ctypes.c_int
            g32.DeleteObject.argtypes = [ctypes.c_void_p]
            g32.DeleteObject.restype = ctypes.c_int
            g32.DeleteDC.argtypes = [ctypes.c_void_p]
            g32.DeleteDC.restype = ctypes.c_int

            h_screen_dc = u32.GetDC(None)
            if not h_screen_dc:
                return None
            h_mem_dc = g32.CreateCompatibleDC(h_screen_dc)
            if not h_mem_dc:
                return None
            h_bitmap = g32.CreateCompatibleBitmap(h_screen_dc, src_w, src_h)
            if not h_bitmap:
                return None
            old_bitmap = g32.SelectObject(h_mem_dc, h_bitmap)
            if not old_bitmap:
                return None

            PW_RENDERFULLCONTENT = 0x00000002
            ok = u32.PrintWindow(ctypes.c_void_p(int(hwnd)), h_mem_dc, PW_RENDERFULLCONTENT)
            if not ok:
                return None

            out_bmp, out_w, out_h = h_bitmap, src_w, src_h
            if max_width and max_width > 0 and src_w > max_width:
                scale = max_width / float(src_w)
                target_w = int(max_width)
                target_h = max(1, int(src_h * scale))
                h_scaled_dc = g32.CreateCompatibleDC(h_screen_dc)
                if h_scaled_dc:
                    h_scaled_bitmap = g32.CreateCompatibleBitmap(h_screen_dc, target_w, target_h)
                    if h_scaled_bitmap:
                        old_scaled_bitmap = g32.SelectObject(h_scaled_dc, h_scaled_bitmap)
                        if old_scaled_bitmap:
                            g32.SetStretchBltMode(h_scaled_dc, _HALFTONE)
                            g32.SetBrushOrgEx(h_scaled_dc, 0, 0, None)
                            if g32.StretchBlt(
                                h_scaled_dc, 0, 0, target_w, target_h,
                                h_mem_dc, 0, 0, src_w, src_h, _SRCCOPY,
                            ):
                                g32.SelectObject(h_scaled_dc, old_scaled_bitmap)
                                old_scaled_bitmap = None
                                out_bmp, out_w, out_h = h_scaled_bitmap, target_w, target_h

            # Deselect source bitmap before GetDIBits
            g32.SelectObject(h_mem_dc, old_bitmap)
            old_bitmap = None
            bgra = self._hbitmap_to_bgra(out_bmp, out_w, out_h)
            return (bgra, out_w, out_h) if bgra else None
        except Exception:
            return None
        finally:
            try:
                g32 = ctypes.windll.gdi32
                u32 = ctypes.windll.user32
                if h_scaled_dc and old_scaled_bitmap:
                    g32.SelectObject(h_scaled_dc, old_scaled_bitmap)
                if h_scaled_bitmap:
                    g32.DeleteObject(h_scaled_bitmap)
                if h_scaled_dc:
                    g32.DeleteDC(h_scaled_dc)
                if h_mem_dc and old_bitmap:
                    g32.SelectObject(h_mem_dc, old_bitmap)
                if h_bitmap:
                    g32.DeleteObject(h_bitmap)
                if h_mem_dc:
                    g32.DeleteDC(h_mem_dc)
                if h_screen_dc:
                    u32.ReleaseDC(None, h_screen_dc)
            except Exception:
                pass

    def capture_screen_to_image_bytes(self, hwnd: int = 0, max_width: int = 1280) -> tuple[bytes, str]:
        """Capture target window/screen via GDI BitBlt, auto-retrying with PrintWindow(PW_RENDERFULLCONTENT)
        if an all-black frame is detected. Rejects protected all-black frames instead of sending blank images.
        """
        self.last_capture_status = ""
        bgra = b""
        width = height = 0

        captured = self.capture_screen_to_bitmap(hwnd=hwnd, max_width=max_width)
        if captured:
            h_bitmap, width, height = captured
            try:
                bgra = self._hbitmap_to_bgra(h_bitmap, width, height)
            finally:
                try:
                    g32 = ctypes.windll.gdi32
                    g32.DeleteObject.argtypes = [ctypes.c_void_p]
                    g32.DeleteObject.restype = ctypes.c_int
                    g32.DeleteObject(h_bitmap)
                except Exception:
                    pass

        # If BitBlt returned an all-black frame (e.g. GPU/DirectComposition window), try PrintWindow
        if (not bgra or _is_black_frame_bgra(bgra, width, height)) and hwnd:
            pw_res = self._capture_hwnd_printwindow_bgra(hwnd=hwnd, max_width=max_width)
            if pw_res:
                pw_bgra, pw_w, pw_h = pw_res
                if pw_bgra and not _is_black_frame_bgra(pw_bgra, pw_w, pw_h):
                    bgra, width, height = pw_bgra, pw_w, pw_h

        if not bgra:
            self.last_capture_status = "empty"
            return b"", ""

        if _is_black_frame_bgra(bgra, width, height):
            self.last_capture_status = "black_frame"
            return b"", ""

        img_bytes, mime = _bgra_to_image_bytes(bgra, width, height)
        self.last_capture_status = "ok" if img_bytes else "encode_failed"
        return img_bytes, mime


_SCHRON_ENHANCER = SchronCaptureEnhancer()


def set_window_exclude_from_capture(hwnd):
    """Best-effort: hide window from screen capture APIs via SchronCaptureEnhancer."""
    _SCHRON_ENHANCER.apply_schron_style_capture(hwnd)


# Device verification and license checks removed.
# The application now runs without performing MAC/device verification.

def _D(s: str) -> str:
    """De-obfuscate string at runtime."""
    try:
        return base64.b64decode(s).decode("utf-8")[::-1]
    except Exception:
        return ""

# Vercel Edge AI Hub constants (Obfuscated)
BRIDGE_URL = _D("ZXRhcmVuZWcvZWdkaXJiL2lwYS9wcGEubGVjcmV2Ljc5LWVwdWF0LWlocC1iZXcvLzpzcHR0aA==")
APP_SECRET = os.environ.get(_D("VEVSQ0VTX1BQQQ=="), _D("NjIwMi10ZXJjZXMtcHBha2NvbA=="))


_LAST_BRIDGE_ERROR: str = ""

def _call_vercel_bridge(
    prompt_text: str,
    system_prompt: str = "",
    mode: str = "code",
    options_count: int = 4,
    image_bytes: bytes = b"",
    image_mime: str = "image/png",
) -> str | None:
    """Send question/code prompt (and optional captured screen image) to Vercel Edge AI Hub.
    Bypasses campus Wi-Fi blocking (HTTP 403), eliminates client key exposure,
    and benefits from server-side Gemini rotation + Groq failover.
    """
    global _LAST_BRIDGE_ERROR
    _LAST_BRIDGE_ERROR = ""
    try:
        headers = {
            "Content-Type": "application/json",
            "x-app-secret": APP_SECRET,
        }
        payload = {
            "mode": mode,
            "prompt": prompt_text,
            "systemPrompt": system_prompt,
            "optionsCount": options_count,
            "language": _RUNTIME_LANGUAGE,
            "regKey": _RUNTIME_REG_KEY,
        }
        if image_bytes:
            payload["imageBase64"] = base64.b64encode(image_bytes).decode("ascii")
            payload["imageMimeType"] = image_mime or "image/png"
        resp = HTTP_SESSION.post(BRIDGE_URL, headers=headers, json=payload, timeout=(5, 75), verify=SSL_VERIFY)
        if resp is not None:
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    if data.get("text"):
                        return str(data["text"]).strip()
                    candidates = data.get("candidates")
                    if candidates and isinstance(candidates, list) and len(candidates) > 0:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        if parts and isinstance(parts, list):
                            return parts[0].get("text", "").strip()
            else:
                try:
                    err_json = resp.json()
                    _LAST_BRIDGE_ERROR = err_json.get("error") or err_json.get("message") or f"Bridge HTTP {resp.status_code}"
                except Exception:
                    _LAST_BRIDGE_ERROR = f"Bridge HTTP {resp.status_code}: {resp.text[:120].strip()}"
                logging.warning(f"Vercel Bridge returned HTTP {resp.status_code}: {_LAST_BRIDGE_ERROR}")
    except Exception as e:
        _LAST_BRIDGE_ERROR = f"Bridge network failure: {str(e)[:120]}"
        logging.warning(f"Vercel Bridge query failed: {e}")
    return None


_IGNORED_WINDOW_CLASSES = frozenset({
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Progman",
    "WorkerW",
    "NotifyIconOverflowWindow",
    "TrayNotifyWnd",
    "TaskListThumbnailWnd",
    "Windows.UI.Core.CoreWindow",
    "ApplicationManager_ImmersiveShellWindow",
    "MultitaskingViewFrame",
    "ForegroundStaging",
    "EdgeUiInputTopWndClass",
})

_BROWSER_WINDOW_CLASSES = frozenset({
    "Chrome_WidgetWin_1",
    "Chrome_WidgetWin_0",
    "Chrome_RenderWidgetHostHWND",
    "CefBrowserWindow",
    "MozillaWindowClass",
    "ApplicationFrameWindow",
})

_CHROMIUM_RENDER_CLASSES = frozenset({
    "Chrome_RenderWidgetHostHWND",
    "CefBrowserWindow",
})

# Internal Chromium/Win32 placeholder window names that are NEVER real page content
_JUNK_EXTRACTED_LINES = frozenset({
    "chrome legacy window",
    "intermediate d3d window",
    "chrome_renderwidgethosthwnd",
    "chrome_widgetwin_0",
    "chrome_widgetwin_1",
    "cefbrowserwindow",
    "browserview",
    "webview2",
    "edgewebview",
    "legacyrenderwidgethosthwnd",
    "desktopwindowxamlsource",
    "applicationframeinputsinkwindow",
})

# Standard OS window-frame button labels ignored when deciding if extracted text is meaningful
_WINDOW_CHROME_NOISE_LINES = frozenset({
    "minimize",
    "maximize",
    "restore",
    "close",
    "system",
    "menu bar",
    "title bar",
    "application",
})

_UIA_MOD_LOCK = threading.Lock()
_UIA_COMTYPES_MOD = None
_UIA_COMTYPES_FAILED = False


@contextmanager
def _com_thread_scope():
    """Initialize COM for the current worker thread and balance with CoUninitialize."""
    initialized = False
    try:
        try:
            pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
            initialized = True
        except Exception:
            try:
                pythoncom.CoInitialize()
                initialized = True
            except Exception:
                initialized = False
        yield
    finally:
        if initialized:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


def _get_hwnd_pid(hwnd: int) -> int:
    try:
        pid = ctypes.c_uint32(0)
        fn = ctypes.windll.user32.GetWindowThreadProcessId
        fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        fn.restype = ctypes.c_uint32
        fn(ctypes.c_void_p(int(hwnd)), ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _is_valid_capture_hwnd(hwnd: int, exclude_hwnd: int = 0) -> bool:
    if not hwnd or int(hwnd) == int(exclude_hwnd or 0):
        return False
    try:
        if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return False
        if _get_hwnd_pid(hwnd) == os.getpid():
            return False
        cls = win32gui.GetClassName(hwnd)
        if cls in _IGNORED_WINDOW_CLASSES:
            return False
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        if (right - left) <= 0 or (bottom - top) <= 0:
            return False
        return True
    except Exception:
        return False


def _find_topmost_valid_hwnd(exclude_hwnd: int = 0) -> int:
    """Return the topmost visible non-shell, non-self application window."""
    primary = [0]
    fallback = [0]

    def _enum_cb(hwnd, _):
        if not _is_valid_capture_hwnd(hwnd, exclude_hwnd):
            return True
        if not fallback[0]:
            fallback[0] = hwnd
        try:
            exstyle = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if exstyle & win32con.WS_EX_TOOLWINDOW:
                return True
        except Exception:
            pass
        primary[0] = hwnd
        return False

    try:
        win32gui.EnumWindows(_enum_cb, None)
    except Exception:
        pass  # pywin32 raises error(0) when EnumWindows callback returns False
    return primary[0] or fallback[0]


def _find_chromium_render_hwnds(hwnd: int) -> list:
    """Locate embedded Chromium/Electron/CEF/WebView2 render-widget child HWNDs."""
    found = []
    seen = set()
    try:
        cls = win32gui.GetClassName(hwnd)
        if cls in _CHROMIUM_RENDER_CLASSES:
            found.append(hwnd)
            seen.add(hwnd)
    except Exception:
        pass

    def _enum_child(ch, _):
        try:
            if ch not in seen and win32gui.IsWindowVisible(ch):
                ccls = win32gui.GetClassName(ch)
                if ccls in _CHROMIUM_RENDER_CLASSES:
                    found.append(ch)
                    seen.add(ch)
        except Exception:
            pass
        return len(found) < 8

    try:
        win32gui.EnumChildWindows(hwnd, _enum_child, None)
    except Exception:
        pass
    return found


def _wake_chromium_accessibility(hwnds: list) -> None:
    """Send standard WM_GETOBJECT(OBJID_CLIENT) to Chromium render HWNDs so lazy accessibility trees initialize."""
    if not hwnds:
        return
    try:
        u32 = ctypes.windll.user32
        send_to = u32.SendMessageTimeoutW
        send_to.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        send_to.restype = ctypes.c_size_t
        WM_GETOBJECT = 0x003D
        OBJID_CLIENT = -4
        SMTO_ABORTIFHUNG = 0x0002
        for h in hwnds:
            res = ctypes.c_size_t(0)
            try:
                send_to(
                    ctypes.c_void_p(int(h)),
                    WM_GETOBJECT,
                    0,
                    OBJID_CLIENT,
                    SMTO_ABORTIFHUNG,
                    150,
                    ctypes.byref(res),
                )
            except Exception:
                pass
    except Exception:
        pass


def _clean_extracted_lines(lines: list) -> str:
    cleaned = []
    prev = None
    for raw in lines:
        if not raw:
            continue
        for sub in str(raw).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            s = sub.strip()
            if not s or s == prev:
                continue
            if s.lower() in _JUNK_EXTRACTED_LINES:
                continue
            cleaned.append(s)
            prev = s
    return "\n".join(cleaned).strip()


def _is_meaningful_text(text: str, hwnd: int) -> bool:
    t = (text or "").strip()
    if len(t) < 20:
        return False
    title_lower = ""
    try:
        title_lower = (win32gui.GetWindowText(hwnd) or "").strip().lower()
    except Exception:
        title_lower = ""

    meaningful_parts = []
    for raw_line in t.splitlines():
        s = raw_line.strip()
        if not s:
            continue
        sl = s.lower()
        if sl in _JUNK_EXTRACTED_LINES or sl in _WINDOW_CHROME_NOISE_LINES:
            continue
        if title_lower and sl == title_lower:
            continue
        meaningful_parts.append(s)

    meaningful = "\n".join(meaningful_parts).strip()
    return len(meaningful) >= 20


# UIA control types that only contain browser/window chrome (tabs, toolbars, scrollbars, menus)
_UIA_SKIP_SUBTREE_CTRLS = frozenset({
    50010,  # MenuBar
    50014,  # ScrollBar
    50017,  # StatusBar
    50018,  # Tab (browser tab strip)
    50021,  # ToolBar (address bar, bookmarks, extensions)
    50027,  # Thumb
    50037,  # TitleBar
    50038,  # Separator
})

# Exact case-insensitive UI/exam portal boilerplate lines to strip before sending to AI
_PORTAL_NOISE_EXACT = frozenset({
    "save & next",
    "save and next",
    "save",
    "mark for review",
    "mark for review & next",
    "mark for review and next",
    "unmark",
    "clear response",
    "clear selection",
    "clear answer",
    "reset",
    "previous",
    "previous question",
    "prev",
    "next",
    "next question",
    "submit",
    "submit test",
    "submit exam",
    "submit assessment",
    "end test",
    "finish",
    "finish test",
    "instructions",
    "view instructions",
    "read instructions",
    "question palette",
    "question paper",
    "legend",
    "answered",
    "not answered",
    "unanswered",
    "not visited",
    "marked for review",
    "answered & marked for review",
    "answered and marked for review",
    "rough sheet",
    "scratchpad",
    "calculator",
    "fullscreen",
    "exit fullscreen",
    "report issue",
    "report a problem",
    "report question",
    "help",
    "support",
    "chat with support",
    "logout",
    "log out",
    "sign out",
    "skip to main content",
    "skip to content",
    "back",
    "forward",
    "reload",
    "refresh",
    "new tab",
    "bookmarks",
    "extensions",
    "downloads",
    "history",
    "settings",
    "zoom in",
    "zoom out",
    "reset zoom",
    "proctoring active",
    "webcam",
    "microphone",
    "screen sharing",
    "stop sharing",
    "hide",
    "expand",
    "collapse",
    "menu",
    "profile",
    "notifications",
    "search",
    "time remaining",
    "time left",
    "remaining time",
    "timer",
})

_PORTAL_NOISE_PREFIXES = (
    "powered by ",
    "copyright ",
    "©",
    "all rights reserved",
    "terms of service",
    "terms & conditions",
    "privacy policy",
    "candidate name:",
    "candidate id:",
    "roll no:",
    "roll number:",
    "test id:",
    "assessment id:",
    "logged in as",
    "session id:",
    "time remaining:",
    "time left:",
    "remaining time:",
    "answered:",
    "not answered:",
    "not visited:",
    "marked for review:",
    "total questions:",
    "attempted:",
    "clicking the 'submit'",
    "clicking the submit",
)

# Legitimate short MCQ options that may repeat across multiple questions on one page
_MCQ_KEEP_REPEAT_OPTIONS = frozenset({
    "a", "b", "c", "d", "e", "1", "2", "3", "4", "5",
    "true", "false", "yes", "no", "both", "neither",
    "none of the above", "all of the above", "none of these", "all of these",
    "both a and b", "both (a) and (b)", "cannot be determined", "data inadequate",
})

_RE_PURE_URL = re.compile(r"^(?:https?://|www\.|javascript:|data:|chrome(?:-extension)?://|edge://)\S+$", re.I)
_RE_INLINE_LONG_URL = re.compile(r"\s*[-|:]?\s*https?://\S{30,}", re.I)
_RE_PURE_TIMER = re.compile(
    r"^(?:\d{1,2}\s*:\s*\d{2}(?:\s*:\s*\d{2})?(?:\s*(?:am|pm|hrs?|mins?|secs?))?|"
    r"(?:\d+\s*(?:hr|hrs|hour|hours|min|mins|minute|minutes|sec|secs|second|seconds)\s*){1,3})$",
    re.I,
)
_RE_PALETTE_TOKEN = re.compile(r"^(?:q\.?\s*)?\d{1,3}\.?$", re.I)
_RE_STATUS_COUNTER = re.compile(
    r"^(?:answered|not\s+answered|unanswered|not\s+visited|marked(?:\s+for\s+review)?|attempted|remaining|total)\s*[:\-]?\s*\d+(?:\s*/\s*\d+)?$",
    re.I,
)
_RE_OPTION_LINE = re.compile(r"^(?:[a-e]\s*[.)]|\([a-e]\)|option\s*[a-e1-5]\b|[1-5]\s*[.)])\s*\S", re.I)


def _scrub_captured_noise(text: str, mode: str = 'general', max_chars: int = 35000) -> str:
    """
    Strip browser/portal UI clutter, raw URLs, timers, sidebar question-palette number runs,
    and UIA/MSAA parent-child echo duplicates while preserving real questions, options, and code.
    """
    if not text:
        return ""

    raw_lines = [ln.strip() for ln in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")]

    # Pass 1: Remove contiguous sidebar question-palette runs (>= 5 consecutive bare numbers / Q-numbers)
    pass1 = []
    idx = 0
    n_raw = len(raw_lines)
    while idx < n_raw:
        s = raw_lines[idx]
        if s and _RE_PALETTE_TOKEN.match(s):
            j = idx
            while j < n_raw and raw_lines[j] and _RE_PALETTE_TOKEN.match(raw_lines[j]):
                j += 1
            if (j - idx) >= 5:
                idx = j
                continue
        pass1.append(s)
        idx += 1

    # Pass 2: Drop URLs, timers, browser/portal UI labels, and status counters
    pass2 = []
    for s in pass1:
        if not s:
            continue
        if _RE_PURE_URL.match(s):
            continue
        # Strip embedded long URLs (e.g. "Assessment - https://assess.cocubes.com/... - Google Chrome")
        s = _RE_INLINE_LONG_URL.sub("", s).strip(" -|:\t")
        if not s:
            continue
        sl = s.lower()
        if sl in _JUNK_EXTRACTED_LINES or sl in _WINDOW_CHROME_NOISE_LINES or sl in _PORTAL_NOISE_EXACT:
            continue
        if any(sl.startswith(pref) for pref in _PORTAL_NOISE_PREFIXES):
            continue
        if _RE_PURE_TIMER.match(s) or _RE_STATUS_COUNTER.match(s):
            continue
        # Strip trailing browser suffix from window title lines if present
        for browser_suf in (" - google chrome", " - microsoft edge", " - mozilla firefox", " - brave"):
            if sl.endswith(browser_suf):
                s = s[: -len(browser_suf)].strip(" -|:")
                sl = s.lower()
                break
        if not s:
            continue
        pass2.append(s)

    # Pass 3: Remove consecutive duplicates, UIA adjacent parent/child echo fragments,
    # and repeated short UI chrome labels (preserving code lines in code mode and valid repeated MCQ options)
    deduped = []
    seen_short = set()
    n2 = len(pass2)
    for i, s in enumerate(pass2):
        if deduped and s == deduped[-1]:
            continue
        sl = s.lower()
        is_opt = bool(_RE_OPTION_LINE.match(s)) or (sl in _MCQ_KEEP_REPEAT_OPTIONS)

        # Drop adjacent substring echoes produced when UIA emits both container Name and child Text
        if mode != "code" and len(s) <= 90 and not is_opt:
            prev_l = deduped[-1].lower() if deduped else ""
            next_l = pass2[i + 1].lower() if (i + 1) < n2 else ""
            if (prev_l and len(prev_l) > len(sl) and sl in prev_l) or (
                next_l and len(next_l) > len(sl) and sl in next_l
            ):
                continue

        # In non-code mode, drop non-adjacent repeated short UI labels (e.g., repeated nav/section badges)
        if mode != "code" and len(s) <= 45 and not is_opt:
            if sl in seen_short:
                continue
            seen_short.add(sl)

        deduped.append(s)

    cleaned = "\n".join(deduped).strip()
    if max_chars and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit("\n", 1)[0].strip() or cleaned[:max_chars]
    return cleaned


def _get_uia_comtypes_module():
    global _UIA_COMTYPES_MOD, _UIA_COMTYPES_FAILED
    if _UIA_COMTYPES_MOD is not None:
        return _UIA_COMTYPES_MOD
    if _UIA_COMTYPES_FAILED:
        return None
    with _UIA_MOD_LOCK:
        if _UIA_COMTYPES_MOD is not None:
            return _UIA_COMTYPES_MOD
        if _UIA_COMTYPES_FAILED:
            return None
        try:
            import comtypes.client
            _UIA_COMTYPES_MOD = comtypes.client.GetModule("UIAutomationCore.dll")
            return _UIA_COMTYPES_MOD
        except Exception:
            _UIA_COMTYPES_FAILED = True
            return None


def _extract_via_uia_comtypes(hwnd: int, deadline_sec: float = 3.5) -> str:
    """Passive UI Automation text extraction via comtypes + UIAutomationCore.dll."""
    uia_mod = _get_uia_comtypes_module()
    if uia_mod is None:
        return ""
    try:
        import comtypes.client
        uia = comtypes.client.CreateObject(
            "{FF48DBA4-60EF-4201-AA87-54103EEF594E}",
            interface=uia_mod.IUIAutomation,
        )
        root = uia.ElementFromHandle(int(hwnd))
        if not root:
            return ""

        walker = uia.ControlViewWalker
        deadline = time.monotonic() + deadline_sec
        max_nodes = 3500
        max_depth = 100
        visited = 0
        lines = []
        doc_chunks = []

        # UIA pattern / control type constants
        UIA_VALUE_PATTERN_ID = 10002
        UIA_TEXT_PATTERN_ID = 10014
        UIA_COMBO_CTRL = 50003
        UIA_EDIT_CTRL = 50004
        UIA_DOCUMENT_CTRL = 50030
        UIA_PANE_CTRL = 50033

        stack = [(root, 0)]
        while stack and visited < max_nodes and time.monotonic() < deadline:
            elem, depth = stack.pop()
            visited += 1

            ctrl_type = 0
            try:
                ctrl_type = int(elem.CurrentControlType)
            except Exception:
                pass

            if depth > 0 and ctrl_type in _UIA_SKIP_SUBTREE_CTRLS:
                continue

            try:
                name = elem.CurrentName
                if name and isinstance(name, str) and name.strip():
                    lines.append(name)
            except Exception:
                pass

            if ctrl_type in (UIA_COMBO_CTRL, UIA_EDIT_CTRL, UIA_DOCUMENT_CTRL):
                try:
                    pat = elem.GetCurrentPattern(UIA_VALUE_PATTERN_ID)
                    if pat:
                        val_pat = pat.QueryInterface(uia_mod.IUIAutomationValuePattern)
                        val = val_pat.CurrentValue
                        if val and isinstance(val, str) and val.strip():
                            lines.append(val)
                except Exception:
                    pass

            if depth == 0 or ctrl_type in (UIA_EDIT_CTRL, UIA_DOCUMENT_CTRL, UIA_PANE_CTRL):
                try:
                    tpat = elem.GetCurrentPattern(UIA_TEXT_PATTERN_ID)
                    if tpat:
                        txt_pat = tpat.QueryInterface(uia_mod.IUIAutomationTextPattern)
                        doc_range = txt_pat.DocumentRange
                        if doc_range:
                            doc_txt = doc_range.GetText(-1)
                            if doc_txt and isinstance(doc_txt, str) and doc_txt.strip():
                                doc_chunks.append(doc_txt)
                except Exception:
                    pass

            if depth < max_depth:
                children = []
                try:
                    child = walker.GetFirstChildElement(elem)
                    child_cap = 0
                    while child and child_cap < 400 and time.monotonic() < deadline:
                        children.append(child)
                        child_cap += 1
                        try:
                            child = walker.GetNextSiblingElement(child)
                        except Exception:
                            break
                except Exception:
                    pass
                for ch in reversed(children):
                    stack.append((ch, depth + 1))

        tree_text = _clean_extracted_lines(lines)
        doc_text = _clean_extracted_lines(doc_chunks)
        if len(doc_text) > len(tree_text):
            return doc_text
        return tree_text or doc_text
    except Exception:
        return ""


def _extract_via_uiautomation_pkg(hwnd: int, deadline_sec: float = 3.5) -> str:
    """Optional UIA fallback when the `uiautomation` Python package is installed."""
    try:
        import uiautomation as auto
    except Exception:
        return ""
    try:
        ctrl = auto.ControlFromHandle(int(hwnd))
        if not ctrl:
            return ""
        deadline = time.monotonic() + deadline_sec
        max_nodes = 2000
        visited = 0
        lines = []
        stack = [(ctrl, 0)]
        while stack and visited < max_nodes and time.monotonic() < deadline:
            node, depth = stack.pop()
            visited += 1
            try:
                name = node.Name
                if name and name.strip():
                    lines.append(name)
            except Exception:
                pass
            try:
                vp = node.GetValuePattern()
                if vp and vp.Value and vp.Value.strip():
                    lines.append(vp.Value)
            except Exception:
                pass
            if depth < 40:
                try:
                    children = node.GetChildren()
                    for ch in reversed(children[:300]):
                        stack.append((ch, depth + 1))
                except Exception:
                    pass
        return _clean_extracted_lines(lines)
    except Exception:
        return ""


class _COM_GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _com_release_raw(ptr_val: int):
    if not ptr_val:
        return
    try:
        vtable = ctypes.cast(ptr_val, ctypes.POINTER(ctypes.c_void_p))[0]
        release_fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(
            ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[2]
        )
        release_fn(ptr_val)
    except Exception:
        pass


def _bstr_to_str_and_free(bstr_val: int) -> str:
    """Read a COM BSTR pointer into a Python str and free it with SysFreeString."""
    if not bstr_val:
        return ""
    try:
        return ctypes.wstring_at(bstr_val)
    except Exception:
        return ""
    finally:
        try:
            fn = ctypes.windll.oleaut32.SysFreeString
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = None
            fn(ctypes.c_void_p(bstr_val))
        except Exception:
            pass


def _com_vtable_fn(ptr_val: int, slot_idx: int, restype, *argtypes):
    """Build a callable ctypes COM method wrapper from an IUnknown pointer and vtable slot."""
    vtable = ctypes.cast(ptr_val, ctypes.POINTER(ctypes.c_void_p))[0]
    fn_addr = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[slot_idx]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(fn_addr)


def _extract_via_uia_ctypes(hwnd: int, deadline_sec: float = 3.5) -> str:
    """Zero-dependency native Windows UI Automation (IUIAutomation) via pure ctypes COM vtables.
    Works on Chrome, Edge, Firefox, Electron, VS Code, WPF, WinUI/UWP, Qt, and Office
    even when neither `comtypes` nor `uiautomation` pip packages are installed.
    """
    uia_ptr = 0
    walker_ptr = 0
    stack = []
    try:
        ole32 = ctypes.windll.ole32
        co_create = ole32.CoCreateInstance
        co_create.argtypes = [
            ctypes.POINTER(_COM_GUID),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(_COM_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        co_create.restype = ctypes.c_long

        # CLSID_CUIAutomation = {FF48DBA4-60EF-4201-AA87-54103EEF594E}
        clsid_uia = _COM_GUID(
            0xFF48DBA4, 0x60EF, 0x4201,
            (ctypes.c_ubyte * 8)(0xAA, 0x87, 0x54, 0x10, 0x3E, 0xEF, 0x59, 0x4E),
        )
        # IID_IUIAutomation = {30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}
        iid_uia = _COM_GUID(
            0x30CBE57D, 0xD9D0, 0x452A,
            (ctypes.c_ubyte * 8)(0xAB, 0x13, 0x7A, 0xC5, 0xAC, 0x48, 0x25, 0xEE),
        )
        # IID_IUIAutomationValuePattern = {A94CD8B1-0844-4CD6-9D2D-640537AB39E9}
        iid_val_pat = _COM_GUID(
            0xA94CD8B1, 0x0844, 0x4CD6,
            (ctypes.c_ubyte * 8)(0x9D, 0x2D, 0x64, 0x05, 0x37, 0xAB, 0x39, 0xE9),
        )
        # IID_IUIAutomationTextPattern = {32EBA289-3583-42C9-9C59-3B6D9A1E9B6A}
        iid_txt_pat = _COM_GUID(
            0x32EBA289, 0x3583, 0x42C9,
            (ctypes.c_ubyte * 8)(0x9C, 0x59, 0x3B, 0x6D, 0x9A, 0x1E, 0x9B, 0x6A),
        )

        out_uia = ctypes.c_void_p(0)
        hr = co_create(ctypes.byref(clsid_uia), None, 1, ctypes.byref(iid_uia), ctypes.byref(out_uia))
        if hr != 0 or not out_uia.value:
            return ""
        uia_ptr = out_uia.value

        # IUIAutomation::ElementFromHandle (vtable slot 6)
        root_out = ctypes.c_void_p(0)
        fn_from_hwnd = _com_vtable_fn(uia_ptr, 6, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        hr = fn_from_hwnd(uia_ptr, ctypes.c_void_p(int(hwnd)), ctypes.byref(root_out))
        if hr != 0 or not root_out.value:
            return ""

        # IUIAutomation::get_ControlViewWalker (vtable slot 14)
        walker_out = ctypes.c_void_p(0)
        fn_get_walker = _com_vtable_fn(uia_ptr, 14, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
        hr = fn_get_walker(uia_ptr, ctypes.byref(walker_out))
        if hr != 0 or not walker_out.value:
            _com_release_raw(root_out.value)
            return ""
        walker_ptr = walker_out.value

        # IUIAutomationTreeWalker methods: slot 4 = GetFirstChildElement, slot 6 = GetNextSiblingElement
        fn_first_child = _com_vtable_fn(
            walker_ptr, 4, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        )
        fn_next_sibling = _com_vtable_fn(
            walker_ptr, 6, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        )

        UIA_VALUE_PATTERN_ID = 10002
        UIA_TEXT_PATTERN_ID = 10014
        UIA_COMBO_CTRL = 50003
        UIA_EDIT_CTRL = 50004
        UIA_DOCUMENT_CTRL = 50030
        UIA_PANE_CTRL = 50033

        deadline = time.monotonic() + deadline_sec
        max_nodes = 3500
        max_depth = 100
        visited = 0
        lines = []
        doc_chunks = []

        stack = [(root_out.value, 0)]
        while stack and visited < max_nodes and time.monotonic() < deadline:
            elem_ptr, depth = stack.pop()
            visited += 1
            try:
                # IUIAutomationElement::get_CurrentControlType (slot 21)
                ctrl_type_out = ctypes.c_int(0)
                try:
                    fn_ct = _com_vtable_fn(elem_ptr, 21, ctypes.c_long, ctypes.POINTER(ctypes.c_int))
                    if fn_ct(elem_ptr, ctypes.byref(ctrl_type_out)) == 0:
                        ctrl_type = int(ctrl_type_out.value)
                    else:
                        ctrl_type = 0
                except Exception:
                    ctrl_type = 0

                # Skip browser/window chrome subtrees (tabs, toolbars, scrollbars, menus, titlebar)
                if depth > 0 and ctrl_type in _UIA_SKIP_SUBTREE_CTRLS:
                    continue

                # IUIAutomationElement::get_CurrentName (slot 23)
                try:
                    bstr_out = ctypes.c_void_p(0)
                    fn_name = _com_vtable_fn(elem_ptr, 23, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
                    if fn_name(elem_ptr, ctypes.byref(bstr_out)) == 0 and bstr_out.value:
                        name = _bstr_to_str_and_free(bstr_out.value)
                        if name and name.strip():
                            lines.append(name)
                except Exception:
                    pass

                # ValuePattern only on input/document controls (avoids dumping raw URLs from Hyperlinks)
                if ctrl_type in (UIA_COMBO_CTRL, UIA_EDIT_CTRL, UIA_DOCUMENT_CTRL):
                    try:
                        pat_out = ctypes.c_void_p(0)
                        fn_pat = _com_vtable_fn(
                            elem_ptr, 14, ctypes.c_long,
                            ctypes.c_int, ctypes.POINTER(_COM_GUID), ctypes.POINTER(ctypes.c_void_p),
                        )
                        if fn_pat(elem_ptr, UIA_VALUE_PATTERN_ID, ctypes.byref(iid_val_pat), ctypes.byref(pat_out)) == 0 and pat_out.value:
                            try:
                                vbstr = ctypes.c_void_p(0)
                                fn_val = _com_vtable_fn(pat_out.value, 4, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
                                if fn_val(pat_out.value, ctypes.byref(vbstr)) == 0 and vbstr.value:
                                    val = _bstr_to_str_and_free(vbstr.value)
                                    if val and val.strip():
                                        lines.append(val)
                            finally:
                                _com_release_raw(pat_out.value)
                    except Exception:
                        pass

                # TextPattern::get_DocumentRange (slot 7) -> TextRange::GetText (slot 12)
                if depth == 0 or ctrl_type in (UIA_EDIT_CTRL, UIA_DOCUMENT_CTRL, UIA_PANE_CTRL):
                    try:
                        tpat_out = ctypes.c_void_p(0)
                        fn_pat = _com_vtable_fn(
                            elem_ptr, 14, ctypes.c_long,
                            ctypes.c_int, ctypes.POINTER(_COM_GUID), ctypes.POINTER(ctypes.c_void_p),
                        )
                        if fn_pat(elem_ptr, UIA_TEXT_PATTERN_ID, ctypes.byref(iid_txt_pat), ctypes.byref(tpat_out)) == 0 and tpat_out.value:
                            try:
                                rng_out = ctypes.c_void_p(0)
                                fn_doc = _com_vtable_fn(tpat_out.value, 7, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
                                if fn_doc(tpat_out.value, ctypes.byref(rng_out)) == 0 and rng_out.value:
                                    try:
                                        tbstr = ctypes.c_void_p(0)
                                        fn_txt = _com_vtable_fn(
                                            rng_out.value, 12, ctypes.c_long,
                                            ctypes.c_int, ctypes.POINTER(ctypes.c_void_p),
                                        )
                                        if fn_txt(rng_out.value, -1, ctypes.byref(tbstr)) == 0 and tbstr.value:
                                            doc_txt = _bstr_to_str_and_free(tbstr.value)
                                            if doc_txt and doc_txt.strip():
                                                doc_chunks.append(doc_txt)
                                    finally:
                                        _com_release_raw(rng_out.value)
                            finally:
                                _com_release_raw(tpat_out.value)
                    except Exception:
                        pass

                # Traverse children in natural reading order
                if depth < max_depth:
                    children = []
                    child_out = ctypes.c_void_p(0)
                    if fn_first_child(walker_ptr, ctypes.c_void_p(elem_ptr), ctypes.byref(child_out)) == 0 and child_out.value:
                        cur_child = child_out.value
                        child_cap = 0
                        while cur_child and child_cap < 400 and time.monotonic() < deadline:
                            children.append(cur_child)
                            child_cap += 1
                            next_out = ctypes.c_void_p(0)
                            if fn_next_sibling(walker_ptr, ctypes.c_void_p(cur_child), ctypes.byref(next_out)) == 0 and next_out.value:
                                cur_child = next_out.value
                            else:
                                cur_child = 0
                    for ch_ptr in reversed(children):
                        stack.append((ch_ptr, depth + 1))
            finally:
                _com_release_raw(elem_ptr)

        tree_text = _clean_extracted_lines(lines)
        doc_text = _clean_extracted_lines(doc_chunks)
        if len(doc_text) > len(tree_text):
            return doc_text
        return tree_text or doc_text
    except Exception:
        return ""
    finally:
        for rem_ptr, _ in stack:
            _com_release_raw(rem_ptr)
        if walker_ptr:
            _com_release_raw(walker_ptr)
        if uia_ptr:
            _com_release_raw(uia_ptr)


def _extract_via_msaa_oleacc(hwnd: int, deadline_sec: float = 3.0) -> str:
    """Passive MSAA fallback using oleacc.AccessibleObjectFromWindow + pythoncom."""
    try:
        oleacc = ctypes.windll.oleacc
        aofw = oleacc.AccessibleObjectFromWindow
        aofw.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(_COM_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        aofw.restype = ctypes.c_long

        # IID_IAccessible = {618736E0-3C3D-11CF-810C-00AA00389B71}
        iid_iacc = _COM_GUID(
            0x618736E0, 0x3C3D, 0x11CF,
            (ctypes.c_ubyte * 8)(0x81, 0x0C, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71),
        )
        OBJID_CLIENT = 0xFFFFFFFC
        DISPID_ACC_CHILDCOUNT = -5001
        DISPID_ACC_CHILD = -5002
        DISPID_ACC_NAME = -5003
        DISPID_ACC_VALUE = -5004

        deadline = time.monotonic() + deadline_sec
        lines = []
        visited = [0]
        max_nodes = 1800

        def _walk_hwnd(target_h: int):
            ptr = ctypes.c_void_p(0)
            hr = aofw(ctypes.c_void_p(int(target_h)), OBJID_CLIENT, ctypes.byref(iid_iacc), ctypes.byref(ptr))
            if hr != 0 or not ptr.value:
                return
            try:
                root_disp = pythoncom.ObjectFromAddress(ptr.value, pythoncom.IID_IDispatch)
            except Exception:
                _com_release_raw(ptr.value)
                return
            _com_release_raw(ptr.value)

            stack = [(root_disp, 0)]
            while stack and visited[0] < max_nodes and time.monotonic() < deadline:
                disp, depth = stack.pop()
                visited[0] += 1
                for dispid in (DISPID_ACC_NAME, DISPID_ACC_VALUE):
                    try:
                        val = disp.Invoke(dispid, 0, pythoncom.DISPATCH_PROPERTYGET, True, 0)
                        if isinstance(val, str) and val.strip():
                            lines.append(val)
                    except Exception:
                        pass

                if depth >= 30:
                    continue
                try:
                    count = disp.Invoke(DISPID_ACC_CHILDCOUNT, 0, pythoncom.DISPATCH_PROPERTYGET, True)
                    count = int(count) if count else 0
                except Exception:
                    count = 0

                if count <= 0:
                    continue
                child_disps = []
                for idx in range(1, min(count, 250) + 1):
                    if time.monotonic() >= deadline or visited[0] >= max_nodes:
                        break
                    child_obj = None
                    try:
                        child_obj = disp.Invoke(DISPID_ACC_CHILD, 0, pythoncom.DISPATCH_PROPERTYGET, True, idx)
                    except Exception:
                        child_obj = None

                    if child_obj is not None and hasattr(child_obj, "Invoke"):
                        child_disps.append(child_obj)
                    else:
                        for dispid in (DISPID_ACC_NAME, DISPID_ACC_VALUE):
                            try:
                                val = disp.Invoke(dispid, 0, pythoncom.DISPATCH_PROPERTYGET, True, idx)
                                if isinstance(val, str) and val.strip():
                                    lines.append(val)
                            except Exception:
                                pass
                for cd in reversed(child_disps):
                    stack.append((cd, depth + 1))

        _walk_hwnd(hwnd)
        result = _clean_extracted_lines(lines)
        if _is_meaningful_text(result, hwnd):
            return result

        # Probe visible child HWNDs if root client object returned little text
        child_hwnds = []

        def _enum_child(ch, _):
            try:
                if win32gui.IsWindowVisible(ch):
                    child_hwnds.append(ch)
            except Exception:
                pass
            return len(child_hwnds) < 64

        try:
            win32gui.EnumChildWindows(hwnd, _enum_child, None)
        except Exception:
            pass

        for ch in child_hwnds:
            if time.monotonic() >= deadline or visited[0] >= max_nodes:
                break
            _walk_hwnd(ch)

        return _clean_extracted_lines(lines)
    except Exception:
        return ""


def _extract_via_win32_gettext(hwnd: int, deadline_sec: float = 1.5) -> str:
    """Non-blocking Win32 WM_GETTEXT fallback for classic controls (Edit/RichEdit/Static)."""
    try:
        send_msg = ctypes.windll.user32.SendMessageTimeoutW
        send_msg.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        send_msg.restype = ctypes.c_size_t

        WM_GETTEXT = 0x000D
        WM_GETTEXTLENGTH = 0x000E
        SMTO_ABORTIFHUNG = 0x0002
        deadline = time.monotonic() + deadline_sec

        def _read_hwnd_text(h: int) -> str:
            if time.monotonic() >= deadline:
                return ""
            res_len = ctypes.c_size_t(0)
            ok = send_msg(
                ctypes.c_void_p(int(h)), WM_GETTEXTLENGTH, 0, None,
                SMTO_ABORTIFHUNG, 150, ctypes.byref(res_len),
            )
            length = int(res_len.value) if ok else 0
            if length <= 0:
                try:
                    return (win32gui.GetWindowText(h) or "").strip()
                except Exception:
                    return ""
            cap = min(length, 65536)
            buf = ctypes.create_unicode_buffer(cap + 2)
            copied = ctypes.c_size_t(0)
            ok2 = send_msg(
                ctypes.c_void_p(int(h)), WM_GETTEXT, cap + 1, ctypes.cast(buf, ctypes.c_void_p),
                SMTO_ABORTIFHUNG, 150, ctypes.byref(copied),
            )
            return buf.value.strip() if ok2 else ""

        hwnds = [hwnd]

        def _enum_child(ch, _):
            try:
                if win32gui.IsWindowVisible(ch):
                    hwnds.append(ch)
            except Exception:
                pass
            return len(hwnds) < 200

        try:
            win32gui.EnumChildWindows(hwnd, _enum_child, None)
        except Exception:
            pass

        lines = []
        for h in hwnds:
            if time.monotonic() >= deadline:
                break
            t = _read_hwnd_text(h)
            if t:
                lines.append(t)
        return _clean_extracted_lines(lines)
    except Exception:
        return ""


def extract_window_text_from_foreground(target_hwnd: int = 0, exclude_hwnd: int = 0) -> str:
    """
    Extract readable text from target window using the verified native accessibility pipeline:
      Strategy 1: UI Automation (pure ctypes IUIAutomation + TextPattern/ValuePattern, targeting
                  embedded Chrome_RenderWidgetHostHWND children with WM_GETOBJECT wake-up)
      Strategy 2: MSAA (IAccessible via oleacc.dll on Chromium children + top-level window)
    If neither returns meaningful text, returns "" so callers proceed directly to:
      Strategy 3: GDI Desktop BitBlt (SRCCOPY | CAPTUREBLT)
      Strategy 4: PrintWindow (PW_RENDERFULLCONTENT = 0x2)
    """
    hwnd = target_hwnd if _is_valid_capture_hwnd(target_hwnd, exclude_hwnd) else 0
    if not hwnd:
        try:
            fg = win32gui.GetForegroundWindow()
            if _is_valid_capture_hwnd(fg, exclude_hwnd):
                hwnd = fg
        except Exception:
            hwnd = 0
    if not hwnd:
        hwnd = _find_topmost_valid_hwnd(exclude_hwnd)
    if not hwnd:
        return ""

    best_text = ""

    def _update_best(candidate: str) -> bool:
        nonlocal best_text
        cand = _clean_extracted_lines([candidate]) if candidate else ""
        if len(cand) > len(best_text):
            best_text = cand
        return _is_meaningful_text(cand, hwnd)

    try:
        cls = win32gui.GetClassName(hwnd)
    except Exception:
        cls = ""

    # Discover embedded Chromium/Electron/CEF/WebView2 render-widget HWNDs (works even inside WPF/Qt/WinForms hosts)
    render_hwnds = _find_chromium_render_hwnds(hwnd)
    is_browser_or_chromium = (cls in _BROWSER_WINDOW_CLASSES) or bool(render_hwnds)
    if render_hwnds:
        _wake_chromium_accessibility(render_hwnds)

    targets = [rh for rh in render_hwnds if rh != hwnd] + [hwnd]

    def _try_uia_on_targets() -> bool:
        # Strategy 1 (primary): Zero-dependency pure-ctypes UIA (Name + ValuePattern + TextPattern)
        for th in targets:
            if _update_best(_extract_via_uia_ctypes(th)):
                return True
        # Strategy 1 (backup): comtypes UIA if available
        for th in targets:
            if _update_best(_extract_via_uia_comtypes(th)):
                return True
        return False

    # Strategy 1: UI Automation (IUIAutomation)
    if _try_uia_on_targets():
        return best_text

    # Chromium / Electron / CEF / WebView2 / Firefox lazily build their accessibility tree on first query.
    # If the first pass only yielded the title, "Chrome Legacy Window", or empty text, wait 350ms and retry.
    if is_browser_or_chromium:
        time.sleep(0.35)
        if render_hwnds:
            _wake_chromium_accessibility(render_hwnds)
        if _try_uia_on_targets():
            return best_text

    # Strategy 2: Native MSAA (IAccessible via oleacc.dll)
    for th in targets:
        if _update_best(_extract_via_msaa_oleacc(th)):
            return best_text

    # Do not return bare window titles / chrome boilerplate — let callers trigger Strategy 3/4 image capture
    return best_text if _is_meaningful_text(best_text, hwnd) else ""


class CodeExtractThread(QThread):
    # NOTE: Do NOT name this signal `finished` — it shadows QThread.finished()!
    extracted = pyqtSignal(str, bytes, str)  # (text, image_bytes, image_mime)
    error = pyqtSignal(str)

    def __init__(self, target_hwnd: int = 0, exclude_hwnd: int = 0):
        super().__init__()
        self._target_hwnd = target_hwnd  # pre-captured non-TITAN hwnd from HWNDTracker
        self._exclude_hwnd = exclude_hwnd

    def run(self):
        try:
            capture_hwnd = self._target_hwnd
            with _com_thread_scope():
                text = extract_window_text_from_foreground(self._target_hwnd, exclude_hwnd=self._exclude_hwnd)
                if not _is_meaningful_text(text, capture_hwnd):
                    try:
                        fg = win32gui.GetForegroundWindow()
                        if fg != self._target_hwnd and _is_valid_capture_hwnd(fg, self._exclude_hwnd):
                            fg_text = extract_window_text_from_foreground(fg, exclude_hwnd=self._exclude_hwnd)
                            if _is_meaningful_text(fg_text, fg):
                                capture_hwnd = fg
                                text = fg_text
                    except Exception:
                        pass
                if not _is_meaningful_text(text, capture_hwnd):
                    top = _find_topmost_valid_hwnd(self._exclude_hwnd)
                    if top and top != self._target_hwnd:
                        top_text = extract_window_text_from_foreground(top, exclude_hwnd=self._exclude_hwnd)
                        if _is_meaningful_text(top_text, top):
                            capture_hwnd = top
                            text = top_text

            clean_text = _scrub_captured_noise(text, mode='code', max_chars=35000) if text else ""
            img_bytes, img_mime = b"", ""
            # Strategy 3 & 4 fallback: GDI BitBlt (SRCCOPY|CAPTUREBLT) -> PrintWindow(PW_RENDERFULLCONTENT)
            if not _is_meaningful_text(clean_text, capture_hwnd):
                clean_text = ""
                img_bytes, img_mime = _SCHRON_ENHANCER.capture_screen_to_image_bytes(
                    hwnd=capture_hwnd, max_width=1280
                )
            self.extracted.emit(clean_text, img_bytes, img_mime)
        except Exception as e:
            self.error.emit(str(e))

class CodeChatbotThread(QThread):
    """Thread to send a prompt (text and/or captured screen image) to a generative model."""
    response_ready = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    MAX_429_RETRIES = 1
    BASE_429_BACKOFF_SECONDS = 1

    MODEL_FALLBACKS = [
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-flash-latest",
    ]

    def __init__(self, prompt, api_keys=None, image_bytes: bytes = b"", image_mime: str = "image/png"):
        super().__init__()
        self.prompt = prompt or ""
        self.api_keys = list(api_keys or [])
        self.image_bytes = image_bytes or b""
        self.image_mime = image_mime or "image/png"

    def _strip_code_comments(self, code: str) -> str:
        """Post-processing safety net: remove comment lines the AI added despite instructions.

        Strips:
          - Single-line //  comments (Java, C, C++, JS)
          - Single-line #   comments (Python, bash) — but NOT shebang lines
          - Block   /* … */ comments (single or multi-line)
          - Block   <!-- … --> comments (HTML/XML)
          Empty lines left by removed comments are collapsed (max 1 consecutive blank).
        """
        if not code:
            return code

        import re as _re

        # Remove /* ... */ blocks (greedy=False so we don't eat across blocks)
        code = _re.sub(r'/\*.*?\*/', '', code, flags=_re.DOTALL)

        # Remove <!-- ... --> blocks
        code = _re.sub(r'<!--.*?-->', '', code, flags=_re.DOTALL)

        result_lines = []
        for line in code.splitlines():
            stripped = line.lstrip()

            # Drop pure // comment lines
            if stripped.startswith('//'):
                continue

            # Drop pure # comment lines (keep shebangs like #!/usr/bin/env)
            if stripped.startswith('#') and not stripped.startswith('#!'):
                continue

            # Drop trailing // inline comments (but only if outside strings — simple heuristic)
            # Only strip if the comment is preceded by code (not inside a string literal).
            if '//' in line:
                # Rough check: don't strip if inside a string (contains " or ' before //)
                before_comment = line[:line.index('//')]
                quote_count = before_comment.count('"') + before_comment.count("'")
                if quote_count % 2 == 0:  # even = not inside string
                    line = before_comment.rstrip()

            result_lines.append(line)

        # Collapse consecutive blank lines to maximum 1
        collapsed = []
        prev_blank = False
        for line in result_lines:
            is_blank = not line.strip()
            if is_blank and prev_blank:
                continue
            collapsed.append(line)
            prev_blank = is_blank

        return '\n'.join(collapsed).strip()


    def _extract_response_text(self, response):
        try:
            response_data = response.json()
        except Exception:
            return None

        # OpenAI format check
        if "choices" in response_data and isinstance(response_data["choices"], list) and len(response_data["choices"]) > 0:
            msg = response_data["choices"][0].get("message", {})
            if "content" in msg:
                return str(msg["content"]).strip()

        candidates = response_data.get("candidates") or response_data.get("candidateResponses")
        if candidates and isinstance(candidates, list) and len(candidates) > 0:
            first = candidates[0]
            content = first.get("content") or first.get("message") or {}
            if isinstance(content, dict):
                parts = content.get("parts")
                if parts and isinstance(parts, list) and len(parts) > 0:
                    texts = []
                    for p in parts:
                        if isinstance(p, dict):
                            if p.get("thought"):
                                continue
                            t = p.get("text")
                            if t:
                                texts.append(t)
                        elif isinstance(p, str):
                            texts.append(p)
                    if texts:
                        return "\n".join(texts).strip()

        try:
            answer = response_data.get("candidates", [])[0].get("content", {}).get("parts", [])[0].get("text", "")
            return answer.strip() if answer else None
        except Exception:
            return None

    def _retry_after_seconds(self, response, attempt_index):
        try:
            retry_after = response.headers.get("Retry-After")
            if retry_after and str(retry_after).isdigit():
                return min(int(retry_after), 30)
        except Exception:
            pass

        return min(self.BASE_429_BACKOFF_SECONDS * (2 ** attempt_index), 30)

    def run(self):
        try:
            system_prompt = get_coding_prompt(_RUNTIME_LANGUAGE)
            user_text = (
                "The text below was captured from an application window and may contain leftover navigation, "
                "headers, timers, or UI buttons. IGNORE all non-problem UI clutter and solve ONLY the actual "
                "coding problem strictly:\n\n" + self.prompt
                if self.prompt.strip()
                else "Read the coding problem from the attached screenshot and solve it strictly."
            )

            # ── 1. Primary: Centralized Vercel Edge AI Hub ──
            bridge_answer = _call_vercel_bridge(
                user_text,
                system_prompt,
                mode="code",
                image_bytes=self.image_bytes,
                image_mime=self.image_mime,
            )
            if bridge_answer:
                clean = self._strip_code_comments(bridge_answer)
                self.response_ready.emit(clean)
                return

            # ── 2. Fallback: Direct API if local keys were provided ──
            if self.api_keys:

                headers = {"Content-Type": "application/json"}
                img_b64 = base64.b64encode(self.image_bytes).decode("ascii") if self.image_bytes else ""
                
                if _RUNTIME_MODEL != "gemini":
                    base_endpoint = "https://integrate.api.nvidia.com/v1/chat/completions"
                    if img_b64:
                        user_content = [
                            {"type": "text", "text": user_text},
                            {"type": "image_url", "image_url": {"url": f"data:{self.image_mime};base64,{img_b64}"}},
                        ]
                    else:
                        user_content = user_text
                    data = {
                        "model": _RUNTIME_MODEL,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_content}
                        ],
                        # Tested optimal: temp=0.0 gives fastest deterministic code output (~2-3s)
                        "temperature": 0.0,
                        "top_p": 1.0,
                        "max_tokens": 8192
                    }
                    model_fallbacks = [_RUNTIME_MODEL]
                else:
                    user_parts = [{"text": user_text}]
                    if img_b64:
                        user_parts.append({"inlineData": {"mimeType": self.image_mime, "data": img_b64}})
                    data = {
                        "contents": [
                            {"role": "user", "parts": user_parts}
                        ],
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "generationConfig": {
                            "temperature": 0.0,
                            "topP": 1.0,
                            "maxOutputTokens": 8192
                        }
                    }
                    model_fallbacks = self.MODEL_FALLBACKS

                last_error = None
                for api_key in self.api_keys:
                    key_failed = False
                    
                    if _RUNTIME_MODEL != "gemini":
                        headers["Authorization"] = f"Bearer {api_key}"
                        req_params = {}
                    else:
                        req_params = {"key": api_key}

                    for model_short in model_fallbacks:
                        if _RUNTIME_MODEL == "gemini":
                            base_endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model_short}:generateContent"

                        try:
                            # NIM models (Llama/Minimax) need longer read timeout; vision payloads need extra time too
                            if _RUNTIME_MODEL != "gemini":
                                _timeout = (5, 90)
                            elif img_b64:
                                _timeout = (5, 60)
                            else:
                                _timeout = (5, 45)
                            response = HTTP_SESSION.post(base_endpoint, headers=headers, params=req_params, json=data, timeout=_timeout, verify=SSL_VERIFY)
                            if response is not None:
                                logging.debug(f"Generative API response status ({model_short}): {response.status_code}")

                            if response and response.status_code == 200:
                                answer = self._extract_response_text(response)
                                if answer:
                                    clean = self._strip_code_comments(answer)
                                    self.response_ready.emit(clean)
                                    return

                            status_code = getattr(response, 'status_code', 'N/A')
                            if status_code == 404:
                                last_error = f"Model not available: {model_short}"
                                continue

                            if status_code == 429:
                                retry_success = False
                                for attempt_idx in range(self.MAX_429_RETRIES):
                                    wait_seconds = self._retry_after_seconds(response, attempt_idx)
                                    time.sleep(wait_seconds)
                                    retry_response = HTTP_SESSION.post(base_endpoint, headers=headers, params=req_params, json=data, timeout=(3, 10), verify=SSL_VERIFY)
                                    if retry_response and retry_response.status_code == 200:
                                        answer = self._extract_response_text(retry_response)
                                        if answer:
                                            clean = self._strip_code_comments(answer)
                                            self.response_ready.emit(clean)
                                            return
                                        retry_success = True
                                        break
                                    if getattr(retry_response, 'status_code', 'N/A') != 429:
                                        response = retry_response
                                        status_code = getattr(response, 'status_code', 'N/A')
                                        retry_success = True
                                        break
                                if not retry_success and status_code == 429:
                                    last_error = f"Rate limit (429) for key ...{api_key[max(0, len(api_key)-4):]}, rotating."
                                    key_failed = True
                                    break

                            if status_code in (401, 403):
                                last_error = f"Auth error ({status_code}) for key ...{api_key[max(0, len(api_key)-4):]}, rotating."
                                key_failed = True
                                break

                            body = None
                            try:
                                body = response.text
                            except Exception:
                                body = '<unreadable>'
                            msg = f"API Error (Status {status_code}). Check model, API key, and internet."
                            logging.error(f"Full error: {msg}; body={body}")
                            self.error_occurred.emit(msg)
                            return
                        except requests.exceptions.RequestException as e:
                            last_error = f"Network error: {str(e)[:100]}"
                            continue
                        except Exception as e:
                            last_error = f"Request failed: {str(e)[:100]}"
                            continue
                    if key_failed:
                        continue

                self.error_occurred.emit(last_error or "All API keys exhausted. Verify your license key is valid.")
                return

            fallback = _LAST_BRIDGE_ERROR if _LAST_BRIDGE_ERROR else "No API keys found. Contact admin to verify your license."
            self.error_occurred.emit(fallback)
        except Exception as e:
            self.error_occurred.emit(str(e))





# ═══════════════════════════════════════════════════
# MCQ ASSISTANT
# ═══════════════════════════════════════════════════
# pyright: reportAttributeAccessIssue=false, reportIncompatibleMethodOverride=false

# Suppress UserWarnings
warnings.simplefilter('ignore', UserWarning)

# Use only the requested model.
MODEL_CANDIDATES = [
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
]

# Retry strategy for transient throttling/server issues
MAX_RETRIES = 1
BASE_BACKOFF_SECONDS = 1.0
ROUTE_COOLDOWN_503_SECONDS = 45.0
ROUTE_COOLDOWN_429_SECONDS = 20.0
REQUEST_TIMEOUT_SECONDS = 6
SEND_DEBOUNCE_MS = 350
CURSOR_MOVE_DURATION_SECONDS = 0.08
EDGE_PADDING = 10
POSITIONS_FILE_NAME = "option_positions.json"
# API_CONFIG_FILE_NAME already defined at module level above — no duplicate needed

# Create a persistent HTTP session for connection reuse (reduces latency)
HTTP_SESSION = requests.Session()
HTTP_SESSION.headers.update({"Content-Type": "application/json"})

# #6: ssl_verify — read from INI, defaults False (corporate proxy bypass)
def _load_ssl_verify():
    _p = configparser.ConfigParser()
    for _loc in [
        os.path.join(os.path.dirname(os.path.abspath(sys.executable if getattr(sys,'frozen',False) else __file__)), API_CONFIG_FILE_NAME),
        os.path.join(os.getcwd(), API_CONFIG_FILE_NAME),
    ]:
        if os.path.exists(_loc):
            _p.read(_loc, encoding="utf-8")
            break
    val = _p.get("gemini", "ssl_verify", fallback="false").strip().lower()
    return val not in ("false", "0", "no", "off")

SSL_VERIFY = _load_ssl_verify()




def mcq_extract_window_text_from_foreground(target_hwnd: int = 0, exclude_hwnd: int = 0) -> str:
    """
    Extract MCQ question text using unified native accessibility extraction, scrub portal/browser
    noise (palettes, timers, URLs, nav buttons, UIA duplicates), then apply MCQ section filtering.
    Preserves all questions intact when multiple questions appear on the same screen.
    target_hwnd: pre-captured HWND (0 = auto-detect).
    """
    raw_text = extract_window_text_from_foreground(target_hwnd, exclude_hwnd=exclude_hwnd)
    if not raw_text:
        return ""

    # Strip browser chrome, raw URLs, timers, sidebar question-palette number runs, and UIA duplicates
    scrubbed = _scrub_captured_noise(raw_text, mode='mcq', max_chars=35000)
    if not scrubbed:
        scrubbed = raw_text.strip()
    text_lines = scrubbed.split("\n")

    # ── MCQ section filter ────────────────────────────────────────────
    # Isolate the question block on single-question pages, stripping navigation/timer noise.
    # On multi-question pages (e.g., 4-5 questions in a list), keep all questions intact.
    section_start_markers = [
        "select the correct answer",
        "choose the correct option",
        "choose the correct answer",
        "select one",
        "select the right answer",
        "question no",
        "question :",
    ]
    section_end_markers = [
        "confirmation",
        "next question",
        "previous question",
        "time remaining",
        "save & next",
        "mark for review",
    ]

    _q_header_hits = len(re.findall(r"(?im)(?:^|\n)\s*q(?:uestion)?\s*\.?\s*\d+\b", scrubbed))
    _num_q_hits = len(re.findall(r"(?im)(?:^|\n)\s*\d{1,2}\s*[.)]\s+\S", scrubbed))
    _q_mark_lines = sum(1 for ln in text_lines if "?" in ln and len(ln.strip()) >= 10)
    _opt_hits = len(re.findall(r"(?im)(?:^|\n)\s*(?:(?:ops\s*:\s*)?[a-e]\s*[.)]|\([a-e]\)|option\s*[a-e1-5]\b)", scrubbed))
    _start_marker_hits = sum(
        1 for ln in text_lines if any(m in ln.strip().lower() for m in section_start_markers)
    )
    _is_multi_question = (
        _q_header_hits >= 2
        or _num_q_hits >= 2
        or _q_mark_lines >= 2
        or _opt_hits >= 2
        or _start_marker_hits >= 2
        or len(text_lines) > 25
    )

    if _is_multi_question:
        filtered_lines = text_lines
    else:
        filtered_lines      = []
        is_question_section = False
        for line in text_lines:
            line_lower = line.strip().lower()
            if not is_question_section:
                for marker in section_start_markers:
                    if marker in line_lower:
                        is_question_section = True
                        break
            if is_question_section:
                hit_end = False
                for marker in section_end_markers:
                    if line_lower == marker or line_lower.startswith("clicking the"):
                        hit_end = True
                        break
                if hit_end:
                    # Skip noise line instead of cutting off remaining questions!
                    continue
                filtered_lines.append(line)

        if not is_question_section:
            filtered_lines = text_lines

    result_text = "\n".join(filtered_lines).strip()

    # Safety net: If section filtering reduced text too aggressively, fall back to scrubbed text
    if len(result_text) < 20 or len(filtered_lines) < 2:
        result_text = scrubbed.strip()

    # Remove trailing noise from submission prompts
    for noise in ["Clicking the 'Submit'", "Clicking the Submit", "Click Submit"]:
        if noise in result_text:
            result_text = result_text[:result_text.index(noise)]
            break

    return result_text.strip()


class McqExtractThread(QThread):
    # NOTE: Do NOT name this signal `finished` — it shadows QThread.finished()!
    extracted = pyqtSignal(str, bytes, str)  # (text, image_bytes, image_mime)
    error     = pyqtSignal(str)

    def __init__(self, target_hwnd: int = 0, exclude_hwnd: int = 0):
        super().__init__()
        self._target_hwnd = target_hwnd  # pre-captured before any Qt UI updates
        self._exclude_hwnd = exclude_hwnd

    def run(self):
        try:
            capture_hwnd = self._target_hwnd
            with _com_thread_scope():
                text = mcq_extract_window_text_from_foreground(
                    self._target_hwnd, exclude_hwnd=self._exclude_hwnd
                )
                if not _is_meaningful_text(text, capture_hwnd):
                    try:
                        fg = win32gui.GetForegroundWindow()
                        if fg != self._target_hwnd and _is_valid_capture_hwnd(fg, self._exclude_hwnd):
                            fg_text = mcq_extract_window_text_from_foreground(
                                fg, exclude_hwnd=self._exclude_hwnd
                            )
                            if _is_meaningful_text(fg_text, fg):
                                capture_hwnd = fg
                                text = fg_text
                    except Exception:
                        pass
                if not _is_meaningful_text(text, capture_hwnd):
                    top = _find_topmost_valid_hwnd(self._exclude_hwnd)
                    if top and top != self._target_hwnd:
                        top_text = mcq_extract_window_text_from_foreground(
                            top, exclude_hwnd=self._exclude_hwnd
                        )
                        if _is_meaningful_text(top_text, top):
                            capture_hwnd = top
                            text = top_text

            clean_text = _scrub_captured_noise(text, mode='mcq', max_chars=35000) if text else ""
            img_bytes, img_mime = b"", ""
            # Strategy 3 & 4 fallback: GDI BitBlt (SRCCOPY|CAPTUREBLT) -> PrintWindow(PW_RENDERFULLCONTENT)
            if not _is_meaningful_text(clean_text, capture_hwnd):
                clean_text = ""
                img_bytes, img_mime = _SCHRON_ENHANCER.capture_screen_to_image_bytes(
                    hwnd=capture_hwnd, max_width=1280
                )
            self.extracted.emit(clean_text, img_bytes, img_mime)
        except Exception as e:
            self.error.emit(str(e))


class McqChatbotThread(QThread):
    response_ready = pyqtSignal(str, list)  # (answer_text, ordered list of option digits)
    option_ready = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    _cached_model_candidates = []
    _model_cache_built = False
    _preferred_route = None  # tuple(api_version, model_name)
    _preferred_api_key = None
    _route_cooldowns = {}  # (api_version, model_name) -> monotonic timestamp
    _api_key_cooldowns = {}  # api_key -> monotonic timestamp
    
    def __init__(self, prompt, api_keys, options_count: int = 4, image_bytes: bytes = b"", image_mime: str = "image/png"):
        super().__init__()
        self.prompt = prompt or ""
        self.api_keys = list(api_keys or [])
        self.options_count = options_count
        self.image_bytes = image_bytes or b""
        self.image_mime = image_mime or "image/png"

    def _extract_api_error_message(self, response):
        try:
            payload = response.json()
            err = payload.get("error", {}) if isinstance(payload, dict) else {}
            if isinstance(err, dict):
                msg = err.get("message")
                if msg:
                    return str(msg)
        except Exception:
            pass
        try:
            return response.text[:500]
        except Exception:
            return "<unreadable>"

    def _calculate_backoff(self, response, attempt_index):
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                pass
        return BASE_BACKOFF_SECONDS * (2 ** attempt_index)

    def _normalize_answer(self, raw_text, num_options=5):
        """
        Normalize model output into one of: '1', '2', '3', '4', '5'.
        Supports both 4-option (F4) and 5-option (F8) MCQ modes.
        """
        if not raw_text:
            return None

        text = str(raw_text).strip()
        if not text:
            return None

        original_text = text
        text_lower = text.lower()

        if num_options == 5:
            allowed_digits = ('1', '2', '3', '4', '5')
            letter_map = {'a': '1', 'b': '2', 'c': '3', 'd': '4', 'e': '5'}
            word_map = {
                'one': '1', 'two': '2', 'three': '3', 'four': '4', 'five': '5',
                'first': '1', 'second': '2', 'third': '3', 'fourth': '4', 'fifth': '5'
            }
        else:
            allowed_digits = ('1', '2', '3', '4')
            letter_map = {'a': '1', 'b': '2', 'c': '3', 'd': '4'}
            word_map = {
                'one': '1', 'two': '2', 'three': '3', 'four': '4',
                'first': '1', 'second': '2', 'third': '3', 'fourth': '4'
            }

        # PRIORITY 1: Explicit answer declarations
        start_idx = max(0, len(text_lower) - 200)
        last_portion = text_lower[start_idx:]
        answer_patterns = [
            "answer: ", "answer is ", "the answer is ",
            "correct answer: ", "correct answer is ",
            "the correct option is ", "correct option: ",
        ]

        for pattern in answer_patterns:
            if pattern in last_portion:
                idx = last_portion.rfind(pattern)
                after_pattern = last_portion[idx + len(pattern):].strip()
                for char in after_pattern:
                    if char in allowed_digits:
                        return char
                    if char.lower() in letter_map:
                        return letter_map[char.lower()]
                    if char in ".!?\n":
                        break

        # PRIORITY 2: Patterns with explicit option/choice references
        for digit in allowed_digits:
            letter = chr(ord('a') + int(digit) - 1)
            patterns = [
                f"option {digit}", f"choice {digit}",
                f"option {letter}", f"choice {letter}",
            ]
            for pattern in patterns:
                if pattern in text_lower:
                    return digit

        # PRIORITY 3: Fast path for exact single token
        if text in allowed_digits:
            return text

        if text_lower in word_map:
            return word_map[text_lower]

        # PRIORITY 4: Word-based token search
        tokens = text_lower.split()
        for token in tokens:
            clean_token = token.strip(".,!?;:()[]{}").lower()
            if clean_token in allowed_digits:
                return clean_token
            if clean_token in word_map:
                return word_map[clean_token]
            if len(clean_token) == 1 and clean_token in letter_map:
                return letter_map[clean_token]

        # PRIORITY 5: Scan original text for any allowed digit
        for char in original_text:
            if char in allowed_digits:
                return char

        return None

    def _build_prompt(self, strict=False):
        opt_range = "1, 2, 3, 4, or 5" if self.options_count == 5 else "1, 2, 3, or 4"
        base_prompt = (
            "The captured text below comes from a window accessibility tree and may still contain leftover "
            "webpage headers, sidebar labels, timers, or UI buttons — IGNORE all non-question UI clutter.\n"
            "Analyze EVERY actual multiple choice question provided (there may be 1 question or a list of multiple questions).\n"
            "Solve ALL of them in order (Q1, Q2, Q3, ...) without skipping any.\n"
            f"Use ONLY option numbers ({opt_range}, where A=1, B=2, C=3, D=4"
            + (", E=5" if self.options_count == 5 else "")
            + ").\n"
            "At the VERY END of your response:\n"
            "- If there is 1 question, write: Answer: <number>\n"
            "- If there are multiple questions, write one line per question in order:\n"
            "  Q1: <number>\n"
            "  Q2: <number>\n"
            "  ...\n"
        )

        if strict:
            base_prompt = (
                "IGNORE any webpage/UI clutter. Answer ALL actual MCQs shown with ONLY the option number(s) — no explanation.\n"
                "If 1 question: Answer: <number>\n"
                "If multiple questions:\n"
                "Q1: <number>\nQ2: <number>\n...\n"
            )

        body = (self.prompt or "").strip()
        if self.image_bytes and not body:
            return f"{base_prompt}\n\nRead EVERY multiple-choice question and its options from the attached screenshot image."
        return f"{base_prompt}\n\nQuestion(s):\n{body}"


    def _extract_answer_text(self, response_data):
        """
        Extract plain text from Gemini response format.
        """
        texts = []
        if not isinstance(response_data, dict):
            return ""

        # OpenAI format check
        if "choices" in response_data and isinstance(response_data["choices"], list) and len(response_data["choices"]) > 0:
            msg = response_data["choices"][0].get("message", {})
            if "content" in msg:
                return str(msg["content"]).strip()

        candidates = response_data.get("candidates", [])
        if not isinstance(candidates, list):
            return ""

        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            content = candidate.get("content", {})
            if not isinstance(content, dict):
                continue
            parts = content.get("parts", [])
            if not isinstance(parts, list):
                continue
            for part in parts:
                if isinstance(part, dict):
                    t = part.get("text")
                    if t:
                        texts.append(str(t).strip())

        return "\n".join(texts).strip()

    def _build_model_candidates(self):
        if McqChatbotThread._model_cache_built and McqChatbotThread._cached_model_candidates:
            return list(McqChatbotThread._cached_model_candidates)

        McqChatbotThread._cached_model_candidates = list(MODEL_CANDIDATES)
        McqChatbotThread._model_cache_built = True
        return list(MODEL_CANDIDATES)

    def _extract_mcq_answer_line(self, text: str) -> str:
        """Post-processor: scan from the END of the AI response and return only the
        'Answer: N' line.  This makes the system immune to long explanations:
        no matter how much the model writes, we only surface the answer line.
        Falls back to the full text if no Answer: line is found (so _normalize_answer
        can still do its best-effort extraction).
        """
        if not text:
            return text
        import re as _re
        # Search from the bottom of the response for the last Answer: N line
        match = None
        for line in reversed(text.splitlines()):
            m = _re.search(r'answer\s*:\s*([1-5a-eA-E])\b', line.strip(), _re.IGNORECASE)
            if m:
                match = m.group(0).strip().capitalize()  # "Answer: 2"
                # Normalise capitalisation to "Answer: N"
                match = _re.sub(r'(?i)answer\s*:', 'Answer:', match)
                break
        return match if match else text

    def _extract_all_answers(self, text: str, num_options: int = None) -> list:
        """Extract an ordered list of option digits ('1'..'4' or '1'..'5') from an AI response.
        Handles both multi-question batches (Q1: 2 / Q2: 4 / ...) and single-question answers.
        """
        if not text:
            return []
        opts = num_options or self.options_count
        if opts == 5:
            allowed_digits = ('1', '2', '3', '4', '5')
            letter_map = {'a': '1', 'b': '2', 'c': '3', 'd': '4', 'e': '5'}
            opt_pat = r'[1-5a-eA-E]'
        else:
            allowed_digits = ('1', '2', '3', '4')
            letter_map = {'a': '1', 'b': '2', 'c': '3', 'd': '4'}
            opt_pat = r'[1-4a-dA-D]'

        def _to_digit(tok: str):
            t = (tok or "").strip().lower()
            if t in allowed_digits:
                return t
            return letter_map.get(t)

        numbered_strict = {}
        numbered_loose = {}
        plain_numbered = {}
        answer_lines = []

        re_strict_q = re.compile(
            rf'^\s*(?:[-*•]\s*)?(?:q(?:uestion)?\s*\.?\s*|answer\s+|ans\s*\.?\s*)(\d{{1,2}})\s*[:.)\-]\s*'
            rf'(?:(?:correct\s+)?(?:answer|ans|option|choice)\s*[:=\-]?\s*)?\(?({opt_pat})\)?(?:\b[\.\)]?\s*$|\s*[-–—:(])',
            re.IGNORECASE,
        )
        re_loose_q = re.compile(
            rf'^\s*(?:[-*•]\s*)?q(?:uestion)?\s*\.?\s*(\d{{1,2}})\s*[:.)\-].*?'
            rf'(?:(?:correct\s+)?answer\s*[:=\-]?\s*|option\s+|choice\s+|->\s*(?:option\s+)?)\(?({opt_pat})\)?\b',
            re.IGNORECASE,
        )
        re_plain_num = re.compile(
            rf'^\s*(?:[-*•]\s*)?(\d{{1,2}})\s*[:.)\-]\s*'
            rf'(?:(?:answer|ans|option|choice)\s*[:=\-]?\s*)?\(?({opt_pat})\)?\s*\.?$',
            re.IGNORECASE,
        )
        re_ans_line = re.compile(
            rf'^\s*(?:[-*•]\s*)?(?:correct\s+)?answer\s*[:=\-]\s*'
            rf'(?:(?:option|choice)\s+)?\(?({opt_pat})\)?(?:\b[\.\)]?\s*$|\s*[-–—:(])',
            re.IGNORECASE,
        )

        for raw_line in text.splitlines():
            # Strip common markdown formatting around labels/answers
            line = raw_line.replace("**", "").replace("__", "").replace("`", "").strip()
            if not line:
                continue

            m = re_strict_q.match(line)
            if m:
                d = _to_digit(m.group(2))
                if d:
                    numbered_strict[int(m.group(1))] = d
                    continue

            m = re_loose_q.match(line)
            if m:
                d = _to_digit(m.group(2))
                if d:
                    numbered_loose[int(m.group(1))] = d

            m = re_plain_num.match(line)
            if m:
                d = _to_digit(m.group(2))
                if d:
                    plain_numbered[int(m.group(1))] = d

            m = re_ans_line.match(line)
            if m:
                d = _to_digit(m.group(1))
                if d:
                    answer_lines.append(d)

        # Priority 1: Numbered Q1/Q2/... answers
        if len(numbered_strict) >= 2:
            return [numbered_strict[k] for k in sorted(numbered_strict)]
        if len(numbered_loose) >= 2:
            merged = dict(numbered_loose)
            merged.update(numbered_strict)
            return [merged[k] for k in sorted(merged)]
        if len(plain_numbered) >= 2:
            return [plain_numbered[k] for k in sorted(plain_numbered)]

        # Priority 2: Multiple explicit "Answer: N" lines
        if len(answer_lines) >= 2:
            return answer_lines

        # Priority 3: Compact list like "Answers: 1, 3, 2, 4" or "Answers: A, C, B, D"
        m_list = re.search(
            rf'(?i)answers?\s*[:=\-]\s*({opt_pat}(?:\s*[,;/]\s*{opt_pat})+)',
            text.replace("**", ""),
        )
        if m_list:
            toks = re.findall(opt_pat, m_list.group(1))
            digits = [d for d in (_to_digit(t) for t in toks) if d]
            if len(digits) >= 2:
                return digits

        # Priority 4: Single-question fallback
        if len(numbered_strict) == 1:
            return [next(iter(numbered_strict.values()))]
        if len(answer_lines) == 1:
            return [answer_lines[0]]

        answer_line = self._extract_mcq_answer_line(text)
        single = (
            self._normalize_answer(answer_line, num_options=opts)
            or self._normalize_answer(text, num_options=opts)
        )
        return [single] if single else []

    def _send_request(self, api_key, api_version, model_name, prompt_text):
        sys_prompt = get_mcq_prompt(self.options_count)
        img_b64 = base64.b64encode(self.image_bytes).decode("ascii") if self.image_bytes else ""
        if _RUNTIME_MODEL != "gemini":
            base_endpoint = "https://integrate.api.nvidia.com/v1/chat/completions"
            if img_b64:
                user_content = [
                    {"type": "text", "text": prompt_text},
                    {"type": "image_url", "image_url": {"url": f"data:{self.image_mime};base64,{img_b64}"}},
                ]
            else:
                user_content = prompt_text
            data = {
                "model": _RUNTIME_MODEL,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_content}
                ],
                "temperature": 0.0,
                "top_p": 1.0,
                "max_tokens": 8192
            }
            headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
            # NIM models need longer read timeout (Minimax can take 60-90s)
            return HTTP_SESSION.post(base_endpoint, headers=headers, json=data, timeout=(5, 90), verify=SSL_VERIFY)

        base_endpoint = f"https://generativelanguage.googleapis.com/{api_version}/models/{model_name}:generateContent"
        user_parts = [{"text": prompt_text}]
        if img_b64:
            user_parts.append({"inlineData": {"mimeType": self.image_mime, "data": img_b64}})
        data = {
            "contents": [
                {"role": "user", "parts": user_parts}
            ],
            "systemInstruction": {"parts": [{"text": sys_prompt}]},
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": 8192,
                "topP": 1
            }
        }

        headers = {"Content-Type": "application/json"}
        req_timeout = (5, 25) if img_b64 else REQUEST_TIMEOUT_SECONDS

        return HTTP_SESSION.post(
            base_endpoint,
            headers=headers,
            params={"key": api_key},
            json=data,
            timeout=req_timeout,
            verify=SSL_VERIFY
        )

    def _build_api_keys(self):
        """Return API keys from runtime credentials (stdin pipe) + optional env var.
        Supports comma-separated keys in both sources for multi-key rotation."""
        merged_keys = []
        seen = set()

        # Flatten comma-separated keys from self.api_keys
        raw_keys = []
        for k in self.api_keys:
            raw_keys.extend(sub.strip() for sub in k.split(",") if sub.strip())

        # Also flatten from env var
        env_raw = os.getenv("GEMINI_API_KEY", "")
        if env_raw:
            raw_keys.extend(sub.strip() for sub in env_raw.split(",") if sub.strip())

        for api_key in raw_keys:
            if api_key and api_key not in seen:
                seen.add(api_key)
                merged_keys.append(api_key)
        return merged_keys

    def _build_routes(self, model_candidates):
        now = time.monotonic()
        hot_routes = []
        cooled_routes = []
        seen = set()

        def add_route(key):
            if key in seen:
                return
            seen.add(key)
            cooldown_until = McqChatbotThread._route_cooldowns.get(key, 0.0)
            if cooldown_until > now:
                cooled_routes.append(key)
            else:
                hot_routes.append(key)

        if McqChatbotThread._preferred_route:
            add_route(McqChatbotThread._preferred_route)

        if _RUNTIME_MODEL != "gemini":
            add_route(("v1", _RUNTIME_MODEL))
        else:
            for model_name in model_candidates:
                # Gemini uses v1beta API
                add_route(("v1beta", model_name))

        # Try healthy routes first; if all are cooling, still attempt cooled routes as fallback.
        return hot_routes + cooled_routes

    def _set_route_cooldown(self, route, seconds):
        McqChatbotThread._route_cooldowns[route] = time.monotonic() + max(0.0, float(seconds))

    def _clear_route_cooldown(self, route):
        if route in McqChatbotThread._route_cooldowns:
            del McqChatbotThread._route_cooldowns[route]

    def _set_api_key_cooldown(self, api_key, seconds):
        McqChatbotThread._api_key_cooldowns[api_key] = time.monotonic() + max(0.0, float(seconds))

    def _clear_api_key_cooldown(self, api_key):
        if api_key in McqChatbotThread._api_key_cooldowns:
            del McqChatbotThread._api_key_cooldowns[api_key]

    def _build_api_key_order(self, api_keys):
        now = time.monotonic()
        hot_keys = []
        cooled_keys = []
        seen = set()

        def add_key(api_key):
            if not api_key or api_key in seen:
                return
            seen.add(api_key)
            cooldown_until = McqChatbotThread._api_key_cooldowns.get(api_key, 0.0)
            if cooldown_until > now:
                cooled_keys.append(api_key)
            else:
                hot_keys.append(api_key)

        if McqChatbotThread._preferred_api_key:
            add_key(McqChatbotThread._preferred_api_key)

        for api_key in api_keys:
            add_key(api_key)

        return hot_keys + cooled_keys
    
    def run(self):
        try:
            prompt_text = self._build_prompt(strict=False)

            # ── 1. Primary: Centralized Vercel Edge AI Hub ──
            bridge_answer = _call_vercel_bridge(
                prompt_text,
                get_mcq_prompt(self.options_count),
                mode="mcq",
                options_count=self.options_count,
                image_bytes=self.image_bytes,
                image_mime=self.image_mime,
            )
            if bridge_answer:
                answers = self._extract_all_answers(bridge_answer, num_options=self.options_count)
                self.response_ready.emit(bridge_answer, answers)
                return

            # ── 2. Fallback: Local API keys ──
            api_keys = self._build_api_keys()
            if not api_keys:
                fallback = _LAST_BRIDGE_ERROR if _LAST_BRIDGE_ERROR else "No API keys found. Contact admin to verify your license is active."
                self.error_occurred.emit(fallback)
                return

            response = None
            model_candidates = self._build_model_candidates()
            candidate_count = len(model_candidates)

            if not model_candidates:
                self.error_occurred.emit(
                    "No compatible models available for this Gemini API key. "
                    "Check your API key at https://aistudio.google.com/apikey"
                )
                return

            # Try cached best route first, then fall back to discovered keys and model candidates.
            last_transient_error_detail = None
            last_error_status = None
            for api_key in self._build_api_key_order(api_keys):
                if not api_key:
                    continue

                switch_to_next_key = False
                for api_version, model_name in self._build_routes(model_candidates):
                    route = (api_version, model_name)
                    prompt_text = self._build_prompt(strict=False)

                    for attempt in range(MAX_RETRIES + 1):
                        try:
                            response = self._send_request(api_key, api_version, model_name, prompt_text)
                        except requests.exceptions.Timeout:
                            self.error_occurred.emit("API timeout - request took too long")
                            return
                        except requests.exceptions.ConnectionError as exc:
                            self.error_occurred.emit(f"Connection error: {exc}")
                            return
                        except Exception as exc:
                            self.error_occurred.emit(f"Network error: {exc}")
                            return

                        if response.ok:
                            McqChatbotThread._preferred_api_key = api_key
                            McqChatbotThread._preferred_route = (api_version, model_name)
                            self._clear_api_key_cooldown(api_key)
                            self._clear_route_cooldown(route)
                            break

                        last_error_status = response.status_code

                        if response.status_code in (401, 403):
                            self._set_api_key_cooldown(api_key, ROUTE_COOLDOWN_429_SECONDS)
                            last_transient_error_detail = self._extract_api_error_message(response)
                            break

                        if response.status_code == 503:
                            # Model endpoint is overloaded; cool it down and switch route quickly.
                            self._set_route_cooldown(route, ROUTE_COOLDOWN_503_SECONDS)
                            last_transient_error_detail = self._extract_api_error_message(response)
                            break

                        if response.status_code == 429:
                            self._set_api_key_cooldown(api_key, ROUTE_COOLDOWN_429_SECONDS)
                            self._set_route_cooldown(route, ROUTE_COOLDOWN_429_SECONDS)
                            last_transient_error_detail = self._extract_api_error_message(response)
                            switch_to_next_key = True
                            break

                        if response.status_code in (500, 502, 503, 504) and attempt < MAX_RETRIES:
                            sleep_seconds = self._calculate_backoff(response, attempt)
                            time.sleep(sleep_seconds)
                            continue

                        break

                    if response is not None and response.ok:
                        break

                    # 404 may mean unavailable model for this key; try next route/key.
                    if response is not None and response.status_code == 404:
                        continue

                    # A 429 means this key is rate-limited; move to the next key immediately.
                    if switch_to_next_key:
                        break

                    # For auth failures, immediately try the next key.
                    if response is not None and response.status_code in (401, 403):
                        break

                    # For non-404 hard failures, stop early and show details.
                    if response is not None and response.status_code not in (500, 502, 503, 504):
                        break

                if response is not None and response.ok:
                    break

                if switch_to_next_key:
                    continue

            # If cached route became invalid, force refresh candidates for next request.
            if response is not None and response.status_code in (400, 403, 404):
                McqChatbotThread._model_cache_built = False
                McqChatbotThread._cached_model_candidates = []
                if response.status_code in (403, 404):
                    McqChatbotThread._preferred_route = None
                    McqChatbotThread._preferred_api_key = None

            if response is None:
                self.error_occurred.emit("No response from API")
                return

            # Enhanced error handling after retries/fallback attempts.
            if not response.ok:
                error_detail = self._extract_api_error_message(response)
                if response.status_code == 429:
                    key_count = len(self._build_api_keys())
                    self.error_occurred.emit(
                        f"Rate limit exceeded — all {key_count} API key(s) exhausted. "
                        "Wait ~60s or add more keys (comma-separated) in the admin panel."
                    )
                    return
                if response.status_code in (401, 403):
                    self.error_occurred.emit(
                        "Authentication or permission error from Gemini API. "
                        f"API says: {error_detail}"
                    )
                    return
                if response.status_code == 404:
                    self.error_occurred.emit(
                        "No compatible model found for the available API keys "
                        f"(checked {candidate_count} models). API says: {error_detail}"
                    )
                    return
                if response.status_code >= 500:
                    if response.status_code == 503 and last_transient_error_detail:
                        self.error_occurred.emit(
                            "Gemini API is temporarily overloaded (503). "
                            f"API says: {last_transient_error_detail}. "
                            "The app will auto-skip overloaded routes for a short cooldown."
                        )
                        return
                    self.error_occurred.emit(f"Server error ({response.status_code}) - Gemini API temporarily unavailable")
                    return

                self.error_occurred.emit(f"API error {response.status_code}: {error_detail}")
                return

            # Parse response JSON
            try:
                response_data = response.json()
            except Exception as ex:
                self.error_occurred.emit(f"Invalid JSON response: {ex}")
                return
            
            # Parse response text into an ordered list of option digits for cursor stepping.
            try:
                full_answer_text = self._extract_answer_text(response_data)
                answers = self._extract_all_answers(full_answer_text, num_options=self.options_count)
                if answers:
                    self.response_ready.emit(full_answer_text, answers)
                    return

                # One strict retry with a narrower instruction before giving up.
                strict_text = self._build_prompt(strict=True)
                try:
                    strict_response = self._send_request(api_key, api_version, model_name, strict_text)
                    if strict_response is not None and strict_response.ok:
                        try:
                            strict_data = strict_response.json()
                            full_strict_text = self._extract_answer_text(strict_data)
                            strict_answers = self._extract_all_answers(full_strict_text, num_options=self.options_count)
                            if strict_answers:
                                self.response_ready.emit(full_strict_text, strict_answers)
                                return
                        except Exception:
                            pass
                except Exception:
                    pass

                self.error_occurred.emit("Could not determine a valid option. Please retry.")
                return
                
            except Exception as ex:
                self.error_occurred.emit(f"Response parsing error: {ex}")
        except Exception as e:
            self.error_occurred.emit(str(e))


# ═══════════════════════════════════════════════════
# UNIFIED UI - Auto-selects mode based on hotkey
# F5: Capture & send to Coding AI
# F4: Capture & send to MCQ AI (4-Opt) | F8: MCQ AI (5-Opt)
# F7: Next MCQ answer from batch queue/stack
# F6: Type next line (code) | F9: Paste ALL instantly
# F2: Hide | F3: Stealth | Alt+T: Exit
# ═══════════════════════════════════════════════════
class UnifiedChatbotUI(QWidget):
    @property
    def hwnd(self):
        try:
            return getattr(self, '_zorder_hwnd_cache', 0) or int(self.winId())
        except Exception:
            return 0

    def _track_thread(self, th):
        if th:
            if not hasattr(self, '_thread_pool'):
                self._thread_pool = set()
            self._thread_pool.add(th)
            try:
                th.finished.connect(lambda: self._thread_pool.discard(th))
            except Exception:
                pass

    window_text_ready = pyqtSignal(str)
    set_output_signal = pyqtSignal(str)
    handle_response_signal = pyqtSignal(str)
    handle_error_signal = pyqtSignal(str)

    # Safe thread-crossing signals for worker threads
    extract_done_signal = pyqtSignal(str, bytes, str)
    extract_error_signal = pyqtSignal(str)
    handle_mcq_response_signal = pyqtSignal(str, list)
    handle_mcq_option_signal = pyqtSignal(str)

    # Safe thread-crossing signals for triggers
    trigger_code_signal = pyqtSignal()
    trigger_mcq_signal = pyqtSignal()
    trigger_mcq5_signal = pyqtSignal()
    trigger_next_mcq_signal = pyqtSignal()
    trigger_line_signal = pyqtSignal()
    trigger_paste_signal = pyqtSignal()
    trigger_hide_signal = pyqtSignal()
    trigger_stealth_signal = pyqtSignal()
    trigger_quit_signal = pyqtSignal()
    flash_key_hint_signal = pyqtSignal(str)
    trigger_stop_ghost_signal = pyqtSignal()

    def __init__(self, api_keys=None):
        super().__init__()
        self.api_keys = list(api_keys or [])
        self.mode = None  # 'code' or 'mcq'
        self.response_lines = []
        self.current_line_index = 0
        self.accumulated_text = ""
        self._mcq_answer_queue = []      # Ordered answers for multi-question MCQ batch (Q1..QN)
        self._mcq_queue_index = 0        # Next index to pop/move cursor to on F7 press
        self._mcq_raw_response = ""      # Full AI response text for current MCQ batch
        self._processing = False        # True while extract+AI cycle is running
        self._processing_started_at = 0.0
        self._typing_in_progress = False # True while F6 line is being typed
        self._paste_in_progress = False  # True while F9 paste is running
        # Continuously-updated cache of the last foreground window that is NOT
        # TITAN itself. Used by both F5 and Alt+Y so the HWND is always fresh
        # and can never race-condition to TITAN's own HUD window.
        self._last_target_hwnd = 0
        self.setup_ui()
        from PyQt5.QtCore import Qt
        self.window_text_ready.connect(self._on_window_text, Qt.QueuedConnection)
        self.set_output_signal.connect(self.output.setText, Qt.QueuedConnection)
        self.handle_response_signal.connect(self._handle_code_response, Qt.QueuedConnection)
        self.handle_error_signal.connect(self._handle_error, Qt.QueuedConnection)

        # Thread-safe queued connections for worker thread events to main GUI thread
        self.extract_done_signal.connect(self._on_capture_done, Qt.QueuedConnection)
        self.extract_error_signal.connect(self._on_extract_error, Qt.QueuedConnection)
        self.handle_mcq_response_signal.connect(self._handle_mcq_response, Qt.QueuedConnection)
        self.handle_mcq_option_signal.connect(self._move_cursor, Qt.QueuedConnection)

        # Connect trigger signals to their handlers with strict Qt.QueuedConnection to eliminate 0xc0000409 aborts
        self.trigger_code_signal.connect(self.capture_for_code, Qt.QueuedConnection)
        self.trigger_mcq_signal.connect(self.capture_for_mcq, Qt.QueuedConnection)
        self.trigger_mcq5_signal.connect(self.capture_for_mcq5, Qt.QueuedConnection)
        self.trigger_next_mcq_signal.connect(self.next_mcq_answer, Qt.QueuedConnection)
        self.trigger_line_signal.connect(self.type_next_line, Qt.QueuedConnection)
        self.trigger_paste_signal.connect(self.paste_all_code, Qt.QueuedConnection)
        self.trigger_hide_signal.connect(self.toggle_visibility, Qt.QueuedConnection)
        self.trigger_stealth_signal.connect(self.toggle_stealth_mode, Qt.QueuedConnection)
        self.trigger_quit_signal.connect(self._quit_app, Qt.QueuedConnection)
        self.flash_key_hint_signal.connect(self._flash_key_hint, Qt.QueuedConnection)
        self.trigger_stop_ghost_signal.connect(self.stop_ghost_mode, Qt.QueuedConnection)
        self._start_hwnd_tracker()


    def setup_ui(self):
        self.setWindowTitle("")
        
        # ── Dynamic Sizing ──
        screen = QApplication.primaryScreen().geometry()
        # Scale to max 22% of screen width and 40% of screen height
        # Caps at 360x420, minimum of 280x260
        W = max(280, min(360, int(screen.width() * 0.22)))
        H = max(260, min(420, int(screen.height() * 0.40)))
        
        self.setFixedSize(W, H)
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool |
            Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)

        # ── Position: bottom-right of screen ──
        taskbar_margin = 50
        self.move(screen.width() - W - 18, screen.height() - H - taskbar_margin)

        # ── Main container with dark glass styling ──
        self.container = QWidget(self)
        self.container.setObjectName("hud")
        self.container.setGeometry(0, 0, W, H)
        self.container.setStyleSheet("""
            QWidget#hud {
                background-color: rgba(12, 12, 18, 210);
                border: 1px solid rgba(0, 255, 255, 60);
                border-radius: 12px;
            }
        """)

        layout = QVBoxLayout(self.container)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)

        # ── Header row: status dot + title ──
        header = QHBoxLayout()
        header.setSpacing(8)

        self.label = QLabel("TITAN", self.container)
        self.label.setStyleSheet("""
            color: rgba(0, 255, 255, 220);
            font-size: 13px;
            font-weight: bold;
            letter-spacing: 3px;
            background: transparent;
            border: none;
        """)
        header.addWidget(self.label)
        header.addStretch()
        layout.addLayout(header)

        # ── Hidden text input (still used by backend) ──
        self.text_input = QTextEdit(self.container)
        self.text_input.setVisible(False)
        self.text_input.setEnabled(True)

        # ── Main output area ── (scrollable, syntax-highlighted)
        self.output = QTextEdit(self.container)
        self.output.setReadOnly(True)
        self.output.setAcceptRichText(True)        # enables HTML colour output
        self.output.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.output.setSizePolicy(
            self.output.sizePolicy().horizontalPolicy(),
            __import__('PyQt5.QtWidgets', fromlist=['QSizePolicy']).QSizePolicy.Expanding
        )
        self.output.setStyleSheet("""
            QTextEdit {
                background-color: rgba(20, 20, 30, 180);
                color: #e0e0e0;
                border: 1px solid rgba(0, 255, 255, 25);
                border-radius: 8px;
                font-family: 'Consolas', 'Cascadia Code', monospace;
                font-size: 12px;
                padding: 8px;
                selection-background-color: rgba(0, 255, 255, 80);
            }
            QScrollBar:vertical {
                background: rgba(0,0,0,40);
                width: 6px;
                border-radius: 3px;
            }
            QScrollBar::handle:vertical {
                background: rgba(0, 255, 255, 80);
                border-radius: 3px;
                min-height: 20px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(0, 255, 255, 140);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)
        self.output.setPlaceholderText("Waiting for command...")
        layout.addWidget(self.output, stretch=1)   # stretch=1 lets it grow

        self.is_stealth = False
        self._stealth_level = 0  # cycles: 0=opaque, 1=dim, 2=near-invisible

        self.response_lines = []
        self.current_line = 0

        # ─ Ghost key-intercept state removed ─
        self._ghost_mode = False   # kept as False-sentinel so F9 guard still compiles
        self._ghost_text = ""
        self._ghost_original_text = ""
        self._ghost_pos = 0
        self._ghost_lock = threading.Lock()
        self._ghost_listener = None

        # ── Footer with hotkeys ──
        self.footer = QLabel(
            "F5 Code | F4/F8 MCQ | F7 Next | F6 Line | F2 Hide | F3 Stealth | Alt+T Exit",
            self.container
        )
        self.footer.setAlignment(Qt.AlignCenter)
        self.footer.setWordWrap(True)
        self.footer.setStyleSheet("""
            color: rgba(176, 190, 197, 120);
            font-size: 9px;
            letter-spacing: 1px;
            background: transparent;
            border: none;
            padding-top: 2px;
        """)
        layout.addWidget(self.footer)

        pyautogui.PAUSE = 0

        self.is_hidden = False
        self.old_pos = None

        self.start_global_key_listener()
        # Guardian is started in showEvent — after the native HWND is
        # finalized (Qt.WA_TranslucentBackground may recreate it at show).

    def _quit_app(self):
        """Emergency kill — wipe RAM credentials then hard-exit.

        Overwrites both runtime globals with inert values before os._exit()
        so sensitive material cannot be recovered from a process dump.
        """
        global _RUNTIME_API_KEYS, _RUNTIME_LANGUAGE
        # Secure wipe: overwrite list contents, then replace reference
        try:
            for i in range(len(_RUNTIME_API_KEYS)):
                _RUNTIME_API_KEYS[i] = " " * 64
        except Exception:
            pass
        _RUNTIME_API_KEYS = []
        _RUNTIME_LANGUAGE = ""
        self.stop_ghost_mode()  # stop auto-typing before dying
        import os as _os
        _os._exit(0)            # hard-kill: no atexit, no gc, no lingering threads

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.old_pos = event.globalPos()

    def mouseMoveEvent(self, event):
        if self.old_pos is not None:
            delta = event.globalPos() - self.old_pos
            self.move(self.x() + delta.x(), self.y() + delta.y())
            self.old_pos = event.globalPos()

    def mouseReleaseEvent(self, event):
        self.old_pos = None

    def showEvent(self, event):
        super().showEvent(event)
        hwnd = int(self.winId())
        # Cache HWND here — guaranteed to be the final native handle.
        # (Qt.WA_TranslucentBackground can recreate the HWND at first show;
        #  caching in setup_ui would store a stale handle, breaking SetWindowPos)
        self._zorder_hwnd_cache = hwnd
        set_window_exclude_from_capture(hwnd)
        # Force-hide from taskbar via Win32 extended window styles.
        try:
            GWL_EXSTYLE = -20
            WS_EX_APPWINDOW = 0x00040000
            WS_EX_TOOLWINDOW = 0x00000080
            u32 = ctypes.windll.user32
            get_wl = u32.GetWindowLongW
            get_wl.argtypes = [ctypes.c_void_p, ctypes.c_int]
            get_wl.restype = ctypes.c_long
            set_wl = u32.SetWindowLongW
            set_wl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
            set_wl.restype = ctypes.c_long
            h = ctypes.c_void_p(hwnd)
            style = get_wl(h, GWL_EXSTYLE)
            style = (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
            set_wl(h, GWL_EXSTYLE, style)
        except Exception:
            pass
        # Start the Z-order guardian once — after the HWND is valid.
        if not getattr(self, '_guardian_started', False):
            self._guardian_started = True
            self._start_zorder_guardian()

    def show_window(self):
        try:
            self.show()
            hwnd = getattr(self, '_zorder_hwnd_cache', 0)
            if not hwnd:
                try:
                    hwnd = int(self.winId())
                except Exception:
                    hwnd = 0
            if hwnd:
                _win32_set_topmost(hwnd)
        except Exception:
            pass

    def hide_window(self):
        """Hide window using Qt — keeps Qt's isVisible() in sync."""
        try:
            self.hide()
            self.is_hidden = True
        except Exception:
            pass

    def toggle_visibility(self):
        try:
            if self.is_hidden:
                self.show_window()
                self.is_hidden = False
                if self.is_stealth:
                    levels = [1.0, 0.15, 0.05]
                    self.setWindowOpacity(levels[self._stealth_level])
            else:
                self.hide_window()
        except Exception:
            pass

    def toggle_stealth_mode(self):
        try:
            levels = [1.0, 0.15, 0.05]
            self._stealth_level = (self._stealth_level + 1) % len(levels)
            opacity = levels[self._stealth_level]
            self.setWindowOpacity(opacity)
            self.is_stealth = self._stealth_level != 0
        except Exception:
            pass

    # ── Z-order guardian (root fix for GUI behind browsers) ────────
    def _start_zorder_guardian(self):
        """Install a SetWinEventHook on EVENT_SYSTEM_FOREGROUND.

        Root cause of GUI disappearing behind browsers:
          Windows maintains a TOPMOST Z-list. When a browser window gains
          focus it calls SetWindowPos/SetForegroundWindow internally, which
          can place it above us in the topmost Z-list. A timer counter-
          asserting every N ms is both detectable and racy.

        Root fix:
          SetWinEventHook(EVENT_SYSTEM_FOREGROUND) fires at the OS level
          the INSTANT any window becomes foreground. Our callback fires
          before the next paint cycle and re-asserts HWND_TOPMOST so the
          visual result is: we are always on top after any focus change.

        Why this is stealth-safe:
          - Zero polling / zero background timer
          - SetWinEventHook is the standard API used by IMEs, screen
            readers, accessibility tools, and Windows itself
          - The callback fires at most once per user focus-change (rare)
          - SWP_NOACTIVATE means we never steal focus from the browser
        """
        import ctypes.wintypes as _wt

        _self = self

        # ── CRITICAL: cache HWND as a plain int on the main thread. ──
        # winId() is a Qt method — calling it from ANY background thread
        # is undefined behaviour and causes crashes (seen after F2 hide:
        # hiding the window triggers EVENT_SYSTEM_FOREGROUND which runs
        # _on_fg_change on the guardian thread, which previously called
        # winId() off-thread → segfault / access violation).
        # A QWidget's native HWND never changes after creation, so a
        # one-time cache is safe for the process lifetime.
        _our_hwnd = int(self.winId())          # main-thread call — safe
        _self._zorder_hwnd_cache = _our_hwnd  # keep reference on self too

        _WinEventProc = ctypes.WINFUNCTYPE(
            None,
            ctypes.c_void_p,  # hWinEventHook
            _wt.DWORD,        # event
            _wt.HWND,         # hwnd — the new foreground window
            _wt.LONG,         # idObject
            _wt.LONG,         # idChild
            _wt.DWORD,        # dwEventThread
            _wt.DWORD,        # dwmsEventTime
        )

        def _on_fg_change(hHook, event, hwnd, idObject, idChild, dwThread, dwTime):
            try:
                if _self.is_hidden:
                    return
                # Use cached int — NO Qt calls from background thread
                our_hwnd = _self._zorder_hwnd_cache
                if not our_hwnd or hwnd == our_hwnd:
                    return  # we became foreground — nothing to do
                # Re-assert topmost without stealing focus
                _win32_set_topmost(our_hwnd)
            except Exception:
                pass

        _cb = _WinEventProc(_on_fg_change)
        # MUST hold a Python reference or ctypes GC will free the callback
        # mid-execution and crash the process.
        _self._zorder_cb_ref = _cb

        def _guardian_thread():
            EVENT_SYSTEM_FOREGROUND = 0x0003
            WINEVENT_OUTOFCONTEXT   = 0x0002   # callback on our thread
            hook = ctypes.windll.user32.SetWinEventHook(
                EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND,
                None,   # hmodWinEventProc (not in-process)
                _cb,
                0, 0,   # all processes, all threads
                WINEVENT_OUTOFCONTEXT,
            )
            _self._zorder_hook = hook

            # Windows message pump — required to receive OUTOFCONTEXT callbacks
            msg = _wt.MSG()
            while ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                ctypes.windll.user32.TranslateMessage(ctypes.byref(msg))
                ctypes.windll.user32.DispatchMessageW(ctypes.byref(msg))

            if hook:
                ctypes.windll.user32.UnhookWinEvent(hook)

        t = threading.Thread(target=_guardian_thread, daemon=True,
                             name="ZOrderGuardian")
        t.start()

    # ── Key indicator flash ────────────────────────────────────
    def _flash_key_hint(self, key_name: str):
        try:
            if not getattr(self, 'is_hidden', False):
                self._ensure_topmost_if_visible()
            self.label.setText(f"▊ {key_name} ▊")
            self.label.setStyleSheet("""
                color: rgba(255, 215, 0, 255);
                font-size: 13px;
                font-weight: bold;
                letter-spacing: 3px;
                background: transparent;
                border: none;
            """)
            QTimer.singleShot(1200, self._restore_label)
        except Exception:
            pass

    def _restore_label(self):
        try:
            self.label.setText("TITAN")
            self.label.setStyleSheet("""
                color: rgba(0, 255, 255, 220);
                font-size: 13px;
                font-weight: bold;
                letter-spacing: 3px;
                background: transparent;
                border: none;
            """)
        except Exception:
            pass

    def _ensure_topmost_if_visible(self):
        """Re-assert HWND_TOPMOST only when the window is visible.
        Uses the cached HWND so it is safe to call from any context.
        Never steals focus (SWP_NOACTIVATE always set).
        """
        if getattr(self, 'is_hidden', True):
            return
        try:
            hwnd = getattr(self, '_zorder_hwnd_cache', 0)
            if not hwnd:
                hwnd = int(self.winId())  # fallback — safe only on main thread
            if hwnd:
                _win32_set_topmost(hwnd)
        except Exception:
            pass

    # ── Magic sequence triggers ────────────────────────────────────
    # Typed patterns that work even when proctoring software blocks
    # Alt/Ctrl/F-keys. Both systems coexist: old hotkeys AND new
    # sequences fire the same actions.
    _SEQ_PREFIX = ".."
    _SEQ_TIMEOUT_MS = 800
    _SEQ_TRIGGERS = {
        "..c": "CODE_CAPTURE",
        "..m": "MCQ_CAPTURE",
        "..5": "MCQ5_CAPTURE",
        "..n": "NEXT_MCQ",
        "..h": "TOGGLE_HUD",
        "..t": "STEALTH",
        "..l": "LINE_BY_LINE",
        "..p": "PASTE_ALL",
        "..q": "QUIT",
    }

    def _start_hwnd_tracker(self):
        """Background thread: polls GetForegroundWindow every 100ms and caches
        the last window that is NOT TITAN's own HUD or a Windows shell surface.
        """
        def _track():
            while True:
                try:
                    fg = win32gui.GetForegroundWindow()
                    our_hwnd = getattr(self, '_zorder_hwnd_cache', 0)
                    if _is_valid_capture_hwnd(fg, our_hwnd):
                        self._last_target_hwnd = fg
                except Exception:
                    pass
                time.sleep(0.1)

        t = threading.Thread(target=_track, daemon=True, name="HWNDTracker")
        t.start()

    def _fire_sequence_action(self, action):
        """Dispatch a magic-sequence action to the correct handler.
        Uses defined pyqtSignal.emit() for thread-safe cross-thread delivery.
        """
        dispatch = {
            "CODE_CAPTURE": self.trigger_code_signal.emit,
            "MCQ_CAPTURE":  self.trigger_mcq_signal.emit,
            "MCQ5_CAPTURE": self.trigger_mcq5_signal.emit,
            "NEXT_MCQ":     self.trigger_next_mcq_signal.emit,
            "TOGGLE_HUD":   self.trigger_hide_signal.emit,
            "STEALTH":      self.trigger_stealth_signal.emit,
            "LINE_BY_LINE": self.trigger_line_signal.emit,
            "PASTE_ALL":    self.trigger_paste_signal.emit,
            "QUIT":         self.trigger_quit_signal.emit,
        }
        handler = dispatch.get(action)
        if handler:
            handler()

    def _cleanup_trigger_chars(self, count):
        """Backspace away the trigger chars so they don't stay in the text field."""
        time.sleep(0.02)
        ctrl = keyboard.Controller()
        for _ in range(count):
            ctrl.press(keyboard.Key.backspace)
            ctrl.release(keyboard.Key.backspace)
            time.sleep(0.008)

    def _raw_key_poller_thread(self):
        import ctypes
        import time
        
        VK_CONTROL = 0x11
        VK_MENU = 0x12
        VK_F2 = 0x71
        VK_F3 = 0x72
        VK_F4 = 0x73   # MCQ 4-option trigger
        VK_F5 = 0x74   # Coding trigger
        VK_F6 = 0x75   # Type next line
        VK_F7 = 0x76   # Next MCQ answer from batch queue/stack
        VK_F8 = 0x77   # MCQ 5-option trigger
        VK_F9 = 0x78   # Paste/type all code
        VK_T = 0x54    # Alt+T quit

        state = {VK_F2: False, VK_F3: False, VK_F4: False, VK_F5: False,
                 VK_F6: False, VK_F7: False, VK_F8: False, VK_F9: False, VK_T: False}
        
        def is_pressed(vk):
            return (ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000) != 0

        while True:
            try:
                alt_down = is_pressed(VK_MENU)
                ctrl_down = is_pressed(VK_CONTROL)
                for vk in list(state.keys()):
                    pressed = is_pressed(vk)
                    if pressed and not state[vk]:
                        state[vk] = True
                        if vk == VK_T:
                            if alt_down and not ctrl_down and is_pressed(VK_MENU):
                                self.trigger_quit_signal.emit()
                        elif not alt_down and not ctrl_down:
                            # Guard F2-F9 against OS/browser combos like Alt+F4 or Ctrl+F5
                            if vk == VK_F2:
                                self.trigger_hide_signal.emit()
                            elif vk == VK_F3:
                                self.trigger_stealth_signal.emit()
                                self.flash_key_hint_signal.emit("F3 Stealth")
                            elif vk == VK_F4:
                                self.trigger_mcq_signal.emit()
                                self.flash_key_hint_signal.emit("F4 MCQ (4-Opt)")
                            elif vk == VK_F5:
                                self.trigger_code_signal.emit()
                                self.flash_key_hint_signal.emit("F5 Code")
                            elif vk == VK_F6:
                                self.trigger_line_signal.emit()
                                self.flash_key_hint_signal.emit("F6 Line")
                            elif vk == VK_F7:
                                self.trigger_next_mcq_signal.emit()
                                self.flash_key_hint_signal.emit("F7 Next MCQ")
                            elif vk == VK_F8:
                                self.trigger_mcq5_signal.emit()
                                self.flash_key_hint_signal.emit("F8 MCQ (5-Opt)")
                            elif vk == VK_F9:
                                self.trigger_paste_signal.emit()
                                self.flash_key_hint_signal.emit("F9 Paste")
                    elif not pressed and state[vk]:
                        state[vk] = False
            except Exception:
                pass
            time.sleep(0.02)

    def start_global_key_listener(self):
        import threading
        t = threading.Thread(target=self._raw_key_poller_thread, daemon=True, name="RawKeyPoller")
        t.start()
        
        self.alt_pressed = False
        seq_buffer = deque(maxlen=len(self._SEQ_PREFIX) + 1)
        seq_last_time = [0.0]

        def on_press(key):
            # ── 1. Existing hotkeys (F-keys, Alt combos) ──
            try:
                pass # Handled by _raw_key_poller_thread
            except AttributeError:
                pass

            # ── 2. Magic sequence detection ──
            try:
                ch = key.char
                if ch is None:
                    return
            except AttributeError:
                return

            now = time.time() * 1000
            if now - seq_last_time[0] > self._SEQ_TIMEOUT_MS:
                seq_buffer.clear()
            seq_last_time[0] = now
            seq_buffer.append(ch)

            current = "".join(seq_buffer)
            for trigger, action in self._SEQ_TRIGGERS.items():
                if current.endswith(trigger):
                    threading.Thread(
                        target=self._cleanup_trigger_chars,
                        args=(len(trigger),),
                        daemon=True,
                    ).start()
                    seq_buffer.clear()
                    self._fire_sequence_action(action)
                    return

        def on_release(key):
            if key == keyboard.Key.alt_l or key == keyboard.Key.alt_r:
                self.alt_pressed = False

        listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        listener.daemon = True
        listener.start()

    # ── Ghost key-intercept mode (F7 activate / F8 stop) ─────────────────
    # No suppress=True — zero AV/anti-cheat signatures.
    # Non-suppressing listener detects keypresses, then immediately
    # Backspace (delete user char) + type AI char. Net effect: AI char
    # appears instead of what user typed.

    def activate_ghost_mode(self):
        """F7: Activate key-intercept ghost mode.
        Each keypress the user makes is replaced with the next AI answer char.
        Backspace passes through normally. F8 / answer exhaustion stops.
        """
        if self._ghost_mode:
            return

        raw = self.output.toPlainText().strip()
        answer = self._extract_code_for_typing(raw) if raw else ""
        if not answer:
            self.set_output_signal.emit("[Ghost] No answer loaded yet. Press F5 first.")
            return

        self._ghost_text = answer
        self._ghost_original_text = raw
        with self._ghost_lock:
            self._ghost_pos = 0
        self._ghost_mode = True
        self.set_output_signal.emit(
            f"[Ghost ON ─ {len(answer)} chars] Type any keys → AI answer appears. F8 = stop."
        )

        _ctrl = keyboard.Controller()

        def _on_ghost_press(key):
            """Non-suppressing callback — runs on the listener thread."""
            try:
                if not self._ghost_mode:
                    return False  # stop listener

                # F8 → stop ghost mode
                if key == keyboard.Key.f8:
                    self.trigger_stop_ghost_signal.emit()
                    return False

                # Backspace → let it pass through (non-suppressing), don't advance
                if key == keyboard.Key.backspace:
                    return

                # Skip all modifier/special keys — don't advance AI pointer
                if isinstance(key, keyboard.Key):
                    return

                # F-keys handled by global listener, skip here
                # Printable key → replace with AI char
                with self._ghost_lock:
                    pos = self._ghost_pos
                    if pos >= len(self._ghost_text):
                        self.trigger_stop_ghost_signal.emit()
                        return False
                    self._ghost_pos += 1

                ch = self._ghost_text[pos]

                def _replace(c):
                    """Delete user's char, type AI char instead."""
                    import time as _t
                    _t.sleep(0.012)  # ensure user's char is committed first
                    try:
                        # Delete what user just typed
                        _ctrl.press(keyboard.Key.backspace)
                        _ctrl.release(keyboard.Key.backspace)
                        _t.sleep(0.005)
                        # Type AI char
                        if c == '\n':
                            _ctrl.press(keyboard.Key.enter)
                            _ctrl.release(keyboard.Key.enter)
                        elif c == '\t':
                            _ctrl.press(keyboard.Key.tab)
                            _ctrl.release(keyboard.Key.tab)
                        else:
                            _ctrl.type(c)
                    except Exception:
                        pass

                threading.Thread(target=_replace, args=(ch,), daemon=True).start()

            except Exception:
                pass  # never crash the listener thread

        # Non-suppressing listener — no AV signatures
        self._ghost_listener = keyboard.Listener(
            on_press=_on_ghost_press,
            suppress=False
        )
        self._ghost_listener.daemon = True
        self._ghost_listener.start()

    def stop_ghost_mode(self):
        """F8 / auto: Stop ghost key-intercept and restore original answer text."""
        if not self._ghost_mode and self._ghost_listener is None:
            return

        self._ghost_mode = False

        with self._ghost_lock:
            self._ghost_pos = 0

        gl = self._ghost_listener
        self._ghost_listener = None
        if gl is not None:
            try:
                if gl.is_alive():
                    gl.stop()
            except Exception:
                pass

        original = self._ghost_original_text
        self._ghost_text = ""
        self._ghost_original_text = ""
        self.set_output_signal.emit(original if original else "[Ghost OFF ─ keyboard restored]")


    def _begin_capture(self) -> bool:
        """Acquire processing lock, auto-recovering if a previous capture wedged."""
        if getattr(self, '_processing', False):
            started = getattr(self, '_processing_started_at', 0.0)
            stage = getattr(self, '_processing_stage', 'capture')
            timeout_sec = 20.0 if stage == 'capture' else 120.0
            if started and (time.monotonic() - started) < timeout_sec:
                return False
        self._processing = True
        self._processing_stage = 'capture'
        self._processing_started_at = time.monotonic()
        return True

    def _end_processing(self):
        self._processing = False
        self._processing_stage = None
        self._processing_started_at = 0.0

    def _resolve_target_hwnd(self):
        """Return (target_hwnd, our_hwnd) filtering out TITAN and shell windows."""
        our_hwnd = getattr(self, '_zorder_hwnd_cache', 0)
        if not our_hwnd:
            try:
                our_hwnd = int(self.winId())
            except Exception:
                our_hwnd = 0

        target_hwnd = 0
        try:
            fg = win32gui.GetForegroundWindow()
            if _is_valid_capture_hwnd(fg, our_hwnd):
                target_hwnd = fg
                self._last_target_hwnd = fg
            elif _is_valid_capture_hwnd(self._last_target_hwnd, our_hwnd):
                target_hwnd = self._last_target_hwnd
            else:
                target_hwnd = _find_topmost_valid_hwnd(our_hwnd)
                if target_hwnd:
                    self._last_target_hwnd = target_hwnd
        except Exception:
            pass
        return target_hwnd, our_hwnd

    # ── CODING MODE (F5) ──
    def capture_for_code(self):
        try:
            if not self._begin_capture():
                return
            self.mode = 'code'

            target_hwnd, our_hwnd = self._resolve_target_hwnd()

            self._ensure_topmost_if_visible()
            self.output.setText("1/3 🔍 Capturing screen for Code AI...")
            self.extract_thread = CodeExtractThread(target_hwnd, exclude_hwnd=our_hwnd)
            self._track_thread(self.extract_thread)
            self.extract_thread.extracted.connect(self.extract_done_signal.emit, Qt.QueuedConnection)
            self.extract_thread.error.connect(self.extract_error_signal.emit, Qt.QueuedConnection)
            self.extract_thread.start()
        except Exception as exc:
            self._end_processing()
            try:
                self.output.setText(f"⚠ Code capture trigger error: {exc}")
            except Exception:
                pass

    # ── MCQ MODE (Alt+Y) ──
    def capture_for_mcq(self):
        try:
            self._capture_mcq_with_count(4)
        except Exception as exc:
            self._end_processing()
            try:
                self.output.setText(f"⚠ MCQ trigger error: {exc}")
            except Exception:
                pass

    def capture_for_mcq5(self):
        try:
            self._capture_mcq_with_count(5)
        except Exception as exc:
            self._end_processing()
            try:
                self.output.setText(f"⚠ MCQ5 trigger error: {exc}")
            except Exception:
                pass

    def _capture_mcq_with_count(self, count: int = 4):
        try:
            if not self._begin_capture():
                return
            self.mode = 'mcq'
            self.options_count = count

            target_hwnd, our_hwnd = self._resolve_target_hwnd()

            self._ensure_topmost_if_visible()
            self.output.setText(f"1/3 🔍 Capturing screen for MCQ AI ({count} options)...")
            self.extract_thread = McqExtractThread(target_hwnd, exclude_hwnd=our_hwnd)
            self._track_thread(self.extract_thread)
            self.extract_thread.extracted.connect(self.extract_done_signal.emit, Qt.QueuedConnection)
            self.extract_thread.error.connect(self.extract_error_signal.emit, Qt.QueuedConnection)
            self.extract_thread.start()
        except Exception as exc:
            self._end_processing()
            try:
                self.output.setText(f"⚠ MCQ capture trigger error: {exc}")
            except Exception:
                pass

    def _on_window_text(self, text):
        self.text_input.setPlainText(text)

    def _on_capture_done(self, text, image_bytes=b"", image_mime=""):
        try:
            self.accumulated_text = text or ""
            self.text_input.setPlainText(self.accumulated_text)
            text_to_send = self.accumulated_text.strip()
            img_bytes = image_bytes if isinstance(image_bytes, (bytes, bytearray)) else b""
            img_mime = image_mime or "image/png"

            if not text_to_send and not img_bytes:
                # Secondary fallback: check clipboard for text
                clip_opened = False
                try:
                    import win32clipboard
                    win32clipboard.OpenClipboard()
                    clip_opened = True
                    if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                        clip_data = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
                        if clip_data and len(clip_data.strip()) > 3:
                            text_to_send = clip_data.strip()
                            self.accumulated_text = text_to_send
                            self.text_input.setPlainText(self.accumulated_text)
                except Exception:
                    pass
                finally:
                    if clip_opened:
                        try:
                            win32clipboard.CloseClipboard()
                        except Exception:
                            pass

            if not text_to_send and not img_bytes:
                self._end_processing()
                try:
                    self.text_input.setDisabled(False)
                    self._ensure_topmost_if_visible()
                    if getattr(_SCHRON_ENHANCER, "last_capture_status", "") == "black_frame":
                        self.output.setText(
                            "⚠ Screen returned a black frame (capture-protected or GPU-exclusive window) "
                            "and no accessible text was found. Copy text (Ctrl+C) and retry."
                        )
                    else:
                        self.output.setText("❌ Nothing captured. Ensure the target window is active and visible.")
                except Exception:
                    pass
                return

            self._processing_stage = 'ai'
            self._processing_started_at = time.monotonic()
            self._ensure_topmost_if_visible()
            if img_bytes and len(text_to_send) < 15:
                self.output.setText("2/3 ⏳ Screen image captured — sending to AI... (press F2 to view)")
            else:
                self.output.setText("2/3 ⏳ Sending to AI... (press F2 to view response when ready)")
            self.text_input.setDisabled(True)

            if self.mode == 'code':
                self.worker = CodeChatbotThread(
                    text_to_send, self.api_keys, image_bytes=img_bytes, image_mime=img_mime
                )
                self._track_thread(self.worker)
                self.worker.response_ready.connect(self.handle_response_signal.emit, Qt.QueuedConnection)
                self.worker.error_occurred.connect(self.handle_error_signal.emit, Qt.QueuedConnection)
            else:
                opts_count = getattr(self, 'options_count', 4)
                self.worker = McqChatbotThread(
                    text_to_send,
                    self.api_keys,
                    options_count=opts_count,
                    image_bytes=img_bytes,
                    image_mime=img_mime,
                )
                self._track_thread(self.worker)
                self.worker.response_ready.connect(self.handle_mcq_response_signal.emit, Qt.QueuedConnection)
                self.worker.option_ready.connect(self.handle_mcq_option_signal.emit, Qt.QueuedConnection)
                self.worker.error_occurred.connect(self.handle_error_signal.emit, Qt.QueuedConnection)

            self.worker.start()
        except Exception as exc:
            self._end_processing()
            try:
                self.text_input.setDisabled(False)
                self.output.setText(f"⚠ Capture dispatch error: {exc}")
            except Exception:
                pass

    # ── Response Handlers ──
    def _handle_code_response(self, response):
        try:
            self._end_processing()
            self._ensure_topmost_if_visible()
            clean = (response or "").strip()
            clean_txt = clean if clean else "❌ No response received."
            msg = f"""3/3 ✅ AI Response Ready — press F2 to view:

{clean_txt}"""
            self.output.setText(msg)
            self.text_input.setDisabled(False)
            self.response_lines = self._extract_code_for_typing(clean).splitlines()
            self.current_line_index = 0
            self._typing_in_progress = False
        except Exception:
            self._end_processing()

    def _render_mcq_queue_display(self, finished: bool = False) -> str:
        letter_map = {'1': 'A', '2': 'B', '3': 'C', '4': 'D', '5': 'E'}
        queue = getattr(self, '_mcq_answer_queue', [])
        idx = getattr(self, '_mcq_queue_index', 0)  # count already moved (1-based current = idx)
        total = len(queue)
        raw = getattr(self, '_mcq_raw_response', '')

        if not queue:
            return f"3/3 MCQ Answer Ready - press F2 to view:\n\n{raw}\n\nSelected: See explanation"

        current_pos = min(idx, total)  # 1-based index of most recently moved answer
        remaining = max(0, total - idx)

        rows = []
        for i, d in enumerate(queue, start=1):
            ltr = letter_map.get(d, '?')
            if i < current_pos:
                rows.append(f"✓ Q{i}: Option {d} ({ltr})")
            elif i == current_pos:
                tag = "◄ DONE" if finished else "◄ ACTIVE"
                rows.append(f"▶ Q{i}: Option {d} ({ltr})  {tag}")
            else:
                rows.append(f"• Q{i}: Option {d} ({ltr})")
        summary_block = "\n".join(rows)

        if finished:
            status_line = f"✅ All {total}/{total} MCQ answers completed! Press F4/F8 for next batch."
        elif remaining > 0:
            status_line = f"Cursor moved → Q{current_pos}/{total} (Option {queue[current_pos - 1]}). Press F7 (or ..n) for Q{current_pos + 1} ({remaining} left)."
        else:
            status_line = f"Cursor moved → Q{current_pos}/{total} (Option {queue[current_pos - 1]}). All answers done!"

        return (
            f"3/3 MCQ Batch Ready ({current_pos}/{total}) — press F2 to view:\n\n"
            f"{summary_block}\n\n"
            f"{status_line}\n\n"
            f"{raw}"
        )

    def _handle_mcq_response(self, answer_text, answers):
        try:
            self._end_processing()
            self._ensure_topmost_if_visible()

            if isinstance(answers, str):
                raw_list = [answers]
            elif isinstance(answers, (list, tuple)):
                raw_list = list(answers)
            else:
                raw_list = []

            clean_answers = [
                str(d).strip() for d in raw_list
                if str(d).strip() in ('1', '2', '3', '4', '5')
            ]

            self._mcq_answer_queue = clean_answers
            self._mcq_queue_index = 0
            self._mcq_raw_response = (answer_text or "").strip()

            if clean_answers:
                first_digit = self._mcq_answer_queue[0]
                self._mcq_queue_index = 1
                self._move_cursor(first_digit)

            self.output.setText(self._render_mcq_queue_display())
            self.text_input.clear()
            self.text_input.setDisabled(False)
        except Exception:
            self._end_processing()

    def next_mcq_answer(self):
        """F7 / ..n: Advance to the next MCQ answer in the batch queue and move cursor."""
        try:
            queue = getattr(self, '_mcq_answer_queue', [])
            if not queue:
                self._ensure_topmost_if_visible()
                self.output.setText("[F7 Next] No MCQ answers loaded — press F4 (4-opt) or F8 (5-opt) first.")
                return

            idx = getattr(self, '_mcq_queue_index', 0)
            if idx >= len(queue):
                self._ensure_topmost_if_visible()
                self.output.setText(self._render_mcq_queue_display(finished=True))
                return

            digit = queue[idx]
            self._mcq_queue_index = idx + 1
            self._move_cursor(digit)
            self._ensure_topmost_if_visible()
            self.output.setText(self._render_mcq_queue_display())
        except Exception:
            pass

    def _on_extract_error(self, error_text: str):
        try:
            self._end_processing()
            self.output.setText(f"⚠ Capture failed: {error_text} - Ensure the target window is active.")
            self.text_input.setDisabled(False)
        except Exception:
            self._end_processing()

    def _handle_error(self, error_text: str):
        try:
            self._end_processing()
            self._typing_in_progress = False
            self._ensure_topmost_if_visible()
            display = f"⚠ {error_text}" if error_text else "⚠ Unknown error — please retry."
            self.output.setText(display)
            self.text_input.setDisabled(False)
        except Exception:
            self._end_processing()

    # ── MCQ Cursor Movement ──
    def _get_option_positions(self):
        try:
            screen_width, screen_height = pyautogui.size()
        except Exception:
            screen_width = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
            screen_height = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)
        positions = {
            '1': (EDGE_PADDING, EDGE_PADDING),                                  # Top-Left (Option 1 / A)
            '2': (screen_width - EDGE_PADDING, EDGE_PADDING),                   # Top-Right (Option 2 / B)
            '3': (EDGE_PADDING, screen_height - EDGE_PADDING),                  # Bottom-Left (Option 3 / C)
            '4': (screen_width - EDGE_PADDING, screen_height - EDGE_PADDING),   # Bottom-Right (Option 4 / D)
            '5': (screen_width // 2, screen_height // 2)                        # Center of Screen (Option 5 / E)
        }
        for option in ('1', '2', '3', '4', '5'):
            x_val = os.getenv(f"OPT_{option}_X")
            y_val = os.getenv(f"OPT_{option}_Y")
            if x_val is not None and y_val is not None:
                try:
                    x = max(0, min(int(x_val), screen_width - 1))
                    y = max(0, min(int(y_val), screen_height - 1))
                    positions[option] = (x, y)
                except ValueError:
                    pass
        return positions

    def _move_cursor(self, position):
        pos_str = str(position).strip()
        if pos_str not in ('1', '2', '3', '4', '5'):
            return
        try:
            positions = self._get_option_positions()
            if pos_str not in positions:
                return
            x, y = positions[pos_str]
            try:
                win32api.SetCursorPos((int(x), int(y)))
            except Exception:
                pyautogui.FAILSAFE = False
                pyautogui.moveTo(x, y, duration=CURSOR_MOVE_DURATION_SECONDS)
        except Exception:
            pass

    def type_next_line(self):
        """Type one response line per F6 press — runs on background thread so HUD stays responsive.

        Guard: if a line is already being typed, the press is silently dropped
        to prevent concurrent threads from scrambling output into the editor.
        """
        # Prevent overlapping typing threads — the root cause of garbled output
        if getattr(self, '_typing_in_progress', False):
            return

        if not self.response_lines:
            current = self._extract_code_for_typing(self.output.toPlainText())
            if not current:
                return
            self.response_lines = current.splitlines()
            self.current_line_index = 0

        if self.current_line_index >= len(self.response_lines):
            return

        # Snapshot index + line before spawning thread (avoid race)
        line = self.response_lines[self.current_line_index]
        self.current_line_index += 1

        def _type_line(ln):
            self._typing_in_progress = True
            
            # Force Windows timer resolution to 1ms to prevent 'uneven' time.sleep() jitter on laptops
            try:
                ctypes.windll.winmm.timeBeginPeriod(1)
            except:
                pass
                
            try:
                # Key release gap to prevent 'sssshhhh' character repeats
                # Increased to 0.08s to guarantee the OS registers the KeyUp even under heavy load
                old_pause = pyautogui.PAUSE
                pyautogui.PAUSE = 0.08
                pyautogui.FAILSAFE = False
                
                symbol_chars = set('{}[];,()="\':<>!@#$%^&*_+-|?/')
                end_stmt_chars = set(';})')
                
                for ch in ln:
                    pyautogui.write(ch)
                    
                    # Slower than normal human typing
                    if ch == ' ':
                        time.sleep(random.uniform(0.35, 0.55))  # Long pause at word boundary
                    elif ch in end_stmt_chars:
                        time.sleep(random.uniform(0.60, 1.20))  # Long think pause after statement
                    elif ch in symbol_chars:
                        time.sleep(random.uniform(0.40, 0.70))  # Slower for symbols/shift-keys
                    else:
                        # Random thinking hesitation (8% chance)
                        if random.random() < 0.08:
                            time.sleep(random.uniform(0.80, 1.50))
                        else:
                            time.sleep(random.uniform(0.25, 0.45)) # Slower than normal human
                        
                pyautogui.press('enter')
                # Natural pause between lines to simulate reading what's next
                time.sleep(random.uniform(0.80, 1.50))
            finally:
                try:
                    pyautogui.PAUSE = old_pause
                    ctypes.windll.winmm.timeEndPeriod(1)
                except:
                    pass
                self._typing_in_progress = False

        threading.Thread(target=_type_line, args=(line,), daemon=True).start()

    def _extract_code_for_typing(self, text):
        clean = (text or "").strip()
        if not clean:
            return ""
        blocks = re.findall(r"```(?:[a-zA-Z0-9_+-]+)?\n([\s\S]*?)```", clean)
        if blocks:
            best = max(blocks, key=lambda b: len(b.strip()))
            return best.strip()
        return clean

    # ── F9: Type all code character-by-character (no clipboard, no OCR) ──
    # ── F9: Type all code character-by-character (no clipboard, no OCR) ──
    def paste_all_code(self):
        """F9 / ..p — type every character of the AI code directly into the
        active window using pyautogui.write() line-by-line.
        Guards: aborts if ghost mode active, or already pasting.
        """
        if getattr(self, '_ghost_mode', False):
            self.set_output_signal.emit("[F9] Already processing, please wait.")
            return
        if getattr(self, '_paste_in_progress', False):
            return
        raw = self.output.toPlainText().strip()
        code = self._extract_code_for_typing(raw)
        if not code:
            self.set_output_signal.emit("[F9] No code ready — press F5 first.")
            return

        self._paste_in_progress = True

        def _countdown_and_type(text):
            try:
                for i in (2, 1):
                    self.set_output_signal.emit(
                        f"[F9 TYPE] Click target window — typing in {i}s\n\n{text[:120]}..."
                    )
                    time.sleep(1)

                import pyautogui
                pyautogui.FAILSAFE = False
                pyautogui.PAUSE = 0

                _CHAR_INTERVAL = 0.038   # was 0.025 — ~12x faster char typing
                _LINE_DELAY = 0.06        # was 0.05  — 5x faster line spacing

                lines_list = text.split('\n')
                total = len(text)
                for line_idx, ln in enumerate(lines_list):
                    segments = ln.split('\t')
                    for seg_idx, seg in enumerate(segments):
                        if seg:
                            pyautogui.write(seg, interval=_CHAR_INTERVAL)
                        if seg_idx < len(segments) - 1:
                            pyautogui.press('tab')
                            time.sleep(0.01)
                    if line_idx < len(lines_list) - 1:
                        pyautogui.press('enter')
                        time.sleep(_LINE_DELAY)
                self.set_output_signal.emit(f"[F9 ✓] Typed {total} chars.")
            except Exception as e:
                self.set_output_signal.emit(f"[F9] Typing error: {e}")
            finally:
                self._paste_in_progress = False

        threading.Thread(target=_countdown_and_type, args=(code,), daemon=True).start()

    def closeEvent(self, event):
        """Hide window on close — use Alt+T to fully exit."""
        event.ignore()
        self.stop_ghost_mode()  # restore keyboard if ghost mode is active
        self.hide_window()
        self.is_hidden = True


def run_engine():
    global _RUNTIME_API_KEYS, _RUNTIME_LANGUAGE, _RUNTIME_MODEL, _RUNTIME_REG_KEY
    # Enable Per-Monitor DPI Awareness V2 before Qt initializes window metrics
    _SCHRON_ENHANCER.set_process_dpi_awareness()
    # ── Read credentials from launcher via stdin pipe (zero disk footprint) ──
    _RUNTIME_API_KEYS, _RUNTIME_LANGUAGE, _RUNTIME_MODEL, _RUNTIME_REG_KEY = _read_credentials_from_stdin()

    app = QApplication(sys.argv)
    window = UnifiedChatbotUI(api_keys=_RUNTIME_API_KEYS)

    # Defer show_window until Qt event loop has processed the first paint.
    # This guarantees winId() / HWND is valid before Win32 calls are made.
    # Without this delay the window may appear invisible when run directly
    # (without the launcher) because HWND is 0 at the point show_window() runs.
    QTimer.singleShot(50, window.show_window)

    sys.exit(app.exec_())

if __name__ == "__main__":
    run_engine()
