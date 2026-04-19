"""
Resource Monitor Widget
Single-row horizontal layout with signal-bar indicators.
"""
import tkinter as tk
import psutil
import math
import sys
import os
import logging
import ctypes
import ctypes.wintypes

# Log errors to a file alongside the script (pythonw.exe swallows stderr)
_log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "widget_error.log")
logging.basicConfig(
    filename=_log_path,
    level=logging.ERROR,
    format="%(asctime)s %(levelname)s: %(message)s",
)
sys.excepthook = lambda *args: logging.error("Unhandled exception", exc_info=args)

# ── Win32 helpers ─────────────────────────────────────────────────────────────
_user32 = ctypes.windll.user32

# SetWindowLongPtrW handles both 32/64-bit; explicit argtypes prevent silent failures
_user32.GetWindowLongPtrW.restype  = ctypes.c_size_t
_user32.GetWindowLongPtrW.argtypes = [ctypes.wintypes.HWND, ctypes.c_int]
_user32.SetWindowLongPtrW.restype  = ctypes.c_size_t
_user32.SetWindowLongPtrW.argtypes = [ctypes.wintypes.HWND, ctypes.c_int, ctypes.c_size_t]
_user32.SetWindowPos.restype       = ctypes.wintypes.BOOL
_user32.SetWindowPos.argtypes      = [ctypes.wintypes.HWND, ctypes.wintypes.HWND,
                                       ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_uint]
_user32.SystemParametersInfoW.restype  = ctypes.wintypes.BOOL
_user32.SystemParametersInfoW.argtypes = [ctypes.c_uint, ctypes.c_uint,
                                           ctypes.c_void_p, ctypes.c_uint]

HWND_TOPMOST      = ctypes.wintypes.HWND(-1)
SWP_NOMOVE        = 0x0002
SWP_NOSIZE        = 0x0001
SWP_NOACTIVATE    = 0x0010
GWL_EXSTYLE       = -20
WS_EX_NOACTIVATE  = 0x08000000
WS_EX_TOOLWINDOW  = 0x00000080
SPI_GETWORKAREA   = 0x0030


def _get_work_area():
    """Return (left, top, right, bottom) of the desktop work area (excludes taskbar)."""
    rc = ctypes.wintypes.RECT()
    _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rc), 0)
    return rc.left, rc.top, rc.right, rc.bottom


def _apply_win32_styles(hwnd):
    """Pin window topmost and prevent it from stealing focus when clicked."""
    ex = _user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    _user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE,
                              ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    _user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                         SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

try:
    import pynvml
    pynvml.nvmlInit()
    _gpu_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
    GPU_AVAILABLE = True
except Exception:
    GPU_AVAILABLE = False

# ── PDH real-time CPU frequency ───────────────────────────────────────────────
_pdh = ctypes.windll.pdh

class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]

PDH_FMT_DOUBLE = 0x00000200

_pdh_query   = ctypes.c_void_p()
_pdh_counter = ctypes.c_void_p()
_pdh_ready   = False
try:
    _pdh.PdhOpenQueryW(None, 0, ctypes.byref(_pdh_query))
    _pdh.PdhAddEnglishCounterW(
        _pdh_query,
        r"\Processor Information(_Total)\% Processor Performance",
        0, ctypes.byref(_pdh_counter),
    )
    _pdh.PdhCollectQueryData(_pdh_query)  # prime first sample
    _pdh_ready = True
except Exception:
    pass

def _cpu_perf_ratio() -> float:
    """Current CPU freq as a fraction of base clock (>1.0 when boosting)."""
    if not _pdh_ready:
        return 1.0
    _pdh.PdhCollectQueryData(_pdh_query)
    val = _PDH_FMT_COUNTERVALUE()
    _pdh.PdhGetFormattedCounterValue(_pdh_counter, PDH_FMT_DOUBLE, None, ctypes.byref(val))
    return max(0.0, val.doubleValue) / 100.0

# ── Layout ───────────────────────────────────────────────────────────────────
WIDGET_HEIGHT   = 36
TRANSPARENT_KEY = "#010101"
SCREEN_MARGIN   = 0    # exact corner placement

PAD_X  = 10   # outer left/right padding
PAD_Y  = 7    # outer top/bottom (centers content in row)
SEP_W  = 14   # gap between sections

# Signal bar geometry (5 bars, increasing height, bottom-aligned)
BAR_W       = 3
BAR_GAP     = 2
BAR_HEIGHTS = [5, 8, 11, 14, 17]   # heights for bars 1-5 (short → tall)
BAR_COUNT   = len(BAR_HEIGHTS)
BARS_W      = BAR_COUNT * BAR_W + (BAR_COUNT - 1) * BAR_GAP   # = 23 px
BAR_BOTTOM  = WIDGET_HEIGHT - PAD_Y

