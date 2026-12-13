# -*- coding: utf-8 -*-
"""
普通窗口模式（无 CDP 调试端口）
================================

* 用 Win32 截图（PrintWindow/BitBlt）；
* 用 SetForegroundWindow + SendInput 顺序点击；
* 不依赖 Edge 调试端口，不需要复制 profile。

牺牲的是同步精度：多个窗口只能逐个置前/点击，通常 0.5～2 秒完成。
"""

from __future__ import annotations

import ctypes
import logging
import queue
import struct
import threading
import time
import zlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from ctypes import wintypes

from timed_click import ClickResult, beijing_text

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

SW_RESTORE = 9
SW_SHOW = 5
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
BI_RGB = 0
PW_RENDERFULLCONTENT = 2
INPUT_MOUSE = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


class BITMAPINFOHEADER(ctypes.Structure):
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


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class INPUT(ctypes.Structure):
    class _I(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT)]

    _anonymous_ = ("i",)
    _fields_ = [("type", wintypes.DWORD), ("i", _I)]


user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowDC.argtypes = [wintypes.HWND]
user32.GetWindowDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
user32.SwitchToThisWindow.restype = None
user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetForegroundWindow.restype = wintypes.HWND
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(BITMAPINFO),
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
gdi32.BitBlt.argtypes = [
    wintypes.HDC,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HDC,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.DWORD,
]
gdi32.BitBlt.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
kernel32.SetThreadExecutionState.restype = wintypes.DWORD


def _png(width: int, height: int, rgb_rows: list[bytes]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + row for row in rgb_rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def _set_thread_dpi_awareness():
    """把当前线程临时切到 Per-Monitor V2，避免 150% 缩放下截图被裁掉。"""
    try:
        user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        return user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        return None


def _restore_thread_dpi_awareness(old) -> None:
    if not old:
        return
    try:
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))
    except Exception:
        pass


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    old = _set_thread_dpi_awareness()
    try:
        r = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return (0, 0, 0, 0)
        return (int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top))
    finally:
        _restore_thread_dpi_awareness(old)


def capture_window_png(hwnd: int) -> tuple[bytes, int, int]:
    """截取整个窗口（含标题栏），返回 PNG、宽、高。"""
    old_dpi = _set_thread_dpi_awareness()
    try:
        if not hwnd or not user32.IsWindow(hwnd):
            raise RuntimeError("窗口不存在")
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.15)
        left, top, width, height = window_rect(hwnd)
        if width <= 0 or height <= 0:
            raise RuntimeError("窗口尺寸无效")
        hdc = user32.GetWindowDC(hwnd)
        if not hdc:
            raise RuntimeError("无法获取窗口 DC")
        mem = gdi32.CreateCompatibleDC(hdc)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        bmp = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        old = gdi32.SelectObject(mem, bmp)
        try:
            ok = user32.PrintWindow(hwnd, mem, PW_RENDERFULLCONTENT)
            if not ok:
                gdi32.BitBlt(mem, 0, 0, width, height, hdc, 0, 0, SRCCOPY)
            raw = ctypes.string_at(bits, width * height * 4)
            rows: list[bytes] = []
            non_black = 0
            for y in range(height):
                start = y * width * 4
                line = raw[start : start + width * 4]
                row = bytearray(width * 3)
                for x in range(width):
                    b, g, r = line[x * 4], line[x * 4 + 1], line[x * 4 + 2]
                    row[x * 3 : x * 3 + 3] = bytes((r, g, b))
                    if r or g or b:
                        non_black += 1
                rows.append(bytes(row))
            if non_black < width * height // 100:
                # PrintWindow 可能被 GPU 窗口挡成黑屏，尝试从屏幕 DC 复制
                screen_dc = user32.GetDC(0)
                try:
                    gdi32.BitBlt(mem, 0, 0, width, height, screen_dc, left, top, SRCCOPY)
                    raw = ctypes.string_at(bits, width * height * 4)
                    rows = []
                    for y in range(height):
                        start = y * width * 4
                        line = raw[start : start + width * 4]
                        row = bytearray(width * 3)
                        for x in range(width):
                            b, g, r = line[x * 4], line[x * 4 + 1], line[x * 4 + 2]
                            row[x * 3 : x * 3 + 3] = bytes((r, g, b))
                        rows.append(bytes(row))
                finally:
                    user32.ReleaseDC(0, screen_dc)
            return _png(width, height, rows), width, height
        finally:
            try:
                gdi32.SelectObject(mem, old)
            except Exception:
                pass
            try:
                gdi32.DeleteObject(bmp)
            except Exception:
                pass
            try:
                gdi32.DeleteDC(mem)
            except Exception:
                pass
            user32.ReleaseDC(hwnd, hdc)
    finally:
        _restore_thread_dpi_awareness(old_dpi)


def _attach_foreground(hwnd: int) -> None:
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOW)
        user32.BringWindowToTop(hwnd)
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)
        cur_tid = kernel32.GetCurrentThreadId()
        attached: list[int] = []
        for tid in (fg_tid, target_tid):
            if tid and tid != cur_tid:
                try:
                    if user32.AttachThreadInput(cur_tid, tid, True):
                        attached.append(tid)
                except Exception:
                    pass
        user32.SetForegroundWindow(hwnd)
        try:
            user32.SwitchToThisWindow(hwnd, True)
        except Exception:
            pass
        try:
            user32.SetFocus(hwnd)
        except Exception:
            pass
        for tid in attached:
            try:
                user32.AttachThreadInput(cur_tid, tid, False)
            except Exception:
                pass
    except Exception:
        pass


def force_foreground(hwnd: int) -> bool:
    for _ in range(3):
        _attach_foreground(hwnd)
        time.sleep(0.05)
        fg = user32.GetForegroundWindow()
        if fg and int(fg) == int(hwnd):
            return True
        try:
            user32.SetWindowPos(
                hwnd,
                -1,  # HWND_TOPMOST
                0,
                0,
                0,
                0,
                0x0001 | 0x0002 | 0x0040,  # NOSIZE | NOMOVE | SHOWWINDOW
            )
            user32.SetForegroundWindow(hwnd)
            try:
                user32.SwitchToThisWindow(hwnd, True)
            except Exception:
                pass
            user32.SetWindowPos(
                hwnd,
                -2,  # HWND_NOTOPMOST
                0,
                0,
                0,
                0,
                0x0001 | 0x0002 | 0x0040,
            )
        except Exception:
            pass
        time.sleep(0.1)
    fg = user32.GetForegroundWindow()
    return bool(fg and int(fg) == int(hwnd))


def send_click(hwnd: int, x: int, y: int) -> float:
    """把 x,y 当作窗口外框相对坐标，置前并点击；返回发送时间。"""
    old_dpi = _set_thread_dpi_awareness()
    try:
        left, top, width, height = window_rect(hwnd)
        if not (0 <= int(x) < width and 0 <= int(y) < height):
            raise RuntimeError(f"坐标 ({x},{y}) 超出窗口 {width}×{height}")
        if not force_foreground(hwnd):
            raise RuntimeError("窗口未能置前，为避免点错窗口已取消本次点击")
        time.sleep(0.03)
        screen_x, screen_y = left + int(x), top + int(y)
        user32.SetCursorPos(screen_x, screen_y)
        time.sleep(0.015)
        inputs = (INPUT * 2)()
        inputs[0].type = INPUT_MOUSE
        inputs[0].mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0)
        inputs[1].type = INPUT_MOUSE
        inputs[1].mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)
        sent = time.time()
        sent_count = user32.SendInput(
            2,
            ctypes.cast(inputs, ctypes.POINTER(INPUT)),
            ctypes.sizeof(INPUT),
        )
        if int(sent_count) != 2:
            raise RuntimeError(f"SendInput 发送失败（返回 {sent_count}）")
        return sent
    finally:
        _restore_thread_dpi_awareness(old_dpi)


def _set_awake(active: bool) -> None:
    try:
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if active else 0)
        kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


@dataclass
class NormalClickParticipant:
    slot_index: int
    hwnd: int
    x: int
    y: int
    rect: tuple[int, int, int, int]
    label: str = ""

    def __post_init__(self) -> None:
        if not self.label:
            self.label = f"窗口 {self.slot_index + 1}"