# Section geometry (label + bars + value, all starting from section_x)
LABEL_W      = 20   # reserved width for "CPU" / "MEM" / "GPU" / "PY"
INNER_GAP    = 5    # gap between label→bars and bars→value
VALUE_OFFSET = LABEL_W + INNER_GAP + BARS_W + INNER_GAP   # = 53 px

# Per-section allocated value widths (monospace Consolas 8pt ≈ 6 px/char)
CPU_VAL_W = 62   # "100% 9.9G"  (10 chars)
MEM_VAL_W = 44   # "16/16G"     (7 chars)
GPU_VAL_W = 68   # "100% 16/16G"(11 chars)
PY_VAL_W  = 28   # "999"

CPU_X = PAD_X
MEM_X = CPU_X + VALUE_OFFSET + CPU_VAL_W + SEP_W
GPU_X = MEM_X + VALUE_OFFSET + MEM_VAL_W + SEP_W
PY_X  = GPU_X + VALUE_OFFSET + GPU_VAL_W + SEP_W

WIDGET_WIDTH = PY_X + LABEL_W + INNER_GAP + PY_VAL_W + PAD_X

COLORS_DARK = {
    "cpu":           "#00e5ff",
    "mem":           "#69ff47",
    "gpu":           "#ff4fce",
    "py":            "#ffd740",
    "fg":            "#ffffff",
    "dim":           "#2a2a2a",   # inactive signal bar slot
    "sep":           "#333333",
    "transparent":   "#010101",   # near-black: text anti-aliases against dark
    "panel_bg":      None,
    "text_halo":     None,
}

COLORS_LIGHT = {
    "cpu":           "#004f66",   # dark teal
    "mem":           "#1a5e00",   # dark green
    "gpu":           "#800050",   # dark magenta
    "py":            "#6b4900",   # dark amber
    "fg":            "#111111",   # near-black
    "dim":           "#b0b0b0",   # inactive signal bar slot
    "sep":           "#999999",
    "transparent":   "#fefefe",   # near-white: text anti-aliases against light
    "panel_bg":      None,
    "text_halo":     None,
}

COLORS = COLORS_LIGHT if "--light" in sys.argv else COLORS_DARK

# Resolve the color-key for this theme
TRANSPARENT_KEY = COLORS["transparent"]

FONT      = ("Consolas", 8, "bold")
FONT_BOLD = ("Consolas", 8, "bold")

# ── Metrics ──────────────────────────────────────────────────────────────────

def get_cpu():
    util = psutil.cpu_percent(interval=None)
    freq = psutil.cpu_freq()
    base_mhz = freq.current if freq else 0.0
    ghz = base_mhz * _cpu_perf_ratio() / 1000.0
    return util, ghz


def get_mem():
    vm = psutil.virtual_memory()
    return vm.used / 1e9, vm.total / 1e9


def get_gpu():
    if not GPU_AVAILABLE:
        return None
    try:
        util = pynvml.nvmlDeviceGetUtilizationRates(_gpu_handle).gpu
        mem  = pynvml.nvmlDeviceGetMemoryInfo(_gpu_handle)
        return float(util), mem.used / 1e9, mem.total / 1e9
    except Exception:
        return None


def get_python_count():
    count = 0
    for proc in psutil.process_iter(["name"]):
        try:
            if "python" in (proc.info["name"] or "").lower():
                count += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return count


# ── Widget ───────────────────────────────────────────────────────────────────

class ResourceWidget:
    def __init__(self, root: tk.Tk):
        self.root  = root
        self._configure_window()
        self._build_canvas()
        self._position_window()
        # Get the true top-level HWND (winfo_id returns inner child frame)
        self.root.update_idletasks()
        _user32.GetAncestor.restype  = ctypes.wintypes.HWND
        _user32.GetAncestor.argtypes = [ctypes.wintypes.HWND, ctypes.c_uint]
        child = ctypes.wintypes.HWND(self.root.winfo_id())
        self._hwnd = _user32.GetAncestor(child, 2) or child  # GA_ROOT = 2
        _apply_win32_styles(self._hwnd)
        psutil.cpu_percent(interval=None)
        self._update()

    def _configure_window(self):
        r = self.root
        r.overrideredirect(True)
        r.wm_attributes("-topmost", True)
        r.wm_attributes("-transparentcolor", TRANSPARENT_KEY)
        r.configure(bg=TRANSPARENT_KEY)
        r.resizable(False, False)
        # No drag bindings — widget is locked to corner

    def _build_canvas(self):
        self.canvas = tk.Canvas(
            self.root,
            width=WIDGET_WIDTH, height=WIDGET_HEIGHT,
            bg=TRANSPARENT_KEY, highlightthickness=0, bd=0,
        )
        self.canvas.pack()

    def _target_position(self):
        """Bottom-left, vertically centered within the bottom taskbar band."""
        _, _, _, wa_bottom = _get_work_area()
        sh = self.root.winfo_screenheight()
        taskbar_h = max(0, sh - wa_bottom)
        x = SCREEN_MARGIN
        if taskbar_h > 0:
            y_raw = wa_bottom + (taskbar_h - WIDGET_HEIGHT) // 2
        else:
            y_raw = sh - WIDGET_HEIGHT
        y = max(0, min(y_raw, sh - WIDGET_HEIGHT))
        return x, y, sh, wa_bottom

    def _position_window(self):
        x, y, screen_h, wa_bottom = self._target_position()
        self.root.geometry(f"{WIDGET_WIDTH}x{WIDGET_HEIGHT}+{x}+{y}")
        self._last_screen_h = screen_h
        self._last_wa_bottom = wa_bottom

    # ── Drawing primitives ───────────────────────────────────────────────────

    def _draw_signal_bars(self, sx: int, fraction: float, color: str):
        """Draw 5 signal bars starting at x=sx, bottom-aligned."""
        active = math.ceil(max(0.0, min(1.0, fraction)) * BAR_COUNT)
        for i, h in enumerate(BAR_HEIGHTS):
            bx = sx + i * (BAR_W + BAR_GAP)
            by = BAR_BOTTOM - h
            fill = color if i < active else COLORS["dim"]
            self.canvas.create_rectangle(
                bx, by, bx + BAR_W, BAR_BOTTOM,
                fill=fill, outline="", tags="dynamic",
            )

    def _text(self, x: int, text: str, color: str = COLORS["fg"], bold: bool = False):
        cy = WIDGET_HEIGHT // 2
        self.canvas.create_text(
            x, cy, text=text,
            fill=color, anchor="w",
            font=FONT_BOLD if bold else FONT,
            tags="dynamic",
        )

    def _draw_section(self, sx: int, label: str, fraction: float,
                      value: str, color: str):
        """Draw label + signal bars + value text starting at sx."""
        self._text(sx, label, color, bold=True)
        self._draw_signal_bars(sx + LABEL_W + INNER_GAP, fraction, color)
        self._text(sx + VALUE_OFFSET, value)

    def _draw_sep(self, sx: int):
        """Draw a faint vertical separator at x=sx."""
        cy = WIDGET_HEIGHT // 2
        self.canvas.create_line(
            sx, cy - 6, sx, cy + 6,
            fill=COLORS["sep"], tags="dynamic",
        )

    # ── Update loop ──────────────────────────────────────────────────────────

    def _update(self):
        try:
            screen_h = self.root.winfo_screenheight()
            _, _, _, wa_bottom = _get_work_area()
            if screen_h != self._last_screen_h or wa_bottom != self._last_wa_bottom:
                self._position_window()
            else:
                x, y, _, _ = self._target_position()
                self.root.geometry(f"+{x}+{y}")

            # Keep topmost Z-order stable against taskbar focus changes
            _apply_win32_styles(self._hwnd)

            self.canvas.delete("dynamic")

            cpu_pct, cpu_ghz = get_cpu()
            mem_used, mem_total = get_mem()
            gpu_info  = get_gpu()
            py_count  = get_python_count()

            # CPU
            cpu_val = f"{cpu_pct:.0f}% {cpu_ghz:.1f}G"
            self._draw_section(CPU_X, "CPU", cpu_pct / 100, cpu_val, COLORS["cpu"])

            self._draw_sep(MEM_X - SEP_W // 2)

            # MEM
            mem_val = f"{mem_used:.1f}/{mem_total:.0f}G"
            mem_frac = mem_used / mem_total if mem_total else 0
            self._draw_section(MEM_X, "MEM", mem_frac, mem_val, COLORS["mem"])

            self._draw_sep(GPU_X - SEP_W // 2)

            # GPU
            if gpu_info:
                g_util, g_used, g_total = gpu_info
                gpu_val  = f"{g_util:.0f}% {g_used:.1f}/{g_total:.0f}G"
                gpu_frac = g_util / 100
            else:
                gpu_val, gpu_frac = "N/A", 0.0
            self._draw_section(GPU_X, "GPU", gpu_frac, gpu_val, COLORS["gpu"])

            self._draw_sep(PY_X - SEP_W // 2)

            # PY — just label + count, no bars
            self._text(PY_X, "PY", COLORS["py"], bold=True)
            self._text(PY_X + LABEL_W + INNER_GAP, str(py_count))

        except Exception:
            logging.exception("Error in update loop")

        self.root.after(1000, self._update)


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    root = tk.Tk()
    ResourceWidget(root)
    root.mainloop()


if __name__ == "__main__":
    main()