class NormalClickJob:
    """普通窗口的顺序点击任务；事件格式与 TimedClickJob 保持一致。"""

    def __init__(
        self,
        participants: list[NormalClickParticipant],
        target_dt: datetime,
        event_queue: queue.Queue,
        logger: Optional[logging.Logger] = None,
    ):
        self.participants = list(participants)
        self.target_dt = target_dt
        self.target_epoch = target_dt.timestamp()
        self.target_text = beijing_text(target_dt, millis=True)
        self.event_queue = event_queue
        self.logger = logger or logging.getLogger("yuyue")
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._fired = False
        self.results: dict[int, ClickResult] = {}

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="normal-click", daemon=True)
        self._thread.start()

    def cancel(self, reason: str = "用户取消") -> bool:
        if self._fired:
            return False
        self._stop.set()
        self._emit("click_cancelled", reason)
        return True

    def _emit(self, kind: str, *args: Any) -> None:
        try:
            self.event_queue.put((kind, *args))
        except Exception:
            pass

    def _log(self, level: int, msg: str, *args: Any) -> None:
        try:
            self.logger.log(level, msg, *args)
        except Exception:
            pass

    def _run(self) -> None:
        _set_awake(True)
        try:
            self._emit("click_armed", self.target_text)
            self._log(logging.INFO, "普通窗口定时点击已准备：%s，%d 个窗口", self.target_text, len(self.participants))
            precheck_at = self.target_epoch - 4.0
            while True:
                remain = precheck_at - time.time()
                if remain <= 0:
                    break
                if self._stop.wait(min(0.5, remain)):
                    return
            if self._stop.is_set():
                return
            if time.time() > self.target_epoch + 0.5:
                self._emit(
                    "click_precheck_failed",
                    [f"已经错过目标时间（{self.target_text}），本次不点击"],
                    self.target_text,
                )
                return
            problems: list[str] = []
            valid: list[NormalClickParticipant] = []
            for p in self.participants:
                if not user32.IsWindow(p.hwnd):
                    problems.append(f"{p.label}：窗口已关闭")
                    continue
                left, top, width, height = window_rect(p.hwnd)
                if abs(width - p.rect[2]) > 6 or abs(height - p.rect[3]) > 6:
                    problems.append(
                        f"{p.label}：窗口大小变化（{width}×{height}，取点时 {p.rect[2]}×{p.rect[3]}）"
                    )
                    continue
                valid.append(p)
            if self._stop.is_set():
                return
            if not valid:
                self._emit("click_precheck_failed", problems or ["没有可执行窗口"], self.target_text)
                return
            if problems:
                self._emit("click_partial", problems, len(valid), self.target_text)
                self._log(logging.WARNING, "普通窗口预检跳过：%s", " | ".join(problems))
            self.participants = valid
            self._emit("click_progress", f"等待执行，{len(valid)} 个窗口将顺序点击")
            while True:
                remain = self.target_epoch - time.time()
                if remain <= 0.001:
                    break
                if self._stop.wait(min(0.2, remain)):
                    return
            while time.time() < self.target_epoch:
                pass
            if self._stop.is_set():
                return
            self._fired = True
            results: list[ClickResult] = []
            for n, p in enumerate(self.participants, start=1):
                if self._stop.is_set():
                    break
                result = ClickResult(slot_index=p.slot_index)
                try:
                    if not user32.IsWindow(p.hwnd):
                        raise RuntimeError("窗口已关闭")
                    _l, _t, _w, _h = window_rect(p.hwnd)
                    if abs(_w - p.rect[2]) > 6 or abs(_h - p.rect[3]) > 6:
                        raise RuntimeError("窗口大小在倒计时中变化，已取消该窗口")
                    result.sent_at = send_click(p.hwnd, p.x, p.y)
                    result.error = ""
                    self._emit("click_progress", f"已点击窗口 {p.slot_index + 1}（{n}/{len(self.participants)}）")
                except Exception as exc:
                    result.error = str(exc)
                    result.sent_at = time.time()
                results.append(result)
                self.results[p.slot_index] = result
                self._emit("click_result", p.slot_index, result.sent_at, result.error)
                time.sleep(0.03)
            self._emit("click_done", results, self.target_text)
            self._log(
                logging.INFO,
                "普通窗口顺序点击完成：成功 %d，失败 %d",
                len([r for r in results if not r.error]),
                len([r for r in results if r.error]),
            )
        finally:
            _set_awake(False)
