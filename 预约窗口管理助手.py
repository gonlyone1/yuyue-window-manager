# -*- coding: utf-8 -*-
"""
预约窗口管理助手 v2.0
=====================

用途
----
在 Windows 上同时管理 4 / 6 / 8 个 Microsoft Edge 预约窗口：
每个窗口使用独立的 Edge 配置目录（独立 Cookie、独立登录状态），
并在窗口标题栏中显示对应的预约人姓名，方便识别。

本程序只做“窗口、资料管理与预约辅助”，不会自动提交预约；一键填写先点击
进入按钮一次，再填写预约人的姓名、身份证号和手机号，提交按钮必须由本人点击；
不会读取、识别或绕过验证码、短信验证、身份核验，也不修改银行网站或绕过访问限制。

依赖
----
仅使用 Python 标准库（tkinter + ctypes + subprocess），无需 pip 安装第三方包。
适用：Windows 10 / 11 + Microsoft Edge + Python 3.9+（推荐 3.11/3.13）。

运行
----
    python 预约窗口管理助手.py
或双击同目录的“启动预约助手.bat”。

版本：2.0.0
"""

from __future__ import annotations

import base64
import csv
import ctypes
import io
import json
import logging
import logging.handlers
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from edge_cdp import (
    CdpPage,
    close_target,
    connect_page,
    create_window_target,
    default_edge_user_data,
    get_window_for_target,
    list_targets,
    read_debug_port,
)
from normal_window import (
    NormalClickJob,
    NormalClickParticipant,
    capture_window_png,
    window_rect as normal_window_rect,
)
from timed_click import (
    BEIJING_TZ,
    ClickParticipant,
    FillParticipant,
    TimedClickJob,
    TimedFillJob,
    beijing_now,
    beijing_text,
    describe_element,
    element_signature,
    format_countdown,
    parse_beijing_time,
    precheck_participant,
    system_timezone_text,
)

APP_NAME = "预约窗口管理助手"
APP_VERSION = "5.9.2"
APP_ID = "Yuyue.WindowManager.5"

# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------


def _base_dir() -> Path:
    """程序所在目录（打包成 exe 后是 exe 所在目录）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE_DIR = _base_dir()


def _resolve_data_dir() -> Path:
    """数据目录优先放在程序旁边；若不可写则放到 LocalAppData。"""
    preferred = BASE_DIR / "data"
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        probe = preferred / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return preferred
    except Exception:
        fallback = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME / "data"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


DATA_DIR = _resolve_data_dir()
PEOPLE_FILE = DATA_DIR / "预约人员.json"
CONFIG_FILE = DATA_DIR / "设置.json"
LOG_FILE = DATA_DIR / "运行日志.log"
PROFILE_ROOT = DATA_DIR / "Edge配置"
SHARED_PROFILE_ROOT = DATA_DIR / "Edge共享配置"
ASSET_DIR = BASE_DIR / "素材"
ICON_FILE = ASSET_DIR / "图标.ico"
README_FILE = BASE_DIR / "使用说明.txt"

# 状态
STATE_CLOSED = "未启动"
STATE_STARTING = "启动中"
STATE_RUNNING = "运行中"
STATE_CLOSING = "关闭中"
STATE_ERROR = "启动失败"

# 颜色
COLOR_OK = "#0b7a3b"
COLOR_WARN = "#b45309"
COLOR_ERR = "#b91c1c"
COLOR_MUTED = "#6b7280"
COLOR_ACCENT = "#1d4ed8"

# 界面配色（Windows 11 浅色、轻量 Fluent 风格）
UI_APP_BG = "#f3f4f6"
UI_SURFACE = "#ffffff"
UI_SOFT = "#f8fafc"
UI_BORDER = "#e5e7eb"
UI_TEXT = "#111827"
UI_TEXT_MUTED = "#6b7280"
UI_PRIMARY = "#2563eb"
UI_PRIMARY_HOVER = "#1d4ed8"
UI_DANGER = "#dc2626"
UI_DANGER_HOVER = "#b91c1c"
UI_SELECT = "#dbeafe"
UI_HEADER_BG = "#ffffff"
UI_SIDEBAR = "#0f172a"
UI_SIDEBAR_SOFT = "#1e293b"
UI_SIDEBAR_TEXT = "#e5e7eb"
UI_SIDEBAR_MUTED = "#94a3b8"
UI_SIDEBAR_ACCENT = "#60a5fa"


def _mix_color(color: str, other: str = "#000000", ratio: float = 0.12) -> str:
    """简单混色，用于按钮悬停等状态。"""
    try:
        a = tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))
        b = tuple(int(other[i : i + 2], 16) for i in (1, 3, 5))
        mixed = tuple(int(a[i] * (1 - ratio) + b[i] * ratio) for i in range(3))
        return "#%02x%02x%02x" % mixed
    except Exception:
        return color


class AccentButton(tk.Button):
    """扁平主/危险按钮；兼容 ttk.Button 的 state([...]) 调用。"""

    def __init__(
        self,
        master: tk.Misc,
        *,
        text: str,
        command,
        danger: bool = False,
        **kwargs,
    ):
        base = UI_DANGER if danger else UI_PRIMARY
        hover = UI_DANGER_HOVER if danger else UI_PRIMARY_HOVER
        self._base_bg = base
        self._hover_bg = hover
        super().__init__(
            master,
            text=text,
            command=command,
            bg=base,
            fg="#ffffff",
            activebackground=hover,
            activeforeground="#ffffff",
            disabledforeground="#e5e7eb",
            relief="flat",
            bd=0,
            padx=14,
            pady=5,
            cursor="hand2",
            font=("Microsoft YaHei UI", 9, "bold"),
            highlightthickness=0,
            **kwargs,
        )
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")

    def _on_enter(self, _event=None) -> None:
        if str(self.cget("state")) != "disabled":
            self.configure(bg=self._hover_bg)

    def _on_leave(self, _event=None) -> None:
        if str(self.cget("state")) != "disabled":
            self.configure(bg=self._base_bg)

    def state(self, states) -> None:
        disabled = any("disabled" in str(s) and not str(s).startswith("!") for s in states)
        self.configure(state="disabled" if disabled else "normal")
        if disabled:
            self.configure(bg="#cbd5e1")
        else:
            self.configure(bg=self._base_bg)

# 窗口布局：窗口数 -> (列, 行)
LAYOUTS = {2: (2, 1), 4: (2, 2), 6: (3, 2), 8: (3, 3), 9: (3, 3)}
COUNT_OPTIONS = ("2", "4", "6", "8", "9")
DEFAULT_COUNT = 4
EDGE_MODE_SHARED = "shared"
EDGE_MODE_PROFILES = "profiles"
EDGE_MODE_NORMAL = "normal"
EDGE_MODE_LABELS = {
    EDGE_MODE_SHARED: "共用模式（推荐）",
    EDGE_MODE_PROFILES: "独立配置",
    EDGE_MODE_NORMAL: "普通窗口（无调试端口）",
}
EDGE_MODE_BY_LABEL = {v: k for k, v in EDGE_MODE_LABELS.items()}
TRIGGER_MODE_LABELS = {
    "time": "模式1：定时点击（提前填好）",
    "fill": "模式2：一键填写（到点进入并填表）",
}
TRIGGER_MODE_BY_LABEL = {v: k for k, v in TRIGGER_MODE_LABELS.items()}

# Windows API
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


# 显式声明参数类型，避免 64 位下窗口句柄被截断
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.MoveWindow.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL]
user32.MoveWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
user32.keybd_event.restype = None

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.GetLastError.restype = wintypes.DWORD
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.restype = ctypes.c_void_p

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.CloseClipboard.restype = wintypes.BOOL

SW_SHOW = 5
SW_RESTORE = 9
WM_CLOSE = 0x0010
VK_F5 = 0x74
KEYEVENTF_KEYUP = 0x0002
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
CREATE_NO_WINDOW = 0x08000000

# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------

LOG = logging.getLogger("yuyue")
LOG.setLevel(logging.INFO)
LOG.propagate = False


def _setup_logging() -> None:
    try:
        if not LOG.handlers:
            fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
            fmt.converter = lambda ts: time.gmtime(ts + 8 * 3600)  # 日志统一使用北京时间
            fh = logging.handlers.RotatingFileHandler(
                LOG_FILE, maxBytes=1024 * 1024, backupCount=3, encoding="utf-8"
            )
            fh.setFormatter(fmt)
            LOG.addHandler(fh)
    except Exception:
        # 日志失败不应阻止程序运行
        pass


_setup_logging()


# ---------------------------------------------------------------------------
# Windows 窗口工具
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    title: str
    class_name: str
    visible: bool
    rect: tuple[int, int, int, int]


def get_window_title(hwnd: int) -> str:
    try:
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 2)
        user32.GetWindowTextW(hwnd, buf, length + 2)
        return buf.value
    except Exception:
        return ""


def get_window_class(hwnd: int) -> str:
    try:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


def get_window_pid(hwnd: int) -> int:
    try:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    try:
        r = RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return (r.left, r.top, r.right - r.left, r.bottom - r.top)
    except Exception:
        pass
    return (0, 0, 0, 0)


def get_process_name(pid: int) -> str:
    if not pid:
        return ""
    name = ""
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if handle:
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                name = Path(buf.value).name.lower()
        finally:
            kernel32.CloseHandle(handle)
    return name


def enumerate_top_windows(visible_only: bool = True) -> list[WindowInfo]:
    result: list[WindowInfo] = []

    @WNDENUMPROC
    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            if visible_only and not user32.IsWindowVisible(hwnd):
                return True
            title = get_window_title(hwnd)
            if not title:
                return True
            pid = get_window_pid(hwnd)
            result.append(
                WindowInfo(
                    hwnd=int(hwnd),
                    pid=pid,
                    title=title,
                    class_name=get_window_class(hwnd),
                    visible=bool(user32.IsWindowVisible(hwnd)),
                    rect=get_window_rect(hwnd),
                )
            )
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(_cb, 0)
    except Exception:
        LOG.exception("枚举窗口失败")
    return result


def is_edge_window(win: WindowInfo) -> bool:
    if win.class_name != "Chrome_WidgetWin_1":
        return False
    title = win.title.replace("\u200b", "")
    if "Microsoft Edge" not in title:
        return False
    return get_process_name(win.pid) == "msedge.exe"


def list_edge_windows() -> list[WindowInfo]:
    wins = []
    for win in enumerate_top_windows():
        if is_edge_window(win):
            wins.append(win)
    return wins


def focus_window(hwnd: int) -> bool:
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOW)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        LOG.exception("切换窗口失败")
        return False


def post_close(hwnd: int) -> bool:
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    try:
        return bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))
    except Exception:
        LOG.exception("发送关闭消息失败")
        return False


def send_f5(hwnd: int) -> None:
    if not focus_window(hwnd):
        return
    time.sleep(0.15)
    try:
        user32.keybd_event(VK_F5, 0, 0, 0)
        user32.keybd_event(VK_F5, 0, KEYEVENTF_KEYUP, 0)
    except Exception:
        LOG.exception("发送刷新按键失败")


def get_work_area(hwnd: int = 0) -> tuple[int, int, int, int]:
    """返回窗口所在显示器的工作区（已扣除任务栏），物理像素。"""
    try:
        if hwnd:
            monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        else:
            monitor = user32.MonitorFromPoint(wintypes.POINT(0, 0), 2)
        if monitor:
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(monitor, ctypes.byref(mi)):
                r = mi.rcWork
                return (r.left, r.top, r.right - r.left, r.bottom - r.top)
    except Exception:
        LOG.exception("读取显示器工作区失败")
    # 退路：主显示器
    return (0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1) - 48)


# ---------------------------------------------------------------------------
# Edge 启动
# ---------------------------------------------------------------------------


def find_edge() -> str:
    """按注册表、常见安装位置、PATH 的顺序查找 msedge.exe。"""
    candidates: list[str] = []
    reg_paths = [
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"),
    ]
    for hive, subkey in reg_paths:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, "")
                if value:
                    candidates.append(str(value).strip('"'))
        except OSError:
            pass

    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(env, "")
        if root:
            candidates.append(str(Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))

    which = shutil.which("msedge.exe")
    if which:
        candidates.append(which)

    seen = set()
    for c in candidates:
        try:
            p = Path(c)
            if str(p).lower() in seen:
                continue
            seen.add(str(p).lower())
            if p.is_file():
                return str(p)
        except Exception:
            continue
    return ""


SECURITY_PROCESS_LABELS = {
    "hipsdaemon": "火绒",
    "hipsmain": "火绒",
    "hrsword": "火绒",
    "360tray": "360安全卫士",
    "360safe": "360安全卫士",
    "zhudongfangyu": "360主动防御",
    "qqpctray": "腾讯电脑管家",
    "qqpcrtp": "腾讯电脑管家",
    "kxetray": "金山毒霸",
}
SECURITY_SERVICES = {
    "HipsDaemon": "火绒",
    "HipsMain": "火绒",
    "HRWSCCtrl": "火绒",
    "360rp": "360安全卫士",
    "360sd": "360安全卫士",
    "QQPCRTP": "腾讯电脑管家",
}
SECURITY_DATA_DIRS = {
    "火绒": Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Huorong",
}


def _process_names_snapshot() -> list[str]:
    """用 Toolhelp 枚举进程名，避免 tasklist 在受限环境下被拒绝。"""
    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    names: list[str] = []
    try:
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Process32FirstW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
        ]
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
        ]
        kernel32.Process32NextW.restype = wintypes.BOOL
        snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if snapshot in (None, wintypes.HANDLE(-1).value):
            return names
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
                while True:
                    names.append(str(entry.szExeFile).lower())
                    if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                        break
        finally:
            kernel32.CloseHandle(snapshot)
    except Exception:
        return names
    return names


def detect_security_software() -> list[str]:
    """检测已知会拦截浏览器调试端口的安全软件（只检测，不修改）。"""
    found: list[str] = []
    for raw in _process_names_snapshot():
        name = raw[:-4] if raw.endswith(".exe") else raw
        label = SECURITY_PROCESS_LABELS.get(name)
        if label and label not in found:
            found.append(label)
    for service, label in SECURITY_SERVICES.items():
        if label in found:
            continue
        try:
            result = subprocess.run(
                ["sc", "query", service],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
                timeout=3,
            )
            text = (result.stdout or b"").decode("mbcs", errors="ignore")
            if "RUNNING" in text.upper():
                found.append(label)
        except Exception:
            pass
    for label, path in SECURITY_DATA_DIRS.items():
        if label not in found and path.exists():
            found.append(label)
    return found


def recent_edge_crash_code() -> str:
    """从 Windows 应用程序事件里读取最近一次 msedge.exe 的异常代码。"""
    try:
        result = subprocess.run(
            [
                "wevtutil",
                "qe",
                "Application",
                "/q:*[System[(EventID=1000)]]",
                "/c:30",
                "/rd:true",
                "/f:text",
            ],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
            timeout=12,
        )
        text = (result.stdout or b"").decode("mbcs", errors="ignore")
    except Exception:
        return ""
    for block in text.split("Event["):
        if "msedge.exe" not in block:
            continue
        match = re.search(
            r"(?:异常代码|Exception code)\s*[:：]\s*(0x[0-9a-fA-F]+)",
            block,
        )
        if match:
            return match.group(1)
    return ""


def format_edge_failure(
    title: str,
    exit_code: Optional[int] = None,
    security: Optional[list[str]] = None,
    crash_code: str = "",
) -> str:
    lines = [title]
    if exit_code is not None:
        lines.append(f"Edge 进程退出码：{exit_code}（0x{exit_code & 0xFFFFFFFF:08X}）")
    if crash_code:
        lines.append(f"Windows 记录的 Edge 异常代码：{crash_code}")
    if security:
        lines.append(f"检测到安全软件：{'、'.join(security)}")
    lines.append("")
    lines.append("常见原因：火绒/360 等安全软件拦截了 Edge 的浏览器调试端口。")
    lines.append("处理：在安全软件信任区放行 msedge.exe 和本程序，")
    lines.append("或临时退出安全软件后重试；程序不会自动关闭安全软件。")
    lines.append("也可点“工具 → Edge 调试诊断…”查看详细结果。")
    return "\n".join(lines)


def run_edge_debug_diagnosis(edge: str, timeout: float = 15.0) -> dict:
    """用临时配置启动一次带调试端口的 Edge，检查进程/端口/HTTP 是否正常。"""
    report: dict[str, Any] = {
        "edge": edge,
        "security": detect_security_software(),
        "crash_code": "",
        "port": 0,
        "port_file": False,
        "http": "",
        "exit_code": None,
        "ok": False,
        "error": "",
    }
    temp_dir = Path(tempfile.mkdtemp(prefix="yuyue_edge_diag_"))
    proc: Optional[subprocess.Popen] = None
    try:
        if not edge or not Path(edge).is_file():
            report["error"] = "未找到 msedge.exe"
            return report
        args = [
            edge,
            f"--user-data-dir={temp_dir}",
            "--profile-directory=Default",
            "--remote-debugging-port=0",
            "--no-first-run",
            "--no-default-browser-check",
            "--hide-crash-restore-bubble",
            "--disable-background-mode",
            "--no-sandbox",
            "--disable-gpu",
            "--new-window",
            "about:blank",
        ]
        proc = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        deadline = time.time() + max(5.0, timeout)
        port = 0
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                port = read_debug_port(temp_dir, timeout=1)
                if port:
                    break
            except Exception:
                pass
            time.sleep(0.25)
        report["port"] = int(port or 0)
        report["port_file"] = (temp_dir / "DevToolsActivePort").exists()
        if port:
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{int(port)}/json/version", timeout=4
                ) as response:
                    body = response.read(400).decode("utf-8", errors="replace")
                report["http"] = f"HTTP {response.status}: {body[:200]}"
                report["ok"] = True
            except Exception as exc:
                report["http"] = f"端口已监听，但 HTTP 失败：{exc}"
        else:
            report["http"] = "没有读到 DevToolsActivePort"
        report["exit_code"] = proc.poll()
        report["crash_code"] = recent_edge_crash_code()
        if not report["ok"] and not report["error"]:
            report["error"] = format_edge_failure(
                "Edge 调试端口不可用",
                report["exit_code"],
                report["security"],
                report["crash_code"],
            )
        return report
    finally:
        if proc is not None and proc.poll() is None:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    creationflags=CREATE_NO_WINDOW,
                    timeout=10,
                )
            except Exception:
                pass
        time.sleep(0.5)
        shutil.rmtree(temp_dir, ignore_errors=True)


def format_edge_diagnosis(report: dict) -> str:
    lines = [
        "Edge 调试诊断",
        "=" * 40,
        f"Edge：{report.get('edge') or '未找到'}",
        f"DevToolsActivePort：{'有' if report.get('port_file') else '没有'}",
        f"端口：{report.get('port') or '无'}",
        f"HTTP：{report.get('http') or '未检查'}",
        f"Edge 进程退出码：{report.get('exit_code') if report.get('exit_code') is not None else '运行中/未知'}",
        f"检测到安全软件：{'、'.join(report.get('security') or []) or '无'}",
        f"最近 Edge 异常代码：{report.get('crash_code') or '无'}",
        "",
        f"结论：{'调试端口正常' if report.get('ok') else '调试端口不可用'}",
    ]
    if not report.get("ok") and report.get("error"):
        lines.extend(["", str(report["error"])])
    return "\n".join(lines)


def page_host_equivalent(expected: str, actual: str) -> bool:
    e = (expected or "").lower().removeprefix("www.")
    a = (actual or "").lower().removeprefix("www.")
    return bool(e) and (a == e or a.endswith("." + e))


def _display_for_person(person: dict, people: list[dict]) -> str:
    """窗口标题栏里显示的预约人名称；重名时附加手机号后四位。"""
    name = str(person.get("name", "")).strip() or "未命名"
    name = re.sub(r"[\r\n\t]", " ", name)
    name = name[:20]
    same = [p for p in people if str(p.get("name", "")).strip() == str(person.get("name", "")).strip()]
    if len(same) > 1:
        phone = re.sub(r"\D", "", str(person.get("phone", "")))
        suffix = phone[-4:] if len(phone) >= 4 else person.get("id", "")[:4]
        name = f"{name}·{suffix}"
    return name


def profile_dir_for_person(person: dict) -> Path:
    pid = str(person.get("id") or uuid.uuid4().hex)
    return PROFILE_ROOT / f"人员_{pid[:12]}"


def _read_local_state(path: Path) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def ensure_profile_name(profile_dir: Path, display_name: str) -> None:
    """预置 Edge 配置的显示名称，使窗口标题最终显示为“页面 - 姓名 - Microsoft Edge”。

    只在启动前调用；仅在名称变化时写入，避免频繁改动 Edge 配置。
    """
    profile_dir.mkdir(parents=True, exist_ok=True)
    local_state = profile_dir / "Local State"
    data = _read_local_state(local_state) if local_state.exists() else {}
    profile = data.setdefault("profile", {})
    if not isinstance(profile, dict):
        profile = {}
        data["profile"] = profile
    info_cache = profile.setdefault("info_cache", {})
    if not isinstance(info_cache, dict):
        info_cache = {}
        profile["info_cache"] = info_cache
    default = info_cache.setdefault("Default", {})
    if not isinstance(default, dict):
        default = {}
        info_cache["Default"] = default
    if default.get("name") == display_name and default.get("is_using_default_name") is False:
        return
    default["name"] = display_name
    default["is_using_default_name"] = False
    default.setdefault("avatar_icon", "chrome://theme/IDR_PROFILE_AVATAR_0")
    try:
        atomic_write_json(local_state, data)
    except Exception:
        # 配置被 Edge 占用时不阻止启动，窗口标题可能暂时显示默认配置名
        LOG.warning("写入 Edge 配置名称失败：%s", local_state, exc_info=True)


def build_normal_edge_args(
    edge: str,
    url: str,
    user_data_dir: Path,
    compat_disable_gpu: bool = False,
) -> list[str]:
    """普通窗口模式：使用共享登录副本，但不开任何调试端口。"""
    args = [
        edge,
        f"--user-data-dir={user_data_dir}",
        "--profile-directory=Default",
        "--no-first-run",
        "--no-default-browser-check",
        "--hide-crash-restore-bubble",
        "--disable-background-mode",
        "--no-sandbox",
        "--disable-gpu",
    ]
    args.extend(["--new-window", url])
    return args


def build_profile_edge_args(
    edge: str,
    profile: Path,
    url: str,
    rect: tuple[int, int, int, int],
    compat_disable_gpu: bool = False,
) -> list[str]:
    x, y, w, h = rect
    args = [
        edge,
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--hide-crash-restore-bubble",
        "--disable-background-mode",
        "--disable-features=msEdgeStartupBoost",
        "--remote-debugging-port=0",
        f"--window-size={max(400, int(w))},{max(240, int(h))}",
        f"--window-position={int(x)},{int(y)}",
    ]
    if compat_disable_gpu:
        args.extend(["--no-sandbox", "--disable-gpu"])
    args.extend(["--new-window", url])
    return args


def build_shared_edge_args(
    edge: str,
    url: str,
    rect: tuple[int, int, int, int],
    user_data_dir: Path,
    profile_directory: str = "Default",
    compat_disable_gpu: bool = False,
) -> list[str]:
    """用专用共享配置启动 Edge。

    Edge 136+ 不再允许对默认 User Data 开启远程调试，必须显式指定
    一个非默认的 --user-data-dir。这里使用默认配置的副本，保留登录状态。
    """
    x, y, w, h = rect
    args = [
        edge,
        f"--user-data-dir={user_data_dir}",
        f"--profile-directory={profile_directory or 'Default'}",
        "--remote-debugging-port=0",
        "--no-first-run",
        "--no-default-browser-check",
        "--hide-crash-restore-bubble",
        "--disable-background-mode",
        "--disable-features=msEdgeStartupBoost",
        f"--window-size={max(400, int(w))},{max(240, int(h))}",
        f"--window-position={int(x)},{int(y)}",
    ]
    if compat_disable_gpu:
        args.extend(["--no-sandbox", "--disable-gpu"])
    args.extend(["--new-window", url])
    return args


def process_descendants(root_pid: int) -> set[int]:
    """用 Toolhelp 快照取进程树，兼容 Edge 由子进程创建窗口的情况。"""
    TH32CS_SNAPPROCESS = 0x00000002

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    result = {root_pid}
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.Process32NextW.restype = wintypes.BOOL
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wintypes.HANDLE(-1).value or not snap:
        return result
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return result
        parent_map: dict[int, int] = {}
        while True:
            parent_map[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
            if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
        changed = True
        while changed:
            changed = False
            for child, parent in parent_map.items():
                if child not in result and parent in result:
                    result.add(child)
                    changed = True
    finally:
        kernel32.CloseHandle(snap)
    return result


kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.Process32FirstW.restype = wintypes.BOOL
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.Process32NextW.restype = wintypes.BOOL


def wait_for_edge_window(
    proc: subprocess.Popen,
    marker: str,
    before_hwnds: set[int],
    timeout: float = 25.0,
) -> Optional[WindowInfo]:
    """等待本次启动产生的 Edge 主窗口。

    判定优先级：
      1. 新出现的、标题包含预约人标记的 Edge 主窗口（最可靠）；
      2. 本次启动进程或其子进程拥有的新 Edge 主窗口。
    """
    deadline = time.time() + timeout
    best_hidden: Optional[WindowInfo] = None
    descendants: set[int] = {proc.pid}
    last_tree = 0.0
    while time.time() < deadline:
        now = time.time()
        if now - last_tree > 2.0:
            descendants = process_descendants(proc.pid)
            last_tree = now
        wins = list_edge_windows()
        for win in wins:
            if win.hwnd in before_hwnds:
                continue
            if marker and marker in win.title and win.visible:
                return win
        for win in wins:
            if win.hwnd in before_hwnds or not win.visible:
                continue
            if win.pid in descendants:
                return win
        for win in wins:
            if win.hwnd not in before_hwnds and marker and marker in win.title:
                if best_hidden is None:
                    best_hidden = win
        time.sleep(0.25)

    if best_hidden is not None:
        try:
            user32.ShowWindow(best_hidden.hwnd, SW_SHOW)
            time.sleep(0.3)
            if user32.IsWindowVisible(best_hidden.hwnd):
                return best_hidden
        except Exception:
            pass
    return None


# ---------------------------------------------------------------------------
# 数据存储
# ---------------------------------------------------------------------------


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        LOG.exception("读取数据文件失败：%s", path)
        try:
            bad = path.with_name(path.name + f".损坏-{datetime.now():%Y%m%d-%H%M%S}")
            shutil.copy2(path, bad)
        except Exception:
            pass
        return default


def normalize_url(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", s) or s.lower().startswith(("about:", "edge:")):
        return s
    return "https://" + s


def valid_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme in ("http", "https"):
            return bool(parsed.netloc) and (" " not in parsed.netloc)
        if parsed.scheme in ("about", "file"):
            return True
    except Exception:
        return False
    return False


def mask_phone(phone: str) -> str:
    p = (phone or "").strip()
    if not p:
        return ""
    if len(p) <= 4:
        return "*" * len(p)
    if len(p) <= 8:
        return p[:2] + "*" * (len(p) - 4) + p[-2:]
    return p[:3] + "*" * (len(p) - 7) + p[-4:]


def mask_id(id_number: str) -> str:
    s = (id_number or "").strip()
    if not s:
        return ""
    if len(s) <= 6:
        return "*" * len(s)
    if len(s) <= 10:
        return s[:2] + "*" * (len(s) - 4) + s[-2:]
    return s[:6] + "*" * (len(s) - 10) + s[-4:]


def mask_note(note: str, limit: int = 16) -> str:
    s = (note or "").strip().replace("\n", " ")
    if not s:
        return ""
    return s if len(s) <= limit else s[: limit - 1] + "…"


def copy_to_clipboard_win32(text: str) -> bool:
    """使用 Win32 剪贴板，程序退出后内容仍然保留。"""
    if not text:
        return False
    h_global = None
    try:
        if not user32.OpenClipboard(None):
            raise OSError("OpenClipboard failed")
        try:
            user32.EmptyClipboard()
            size = (len(text) + 1) * 2
            h_global = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
            if not h_global:
                raise OSError("GlobalAlloc failed")
            ptr = kernel32.GlobalLock(h_global)
            if not ptr:
                raise OSError("GlobalLock failed")
            try:
                ctypes.memmove(ptr, ctypes.create_unicode_buffer(text), size)
            finally:
                kernel32.GlobalUnlock(h_global)
            if not user32.SetClipboardData(CF_UNICODETEXT, h_global):
                raise OSError("SetClipboardData failed")
            h_global = None  # 所有权交给系统
            return True
        finally:
            user32.CloseClipboard()
    except Exception:
        LOG.exception("写入剪贴板失败")
    finally:
        if h_global:
            try:
                kernel32.GlobalFree(h_global)
            except Exception:
                pass
    return False


def clean_page_title(title: str, display_name: str = "") -> str:
    t = (title or "").replace("\u200b", "").strip()
    for suffix in (" - Microsoft Edge", " - Microsoft Edge"):
        if t.endswith(suffix):
            t = t[: -len(suffix)].rstrip()
            break
    if display_name:
        suffix = f" - {display_name}"
        if t.endswith(suffix):
            t = t[: -len(suffix)].rstrip()
    return t or "（无标题）"


def tile_rects(count: int, area: tuple[int, int, int, int], gap: int = 6) -> tuple[list[tuple[int, int, int, int]], int, int]:
    x0, y0, total_w, total_h = area
    cols, _rows = LAYOUTS.get(count, (3, 3))
    cols = max(1, cols)
    if count == 9:
        # 9 个窗口固定 3×3；窄屏宁可提示拥挤，也不要排成 2 列 5 行导致超高
        cols = 3
    else:
        # Edge 窗口有最小宽度（约 515px）。屏幕较窄时自动减少列数，
        # 宁可排成 2 列多行，也避免窗口互相覆盖。
        while cols > 1 and (total_w - gap * (cols - 1)) // cols < 520:
            cols -= 1
    rows = max(1, (count + cols - 1) // cols)
    cell_w = max(320, (total_w - gap * (cols - 1)) // cols)
    cell_h = max(200, (total_h - gap * (rows - 1)) // rows)
    rects: list[tuple[int, int, int, int]] = []
    for i in range(count):
        r, c = divmod(i, cols)
        x = x0 + c * (cell_w + gap)
        y = y0 + r * (cell_h + gap)
        w = cell_w
        h = cell_h
        # 最后一列/行贴合可用区域，避免右侧或底部留下大空隙
        if c == cols - 1:
            w = max(320, total_w - (x - x0))
        if r == rows - 1:
            h = max(200, total_h - (y - y0))
        rects.append((x, y, w, h))
    return rects, cols, rows


# ---------------------------------------------------------------------------
# 预约人员编辑对话框
# ---------------------------------------------------------------------------


class PersonDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, title: str, person: Optional[dict] = None):
        super().__init__(parent)
        self.result: Optional[dict] = None
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.configure(padx=18, pady=14)

        person = person or {}
        self.var_name = tk.StringVar(value=str(person.get("name", "")))
        self.var_phone = tk.StringVar(value=str(person.get("phone", "")))
        self.var_id = tk.StringVar(value=str(person.get("id_number", "")))
        self.var_note = tk.StringVar(value=str(person.get("note", "")))

        ttk.Label(self, text="姓名", style="Field.TLabel").grid(row=0, column=0, sticky="w", pady=6)
        e_name = ttk.Entry(self, textvariable=self.var_name, width=34)
        e_name.grid(row=0, column=1, sticky="ew", pady=6, padx=(10, 0))
        ttk.Label(self, text="必填", style="Hint.TLabel").grid(row=0, column=2, sticky="w", padx=(8, 0))

        ttk.Label(self, text="手机号", style="Field.TLabel").grid(row=1, column=0, sticky="w", pady=6)
        ttk.Entry(self, textvariable=self.var_phone, width=34).grid(
            row=1, column=1, sticky="ew", pady=6, padx=(10, 0)
        )
        ttk.Label(self, text="选填", style="Hint.TLabel").grid(row=1, column=2, sticky="w", padx=(8, 0))

        ttk.Label(self, text="证件号码", style="Field.TLabel").grid(row=2, column=0, sticky="w", pady=6)
        ttk.Entry(self, textvariable=self.var_id, width=34).grid(
            row=2, column=1, sticky="ew", pady=6, padx=(10, 0)
        )
        ttk.Label(self, text="选填", style="Hint.TLabel").grid(row=2, column=2, sticky="w", padx=(8, 0))

        ttk.Label(self, text="备注", style="Field.TLabel").grid(row=3, column=0, sticky="w", pady=6)
        ttk.Entry(self, textvariable=self.var_note, width=34).grid(
            row=3, column=1, sticky="ew", pady=6, padx=(10, 0)
        )
        ttk.Label(self, text="如：网点/时段", style="Hint.TLabel").grid(row=3, column=2, sticky="w", padx=(8, 0))

        ttk.Label(
            self,
            text="提示：证件号码仅保存在本机 data 文件夹中，请勿把整个文件夹发给他人。",
            style="Hint.TLabel",
            wraplength=420,
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 4))

        btns = ttk.Frame(self)
        btns.grid(row=5, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="取消", command=self._cancel).pack(side="right", padx=(8, 0))
        ttk.Button(btns, text="保存", command=self._ok).pack(side="right")

        self.columnconfigure(1, weight=1)
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        e_name.focus_set()
        self.update_idletasks()
        self._center(parent)

    def _center(self, parent: tk.Misc) -> None:
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            self.geometry(f"+{px + max(0, (pw - w) // 2)}+{py + max(0, (ph - h) // 3)}")
        except Exception:
            pass

    def _ok(self) -> None:
        name = self.var_name.get().strip()
        if not name:
            messagebox.showwarning("缺少姓名", "请填写预约人姓名。", parent=self)
            return
        if len(name) > 30:
            messagebox.showwarning("姓名过长", "姓名请不要超过 30 个字符。", parent=self)
            return
        phone = re.sub(r"\s+", "", self.var_phone.get().strip())
        if phone and not re.fullmatch(r"[0-9+\-()]{5,25}", phone):
            messagebox.showwarning(
                "手机号格式", "手机号只能包含数字、空格、+、-、括号，长度 5～25 位。", parent=self
            )
            return
        id_number = self.var_id.get().strip()
        if len(id_number) > 40:
            messagebox.showwarning("证件号码过长", "证件号码请不要超过 40 个字符。", parent=self)
            return
        note = self.var_note.get().strip()
        if len(note) > 100:
            messagebox.showwarning("备注过长", "备注请不要超过 100 个字符。", parent=self)
            return

        base = dict(self._original) if hasattr(self, "_original") else {}
        base.update(
            {
                "name": name,
                "phone": phone,
                "id_number": id_number,
                "note": note,
            }
        )
        self.result = base
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()


# ---------------------------------------------------------------------------
# 分配窗口对话框
# ---------------------------------------------------------------------------


class AssignDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, person: dict, slots: list["WindowSlot"], people: dict[str, dict]):
        super().__init__(parent)
        self.result: Optional[int] = None
        self.title("分配窗口")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.configure(padx=16, pady=14)
        self.people = people

        ttk.Label(
            self,
            text=f"把“{person.get('name', '')}”分配到哪个窗口？",
            style="DialogTitle.TLabel",
        ).pack(anchor="w", pady=(0, 8))

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            frame,
            columns=("slot", "person", "state"),
            show="headings",
            height=min(8, max(4, len(slots))),
            selectmode="browse",
        )
        self.tree.heading("slot", text="窗口")
        self.tree.heading("person", text="当前预约人")
        self.tree.heading("state", text="状态")
        self.tree.column("slot", width=90, anchor="center", stretch=False)
        self.tree.column("person", width=180, anchor="w")
        self.tree.column("state", width=100, anchor="center", stretch=False)
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        sb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.tag_configure("busy", foreground=COLOR_MUTED)
        self.tree.tag_configure("current", foreground=COLOR_ACCENT)

        current_slot = None
        for slot in slots:
            occupant = people.get(slot.person_id) if slot.person_id else None
            occ_name = occupant.get("name", "") if occupant else "（未分配）"
            if slot.person_id == person.get("id"):
                state = "当前窗口"
                tag = ("current",)
                current_slot = slot.index
            elif slot.person_id:
                state = "已被占用"
                tag = ("busy",)
            elif slot.state in (STATE_RUNNING, STATE_STARTING, STATE_CLOSING):
                state = "运行中，先关闭"
                tag = ("busy",)
            else:
                state = "可分配"
                tag = ()
            self.tree.insert(
                "",
                "end",
                iid=f"slot_{slot.index}",
                values=(f"窗口 {slot.index + 1}", occ_name, state),
                tags=tag,
            )
        if current_slot is not None:
            iid = f"slot_{current_slot}"
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.see(iid)

        ttk.Label(
            self,
            text="灰色行表示需要先清除原分配，或该窗口正在运行。",
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(8, 0))

        btns = ttk.Frame(self)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="取消", command=self._cancel).pack(side="right", padx=(8, 0))
        ttk.Button(btns, text="确定分配", command=self._ok).pack(side="right")

        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.tree.bind("<Double-1>", lambda _e: self._ok())
        self.update_idletasks()
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            self.geometry(f"+{px + max(0, (pw - w) // 2)}+{py + max(0, (ph - h) // 3)}")
        except Exception:
            pass

    def _ok(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("请选择窗口", "请先选择一个窗口。", parent=self)
            return
        iid = sel[0]
        values = self.tree.item(iid, "values")
        state = str(values[2]) if len(values) >= 3 else ""
        if state in ("已被占用", "运行中，先关闭"):
            messagebox.showwarning("不能分配", f"该窗口{state}，请先处理。", parent=self)
            return
        self.result = int(iid.split("_")[1])
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()


# ---------------------------------------------------------------------------
# 页面截图取点对话框
# ---------------------------------------------------------------------------


class PointPickerDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, png: bytes, css_w: int, css_h: int, window_label: str):
        super().__init__(parent)
        self.result: Optional[tuple[int, int]] = None
        self.retry = False
        self.css_w = max(1, int(css_w))
        self.css_h = max(1, int(css_h))
        self.point: Optional[tuple[int, int]] = None
        self.title(f"从截图取点 - {window_label}")
        self.transient(parent)
        self.grab_set()
        self.configure(padx=12, pady=10)

        self.photo = tk.PhotoImage(data=base64.b64encode(png).decode("ascii"))
        factor = 1
        while self.photo.width() // factor > 900 or self.photo.height() // factor > 560:
            factor += 1
        if factor > 1:
            self.photo = self.photo.subsample(factor, factor)
        self.factor = factor

        ttk.Label(
            self,
            text=(
                f"在截图上点击要点击的位置（{self.css_w}×{self.css_h} CSS 像素）。"
                "建议先确认页面已经填好、滚动到目标按钮可见。"
            ),
            style="Hint.TLabel",
            wraplength=900,
        ).pack(anchor="w", pady=(0, 6))

        canvas_frame = ttk.Frame(self)
        canvas_frame.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(
            canvas_frame,
            width=self.photo.width(),
            height=self.photo.height(),
            cursor="crosshair",
            highlightthickness=1,
            highlightbackground="#cbd5e1",
        )
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.canvas.bind("<Button-1>", self._on_click)

        self.point_var = tk.StringVar(value="尚未选择位置")
        ttk.Label(self, textvariable=self.point_var, style="Field.TLabel").pack(anchor="w", pady=(8, 2))

        btns = ttk.Frame(self)
        btns.pack(fill="x", pady=(6, 0))
        ttk.Button(btns, text="取消", command=self._cancel).pack(side="right", padx=(8, 0))
        self.btn_use = ttk.Button(btns, text="使用此位置", command=self._ok, state="disabled")
        self.btn_use.pack(side="right")
        ttk.Button(btns, text="重新截图", command=self._retry).pack(side="right", padx=(0, 8))

        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.update_idletasks()
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            self.geometry(f"+{px + max(0, (pw - w) // 2)}+{py + max(0, (ph - h) // 3)}")
        except Exception:
            pass

    def _on_click(self, event: tk.Event) -> None:
        img_w = max(1, self.photo.width())
        img_h = max(1, self.photo.height())
        css_x = int(round(event.x * self.css_w / img_w))
        css_y = int(round(event.y * self.css_h / img_h))
        css_x = max(0, min(self.css_w - 1, css_x))
        css_y = max(0, min(self.css_h - 1, css_y))
        self.point = (css_x, css_y)
        self.canvas.delete("mark")
        self.canvas.create_line(event.x - 14, event.y, event.x + 14, event.y, fill="#e11d48", width=2, tags="mark")
        self.canvas.create_line(event.x, event.y - 14, event.x, event.y + 14, fill="#e11d48", width=2, tags="mark")
        self.point_var.set(f"页面坐标：X={css_x}  Y={css_y}")
        self.btn_use.state(["!disabled"])

    def _ok(self) -> None:
        if self.point:
            self.result = self.point
            self.destroy()

    def _retry(self) -> None:
        self.result = None
        self.retry = True
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()


# ---------------------------------------------------------------------------
# 主界面
# ---------------------------------------------------------------------------


@dataclass
class WindowSlot:
    index: int
    person_id: Optional[str] = None
    hwnd: int = 0
    pid: int = 0
    state: str = STATE_CLOSED
    title: str = ""
    cdp: Optional[CdpPage] = None
    cdp_port: int = 0
    cdp_ready: bool = False
    cdp_error: str = ""
    target_id: str = ""
    window_id: int = 0
    shared: bool = False
    normal: bool = False
    page_url: str = ""
    viewport: tuple[int, int] = (0, 0)
    scroll: tuple[float, float] = (0.0, 0.0)
    click_state: str = ""


class App:
    def __init__(self, root: tk.Tk, smoke: bool = False):
        self.root = root
        self.smoke = smoke
        try:
            if ICON_FILE.exists():
                self.root.iconbitmap(default=str(ICON_FILE))
        except Exception:
            pass
        self._shutdown = False
        self._suppress_select = False
        self.busy = False
        self.armed = False
        self.armed_job: Optional[TimedClickJob] = None
        self.selected_slot: Optional[int] = None
        self.selected_person_id: Optional[str] = None
        self.detail_person: Optional[dict] = None
        self.detail_slot: Optional[WindowSlot] = None
        self.close_deadlines: dict[int, float] = {}
        self.event_queue: queue.Queue = queue.Queue()
        self.known_people_ids: set[str] = set()
        self._clock_after_id: Optional[str] = None
        self._cdp_monitor_stop = threading.Event()

        self.config = self._load_config()
        self.people = self._load_people()
        self.edge_mode = str(self.config.get("edge_mode", EDGE_MODE_SHARED) or EDGE_MODE_SHARED)
        if self.edge_mode not in (EDGE_MODE_SHARED, EDGE_MODE_PROFILES, EDGE_MODE_NORMAL):
            self.edge_mode = EDGE_MODE_SHARED
        self.edge_profile_directory = str(self.config.get("edge_profile_directory", "Default") or "Default")
        self.compat_disable_gpu = bool(self.config.get("compat_disable_gpu", False))
        self.window_count = int(self.config.get("window_count", DEFAULT_COUNT))
        if self.window_count not in LAYOUTS:
            self.window_count = DEFAULT_COUNT
        self.edge_path = ""
        saved_edge = str(self.config.get("edge_path", "") or "")
        if saved_edge and Path(saved_edge).is_file():
            self.edge_path = saved_edge
        else:
            self.edge_path = find_edge()
        if self.edge_path:
            self.config["edge_path"] = self.edge_path
        self.security_software = detect_security_software()

        self.slots = self._build_slots(self.window_count)
        self._sync_assignments()

        self._build_ui()
        self._setup_logging_bridge()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.report_callback_exception = self._handle_tk_exception

        self._refresh_people_tree()
        self._refresh_windows_tree()
        self._update_counts()
        self._update_action_buttons()
        self._render_detail()

        self.root.after(120, self._pump_events)
        self.root.after(600, self._timer_tick)
        self._start_beijing_clock()
        if not smoke:
            self.root.after(500, self._startup_reconnect)
            self.root.after(900, self._maybe_show_welcome)
            if not self.edge_path:
                self.root.after(1200, self._warn_no_edge_once)
            self._start_cdp_monitor()
        LOG.info("程序启动，版本 %s，数据目录：%s", APP_VERSION, DATA_DIR)

    # ------------------------------------------------------------------
    # 数据加载与保存
    # ------------------------------------------------------------------

    def _load_config(self) -> dict:
        data = load_json(CONFIG_FILE, {})
        if not isinstance(data, dict):
            data = {}
        old_version = 2
        try:
            old_version = int(data.get("version", 2) or 2)
        except Exception:
            old_version = 2
        default = {
            "version": 4,
            "url": "",
            "window_count": DEFAULT_COUNT,
            "edge_path": "",
            "edge_mode": EDGE_MODE_SHARED,
            "edge_profile_directory": "Default",
            "compat_disable_gpu": False,
            "assignments": [None] * DEFAULT_COUNT,
            "topmost": False,
            "close_on_exit": False,
            "show_sensitive": False,
            "welcome_seen": False,
            "main_pane_ratio": 0.0,
            "icbc_fill": {
                "province": "辽宁省",
                "city": "葫芦岛市",
                "county": "连山区",
                "branch": "中央路支行",
                "quantity": "10",
                "exchange_day": "first",
            },
            "click": {
                "x": None,
                "y": None,
                "viewport_w": None,
                "viewport_h": None,
                "target_desc": "",
                "target_sig": "",
                "target_time": "",
                "scroll_x": 0,
                "scroll_y": 0,
                "mode": "",
                "trigger_mode": "time",
            },
        }
        for k, v in default.items():
            data.setdefault(k, v)
        click = data.get("click")
        if not isinstance(click, dict):
            click = {}
            data["click"] = click
        for k, v in default["click"].items():
            click.setdefault(k, v)
        icbc = data.get("icbc_fill")
        if not isinstance(icbc, dict):
            icbc = {}
            data["icbc_fill"] = icbc
        for k, v in default["icbc_fill"].items():
            icbc.setdefault(k, v)
        if old_version < 4:
            data["version"] = 4
            LOG.info("配置从 v%s 升级到 v4（默认使用本机 Edge 登录状态）", old_version)
        return data

    def _save_config(self) -> None:
        try:
            self.config["window_count"] = self.window_count
            self.config["assignments"] = [s.person_id for s in self.slots]
            self.config["url"] = self.url_var.get().strip() if hasattr(self, "url_var") else self.config.get("url", "")
            self.config["edge_path"] = self.edge_path
            self.config["edge_mode"] = self.edge_mode
            self.config["edge_profile_directory"] = self.edge_profile_directory
            self.config["compat_disable_gpu"] = self.compat_disable_gpu
            self.config["version"] = 4
            if CONFIG_FILE.exists():
                shutil.copy2(CONFIG_FILE, CONFIG_FILE.with_name("设置.bak.json"))
            atomic_write_json(CONFIG_FILE, self.config)
        except Exception:
            LOG.exception("保存设置失败")

    def _load_people(self) -> list[dict]:
        data = load_json(PEOPLE_FILE, {})
        raw = data.get("people", []) if isinstance(data, dict) else data
        if not isinstance(raw, list):
            return []
        result: list[dict] = []
        seen_ids: set[str] = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            pid = str(item.get("id", "") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", pid):
                pid = uuid.uuid4().hex
            if not pid or pid in seen_ids:
                pid = uuid.uuid4().hex
            seen_ids.add(pid)
            result.append(
                {
                    "id": pid,
                    "name": name,
                    "phone": str(item.get("phone", "") or "").strip(),
                    "id_number": str(item.get("id_number", "") or "").strip(),
                    "note": str(item.get("note", "") or "").strip(),
                    "created_at": str(item.get("created_at", "") or ""),
                }
            )
        self.known_people_ids = seen_ids
        return result

    def _save_people(self) -> None:
        try:
            if PEOPLE_FILE.exists():
                shutil.copy2(PEOPLE_FILE, PEOPLE_FILE.with_name("预约人员.bak.json"))
            atomic_write_json(PEOPLE_FILE, {"version": 3, "people": self.people})
        except Exception:
            LOG.exception("保存预约人员失败")
            messagebox.showerror("保存失败", f"无法保存预约人员数据：\n{PEOPLE_FILE}\n\n请检查磁盘空间和权限。")

    def _build_slots(self, count: int) -> list[WindowSlot]:
        assignments = self.config.get("assignments", [])
        if not isinstance(assignments, list):
            assignments = []
        valid_ids = {p["id"] for p in self.people}
        slots: list[WindowSlot] = []
        for i in range(count):
            pid = assignments[i] if i < len(assignments) else None
            if pid not in valid_ids:
                pid = None
            slots.append(WindowSlot(index=i, person_id=pid))
        return slots

    def _sync_assignments(self) -> None:
        valid_ids = {p["id"] for p in self.people}
        seen: set[str] = set()
        for slot in self.slots:
            if slot.person_id not in valid_ids or slot.person_id in seen:
                slot.person_id = None
            if slot.person_id:
                seen.add(slot.person_id)
        self.config["assignments"] = [s.person_id for s in self.slots]

    def people_map(self) -> dict[str, dict]:
        return {p["id"]: p for p in self.people}

    def person_for_slot(self, idx: int) -> Optional[dict]:
        if 0 <= idx < len(self.slots) and self.slots[idx].person_id:
            return self.people_map().get(self.slots[idx].person_id)
        return None

    def slot_for_person(self, person_id: str) -> Optional[WindowSlot]:
        for slot in self.slots:
            if slot.person_id == person_id:
                return slot
        return None

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------

    def _setup_style(self) -> None:
        style = ttk.Style()
        try:
            if "vista" in style.theme_names():
                style.theme_use("vista")
        except Exception:
            pass
        base = ("Microsoft YaHei UI", 10)
        style.configure(".", font=base)
        style.configure("TFrame", background=UI_SURFACE)
        style.configure("TLabel", background=UI_SURFACE, foreground=UI_TEXT)
        style.configure("TCheckbutton", background=UI_SURFACE, foreground=UI_TEXT)
        style.configure("TRadiobutton", background=UI_SURFACE, foreground=UI_TEXT)
        style.configure("TButton", font=("Microsoft YaHei UI", 9), padding=(10, 5))
        style.configure("TEntry", padding=5)
        style.configure("TCombobox", padding=4)
        style.configure("TSeparator", background=UI_BORDER)
        style.configure("TLabelframe", background=UI_SURFACE, bordercolor=UI_BORDER)
        style.configure("TLabelframe.Label", font=("Microsoft YaHei UI", 9, "bold"), foreground="#374151")
        style.configure(
            "Card.TLabelframe",
            background=UI_SURFACE,
            bordercolor=UI_BORDER,
            relief="solid",
            borderwidth=1,
            padding=(12, 9),
        )
        style.configure(
            "Card.TLabelframe.Label",
            font=("Microsoft YaHei UI", 9, "bold"),
            foreground=UI_TEXT,
            background=UI_SURFACE,
        )
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 19, "bold"), foreground=UI_TEXT)
        style.configure("Sub.TLabel", font=("Microsoft YaHei UI", 9), foreground=UI_TEXT_MUTED)
        style.configure("Small.TLabel", font=("Microsoft YaHei UI", 8), foreground=UI_TEXT_MUTED)
        style.configure("Hint.TLabel", font=("Microsoft YaHei UI", 9), foreground=UI_TEXT_MUTED)
        style.configure("Field.TLabel", font=("Microsoft YaHei UI", 9, "bold"), foreground="#374151")
        style.configure("Section.TLabel", font=("Microsoft YaHei UI", 10, "bold"), foreground=UI_TEXT)
        style.configure("DialogTitle.TLabel", font=("Microsoft YaHei UI", 12, "bold"))
        style.configure("EdgeOk.TLabel", font=("Microsoft YaHei UI", 9, "bold"), foreground=COLOR_OK)
        style.configure("EdgeBad.TLabel", font=("Microsoft YaHei UI", 9, "bold"), foreground=COLOR_ERR)
        style.configure("EdgeWarn.TLabel", font=("Microsoft YaHei UI", 9, "bold"), foreground=COLOR_WARN)
        style.configure(
            "Treeview",
            rowheight=30,
            font=("Microsoft YaHei UI", 9),
            background=UI_SURFACE,
            fieldbackground=UI_SURFACE,
            foreground=UI_TEXT,
            borderwidth=0,
        )
        style.configure(
            "Treeview.Heading",
            font=("Microsoft YaHei UI", 9, "bold"),
            background=UI_SOFT,
            foreground=UI_TEXT,
            relief="flat",
            padding=(8, 6),
        )
        style.map(
            "Treeview",
            background=[("selected", UI_SELECT)],
            foreground=[("selected", UI_TEXT)],
        )
        style.map(
            "Treeview.Heading",
            background=[("active", UI_SOFT)],
        )
        style.configure("Status.TLabel", font=("Microsoft YaHei UI", 9), foreground="#4b5563")
        style.configure("DetailName.TLabel", font=("Microsoft YaHei UI", 13, "bold"), foreground=UI_TEXT)
        style.configure("DetailValue.TLabel", font=("Microsoft YaHei UI", 10), foreground=UI_TEXT)
        style.configure("Clock.TLabel", font=("Microsoft YaHei UI", 14, "bold"), foreground=COLOR_ACCENT)
        style.configure("TNotebook", background=UI_SURFACE, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(16, 7), font=("Microsoft YaHei UI", 9, "bold"))
        style.map(
            "TNotebook.Tab",
            background=[("selected", UI_SURFACE), ("!selected", UI_SOFT)],
            foreground=[("selected", UI_PRIMARY), ("!selected", UI_TEXT_MUTED)],
        )

    def _build_ui(self) -> None:
        self.root.title(f"{APP_NAME} v{APP_VERSION}")
        self._setup_style()
        try:
            if ICON_FILE.exists():
                self.root.iconbitmap(default=str(ICON_FILE))
        except Exception:
            pass
        self.root.option_add("*tearOff", False)
        self.root.configure(bg=UI_APP_BG)
        self.root.minsize(1180, 680)
        self._set_initial_geometry()

        # 左侧深色侧栏 + 右侧浅色工作区
        self.shell = tk.Frame(self.root, bg=UI_APP_BG)
        self.shell.pack(fill="both", expand=True)
        self._build_sidebar(self.shell)
        self.content = tk.Frame(self.shell, bg=UI_APP_BG)
        self.content.pack(side="left", fill="both", expand=True)

        # 顶部标题（浅色横幅 + 北京时间胶囊）
        header = tk.Frame(
            self.content,
            bg=UI_HEADER_BG,
            highlightbackground=UI_BORDER,
            highlightthickness=1,
            padx=18,
            pady=12,
        )
        header.pack(side="top", fill="x", padx=16, pady=(12, 8))
        left = tk.Frame(header, bg=UI_HEADER_BG)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(
            left,
            text=APP_NAME,
            bg=UI_HEADER_BG,
            fg=UI_TEXT,
            font=("Microsoft YaHei UI", 20, "bold"),
        ).pack(anchor="w")
        self.header_frame = header
        self.header_subtitle = tk.Label(
            left,
            text="Edge 多窗口 · 一人一窗 · 共用登录 · 定时同步点击",
            bg=UI_HEADER_BG,
            fg=UI_TEXT_MUTED,
            font=("Microsoft YaHei UI", 9),
        )
        self.header_subtitle.pack(anchor="w", pady=(3, 0))
        right = tk.Frame(header, bg=UI_HEADER_BG)
        right.pack(side="right", anchor="ne")
        clock_line = tk.Frame(right, bg=UI_HEADER_BG)
        clock_line.pack(anchor="e")
        self.beijing_clock_label = tk.Label(
            clock_line,
            text="北京时间 --:--:--",
            bg="#eff6ff",
            fg=COLOR_ACCENT,
            font=("Microsoft YaHei UI", 14, "bold"),
            padx=10,
            pady=2,
        )
        self.beijing_clock_label.pack(side="left")
        self.tz_status_label = tk.Label(
            clock_line,
            text="",
            bg=UI_HEADER_BG,
            fg=UI_TEXT_MUTED,
            font=("Microsoft YaHei UI", 8),
        )
        self.tz_status_label.pack(side="left", padx=(10, 0), pady=(4, 0))
        self.edge_status_label = ttk.Label(right, text="", style="EdgeOk.TLabel")
        self.edge_status_label.pack(anchor="e", pady=(3, 0))

        # 状态栏固定；标题固定；标题以下全部放进纵向滚动区。
        self._build_statusbar()
        self._build_scroll_area()
        self._build_settings()
        self.main_paned = ttk.Panedwindow(self.scroll_inner, orient=tk.HORIZONTAL)
        self.main_paned.pack(fill="x", expand=False, padx=16, pady=(0, 6))
        self._build_person_panel()
        self._build_window_panel()
        self._build_bottom_panel()
        self.root.after(200, self._apply_responsive_layout)
        self.root.bind("<Configure>", self._on_root_configure, add="+")

        # 菜单依赖设置区的变量，最后创建
        self._build_menu()
        self._update_edge_status()

    def _build_sidebar(self, parent: tk.Frame) -> None:
        side = tk.Frame(parent, bg=UI_SIDEBAR, width=214)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        self.sidebar = side

        brand = tk.Frame(side, bg=UI_SIDEBAR, padx=16, pady=16)
        brand.pack(fill="x")
        try:
            logo_path = ASSET_DIR / "图标.png"
            if logo_path.exists():
                self._sidebar_logo = tk.PhotoImage(file=str(logo_path)).subsample(5, 5)
                tk.Label(brand, image=self._sidebar_logo, bg=UI_SIDEBAR).pack(anchor="w", pady=(0, 10))
        except Exception:
            pass
        tk.Label(
            brand,
            text="预约窗口\n管理助手",
            bg=UI_SIDEBAR,
            fg=UI_SIDEBAR_TEXT,
            justify="left",
            font=("Microsoft YaHei UI", 15, "bold"),
        ).pack(anchor="w")
        tk.Label(
            brand,
            text=f"v{APP_VERSION} · Edge 多窗口",
            bg=UI_SIDEBAR,
            fg=UI_SIDEBAR_MUTED,
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor="w", pady=(5, 0))
        tk.Frame(side, bg="#334155", height=1).pack(fill="x", padx=16, pady=(4, 12))

        tk.Label(
            side,
            text="当前状态",
            bg=UI_SIDEBAR,
            fg=UI_SIDEBAR_MUTED,
            font=("Microsoft YaHei UI", 8, "bold"),
        ).pack(anchor="w", padx=16)

        def stat_row(label: str, var: tk.StringVar) -> None:
            row = tk.Frame(side, bg=UI_SIDEBAR)
            row.pack(fill="x", padx=16, pady=(7, 0))
            tk.Label(
                row,
                text=label,
                bg=UI_SIDEBAR,
                fg=UI_SIDEBAR_MUTED,
                font=("Microsoft YaHei UI", 9),
            ).pack(side="left")
            tk.Label(
                row,
                textvariable=var,
                bg=UI_SIDEBAR,
                fg=UI_SIDEBAR_TEXT,
                font=("Microsoft YaHei UI", 10, "bold"),
            ).pack(side="right")

        self.side_people_var = tk.StringVar(value="0 人")
        self.side_running_var = tk.StringVar(value="0 / 0")
        self.side_assigned_var = tk.StringVar(value="0 个")
        stat_row("预约人员", self.side_people_var)
        stat_row("运行窗口", self.side_running_var)
        stat_row("已分配", self.side_assigned_var)

        tk.Frame(side, bg="#334155", height=1).pack(fill="x", padx=16, pady=(14, 12))
        tk.Label(
            side,
            text="快捷入口",
            bg=UI_SIDEBAR,
            fg=UI_SIDEBAR_MUTED,
            font=("Microsoft YaHei UI", 8, "bold"),
        ).pack(anchor="w", padx=16)

        def side_button(text: str, command) -> None:
            btn = tk.Button(
                side,
                text=text,
                command=command,
                bg=UI_SIDEBAR_SOFT,
                fg=UI_SIDEBAR_TEXT,
                activebackground="#334155",
                activeforeground="#ffffff",
                relief="flat",
                bd=0,
                anchor="w",
                padx=12,
                pady=7,
                cursor="hand2",
                font=("Microsoft YaHei UI", 9),
            )
            btn.pack(fill="x", padx=12, pady=(6, 0))
            btn.bind(
                "<Enter>",
                lambda _e, b=btn: b.configure(bg="#334155"),
                add="+",
            )
            btn.bind(
                "<Leave>",
                lambda _e, b=btn: b.configure(bg=UI_SIDEBAR_SOFT),
                add="+",
            )

        side_button("打开数据目录", lambda: self._open_path(DATA_DIR))
        side_button("查看使用说明", self._open_readme)

        tk.Frame(side, bg="#334155", height=1).pack(fill="x", padx=16, pady=(14, 12))
        tk.Label(
            side,
            text="操作顺序",
            bg=UI_SIDEBAR,
            fg=UI_SIDEBAR_MUTED,
            font=("Microsoft YaHei UI", 8, "bold"),
        ).pack(anchor="w", padx=16)
        tk.Label(
            side,
            text="① 录入人员\n② 启动窗口\n③ 滚动到按钮取点\n④ 设时执行",
            bg=UI_SIDEBAR,
            fg=UI_SIDEBAR_MUTED,
            justify="left",
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor="w", padx=16, pady=(6, 0))

        footer = tk.Frame(side, bg=UI_SIDEBAR)
        footer.pack(side="bottom", fill="x", padx=16, pady=14)
        self.sidebar_edge_label = tk.Label(
            footer,
            text="● Microsoft Edge",
            bg=UI_SIDEBAR,
            fg=UI_SIDEBAR_MUTED,
            font=("Microsoft YaHei UI", 8),
        )
        self.sidebar_edge_label.pack(anchor="w")
        tk.Label(
            footer,
            text="仅供个人预约使用",
            bg=UI_SIDEBAR,
            fg="#64748b",
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor="w", pady=(4, 0))

    def _build_scroll_area(self) -> None:
        area = tk.Frame(self.content, bg=UI_APP_BG)
        area.pack(fill="both", expand=True)
        canvas = tk.Canvas(area, bg=UI_APP_BG, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(area, orient="vertical", command=canvas.yview)
        sb.pack(side="right", fill="y")
        self.scrollbar = sb
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=sb.set)
        self.scroll_canvas = canvas
        self.scroll_inner = tk.Frame(canvas, bg=UI_APP_BG)
        self._scroll_window = canvas.create_window((0, 0), window=self.scroll_inner, anchor="nw")
        self.scroll_inner.bind(
            "<Configure>",
            lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda e: canvas.itemconfigure(self._scroll_window, width=e.width),
        )
        try:
            self.root.bind_all("<MouseWheel>", self._on_page_mousewheel, add="+")
            canvas.bind("<MouseWheel>", self._on_page_mousewheel, add="+")
            sb.bind("<MouseWheel>", self._on_page_mousewheel, add="+")
            self.scroll_inner.bind("<MouseWheel>", self._on_page_mousewheel, add="+")
        except Exception:
            pass
        self.root.after(300, self._bind_scroll_wheel)

    def _bind_scroll_wheel(self, widget=None) -> None:
        """给滚动区所有子控件绑定滚轮；Treeview 默认会拦截滚轮，这里统一改成整页滚动。"""
        try:
            target = widget or self.scroll_inner
            target.bind("<MouseWheel>", self._on_page_mousewheel, add="+")
            for child in target.winfo_children():
                self._bind_scroll_wheel(child)
        except Exception:
            pass

    @staticmethod
    def _is_widget_inside(widget, container) -> bool:
        try:
            path = str(widget)
            base = str(container)
            return path == base or path.startswith(base + ".")
        except Exception:
            return False

    def _on_page_mousewheel(self, event):
        try:
            widget = self.root.winfo_containing(event.x_root, event.y_root)
            if widget is not None and (
                self._is_widget_inside(widget, self.sidebar)
                or self._is_widget_inside(widget, self.header_frame)
            ):
                return None
            step = -3 if event.delta > 0 else 3
            self.scroll_canvas.yview_scroll(step, "units")
            return "break"
        except Exception:
            return None

    def _init_vertical_sash(self) -> None:
        try:
            h = self.vertical_paned.winfo_height()
            if h <= 0:
                return
            ratio = float(self.config.get("main_pane_ratio", 0.0) or 0.0)
            if ratio > 0:
                ratio = max(0.35, min(0.78, ratio))
                self.vertical_paned.sashpos(0, max(160, int(h * ratio)))
            else:
                bottom = min(240, max(200, int(h * 0.40)))
                self.vertical_paned.sashpos(0, max(160, h - bottom))
        except Exception:
            pass

    def _save_vertical_sash(self, _event=None) -> None:
        try:
            h = self.vertical_paned.winfo_height()
            if h <= 80:
                return
            ratio = max(0.35, min(0.78, self.vertical_paned.sashpos(0) / h))
            self.config["main_pane_ratio"] = round(ratio, 3)
            self._save_config()
        except Exception:
            pass

    def _on_root_configure(self, event=None) -> None:
        if event is not None and event.widget is not self.root:
            return
        pending = getattr(self, "_responsive_after", None)
        if pending:
            try:
                self.root.after_cancel(pending)
            except Exception:
                pass
        self._responsive_after = self.root.after(150, self._apply_responsive_layout)

    def _apply_responsive_layout(self) -> None:
        self._responsive_after = None
        try:
            height = self.root.winfo_height()
        except Exception:
            return
        compact = height < 760
        if compact == getattr(self, "_compact_mode", None):
            return
        self._compact_mode = compact
        try:
            if compact:
                self.header_subtitle.pack_forget()
                self.url_hint_label.grid_remove()
                self.header_frame.configure(pady=8)
            else:
                self.header_subtitle.pack(anchor="w", pady=(3, 0))
                self.url_hint_label.grid()
                self.header_frame.configure(pady=12)
        except Exception:
            LOG.exception("自适应布局切换失败")

    def _set_initial_geometry(self) -> None:
        area = get_work_area()
        x, y, w, h = area
        # 预留标题栏和边框空间，避免窗口底部被任务栏遮住
        width = min(1380, max(1180, w - 90))
        height = min(920, max(680, h - 50))
        left = x + max(0, (w - width) // 2)
        top = y + max(0, (h - height - 60) // 2)
        self.root.geometry(f"{width}x{height}+{left}+{top}")

    def _build_settings(self) -> None:
        self.settings_frame = ttk.LabelFrame(
            self.scroll_inner, text=" 预约设置 ", padding=(12, 9), style="Card.TLabelframe"
        )
        self.settings_frame.pack(side="top", fill="x", padx=16, pady=(6, 8))
        self.settings_frame.columnconfigure(1, weight=1)
        self.settings_frame.columnconfigure(2, weight=0)

        ttk.Label(self.settings_frame, text="预约页面网址", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.url_var = tk.StringVar(value=str(self.config.get("url", "") or ""))
        self.url_entry = ttk.Entry(self.settings_frame, textvariable=self.url_var, font=("Microsoft YaHei UI", 10))
        self.url_entry.grid(row=0, column=1, columnspan=2, sticky="ew", pady=(0, 2))
        self.url_entry.bind("<FocusOut>", lambda _e: self._save_url())
        ttk.Button(self.settings_frame, text="粘贴", width=6, command=self._paste_url).grid(
            row=0, column=3, sticky="e", padx=(8, 0)
        )
        self.url_hint_label = ttk.Label(
            self.settings_frame,
            text="请粘贴银行预约页面的完整网址（https:// 开头）；所有窗口都会打开这个页面。",
            style="Hint.TLabel",
        )
        self.url_hint_label.grid(row=1, column=1, columnspan=3, sticky="w", pady=(0, 6))

        controls = ttk.Frame(self.settings_frame)
        controls.grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Label(controls, text="窗口数量", style="Field.TLabel").pack(side="left", padx=(0, 6))
        self.count_var = tk.StringVar(value=str(self.window_count))
        self.count_combo = ttk.Combobox(
            controls,
            textvariable=self.count_var,
            values=COUNT_OPTIONS,
            width=4,
            state="readonly",
        )
        self.count_combo.pack(side="left")
        self.count_combo.bind("<<ComboboxSelected>>", self._on_count_changed)
        self.layout_label = ttk.Label(controls, text="", style="Hint.TLabel")
        self.layout_label.pack(side="left", padx=(12, 18))
        self.topmost_var = tk.BooleanVar(value=bool(self.config.get("topmost", False)))
        self.topmost_chk = ttk.Checkbutton(
            controls, text="管理窗口置顶", variable=self.topmost_var, command=self._on_topmost
        )
        self.topmost_chk.pack(side="left", padx=(0, 12))
        self.close_exit_var = tk.BooleanVar(value=bool(self.config.get("close_on_exit", False)))
        self.close_exit_chk = ttk.Checkbutton(
            controls,
            text="退出时关闭所有窗口",
            variable=self.close_exit_var,
            command=self._on_close_exit_toggle,
        )
        self.close_exit_chk.pack(side="left")

        mode_row = ttk.Frame(self.settings_frame)
        mode_row.grid(row=3, column=0, columnspan=4, sticky="w", pady=(7, 0))
        ttk.Label(mode_row, text="Edge 登录方式", style="Field.TLabel").pack(side="left", padx=(0, 6))
        self.edge_mode_var = tk.StringVar(value=EDGE_MODE_LABELS[self.edge_mode])
        self.edge_mode_combo = ttk.Combobox(
            mode_row,
            textvariable=self.edge_mode_var,
            values=tuple(EDGE_MODE_LABELS.values()),
            width=23,
            state="readonly",
        )
        self.edge_mode_combo.pack(side="left")
        self.edge_mode_combo.bind("<<ComboboxSelected>>", self._on_edge_mode_changed)
        self.compat_gpu_var = tk.BooleanVar(value=self.compat_disable_gpu)
        self.compat_gpu_chk = ttk.Checkbutton(
            mode_row,
            text="兼容模式（禁用 GPU）",
            variable=self.compat_gpu_var,
            command=self._on_compat_toggle,
        )
        self.compat_gpu_chk.pack(side="left", padx=(14, 0))
        self.edge_mode_hint = ttk.Label(mode_row, text="", style="Hint.TLabel")
        self.edge_mode_hint.pack(side="left", padx=(12, 0))
        self._update_edge_mode_hint()

        icbc_cfg = self.config.get("icbc_fill", {}) or {}
        self.icbc_province_var = tk.StringVar(value=str(icbc_cfg.get("province", "") or ""))
        self.icbc_city_var = tk.StringVar(value=str(icbc_cfg.get("city", "") or ""))
        self.icbc_county_var = tk.StringVar(value=str(icbc_cfg.get("county", "") or ""))
        self.icbc_branch_var = tk.StringVar(value=str(icbc_cfg.get("branch", "") or ""))
        self.icbc_quantity_var = tk.StringVar(value=str(icbc_cfg.get("quantity", "10") or "10"))
        icbc_row = ttk.Frame(self.settings_frame)
        icbc_row.grid(row=4, column=0, columnspan=4, sticky="w", pady=(7, 0))
        ttk.Label(icbc_row, text="工行自动选网点", style="Field.TLabel").pack(
            side="left", padx=(0, 6)
        )
        for label, var, width in (
            ("省", self.icbc_province_var, 8),
            ("市", self.icbc_city_var, 10),
            ("区县", self.icbc_county_var, 8),
            ("网点", self.icbc_branch_var, 16),
            ("预约数量", self.icbc_quantity_var, 4),
        ):
            ttk.Label(icbc_row, text=label, style="Hint.TLabel").pack(side="left", padx=(6, 2))
            entry = ttk.Entry(icbc_row, textvariable=var, width=width)
            entry.pack(side="left")
            entry.bind("<FocusOut>", lambda _e: self._save_icbc_settings())
        ttk.Label(icbc_row, text="兑换日期自动选首日", style="Hint.TLabel").pack(
            side="left", padx=(10, 0)
        )

        buttons = ttk.Frame(self.settings_frame)
        buttons.grid(row=5, column=0, columnspan=4, sticky="e", pady=(8, 0))
        self.btn_launch_all = AccentButton(
            buttons, text="启动全部窗口", command=self._launch_all
        )
        self.btn_launch_all.pack(side="left", padx=(0, 8))
        self.btn_arrange = ttk.Button(buttons, text="重新排列", command=self._arrange)
        self.btn_arrange.pack(side="left", padx=(0, 8))
        self.btn_close_all = AccentButton(
            buttons, text="全部关闭", command=self._close_all, danger=True
        )
        self.btn_close_all.pack(side="left")

        self._update_layout_label()

    def _build_person_panel(self) -> None:
        frame = ttk.LabelFrame(
            self.main_paned, text=" ① 预约人员 ", padding=(8, 6), style="Card.TLabelframe"
        )
        self.main_paned.add(frame, weight=2)

        toolbar = ttk.Frame(frame)
        toolbar.pack(fill="x")
        self.btn_add_person = ttk.Button(toolbar, text="新增", width=6, command=self._add_person)
        self.btn_add_person.pack(side="left", padx=(0, 4))
        self.btn_edit_person = ttk.Button(toolbar, text="编辑", width=6, command=self._edit_person)
        self.btn_edit_person.pack(side="left", padx=(0, 4))
        self.btn_del_person = ttk.Button(toolbar, text="删除", width=6, command=self._delete_person)
        self.btn_del_person.pack(side="left", padx=(0, 8))
        self.btn_import_people = ttk.Button(toolbar, text="导入 CSV", width=9, command=self._import_people)
        self.btn_import_people.pack(side="left", padx=(0, 4))
        self.btn_export_people = ttk.Button(toolbar, text="导出 CSV", width=9, command=self._export_people)
        self.btn_export_people.pack(side="left")

        search_row = ttk.Frame(frame)
        search_row.pack(fill="x", pady=(7, 4))
        ttk.Label(search_row, text="搜索", style="Hint.TLabel").pack(side="left")
        self.search_var = tk.StringVar()
        search_entry = ttk.Entry(search_row, textvariable=self.search_var)
        search_entry.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.search_var.trace_add("write", lambda *_a: self._refresh_people_tree())
        ttk.Label(search_row, text="姓名 / 手机号 / 备注", style="Hint.TLabel").pack(side="left", padx=(6, 0))

        tree_frame = ttk.Frame(frame)
        tree_frame.pack(fill="both", expand=True)
        columns = ("name", "phone", "id", "note")
        self.person_tree = ttk.Treeview(
            tree_frame, columns=columns, show="headings", selectmode="browse", height=10
        )
        self.person_tree.heading("name", text="姓名")
        self.person_tree.heading("phone", text="手机号")
        self.person_tree.heading("id", text="证件号码")
        self.person_tree.heading("note", text="备注")
        self.person_tree.column("name", width=76, anchor="w", stretch=False)
        self.person_tree.column("phone", width=108, anchor="w", stretch=False)
        self.person_tree.column("id", width=136, anchor="w", stretch=False)
        self.person_tree.column("note", width=110, anchor="w")
        self.person_tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.person_tree.yview)
        sb.pack(side="right", fill="y")
        self.person_tree.configure(yscrollcommand=sb.set)
        self.person_tree.bind("<<TreeviewSelect>>", self._on_person_select)
        self.person_tree.bind("<Double-1>", lambda _e: self._edit_person())
        self.person_tree.bind("<Button-3>", self._person_tree_menu)
        self.person_tree.tag_configure("row_even", background=UI_SURFACE)
        self.person_tree.tag_configure("row_odd", background=UI_SOFT)

        footer = ttk.Frame(frame)
        footer.pack(fill="x", pady=(6, 0))
        self.people_count_label = ttk.Label(footer, text="共 0 人", style="Hint.TLabel")
        self.people_count_label.pack(side="left")
        self.btn_assign = ttk.Button(footer, text="分配到窗口…", command=self._assign_selected_person)
        self.btn_assign.pack(side="right")

        # 选中人员的逐字段复制区：每个信息旁边都有“复制”按钮。
        copy_frame = ttk.LabelFrame(frame, text=" 选中人员 · 快捷复制 ", padding=(6, 4))
        copy_frame.pack(fill="x", pady=(6, 0))
        copy_frame.columnconfigure(1, weight=1)
        self.copy_value_vars: dict[str, tk.StringVar] = {}
        self.copy_buttons: dict[str, ttk.Button] = {}
        for row, (key, title) in enumerate(
            (("name", "姓名"), ("phone", "手机号"), ("id_number", "身份证号"), ("note", "备注"))
        ):
            ttk.Label(copy_frame, text=title, width=8).grid(
                row=row, column=0, sticky="nw", padx=(0, 6), pady=1
            )
            var = tk.StringVar(value="")
            self.copy_value_vars[key] = var
            ttk.Label(
                copy_frame,
                textvariable=var,
                style="Hint.TLabel",
                wraplength=230,
                justify="left",
                anchor="w",
            ).grid(row=row, column=1, sticky="ew", pady=1)
            btn = ttk.Button(
                copy_frame,
                text="复制",
                width=5,
                command=lambda k=key: self._copy_person_field(k),
            )
            btn.grid(row=row, column=2, sticky="e", padx=(6, 0), pady=1)
            self.copy_buttons[key] = btn

    def _build_window_panel(self) -> None:
        frame = ttk.LabelFrame(
            self.main_paned, text=" ② 窗口与预约人 ", padding=(8, 6), style="Card.TLabelframe"
        )
        self.main_paned.add(frame, weight=3)

        toolbar = ttk.Frame(frame)
        toolbar.pack(fill="x")
        self.btn_auto_assign = ttk.Button(toolbar, text="自动分配", width=9, command=self._auto_assign)
        self.btn_auto_assign.pack(side="left", padx=(0, 6))
        ttk.Button(toolbar, text="刷新状态", width=9, command=self._refresh_now).pack(side="left", padx=(0, 6))
        ttk.Button(toolbar, text="重新排列", width=9, command=self._arrange).pack(side="left")
        ttk.Label(toolbar, text="双击窗口行 = 置前", style="Hint.TLabel").pack(side="right")

        tree_frame = ttk.Frame(frame)
        tree_frame.pack(fill="both", expand=True, pady=(6, 0))
        columns = ("slot", "person", "state", "click", "page")
        self.window_tree = ttk.Treeview(
            tree_frame, columns=columns, show="headings", selectmode="browse", height=10
        )
        self.window_tree.heading("slot", text="窗口")
        self.window_tree.heading("person", text="预约人")
        self.window_tree.heading("state", text="状态")
        self.window_tree.heading("click", text="点击/填写")
        self.window_tree.heading("page", text="页面标题")
        self.window_tree.column("slot", width=64, anchor="center", stretch=False)
        self.window_tree.column("person", width=100, anchor="w", stretch=False)
        self.window_tree.column("state", width=78, anchor="center", stretch=False)
        self.window_tree.column("click", width=110, anchor="center", stretch=False)
        self.window_tree.column("page", width=240, anchor="w")
        self.window_tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.window_tree.yview)
        sb.pack(side="right", fill="y")
        self.window_tree.configure(yscrollcommand=sb.set)
        self.window_tree.tag_configure("running", foreground=COLOR_OK)
        self.window_tree.tag_configure("starting", foreground=COLOR_WARN)
        self.window_tree.tag_configure("closing", foreground=COLOR_WARN)
        self.window_tree.tag_configure("error", foreground=COLOR_ERR)
        self.window_tree.tag_configure("closed", foreground=COLOR_MUTED)
        self.window_tree.tag_configure("row_even", background=UI_SURFACE)
        self.window_tree.tag_configure("row_odd", background=UI_SOFT)
        self.window_tree.bind("<<TreeviewSelect>>", self._on_window_select)
        self.window_tree.bind("<Double-1>", lambda _e: self._focus_selected_slot())
        self.window_tree.bind("<Button-3>", self._window_tree_menu)

        actions = ttk.Frame(frame)
        actions.pack(fill="x", pady=(6, 0))
        self.btn_open_slot = ttk.Button(actions, text="打开窗口", command=self._open_selected_slot)
        self.btn_open_slot.pack(side="left", padx=(0, 4))
        self.btn_close_slot = ttk.Button(actions, text="关闭窗口", command=self._close_selected_slot)
        self.btn_close_slot.pack(side="left", padx=(0, 4))
        self.btn_focus_slot = ttk.Button(actions, text="置前", command=self._focus_selected_slot)
        self.btn_focus_slot.pack(side="left", padx=(0, 4))
        self.btn_reload_slot = ttk.Button(actions, text="刷新页面", command=self._reload_selected_slot)
        self.btn_reload_slot.pack(side="left", padx=(0, 8))
        self.btn_clear_assign = ttk.Button(actions, text="清除分配", command=self._clear_selected_assignment)
        self.btn_clear_assign.pack(side="left")

    def _build_bottom_panel(self) -> None:
        self.bottom_frame = ttk.Frame(self.scroll_inner)
        self.bottom_frame.pack(fill="x", padx=16, pady=(0, 8))
        self.notebook = ttk.Notebook(self.bottom_frame)
        self.notebook.pack(fill="both", expand=True)

        click_tab = ttk.Frame(self.notebook, padding=(10, 7))
        self.notebook.add(click_tab, text=" 定时点击 / 一键填写 ")
        self._build_click_tab(click_tab)

        log_tab = ttk.Frame(self.notebook, padding=(8, 6))
        self.notebook.add(log_tab, text=" 操作日志 ")
        log_frame = ttk.Frame(log_tab)
        log_frame.pack(fill="both", expand=True)
        self.log_text = tk.Text(
            log_frame,
            height=7,
            wrap="word",
            state="disabled",
            font=("Microsoft YaHei UI", 9),
            bg="#fbfbfc",
            relief="flat",
            padx=6,
            pady=4,
        )
        self.log_text.pack(side="left", fill="both", expand=True)
        log_sb = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        log_sb.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=log_sb.set)
        self.log_text.tag_configure("INFO", foreground="#374151")
        self.log_text.tag_configure("OK", foreground=COLOR_OK)
        self.log_text.tag_configure("WARN", foreground=COLOR_WARN)
        self.log_text.tag_configure("ERROR", foreground=COLOR_ERR)

    def _build_click_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(1, weight=1)
        click_cfg = self.config.get("click", {})
        default_time = (beijing_now() + timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M:%S")
        saved_time = str(click_cfg.get("target_time", "") or "")
        try:
            if saved_time and parse_beijing_time(saved_time) > beijing_now():
                default_time = saved_time
        except Exception:
            pass

        self.selection_label_var = tk.StringVar(value="当前未选择窗口")
        self.target_time_var = tk.StringVar(value=default_time)
        self.click_x_var = tk.StringVar(
            value="" if click_cfg.get("x") is None else str(click_cfg.get("x"))
        )
        self.click_y_var = tk.StringVar(
            value="" if click_cfg.get("y") is None else str(click_cfg.get("y"))
        )
        self.target_desc_var = tk.StringVar(value=str(click_cfg.get("target_desc", "") or "尚未取点"))
        f1_cfg = click_cfg.get("fill_click1") or {}
        self.fill1_x_var = tk.StringVar(
            value="" if f1_cfg.get("x") is None else str(f1_cfg.get("x"))
        )
        self.fill1_y_var = tk.StringVar(
            value="" if f1_cfg.get("y") is None else str(f1_cfg.get("y"))
        )
        self.fill1_desc_var = tk.StringVar(
            value=str(f1_cfg.get("target_desc", "") or "尚未取点")
        )
        self.click_ready_var = tk.StringVar(value="未准备")
        self.countdown_var = tk.StringVar(value="未准备")
        self.click_status_var = tk.StringVar(
            value="定时点击：先手动填好并取点；一键填写：到点自动点进入按钮，再扫描填写（不提交）。"
        )
        self.confirm_filled_var = tk.BooleanVar(value=False)
        self.trigger_mode_var = tk.StringVar(
            value=TRIGGER_MODE_LABELS.get(str(click_cfg.get("trigger_mode", "time") or "time"), TRIGGER_MODE_LABELS["time"])
        )

        top = ttk.Frame(parent)
        top.grid(row=0, column=0, columnspan=6, sticky="ew")
        ttk.Label(top, textvariable=self.selection_label_var, style="DetailName.TLabel").pack(side="left")
        ttk.Label(top, textvariable=self.click_status_var, style="Hint.TLabel").pack(
            side="left", padx=(14, 0), pady=(3, 0)
        )

        ttk.Label(parent, text="执行时间（北京时间）", style="Field.TLabel").grid(
            row=1, column=0, sticky="w", pady=3
        )
        time_row = ttk.Frame(parent)
        time_row.grid(row=1, column=1, columnspan=5, sticky="w", pady=3)
        self.target_time_entry = ttk.Entry(time_row, textvariable=self.target_time_var, width=23)
        self.target_time_entry.pack(side="left")
        self.target_time_entry.bind("<FocusOut>", lambda _e: self._save_click_target_time())
        ttk.Button(time_row, text="1 分钟后", width=9, command=self._set_click_one_minute).pack(
            side="left", padx=(6, 10)
        )
        ttk.Label(time_row, text="倒计时", style="Field.TLabel").pack(side="left")
        ttk.Label(time_row, textvariable=self.countdown_var, style="Clock.TLabel").pack(
            side="left", padx=(6, 10)
        )
        ttk.Label(time_row, text="触发方式", style="Field.TLabel").pack(side="left")
        self.trigger_mode_combo = ttk.Combobox(
            time_row,
            textvariable=self.trigger_mode_var,
            values=tuple(TRIGGER_MODE_LABELS.values()),
            width=38,
            state="readonly",
        )
        self.trigger_mode_combo.pack(side="left", padx=(6, 0))
        self.trigger_mode_combo.bind("<<ComboboxSelected>>", self._on_trigger_mode_changed)

        self.click_point_label = ttk.Label(
            parent, text="定时点击坐标（点击模式）", style="Field.TLabel"
        )
        self.click_point_label.grid(row=2, column=0, sticky="w", pady=3)
        point_row = ttk.Frame(parent)
        self.click_point_row = point_row
        point_row.grid(row=2, column=1, columnspan=5, sticky="w", pady=3)
        ttk.Label(point_row, text="X", style="Hint.TLabel").pack(side="left")
        ttk.Entry(point_row, textvariable=self.click_x_var, width=6).pack(side="left", padx=(3, 6))
        ttk.Label(point_row, text="Y", style="Hint.TLabel").pack(side="left")
        ttk.Entry(point_row, textvariable=self.click_y_var, width=6).pack(side="left", padx=(3, 8))
        self.btn_pick_point = ttk.Button(point_row, text="从窗口截图取点…", command=self._pick_click_point)
        self.btn_pick_point.pack(side="left", padx=(0, 5))
        self.btn_preview_point = ttk.Button(point_row, text="预览红点", command=self._preview_click_point)
        self.btn_preview_point.pack(side="left", padx=(0, 8))
        ttk.Label(point_row, textvariable=self.target_desc_var, style="Hint.TLabel").pack(
            side="left", fill="x", expand=True
        )

        fill_points = ttk.Frame(parent)
        self.fill_points_frame = fill_points
        fill_points.grid(row=3, column=0, columnspan=6, sticky="ew", pady=(2, 2))
        for i, (step, title, xvar, yvar, descvar) in enumerate(
            (
                (1, "填写点击（进入页）", self.fill1_x_var, self.fill1_y_var, self.fill1_desc_var),
            )
        ):
            row = ttk.Frame(fill_points)
            row.grid(row=i, column=0, sticky="ew", pady=2)
            ttk.Label(row, text=title, style="Field.TLabel", width=23).pack(side="left")
            ttk.Label(row, text="X", style="Hint.TLabel").pack(side="left")
            ttk.Entry(row, textvariable=xvar, width=6).pack(side="left", padx=(3, 6))
            ttk.Label(row, text="Y", style="Hint.TLabel").pack(side="left")
            ttk.Entry(row, textvariable=yvar, width=6).pack(side="left", padx=(3, 8))
            pick_btn = ttk.Button(
                row, text="截图取点…", command=lambda s=step: self._pick_fill_click_point(s)
            )
            pick_btn.pack(side="left", padx=(0, 5))
            preview_btn = ttk.Button(
                row, text="预览红点", command=lambda s=step: self._preview_fill_point(s)
            )
            preview_btn.pack(side="left", padx=(0, 8))
            ttk.Label(row, textvariable=descvar, style="Hint.TLabel").pack(
                side="left", fill="x", expand=True
            )
            self.btn_pick_fill1, self.btn_preview_fill1 = pick_btn, preview_btn

        bottom = ttk.Frame(parent)
        bottom.grid(row=4, column=0, columnspan=6, sticky="ew", pady=(4, 2))
        self.confirm_filled_chk = ttk.Checkbutton(
            bottom,
            text="我已手动填好信息，页面停在目标状态",
            variable=self.confirm_filled_var,
        )
        self.confirm_filled_chk.pack(side="left")
        if self._trigger_mode() == "fill":
            self.confirm_filled_chk.configure(text="一键填写无需勾选（只点进入按钮，不点提交）")
        ttk.Label(bottom, textvariable=self.click_ready_var, style="Hint.TLabel").pack(
            side="left", padx=(12, 8)
        )
        self.btn_arm_click = AccentButton(bottom, text="准备执行", command=self._arm_click)
        self.btn_arm_click.pack(side="left", padx=(0, 6))
        self.btn_cancel_click = ttk.Button(bottom, text="取消", command=self._cancel_click)
        self.btn_cancel_click.pack(side="left")

        # 长说明保留在 README/使用说明中；主界面不再占用底部高度。
        self.click_note_label = ttk.Label(
            parent,
            text=(
                "说明：定时点击只发送一次真实左键点击；一键填写到点点击进入按钮一次，再填姓名/身份证号/手机号，不点提交。"
                "验证码、短信、人脸核验和最终提交请本人处理。窗口排列/缩放/滚动变化后需重新取点。"
            ),
            style="Hint.TLabel",
            wraplength=1080,
        )
        self._update_point_rows_for_mode()

    def _update_point_rows_for_mode(self) -> None:
        """定时点击只显示原点击坐标；一键填写只显示进入页的一个点击坐标。"""
        try:
            if self._trigger_mode() == "fill":
                self.click_point_label.grid_remove()
                self.click_point_row.grid_remove()
                self.fill_points_frame.grid(
                    row=3, column=0, columnspan=6, sticky="ew", pady=(2, 2)
                )
            else:
                self.fill_points_frame.grid_remove()
                self.click_point_label.grid(row=2, column=0, sticky="w", pady=3)
                self.click_point_row.grid(
                    row=2, column=1, columnspan=5, sticky="w", pady=3
                )
        except Exception:
            LOG.exception("切换取点区域显示失败")

    def _build_statusbar(self) -> None:
        bar = ttk.Frame(self.content, padding=(16, 4, 16, 4))
        bar.pack(side="bottom", fill="x")
        self.status_var = tk.StringVar(value="准备就绪。请先填写预约网址并录入预约人员。")
        ttk.Label(bar, textvariable=self.status_var, style="Status.TLabel").pack(side="left")
        self.counts_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.counts_var, style="Status.TLabel").pack(side="right")

    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root)
        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="打开数据文件夹", command=lambda: self._open_path(DATA_DIR))
        file_menu.add_command(label="打开程序文件夹", command=lambda: self._open_path(BASE_DIR))
        file_menu.add_separator()
        file_menu.add_command(label="导入预约人员 CSV…", command=self._import_people)
        file_menu.add_command(label="导出预约人员 CSV…", command=self._export_people)
        file_menu.add_separator()
        file_menu.add_command(label="退出", command=self.on_close)
        menubar.add_cascade(label="文件", menu=file_menu)

        tools_menu = tk.Menu(menubar, tearoff=False)
        tools_menu.add_command(label="重新检测 Edge", command=self._redetect_edge)
        tools_menu.add_command(label="环境自检…", command=self._show_environment_check)
        tools_menu.add_command(label="手动选择 Edge 程序…", command=self._choose_edge)
        tools_menu.add_command(label="Edge 调试诊断…", command=self._show_edge_diagnosis)
        tools_menu.add_separator()
        tools_menu.add_command(
            label="所有窗口页面缩小到 75%（窄窗口找按钮）",
            command=lambda: self._scale_all_pages(0.75),
        )
        tools_menu.add_command(
            label="所有窗口页面恢复 100%", command=lambda: self._scale_all_pages(1.0)
        )
        tools_menu.add_separator()
        tools_menu.add_command(
            label="打开 Edge 配置文件夹", command=lambda: self._open_path(PROFILE_ROOT)
        )
        tools_menu.add_command(
            label="打开共享配置文件夹", command=lambda: self._open_path(SHARED_PROFILE_ROOT)
        )
        tools_menu.add_command(label="清理界面日志", command=self._clear_log)
        tools_menu.add_separator()
        tools_menu.add_checkbutton(
            label="管理窗口置顶",
            variable=self.topmost_var,
            command=self._on_topmost,
        )
        tools_menu.add_checkbutton(
            label="退出时关闭所有预约窗口",
            variable=self.close_exit_var,
            command=self._on_close_exit_toggle,
        )
        menubar.add_cascade(label="工具", menu=tools_menu)

        help_menu = tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label="使用说明", command=self._open_readme)
        help_menu.add_command(label="环境检查", command=self._show_environment)
        help_menu.add_separator()
        help_menu.add_command(label="关于", command=self._show_about)
        menubar.add_cascade(label="帮助", menu=help_menu)
        self.root.config(menu=menubar)

    # ------------------------------------------------------------------
    # 基础界面刷新
    # ------------------------------------------------------------------

    def _update_edge_status(self) -> None:
        if self.edge_path and Path(self.edge_path).is_file():
            security = getattr(self, "security_software", [])
            if security and self.edge_mode != EDGE_MODE_NORMAL:
                self.edge_status_label.configure(
                    text=f"● Microsoft Edge 已就绪 · {'、'.join(security)}运行中（调试受限请放行）",
                    style="EdgeWarn.TLabel",
                )
            else:
                self.edge_status_label.configure(text="● Microsoft Edge 已就绪", style="EdgeOk.TLabel")
        else:
            self.edge_status_label.configure(text="● 未找到 Microsoft Edge", style="EdgeBad.TLabel")
        try:
            if not (self.edge_path and Path(self.edge_path).is_file()):
                side_text, side_color = "● 未找到 Edge", "#f87171"
            elif getattr(self, "security_software", []) and self.edge_mode != EDGE_MODE_NORMAL:
                side_text, side_color = "● Edge 已就绪（调试受限）", "#fbbf24"
            else:
                side_text, side_color = "● Edge 已就绪", "#4ade80"
            self.sidebar_edge_label.configure(text=side_text, fg=side_color)
        except Exception:
            pass

    def _update_layout_label(self) -> None:
        cols, rows = LAYOUTS.get(self.window_count, (3, 3))
        area = get_work_area(self.root.winfo_id())
        rects, c, r = tile_rects(self.window_count, area)
        cell_w, cell_h = (rects[0][2], rects[0][3]) if rects else (0, 0)
        warn = ""
        if self.window_count == 9:
            warn = "  ⚠ 9 个独立 Edge 建议 16GB 内存，卡顿请改回 8"
        elif cell_w < 520:
            warn = "  ⚠ 屏幕较窄，建议减少窗口数量"
        elif cell_h < 230:
            warn = "  ⚠ 窗口偏矮，建议减少数量"
        self.layout_label.configure(text=f"布局：{c} 列 × {r} 行，每窗约 {cell_w}×{cell_h}{warn}")

    def _refresh_people_tree(self) -> None:
        if not hasattr(self, "person_tree"):
            return
        query = self.search_var.get().strip().lower() if hasattr(self, "search_var") else ""
        selected = self.selected_person_id
        self._suppress_select = True
        try:
            self.person_tree.configure(height=max(4, min(12, len(self.people) or 4)))
            self.person_tree.delete(*self.person_tree.get_children())
            shown = 0
            for p in self.people:
                haystack = " ".join(
                    [str(p.get("name", "")), str(p.get("phone", "")), str(p.get("note", ""))]
                ).lower()
                if query and query not in haystack:
                    continue
                shown += 1
                row_tag = "row_even" if shown % 2 else "row_odd"
                self.person_tree.insert(
                    "",
                    "end",
                    iid=f"p_{p['id']}",
                    values=(
                        p.get("name", ""),
                        p.get("phone", ""),
                        p.get("id_number", ""),
                        mask_note(p.get("note", "")),
                    ),
                    tags=(row_tag,),
                )
            if selected and self.person_tree.exists(f"p_{selected}"):
                self.person_tree.selection_set(f"p_{selected}")
                self.person_tree.see(f"p_{selected}")
            if hasattr(self, "people_count_label"):
                if query:
                    self.people_count_label.configure(text=f"共 {len(self.people)} 人，显示 {shown} 人")
                else:
                    self.people_count_label.configure(text=f"共 {len(self.people)} 人")
        finally:
            self._suppress_select = False

    def _refresh_windows_tree(self) -> None:
        if not hasattr(self, "window_tree"):
            return
        selected = self.selected_slot
        self._suppress_select = True
        try:
            self.window_tree.configure(height=max(4, len(self.slots)))
            self.window_tree.delete(*self.window_tree.get_children())
            pmap = self.people_map()
            for slot in self.slots:
                person = pmap.get(slot.person_id) if slot.person_id else None
                self.window_tree.insert(
                    "",
                    "end",
                    iid=f"w_{slot.index}",
                    values=self._window_row_values(slot, person),
                    tags=(
                        self._state_tag(slot.state),
                        "row_even" if slot.index % 2 == 0 else "row_odd",
                    ),
                )
            if selected is not None and self.window_tree.exists(f"w_{selected}"):
                self.window_tree.selection_set(f"w_{selected}")
                self.window_tree.see(f"w_{selected}")
        finally:
            self._suppress_select = False

    def _window_row_values(self, slot: WindowSlot, person: Optional[dict]) -> tuple:
        if person:
            name = str(person.get("name", ""))
        else:
            name = "（未分配）"
        if slot.state == STATE_RUNNING:
            display = _display_for_person(person, self.people) if person else f"窗口 {slot.index + 1}"
            page = clean_page_title(slot.title, display)
            if slot.shared or slot.normal:
                page = re.sub(r"\s+-\s+(个人|用户配置\s*\d+)$", "", page)
            if page in ("", "无标题", "（无标题）"):
                page = f"【窗口{slot.index + 1}】无标题"
        else:
            page = "—"
        if slot.state != STATE_RUNNING:
            click = "—"
        elif slot.click_state.startswith("已点击"):
            click = "已点击"
        elif slot.click_state.startswith("点击失败"):
            click = "点击失败"
        elif slot.normal:
            click = "已取点" if self._click_coords() else "普通"
        elif slot.cdp_ready:
            click = "注意" if slot.cdp_error else "就绪"
        elif slot.cdp_error:
            click = "不支持"
        else:
            click = "连接中"
        return (f"窗口 {slot.index + 1}", name, slot.state, click, page)

    def _state_tag(self, state: str) -> str:
        return {
            STATE_RUNNING: "running",
            STATE_STARTING: "starting",
            STATE_CLOSING: "closing",
            STATE_ERROR: "error",
        }.get(state, "closed")

    def _update_window_row(self, idx: int) -> None:
        if not hasattr(self, "window_tree") or not self.window_tree.exists(f"w_{idx}"):
            return
        slot = self.slots[idx]
        person = self.person_for_slot(idx)
        try:
            self.window_tree.item(
                f"w_{idx}",
                values=self._window_row_values(slot, person),
                tags=(
                    self._state_tag(slot.state),
                    "row_even" if slot.index % 2 == 0 else "row_odd",
                ),
            )
        except Exception:
            pass

    def _update_counts(self) -> None:
        running = sum(1 for s in self.slots if s.state == STATE_RUNNING)
        assigned = sum(1 for s in self.slots if s.person_id)
        self.counts_var.set(f"人员 {len(self.people)} · 已分配 {assigned} · 运行 {running} / {self.window_count}")
        if hasattr(self, "side_people_var"):
            self.side_people_var.set(f"{len(self.people)} 人")
            self.side_assigned_var.set(f"{assigned} 个")
            self.side_running_var.set(f"{running} / {self.window_count}")
        self.root.title(f"{APP_NAME} v{APP_VERSION} — 运行 {running}/{self.window_count}")

    def _update_action_buttons(self) -> None:
        if self.armed:
            for btn in (
                self.btn_add_person,
                self.btn_import_people,
                self.btn_export_people,
                self.btn_auto_assign,
                self.btn_edit_person,
                self.btn_del_person,
                self.btn_assign,
                self.btn_open_slot,
                self.btn_close_slot,
                self.btn_focus_slot,
                self.btn_reload_slot,
                self.btn_clear_assign,
                self.btn_launch_all,
                self.btn_arrange,
                self.btn_close_all,
            ):
                btn.state(["disabled"])
            return
        for btn in (
            self.btn_add_person,
            self.btn_import_people,
            self.btn_export_people,
            self.btn_auto_assign,
        ):
            btn.state(["!disabled"])
        has_person = self.selected_person_id is not None and not self.busy
        self.btn_edit_person.state(["!disabled"] if has_person else ["disabled"])
        self.btn_del_person.state(["!disabled"] if has_person else ["disabled"])
        self.btn_assign.state(["!disabled"] if has_person else ["disabled"])

        slot = self.slots[self.selected_slot] if self.selected_slot is not None else None
        running = bool(slot and slot.hwnd and slot.state in (STATE_RUNNING, STATE_CLOSING))
        self.btn_open_slot.state(["disabled"] if (not slot or running or self.busy) else ["!disabled"])
        self.btn_close_slot.state(["!disabled"] if (slot and slot.hwnd and not self.busy) else ["disabled"])
        self.btn_focus_slot.state(["!disabled"] if (running and not self.busy) else ["disabled"])
        self.btn_reload_slot.state(["!disabled"] if (running and not self.busy) else ["disabled"])
        self.btn_clear_assign.state(
            ["!disabled"] if (slot and slot.person_id and not running and not self.busy) else ["disabled"]
        )
        for btn in (self.btn_launch_all, self.btn_arrange, self.btn_close_all):
            btn.state(["disabled"] if self.busy else ["!disabled"])

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = ["disabled"] if busy else ["!disabled"]
        for btn in (self.btn_launch_all, self.btn_arrange, self.btn_close_all):
            btn.state(state)
        self.count_combo.state(["disabled"] if busy else ["!disabled"])
        if hasattr(self, "edge_mode_combo"):
            self.edge_mode_combo.state(["disabled"] if busy else ["!disabled"])
            self.compat_gpu_chk.state(["disabled"] if busy else ["!disabled"])
        if hasattr(self, "trigger_mode_combo"):
            self.trigger_mode_combo.state(["disabled"] if busy else ["!disabled"])
        self._update_action_buttons()
        if hasattr(self, "btn_arm_click"):
            self._update_click_buttons()

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)

    # ------------------------------------------------------------------
    # 北京时间 / 定时点击界面
    # ------------------------------------------------------------------

    def _start_beijing_clock(self) -> None:
        self._tick_beijing_clock()

    def _tick_beijing_clock(self) -> None:
        if self._shutdown:
            return
        try:
            now = beijing_now()
            self.beijing_clock_label.configure(text=f"北京时间 {now:%Y-%m-%d %H:%M:%S}")
            tz_text, is_beijing = system_timezone_text()
            self.tz_status_label.configure(
                text=tz_text,
                foreground=COLOR_OK if is_beijing else COLOR_WARN,
            )
            if self.armed and self.armed_job:
                remain = self.armed_job.target_epoch - now.timestamp()
                self.countdown_var.set(format_countdown(remain))
        except Exception:
            LOG.exception("刷新北京时间失败")
        finally:
            if not self._shutdown:
                self._clock_after_id = self.root.after(200, self._tick_beijing_clock)

    def _set_click_one_minute(self) -> None:
        if self.armed:
            return
        self.target_time_var.set((beijing_now() + timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S"))
        if self._trigger_mode() == "fill":
            self.click_status_var.set("已设为 1 分钟后，到点自动进入填写页并填写（不提交）。")
        else:
            self.click_status_var.set("已设为 1 分钟后，请确认页面已经填好并取点。")
        self._save_click_target_time()

    def _trigger_mode(self) -> str:
        return TRIGGER_MODE_BY_LABEL.get(self.trigger_mode_var.get().strip(), "time")

    def _on_trigger_mode_changed(self, _event: Any = None) -> None:
        try:
            cfg = self.config.setdefault("click", {})
            cfg["trigger_mode"] = self._trigger_mode()
            self._save_config()
            if hasattr(self, "confirm_filled_chk"):
                if self._trigger_mode() == "fill":
                    self.confirm_filled_chk.configure(text="一键填写无需勾选（只点进入按钮，不点提交）")
                else:
                    self.confirm_filled_chk.configure(text="我已手动填好信息，页面停在目标状态")
            if self._trigger_mode() == "fill":
                self._set_status(
                    "一键填写：到目标时间等待进入按钮可点后点击一次，再扫描填写姓名/身份证号/手机号；绝不点击提交。"
                )
                self.click_status_var.set(
                    "一键填写：到点等进入按钮可点后点击一次，再扫描填写（不提交）。"
                )
            else:
                self._set_status("定时点击：到目标时间点击一次。")
                self.click_status_var.set("定时点击：先手动填好并取点，到目标时间点击一次。")
            self._update_point_rows_for_mode()
            self._refresh_click_ready()
        except Exception:
            LOG.exception("保存触发方式失败")

    def _save_click_target_time(self) -> None:
        try:
            cfg = self.config.setdefault("click", {})
            cfg["target_time"] = self.target_time_var.get().strip()
            cfg["trigger_mode"] = self._trigger_mode()
            self._save_config()
        except Exception:
            LOG.exception("保存执行时间失败")

    def _current_click_slot(self) -> Optional[WindowSlot]:
        if self.selected_slot is not None:
            slot = self.slots[self.selected_slot]
            if slot.state == STATE_RUNNING and (slot.cdp or slot.normal):
                return slot
        for slot in self.slots:
            if slot.state == STATE_RUNNING and (slot.cdp or slot.normal):
                return slot
        return None

    def _click_coords(self) -> Optional[tuple[int, int]]:
        try:
            x = int(float(self.click_x_var.get().strip()))
            y = int(float(self.click_y_var.get().strip()))
        except Exception:
            return None
        return (x, y)

    def _fill_click_config(self, step: int) -> dict:
        click_cfg = self.config.get("click", {}) or {}
        return dict(click_cfg.get(f"fill_click{step}") or {})

    def _fill_click_coords(self, step: int) -> Optional[tuple[int, int]]:
        try:
            x = int(float(getattr(self, f"fill{step}_x_var").get().strip()))
            y = int(float(getattr(self, f"fill{step}_y_var").get().strip()))
            return (x, y)
        except Exception:
            pass
        cfg = self._fill_click_config(step)
        try:
            x = int(float(cfg.get("x")))
            y = int(float(cfg.get("y")))
        except Exception:
            return None
        return (x, y)

    def _capture_scroll_containers(self, slot: WindowSlot) -> list[list[float]]:
        """记录页面内部的滚动容器（工行的预约列表在 div.main 里滚动，不是 window）。"""
        expr = """(() => {
            const list = [...document.querySelectorAll('*')].filter(e => {
                const s = getComputedStyle(e);
                return /^(auto|scroll|overlay)$/.test(s.overflowY) && e.scrollHeight > e.clientHeight + 5;
            });
            list.sort((a, b) => b.scrollHeight - a.scrollHeight);
            return JSON.stringify(list.map(e => [Number(e.scrollTop) || 0, Number(e.scrollLeft) || 0]));
        })()"""
        try:
            value = slot.cdp.evaluate(expr, timeout=2.0)
            data = json.loads(value) if isinstance(value, str) else value
            if isinstance(data, list):
                return [[float(x[0]), float(x[1])] for x in data if isinstance(x, (list, tuple)) and len(x) >= 2]
        except Exception:
            LOG.exception("记录页面内部滚动位置失败")
        return []

    def _save_fill_click_config(
        self,
        step: int,
        x: int,
        y: int,
        desc: dict,
        zoom: str = "",
        scroll_containers: Optional[list[list[float]]] = None,
    ) -> None:
        cfg = self.config.setdefault("click", {})
        cfg[f"fill_click{step}"] = {
            "x": int(x),
            "y": int(y),
            "viewport_w": int(desc.get("width", 0) or 0),
            "viewport_h": int(desc.get("height", 0) or 0),
            "scroll_x": float(desc.get("scrollX", 0) or 0),
            "scroll_y": float(desc.get("scrollY", 0) or 0),
            "target_desc": describe_element(desc),
            "target_sig": element_signature(desc),
            "zoom": str(zoom or ""),
            "scroll_containers": list(scroll_containers or []),
        }
        cfg["target_time"] = self.target_time_var.get().strip()
        cfg["trigger_mode"] = self._trigger_mode()
        self._save_config()

    def _save_click_config(self, x: int, y: int, desc: dict) -> None:
        cfg = self.config.setdefault("click", {})
        cfg["x"] = int(x)
        cfg["y"] = int(y)
        cfg["viewport_w"] = int(desc.get("width", 0) or 0)
        cfg["viewport_h"] = int(desc.get("height", 0) or 0)
        cfg["scroll_x"] = float(desc.get("scrollX", 0) or 0)
        cfg["scroll_y"] = float(desc.get("scrollY", 0) or 0)
        cfg["target_desc"] = describe_element(desc)
        cfg["target_sig"] = element_signature(desc)
        cfg["target_time"] = self.target_time_var.get().strip()
        cfg["mode"] = "cdp"
        cfg["trigger_mode"] = self._trigger_mode()
        self._save_config()

    def _sync_fill_layout_to_others(
        self,
        source_slot: WindowSlot,
        zoom: str,
        scroll_x: float,
        scroll_y: float,
        scroll_containers: Optional[list[list[float]]] = None,
    ) -> int:
        """取点后把选中窗口的缩放、window 滚动和页面内部滚动同步到其他窗口。"""
        zoom_text = str(zoom or "1")
        states = json.dumps(list(scroll_containers or []))
        js = (
            f"document.body.style.zoom={json.dumps(zoom_text)};"
            f"window.scrollTo({float(scroll_x)}, {float(scroll_y)});"
            "(() => {"
            " const states = " + states + ";"
            " const list = [...document.querySelectorAll('*')].filter(e => {"
            "   const s = getComputedStyle(e);"
            "   return /^(auto|scroll|overlay)$/.test(s.overflowY) && e.scrollHeight > e.clientHeight + 5;"
            " });"
            " list.sort((a, b) => b.scrollHeight - a.scrollHeight);"
            " list.forEach((e, i) => { if (states[i]) { e.scrollTop = states[i][0]; e.scrollLeft = states[i][1]; } });"
            " return list.length;"
            "})()"
        )
        done = 0
        for other in self.slots:
            if other is source_slot or other.state != STATE_RUNNING or not other.cdp:
                continue
            try:
                other.cdp.evaluate(js, timeout=2.0)
                done += 1
            except Exception:
                LOG.exception("同步缩放/滚动失败：窗口 %d", other.index + 1)
        return done

    def _reset_click_point(self, reason: str = "") -> None:
        try:
            self.click_x_var.set("")
            self.click_y_var.set("")
            self.target_desc_var.set("尚未取点")
            cfg = self.config.setdefault("click", {})
            cfg["x"] = None
            cfg["y"] = None
            cfg["viewport_w"] = None
            cfg["viewport_h"] = None
            cfg["target_desc"] = ""
            cfg["target_sig"] = ""
            cfg["scroll_x"] = 0
            cfg["scroll_y"] = 0
            cfg["mode"] = ""
            for step in (1,):
                cfg.pop(f"fill_click{step}", None)
                getattr(self, f"fill{step}_x_var").set("")
                getattr(self, f"fill{step}_y_var").set("")
                getattr(self, f"fill{step}_desc_var").set("尚未取点")
            cfg.pop("fill_click2", None)
            self._save_config()
            self._refresh_click_ready()
            if reason:
                self._set_status(reason)
        except Exception:
            LOG.exception("清除点击坐标失败")

    def _pick_fill_click_point(self, step: int) -> None:
        if self.armed or self.busy:
            return
        if self.edge_mode == EDGE_MODE_NORMAL:
            messagebox.showwarning(
                "普通模式不支持一键填写",
                "一键填写需要 CDP 页面，普通窗口模式无法扫描/填写表单。",
                parent=self.root,
            )
            return
        slot = self._current_click_slot()
        if not slot or not slot.cdp or not slot.cdp_ready:
            messagebox.showwarning(
                "窗口未就绪",
                "请先选中一个运行中、支持定时点击的窗口。\n"
                "然后在该窗口显示要点击的按钮后再取点。",
                parent=self.root,
            )
            return
        title = "进入填写页"
        while True:
            try:
                try:
                    slot.cdp.request("Page.bringToFront", timeout=2.0)
                except Exception:
                    pass
                if slot.hwnd:
                    focus_window(slot.hwnd)
                self.root.update_idletasks()
                time.sleep(0.15)
                png, css_w, css_h = slot.cdp.screenshot()
            except Exception as exc:
                messagebox.showerror(
                    "截图失败",
                    f"无法获取窗口 {slot.index + 1} 的页面截图：\n{exc}",
                    parent=self.root,
                )
                return
            dlg = PointPickerDialog(
                self.root, png, css_w, css_h, f"窗口 {slot.index + 1} · {title}"
            )
            self.root.wait_window(dlg)
            if dlg.result:
                break
            if dlg.retry:
                continue
            return
        x, y = dlg.result
        try:
            desc = slot.cdp.describe_point(x, y)
        except Exception:
            desc = {"ok": False, "width": css_w, "height": css_h}
        try:
            zoom_text = str(
                slot.cdp.evaluate(
                    "document.body.style.zoom || getComputedStyle(document.body).zoom || '1'",
                    timeout=2.0,
                )
                or "1"
            )
        except Exception:
            zoom_text = "1"
        scroll_containers = self._capture_scroll_containers(slot)
        self._save_fill_click_config(step, x, y, desc, zoom_text, scroll_containers)
        synced = self._sync_fill_layout_to_others(
            slot,
            zoom_text,
            float(desc.get("scrollX", 0) or 0),
            float(desc.get("scrollY", 0) or 0),
            scroll_containers,
        )
        self.fill1_x_var.set(str(x))
        self.fill1_y_var.set(str(y))
        self.fill1_desc_var.set(
            f"{describe_element(desc)} · 可视区 {css_w}×{css_h}"
            if desc.get("ok")
            else f"未知元素 · 可视区 {css_w}×{css_h}"
        )
        self.click_status_var.set(
            f"已取进入按钮位置：({x}, {y})，并同步其余 {synced} 个窗口的缩放/滚动。"
            "若再调整窗口/缩放/滚动，请重新取点；一键填写不会点击提交按钮。"
        )
        self._set_status(f"已取一键填写进入按钮位置：({x}, {y})；同步了 {synced} 个窗口")
        LOG.info("一键填写进入按钮取点：窗口 %d，(%d,%d)，%s；缩放=%s，同步其他窗口=%d", slot.index + 1, x, y, desc, zoom_text, synced)
        self._update_click_buttons()

    def _preview_fill_point(self, step: int) -> None:
        if self.armed or self.busy:
            return
        coords = self._fill_click_coords(step)
        if not coords:
            messagebox.showwarning(
                "缺少坐标", "请先取“进入填写页”按钮的位置。", parent=self.root
            )
            return
        x, y = coords
        slots = [s for s in self.slots if s.state == STATE_RUNNING and s.cdp]
        if not slots:
            messagebox.showwarning("没有就绪窗口", "当前没有运行中的 CDP 窗口。", parent=self.root)
            return
        ok = 0
        for slot in slots:
            try:
                if slot.cdp and slot.cdp.preview_point(x, y):
                    ok += 1
            except Exception:
                LOG.exception("预览一键填写红点失败：窗口 %d", slot.index + 1)
        self.click_status_var.set(
            f"已在 {ok}/{len(slots)} 个窗口显示第{step}次点击红点（约 2.5 秒）。"
        )
        self._set_status(self.click_status_var.get())

    def _pick_click_point(self) -> None:
        if self.armed or self.busy:
            return
        slot = self._current_click_slot()
        if not slot or not (slot.cdp or slot.normal):
            messagebox.showwarning(
                "窗口未就绪",
                "请先在右侧窗口列表选中一个运行中的窗口。\n"
                "如果都显示“不支持”，请关闭窗口后用“启动全部窗口”重新打开。",
                parent=self.root,
            )
            return
        if self.edge_mode == EDGE_MODE_NORMAL:
            if not slot.hwnd or not user32.IsWindow(slot.hwnd):
                messagebox.showwarning("窗口已关闭", "该普通窗口已经关闭，请重新打开。", parent=self.root)
                return
            try:
                png, w, h = capture_window_png(slot.hwnd)
            except Exception as exc:
                messagebox.showerror(
                    "截图失败",
                    f"无法截取普通窗口 {slot.index + 1}：\n{exc}\n\n"
                    "请保持窗口可见、不要最小化；被遮挡时可先点“置前”。",
                    parent=self.root,
                )
                return
            dlg = PointPickerDialog(self.root, png, w, h, f"窗口 {slot.index + 1}（普通）")
            self.root.wait_window(dlg)
            if not dlg.result:
                return
            x, y = dlg.result
            self.click_x_var.set(str(x))
            self.click_y_var.set(str(y))
            self.target_desc_var.set(f"普通窗口坐标 · 窗口 {w}×{h}")
            cfg = self.config.setdefault("click", {})
            cfg["x"] = int(x)
            cfg["y"] = int(y)
            cfg["viewport_w"] = int(w)
            cfg["viewport_h"] = int(h)
            cfg["scroll_x"] = 0
            cfg["scroll_y"] = 0
            cfg["target_desc"] = "普通窗口坐标"
            cfg["target_sig"] = "normal"
            cfg["mode"] = "normal"
            cfg["target_time"] = self.target_time_var.get().strip()
            self._save_config()
            self.click_status_var.set(f"已取点：({x}, {y})（普通窗口，按窗口左上角计算）")
            self._set_status(f"已从普通窗口 {slot.index + 1} 取点：({x}, {y})")
            LOG.info("普通窗口取点：窗口 %d，坐标 (%d,%d)，窗口 %dx%d", slot.index + 1, x, y, w, h)
            self._update_window_row(slot.index)
            self._refresh_windows_tree()
            self._refresh_click_ready()
            self._update_click_buttons()
            return
        while True:
            try:
                # 后台标签页/被遮挡的 Edge 窗口偶尔会截出空白；
                # 截图前先把页面和窗口置前，强制一次绘制。
                try:
                    slot.cdp.request("Page.bringToFront", timeout=2.0)
                except Exception:
                    pass
                if slot.hwnd:
                    focus_window(slot.hwnd)
                self.root.update_idletasks()
                time.sleep(0.15)
                png, css_w, css_h = slot.cdp.screenshot()
            except Exception as exc:
                messagebox.showerror(
                    "截图失败", f"无法获取窗口 {slot.index + 1} 的页面截图：\n{exc}", parent=self.root
                )
                return
            dlg = PointPickerDialog(self.root, png, css_w, css_h, f"窗口 {slot.index + 1}")
            self.root.wait_window(dlg)
            if dlg.result:
                break
            if dlg.retry:
                continue
            return
        x, y = dlg.result
        try:
            desc = slot.cdp.describe_point(x, y)
        except Exception:
            desc = {"ok": False, "width": css_w, "height": css_h}
        self.click_x_var.set(str(x))
        self.click_y_var.set(str(y))
        self.target_desc_var.set(
            f"{describe_element(desc)} · 可视区 {css_w}×{css_h}" if desc.get("ok") else f"未知元素 · 可视区 {css_w}×{css_h}"
        )
        self._save_click_config(x, y, desc)
        self.click_status_var.set(f"已取点：({x}, {y})，请先点“预览红点”确认位置。")
        self._set_status(f"已从窗口 {slot.index + 1} 取点：({x}, {y})")
        LOG.info("取点：窗口 %d，坐标 (%d,%d)，%s", slot.index + 1, x, y, self.target_desc_var.get())
        self._update_click_buttons()

    def _preview_click_point(self) -> None:
        if self.armed or self.busy:
            return
        coords = self._click_coords()
        if not coords:
            messagebox.showwarning("缺少坐标", "请先“从窗口截图取点”，或手动填写 X/Y。", parent=self.root)
            return
        x, y = coords
        if self.edge_mode == EDGE_MODE_NORMAL:
            slots = [s for s in self.slots if s.normal and s.state == STATE_RUNNING and s.hwnd]
            if not slots:
                messagebox.showwarning("没有就绪窗口", "当前没有运行中的普通窗口。", parent=self.root)
                return
            ok = 0
            for slot in slots:
                lx, ly, lw, lh = get_window_rect(slot.hwnd)
                px, py, pw, ph = normal_window_rect(slot.hwnd)
                if not (0 <= x < pw and 0 <= y < ph) or not lw or not lh:
                    continue
                sx = lx + int(x * lw / max(1, pw))
                sy = ly + int(y * lh / max(1, ph))
                try:
                    top_win = tk.Toplevel(self.root)
                    top_win.overrideredirect(True)
                    top_win.attributes("-topmost", True)
                    top_win.configure(bg="#e11d48")
                    top_win.geometry(f"22x22+{sx - 11}+{sy - 11}")
                    top_win.after(2000, top_win.destroy)
                    ok += 1
                except Exception:
                    LOG.exception("普通窗口预览失败：窗口 %d", slot.index + 1)
            self.click_status_var.set(f"已在 {ok}/{len(slots)} 个普通窗口显示红点（约 2 秒）。")
            self._set_status(self.click_status_var.get())
            return
        slots = [s for s in self.slots if s.cdp and s.state == STATE_RUNNING]
        if not slots:
            messagebox.showwarning("没有就绪窗口", "当前没有可预览的定时点击窗口。", parent=self.root)
            return
        ok = 0
        for slot in slots:
            try:
                if slot.cdp and slot.cdp.preview_point(x, y):
                    ok += 1
            except Exception:
                LOG.exception("预览红点失败：窗口 %d", slot.index + 1)
        self.click_status_var.set(f"已在 {ok}/{len(slots)} 个窗口显示红点（约 2.5 秒）。")
        self._set_status(self.click_status_var.get())

    def _collect_participants(self, check_target: bool = True) -> tuple[list[ClickParticipant], list[str]]:
        coords = self._click_coords()
        if not coords:
            return [], ["还没有设置点击坐标"]
        x, y = coords
        cfg = self.config.get("click", {}) or {}
        viewport = (
            int(cfg.get("viewport_w") or 0),
            int(cfg.get("viewport_h") or 0),
        )
        scroll = (float(cfg.get("scroll_x") or 0), float(cfg.get("scroll_y") or 0))
        sig = str(cfg.get("target_sig", "") or "")
        target_desc = str(cfg.get("target_desc", "") or "")
        expected_url = self.url_var.get().strip()
        expected_host = (urlparse(expected_url).hostname or "").lower()
        participants: list[ClickParticipant] = []
        errors: list[str] = []
        for slot in self.slots:
            person = self.person_for_slot(slot.index)
            label = f"窗口 {slot.index + 1}" + (f"（{person.get('name', '')}）" if person else "")
            if slot.state != STATE_RUNNING:
                if slot.person_id:
                    errors.append(f"{label}：窗口未运行")
                continue
            if not slot.cdp or not slot.cdp_ready:
                errors.append(f"{label}：不支持定时点击（请重新打开窗口）")
                continue
            part = ClickParticipant(
                slot_index=slot.index,
                page=slot.cdp,
                x=x,
                y=y,
                target_desc=target_desc,
                target_sig=sig,
                viewport=viewport,
                scroll=scroll,
                url=expected_url,
            )
            if not check_target:
                participants.append(part)
                continue
            issues, state, desc = precheck_participant(part)
            if state:
                host = (urlparse(str(state.get("url", ""))).hostname or "").lower()
                if expected_host and not page_host_equivalent(expected_host, host):
                    issues.append(f"页面域名不是预约网址（{host or '空白页'}）")
                slot.page_url = str(state.get("url", ""))
                slot.viewport = (int(state.get("width", 0)), int(state.get("height", 0)))
                slot.scroll = (float(state.get("scrollX", 0)), float(state.get("scrollY", 0)))
            if issues:
                errors.append(f"{label}：" + "；".join(issues))
            else:
                participants.append(part)
                self.target_desc_var.set(f"{describe_element(desc)} · 可视区 {part.viewport[0]}×{part.viewport[1]}")
        return participants, errors

    def _arm_click(self) -> None:
        if self.armed or self.busy:
            return
        if self._trigger_mode() == "fill":
            self._arm_fill()
            return
        if not self.confirm_filled_var.get():
            messagebox.showwarning(
                "请先确认",
                "请先勾选“我已手动填好信息，页面停在目标状态”。\n"
                "程序不会替你填写任何表单。",
                parent=self.root,
            )
            return
        try:
            target = parse_beijing_time(self.target_time_var.get())
        except Exception as exc:
            messagebox.showwarning("时间格式", str(exc), parent=self.root)
            return
        now = beijing_now()
        remain = target.timestamp() - now.timestamp()
        if remain < 5:
            messagebox.showwarning(
                "时间太近",
                f"执行时间必须至少比现在晚 5 秒。\n当前北京时间：{beijing_text(now)}\n目标：{beijing_text(target)}",
                parent=self.root,
            )
            return
        if not self._click_coords():
            messagebox.showwarning("缺少坐标", "请先“从窗口截图取点”，或手动填写 X/Y。", parent=self.root)
            return
        if self.edge_mode == EDGE_MODE_NORMAL:
            self._arm_normal_click(target, remain)
            return
        participants, errors = self._collect_participants(check_target=True)
        if not participants:
            messagebox.showerror(
                "没有可执行窗口",
                "所有窗口都没有准备好：\n\n" + "\n".join(errors[:8]),
                parent=self.root,
            )
            return
        if errors:
            detail = "\n".join(errors[:8])
            if not messagebox.askyesno(
                "部分窗口未就绪",
                f"以下窗口不会参与本次点击：\n{detail}\n\n"
                f"仍然只对 {len(participants)} 个就绪窗口执行吗？",
                parent=self.root,
            ):
                return
        x, y = self._click_coords() or (0, 0)
        if not messagebox.askyesno(
            "确认定时点击",
            f"触发方式：模式1 定时点击（到目标时间点击你取的按钮）\n"
            f"执行时间（北京时间）：{beijing_text(target, millis=True)}\n"
            f"点击位置：X={x}  Y={y}\n"
            f"参与窗口：{len(participants)} 个\n\n"
            "每个窗口会真实点击一次，可能直接提交预约。\n"
            "确定准备执行吗？",
            parent=self.root,
        ):
            return
        self._save_click_target_time()
        for part in participants:
            self.slots[part.slot_index].click_state = "就绪"
            self._update_window_row(part.slot_index)
        job = TimedClickJob(participants, target, self.event_queue, LOG)
        self.armed_job = job
        self.armed = True
        self._set_armed(True)
        self.countdown_var.set(format_countdown(remain))
        self.click_status_var.set(f"已准备，等待 {beijing_text(target, millis=True)}")
        self._set_status(
            f"定时点击已准备：{beijing_text(target, millis=True)}，{len(participants)} 个窗口"
        )
        job.start()

    def _collect_fill_participants(self) -> tuple[list[FillParticipant], list[str]]:
        expected_url = self.url_var.get().strip()
        expected_host = (urlparse(expected_url).hostname or "").lower()
        c1 = self._fill_click_config(1)
        c1_xy = self._fill_click_coords(1)
        if not c1_xy:
            return [], ["还没有设置一键填写的进入按钮位置（进入填写页）"]
        viewport = (
            int(c1.get("viewport_w") or 0),
            int(c1.get("viewport_h") or 0),
        )
        icbc_options: dict = {}
        if "icbc.com.cn" in expected_host:
            icbc_options = self._icbc_fill_options()
            if not all(
                icbc_options.get(k, "").strip()
                for k in ("province", "city", "county", "branch", "quantity")
            ):
                return [], [
                    "工行一键填写需要先设置：省、市、区县、网点、预约数量（默认10）；兑换日期自动选首日"
                ]
        participants: list[FillParticipant] = []
        errors: list[str] = []
        for slot in self.slots:
            person = self.person_for_slot(slot.index)
            label = f"窗口 {slot.index + 1}" + (f"（{person.get('name', '')}）" if person else "")
            if slot.state != STATE_RUNNING:
                if slot.person_id:
                    errors.append(f"{label}：窗口未运行")
                continue
            if not slot.cdp or not slot.cdp_ready:
                errors.append(f"{label}：不支持一键填写（请重新打开窗口）")
                continue
            if not person:
                errors.append(f"{label}：未分配预约人")
                continue
            name = str(person.get("name", "") or "").strip()
            id_number = str(person.get("id_number", "") or "").strip()
            if not name or not id_number:
                errors.append(f"{label}：预约人缺少姓名或身份证号")
                continue
            if expected_host:
                try:
                    state = slot.cdp.get_state(timeout=2.0)
                    host = (urlparse(str(state.get("url", ""))).hostname or "").lower()
                    if not page_host_equivalent(expected_host, host):
                        errors.append(f"{label}：页面域名不是预约网址（{host or '空白页'}）")
                        continue
                    slot.page_url = str(state.get("url", ""))
                except Exception as exc:
                    errors.append(f"{label}：无法读取页面（{exc}）")
                    continue
            participants.append(
                FillParticipant(
                    slot.index,
                    slot.cdp,
                    name,
                    id_number,
                    phone=str(person.get("phone", "") or "").strip(),
                    note=str(person.get("note", "") or "").strip(),
                    expected_url=expected_url,
                    click1=c1_xy,
                    click1_sig=str(c1.get("target_sig", "") or ""),
                    click1_scroll=(
                        float(c1.get("scroll_x") or 0),
                        float(c1.get("scroll_y") or 0),
                    ),
                    viewport=viewport,
                    zoom=str(c1.get("zoom", "") or ""),
                    scroll_containers=tuple(
                        (float(pair[0]), float(pair[1]))
                        for pair in (c1.get("scroll_containers") or [])
                        if isinstance(pair, (list, tuple)) and len(pair) >= 2
                    ),
                    icbc_options=dict(icbc_options),
                )
            )
        return participants, errors

    def _arm_fill(self) -> None:
        if self.edge_mode == EDGE_MODE_NORMAL:
            messagebox.showwarning(
                "普通模式不支持一键填写",
                "一键填写需要读取页面 DOM，只能在“共用模式”或“独立配置”下使用。\n"
                "请切换 Edge 登录方式，或继续使用“定时点击（到点）”。",
                parent=self.root,
            )
            return
        self._save_icbc_settings()
        try:
            target = parse_beijing_time(self.target_time_var.get())
        except Exception as exc:
            messagebox.showwarning("时间格式", str(exc), parent=self.root)
            return
        now = beijing_now()
        remain = target.timestamp() - now.timestamp()
        if remain < 5:
            messagebox.showwarning(
                "时间太近",
                f"执行时间必须至少比现在晚 5 秒。\n当前北京时间：{beijing_text(now)}\n目标：{beijing_text(target)}",
                parent=self.root,
            )
            return
        participants, errors = self._collect_fill_participants()
        if not participants:
            messagebox.showerror(
                "没有可填写窗口",
                "所有窗口都没有准备好：\n\n" + "\n".join(errors[:8]),
                parent=self.root,
            )
            return
        if errors:
            if not messagebox.askyesno(
                "部分窗口未就绪",
                "以下窗口不会参与本次填写：\n"
                + "\n".join(errors[:8])
                + f"\n\n仍然只对 {len(participants)} 个就绪窗口执行吗？",
                parent=self.root,
            ):
                return
        extra_line = ""
        if participants and participants[0].icbc_options:
            ic = participants[0].icbc_options
            extra_line = (
                f"工行网点：{ic.get('province', '')}{ic.get('city', '')}"
                f"{ic.get('county', '')}{ic.get('branch', '')}\n"
                f"兑换日期：首日；预约数量：{ic.get('quantity', '10')}\n"
            )
        if not messagebox.askyesno(
            "确认一键填写",
            f"触发方式：一键填写（到点点击进入页一次，自动填表；不提交）\n"
            f"执行时间（北京时间）：{beijing_text(target, millis=True)}\n"
            f"参与窗口：{len(participants)} 个\n"
            f"{extra_line}"
            f"\n到点会等待“未开始/灰色/不可点”的进入按钮变成可点，点击进入填写页一次；\n"
            "然后扫描页面并填写姓名、身份证号、手机号。\n"
            "绝不会点击“预约/提交”，也不会绕过验证码、短信或人脸核验。\n"
            "填写后请在每个窗口人工核对并点击提交。\n\n"
            "确定准备执行吗？",
            parent=self.root,
        ):
            return
        self._save_click_target_time()
        for part in participants:
            self.slots[part.slot_index].click_state = "待填写"
            self._update_window_row(part.slot_index)
        job = TimedFillJob(participants, target, self.event_queue, LOG)
        self.armed_job = job
        self.armed = True
        self._set_armed(True)
        self.countdown_var.set(format_countdown(remain))
        self.click_status_var.set(
            f"已准备，等待 {beijing_text(target, millis=True)} 点击进入页并填写（不提交）"
        )
        self._set_status(
            f"一键填写已准备：{beijing_text(target, millis=True)}，{len(participants)} 个窗口（到点自动点进入按钮）"
        )
        job.start()

    def _collect_normal_participants(
        self,
    ) -> tuple[list[NormalClickParticipant], list[str]]:
        coords = self._click_coords()
        if not coords:
            return [], ["还没有设置点击坐标"]
        x, y = coords
        cfg = self.config.get("click", {}) or {}
        viewport = (
            int(cfg.get("viewport_w") or 0),
            int(cfg.get("viewport_h") or 0),
        )
        participants: list[NormalClickParticipant] = []
        errors: list[str] = []
        for slot in self.slots:
            person = self.person_for_slot(slot.index)
            label = f"窗口 {slot.index + 1}" + (f"（{person.get('name', '')}）" if person else "")
            if slot.state != STATE_RUNNING:
                if slot.person_id:
                    errors.append(f"{label}：窗口未运行")
                continue
            if not slot.normal or not slot.hwnd or not user32.IsWindow(slot.hwnd):
                errors.append(f"{label}：不是运行中的普通窗口")
                continue
            left, top, width, height = normal_window_rect(slot.hwnd)
            if not (0 <= x < width and 0 <= y < height):
                errors.append(f"{label}：坐标 ({x},{y}) 超出窗口 {width}×{height}")
                continue
            if (
                viewport[0]
                and viewport[1]
                and (
                    abs(width - viewport[0]) > 6
                    or abs(height - viewport[1]) > 6
                )
            ):
                errors.append(
                    f"{label}：窗口大小变化（{width}×{height}，取点时 {viewport[0]}×{viewport[1]}）"
                )
                continue
            participants.append(
                NormalClickParticipant(
                    slot_index=slot.index,
                    hwnd=slot.hwnd,
                    x=x,
                    y=y,
                    rect=(left, top, width, height),
                    label=label,
                )
            )
        return participants, errors

    def _arm_normal_click(self, target: datetime, remain: float) -> None:
        participants, errors = self._collect_normal_participants()
        if not participants:
            messagebox.showerror(
                "没有可执行窗口",
                "所有窗口都没有准备好：\n\n" + "\n".join(errors[:8]),
                parent=self.root,
            )
            return
        if errors:
            if not messagebox.askyesno(
                "部分窗口未就绪",
                "以下窗口不会参与本次点击：\n"
                + "\n".join(errors[:8])
                + f"\n\n仍然只对 {len(participants)} 个就绪窗口执行吗？",
                parent=self.root,
            ):
                return
        x, y = self._click_coords() or (0, 0)
        if not messagebox.askyesno(
            "确认普通窗口点击",
            f"执行时间（北京时间）：{beijing_text(target, millis=True)}\n"
            f"点击位置：X={x}  Y={y}（相对每个窗口左上角）\n"
            f"参与窗口：{len(participants)} 个\n\n"
            "普通窗口模式会逐个把窗口置前并移动鼠标点击，\n"
            "9 个窗口预计 0.5～2 秒，期间请不要动鼠标/切换窗口。\n"
            "程序无法校验网页按钮，只按截图坐标点击。\n\n"
            "确定准备执行吗？",
            parent=self.root,
        ):
            return
        self._save_click_target_time()
        for part in participants:
            self.slots[part.slot_index].click_state = "等待"
            self._update_window_row(part.slot_index)
        job = NormalClickJob(participants, target, self.event_queue, LOG)
        self.armed_job = job
        self.armed = True
        self._set_armed(True)
        self.countdown_var.set(format_countdown(remain))
        self.click_status_var.set(f"已准备（普通窗口），等待 {beijing_text(target, millis=True)}")
        self._set_status(
            f"定时点击已准备（普通窗口，顺序点击）：{beijing_text(target, millis=True)}，{len(participants)} 个窗口"
        )
        job.start()

    def _cancel_click(self) -> None:
        if self.armed_job:
            if self.armed_job.cancel("用户取消"):
                self.click_status_var.set("已请求取消，等待任务停止…")
            else:
                self.click_status_var.set("已到执行时刻，无法取消，请观察各窗口结果。")
        else:
            self._set_armed(False)
            self.click_status_var.set("当前没有等待中的定时点击。")

    def _set_armed(self, active: bool) -> None:
        self.armed = active
        self.btn_arm_click.state(["disabled"] if active else ["!disabled"])
        self.btn_cancel_click.state(["!disabled"] if active else ["disabled"])
        self.btn_pick_point.state(["disabled"] if (active or self.busy) else ["!disabled"])
        self.btn_preview_point.state(["disabled"] if (active or self.busy) else ["!disabled"])
        for name in ("btn_pick_fill1", "btn_preview_fill1"):
            btn = getattr(self, name, None)
            if btn is not None:
                btn.state(["disabled"] if (active or self.busy) else ["!disabled"])
        self.count_combo.state(["disabled"] if (active or self.busy) else ["!disabled"])
        self.url_entry.state(["disabled"] if active else ["!disabled"])
        if hasattr(self, "edge_mode_combo"):
            self.edge_mode_combo.state(["disabled"] if active else ["!disabled"])
            self.compat_gpu_chk.state(["disabled"] if active else ["!disabled"])
        if hasattr(self, "trigger_mode_combo"):
            self.trigger_mode_combo.state(["disabled"] if active else ["!disabled"])
        self._update_action_buttons()
        self._refresh_click_ready()

    def _update_click_buttons(self) -> None:
        if not hasattr(self, "btn_arm_click"):
            return
        if self.armed:
            self.btn_arm_click.state(["disabled"])
            self.btn_cancel_click.state(["!disabled"])
            return
        self.btn_cancel_click.state(["disabled"])
        self.btn_arm_click.state(["disabled"] if self.busy else ["!disabled"])
        self.btn_pick_point.state(["disabled"] if self.busy else ["!disabled"])
        self.btn_preview_point.state(["disabled"] if self.busy else ["!disabled"])
        for name in ("btn_pick_fill1", "btn_preview_fill1"):
            btn = getattr(self, name, None)
            if btn is not None:
                btn.state(["disabled"] if self.busy else ["!disabled"])
        self._refresh_click_ready()

    def _refresh_click_ready(self) -> None:
        running = sum(1 for s in self.slots if s.state == STATE_RUNNING)
        if self._trigger_mode() == "fill":
            ready = sum(1 for s in self.slots if s.state == STATE_RUNNING and s.cdp_ready)
            if self.edge_mode == EDGE_MODE_NORMAL:
                self.click_ready_var.set("普通窗口模式不支持一键填写（需 CDP）")
            elif self.armed:
                self.click_ready_var.set(f"已锁定 · {ready}/{running} 窗口待填写")
            elif not self._fill_click_coords(1):
                self.click_ready_var.set("一键填写需先取进入按钮位置")
            elif running:
                self.click_ready_var.set(f"{ready}/{running} 窗口可一键填写")
            else:
                self.click_ready_var.set("没有运行中的窗口")
            return
        if self.edge_mode == EDGE_MODE_NORMAL:
            ready = sum(1 for s in self.slots if s.state == STATE_RUNNING and s.normal and s.hwnd)
            if self.armed:
                self.click_ready_var.set(f"已锁定 · {ready}/{running} 普通窗口")
            elif not self._click_coords():
                self.click_ready_var.set("尚未取点")
            elif running:
                self.click_ready_var.set(f"{ready}/{running} 普通窗口可顺序点击")
            else:
                self.click_ready_var.set("没有运行中的窗口")
            return
        ready = sum(1 for s in self.slots if s.state == STATE_RUNNING and s.cdp_ready)
        if self.armed:
            self.click_ready_var.set(f"已锁定 · {ready}/{running} 就绪")
        elif not self._click_coords():
            self.click_ready_var.set("尚未取点")
        elif running:
            self.click_ready_var.set(f"{ready}/{running} 窗口可定时点击")
        else:
            self.click_ready_var.set("没有运行中的窗口")

    def _finish_click_job(self, countdown_text: str = "已结束") -> None:
        self.armed_job = None
        self.armed = False
        self._set_armed(False)
        self.countdown_var.set(countdown_text)
        self._refresh_click_ready()


    # ------------------------------------------------------------------
    # 选择与详情
    # ------------------------------------------------------------------

    def _on_person_select(self, _event: Any = None) -> None:
        if self._suppress_select:
            return
        sel = self.person_tree.selection()
        if not sel:
            return
        self._suppress_select = True
        try:
            self.window_tree.selection_remove(*self.window_tree.selection())
        finally:
            self._suppress_select = False
        self.selected_person_id = sel[0][2:]
        self.selected_slot = None
        self._render_detail()
        self._update_action_buttons()

    def _on_window_select(self, _event: Any = None) -> None:
        if self._suppress_select:
            return
        sel = self.window_tree.selection()
        if not sel:
            return
        self._suppress_select = True
        try:
            self.person_tree.selection_remove(*self.person_tree.selection())
        finally:
            self._suppress_select = False
        self.selected_slot = int(sel[0].split("_")[1])
        self.selected_person_id = None
        self._render_detail()
        self._update_action_buttons()

    def _person_tree_menu(self, event: tk.Event) -> None:
        iid = self.person_tree.identify_row(event.y)
        if not iid:
            return
        self._suppress_select = True
        try:
            self.person_tree.selection_set(iid)
            self.window_tree.selection_remove(*self.window_tree.selection())
        finally:
            self._suppress_select = False
        self.selected_person_id = iid[2:]
        self.selected_slot = None
        self._render_detail()
        self._update_action_buttons()

        menu = tk.Menu(self.root, tearoff=False)
        menu.add_command(label="编辑", command=self._edit_person)
        menu.add_command(label="删除", command=self._delete_person)
        menu.add_command(label="分配到窗口…", command=self._assign_selected_person)
        copy_menu = tk.Menu(menu, tearoff=False)
        for key, title in (("name", "姓名"), ("phone", "手机号"), ("id_number", "身份证号"), ("note", "备注")):
            copy_menu.add_command(
                label=f"复制{title}", command=lambda k=key: self._copy_person_field(k)
            )
        menu.add_cascade(label="复制", menu=copy_menu)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _window_tree_menu(self, event: tk.Event) -> None:
        iid = self.window_tree.identify_row(event.y)
        if not iid:
            return
        self._suppress_select = True
        try:
            self.window_tree.selection_set(iid)
            self.person_tree.selection_remove(*self.person_tree.selection())
        finally:
            self._suppress_select = False
        self.selected_slot = int(iid.split("_")[1])
        self.selected_person_id = None
        self._render_detail()
        self._update_action_buttons()

        slot = self.slots[self.selected_slot]
        running = bool(slot.hwnd and slot.state in (STATE_RUNNING, STATE_CLOSING))
        menu = tk.Menu(self.root, tearoff=False)
        menu.add_command(
            label="打开窗口" if not running else "切换到窗口",
            command=self._open_selected_slot if not running else self._focus_selected_slot,
        )
        menu.add_command(label="关闭窗口", command=self._close_selected_slot, state="normal" if slot.hwnd else "disabled")
        menu.add_command(label="刷新页面", command=self._reload_selected_slot, state="normal" if running else "disabled")
        menu.add_separator()
        menu.add_command(
            label="清除分配",
            command=self._clear_selected_assignment,
            state="normal" if (slot.person_id and not running) else "disabled",
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _current_detail(self) -> tuple[Optional[dict], Optional[WindowSlot]]:
        if self.selected_slot is not None:
            slot = self.slots[self.selected_slot]
            return (self.people_map().get(slot.person_id) if slot.person_id else None, slot)
        if self.selected_person_id:
            person = self.people_map().get(self.selected_person_id)
            return (person, self.slot_for_person(self.selected_person_id) if person else None)
        return (None, None)

    def _render_detail(self) -> None:
        person, slot = self._current_detail()
        self.detail_person = person
        self.detail_slot = slot
        if not hasattr(self, "selection_label_var"):
            return
        if slot:
            name = str(person.get("name", "")) if person else "未分配"
            self.selection_label_var.set(f"当前窗口：窗口 {slot.index + 1} · {name} · {slot.state}")
        elif person:
            assigned = self.slot_for_person(person["id"])
            where = f"已分配到窗口 {assigned.index + 1}" if assigned else "尚未分配窗口"
            self.selection_label_var.set(f"当前人员：{person.get('name', '')} · {where}")
        else:
            self.selection_label_var.set("当前未选择窗口")
        self._update_copy_panel(person)
        self._update_click_buttons()

    def _update_copy_panel(self, person: Optional[dict] = None) -> None:
        if not hasattr(self, "copy_value_vars"):
            return
        for key, var in self.copy_value_vars.items():
            value = str(person.get(key, "") or "") if person else ""
            var.set(value)
            btn = self.copy_buttons.get(key)
            if btn is not None:
                btn.state(["!disabled"] if value else ["disabled"])

    def _copy_person_field(self, key: str) -> None:
        labels = {"name": "姓名", "phone": "手机号", "id_number": "身份证号", "note": "备注"}
        var = getattr(self, "copy_value_vars", {}).get(key)
        value = var.get() if var is not None else ""
        if not value:
            self._set_status(f"{labels.get(key, key)}为空，没有可复制内容。")
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(value)
            self.root.update_idletasks()
            self._set_status(f"已复制{labels.get(key, key)}。")
            LOG.info("已复制选中人员的%s", labels.get(key, key))
        except Exception as exc:
            messagebox.showerror("复制失败", f"无法写入剪贴板：{exc}", parent=self.root)

    # ------------------------------------------------------------------
    # 人员管理
    # ------------------------------------------------------------------

    def _add_person(self) -> None:
        if self.busy or self.armed:
            return
        dlg = PersonDialog(self.root, "新增预约人")
        self.root.wait_window(dlg)
        if not dlg.result:
            return
        data = dlg.result
        if self._looks_duplicate(data):
            if not messagebox.askyesno(
                "可能重复",
                "已存在姓名相同且手机号或证件号相同的预约人。\n仍要添加吗？",
                parent=self.root,
            ):
                return
        data["id"] = uuid.uuid4().hex
        data["created_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.people.append(data)
        self._save_people()
        self.selected_person_id = data["id"]
        self.selected_slot = None
        self._refresh_people_tree()
        self._refresh_windows_tree()
        self._render_detail()
        self._update_counts()
        self._update_action_buttons()
        self._set_status(f"已新增预约人：{data['name']}")
        LOG.info("新增预约人：%s", data["name"])

    def _looks_duplicate(self, data: dict) -> bool:
        for p in self.people:
            if p.get("name", "").strip() != data.get("name", "").strip():
                continue
            same_phone = data.get("phone") and p.get("phone") == data.get("phone")
            same_id = data.get("id_number") and p.get("id_number") == data.get("id_number")
            if same_phone or same_id:
                return True
        return False

    def _edit_person(self) -> None:
        if self.busy or self.armed:
            return
        pid = self.selected_person_id
        if not pid:
            return
        person = self.people_map().get(pid)
        if not person:
            return
        dlg = PersonDialog(self.root, "编辑预约人", person)
        dlg._original = dict(person)  # type: ignore[attr-defined]
        self.root.wait_window(dlg)
        if not dlg.result:
            return
        old_name = person.get("name", "")
        person.update(dlg.result)
        self._save_people()
        self._refresh_people_tree()
        self._refresh_windows_tree()
        self._render_detail()
        self._set_status(f"已保存预约人：{person['name']}")
        LOG.info("编辑预约人：%s -> %s", old_name, person["name"])
        slot = self.slot_for_person(pid)
        if slot and slot.state == STATE_RUNNING and old_name != person["name"]:
            self._set_status("已保存；窗口标题会在下次重新打开该窗口时更新。")
            LOG.warning("预约人 %s 正在窗口 %d 运行，改名后需重开窗口才会更新标题", person["name"], slot.index + 1)

    def _delete_person(self) -> None:
        if self.busy or self.armed:
            return
        pid = self.selected_person_id
        if not pid:
            return
        person = self.people_map().get(pid)
        if not person:
            return
        slot = self.slot_for_person(pid)
        if slot and slot.state in (STATE_RUNNING, STATE_STARTING, STATE_CLOSING):
            messagebox.showwarning(
                "窗口正在运行",
                f"该预约人正在窗口 {slot.index + 1} 中使用。\n请先关闭该窗口，再删除。",
                parent=self.root,
            )
            return
        if not messagebox.askyesno(
            "删除预约人",
            f"确定删除“{person.get('name', '')}”吗？\n\n只会从名单中删除，Edge 配置目录不会自动删除。",
            parent=self.root,
        ):
            return
        self.people = [p for p in self.people if p["id"] != pid]
        for s in self.slots:
            if s.person_id == pid:
                s.person_id = None
        self._save_people()
        self._save_config()
        self.selected_person_id = None
        self.selected_slot = None
        self._refresh_people_tree()
        self._refresh_windows_tree()
        self._render_detail()
        self._update_counts()
        self._update_action_buttons()
        self._set_status(f"已删除预约人：{person.get('name', '')}")
        LOG.info("删除预约人：%s", person.get("name", ""))

    # ------------------------------------------------------------------
    # 分配
    # ------------------------------------------------------------------

    def _assign_selected_person(self) -> None:
        if self.busy or self.armed:
            return
        pid = self.selected_person_id
        if not pid:
            return
        person = self.people_map().get(pid)
        if not person:
            return
        dlg = AssignDialog(self.root, person, self.slots, self.people_map())
        self.root.wait_window(dlg)
        if dlg.result is None:
            return
        self._assign_to_slot(pid, dlg.result)

    def _assign_to_slot(self, person_id: str, slot_idx: int) -> None:
        if self.busy or self.armed:
            return
        person = self.people_map().get(person_id)
        if not person:
            return
        slot = self.slots[slot_idx]
        if slot.state in (STATE_RUNNING, STATE_STARTING, STATE_CLOSING) or (slot.hwnd and user32.IsWindow(slot.hwnd)):
            messagebox.showwarning(
                "窗口正在运行",
                f"窗口 {slot_idx + 1} 正在运行。\n请先关闭该窗口，再更改预约人，避免窗口与人员错配。",
                parent=self.root,
            )
            return
        if slot.person_id and slot.person_id != person_id:
            messagebox.showwarning(
                "窗口已占用",
                f"窗口 {slot_idx + 1} 已分配给“{self.people_map().get(slot.person_id, {}).get('name', '')}”。\n"
                "如需更换，请先在窗口列表中选中该窗口并点“清除分配”。",
                parent=self.root,
            )
            return
        other = self.slot_for_person(person_id)
        if other and other.index != slot_idx:
            messagebox.showwarning(
                "不能重复分配",
                f"“{person.get('name', '')}”已分配到窗口 {other.index + 1}。\n"
                "为避免重复预约，同一位预约人只能占用一个窗口。",
                parent=self.root,
            )
            return
        slot.person_id = person_id
        self._save_config()
        self.selected_slot = slot_idx
        self.selected_person_id = None
        self._refresh_windows_tree()
        self._refresh_people_tree()
        self._render_detail()
        self._update_counts()
        self._update_action_buttons()
        self._set_status(f"已将“{person.get('name', '')}”分配到窗口 {slot_idx + 1}。")
        LOG.info("分配：%s -> 窗口 %d", person.get("name", ""), slot_idx + 1)

    def _auto_assign(self) -> None:
        if self.busy or self.armed:
            return
        assigned_ids = {s.person_id for s in self.slots if s.person_id}
        free_slots = [s for s in self.slots if not s.person_id]
        free_people = [p for p in self.people if p["id"] not in assigned_ids]
        busy_free = [s for s in free_slots if s.state in (STATE_RUNNING, STATE_STARTING, STATE_CLOSING)]
        free_slots = [s for s in free_slots if s not in busy_free]
        if not free_slots:
            messagebox.showinfo("没有空闲窗口", "当前没有可分配的空闲窗口。", parent=self.root)
            return
        if not free_people:
            messagebox.showinfo(
                "没有未分配人员",
                "所有预约人都已分配，或人员名单为空。\n请先新增/导入预约人员。",
                parent=self.root,
            )
            return
        count = min(len(free_slots), len(free_people))
        for i in range(count):
            free_slots[i].person_id = free_people[i]["id"]
        self._save_config()
        self._refresh_windows_tree()
        self._refresh_people_tree()
        self._render_detail()
        self._update_counts()
        self._update_action_buttons()
        msg = f"已自动分配 {count} 位预约人。"
        if len(free_people) > count:
            msg += f" 还有 {len(free_people) - count} 人未分配。"
        if busy_free:
            msg += f" {len(busy_free)} 个运行中的空窗口已跳过。"
        self._set_status(msg)
        LOG.info(msg)

    def _clear_selected_assignment(self) -> None:
        if self.busy or self.armed:
            return
        if self.selected_slot is None:
            return
        slot = self.slots[self.selected_slot]
        if not slot.person_id:
            return
        if slot.state in (STATE_RUNNING, STATE_STARTING, STATE_CLOSING):
            messagebox.showwarning(
                "窗口正在运行", "请先关闭窗口，再清除分配。", parent=self.root
            )
            return
        person = self.people_map().get(slot.person_id, {})
        slot.person_id = None
        self._save_config()
        self._refresh_windows_tree()
        self._refresh_people_tree()
        self._render_detail()
        self._update_counts()
        self._update_action_buttons()
        self._set_status(f"已清除窗口 {slot.index + 1} 的分配（原预约人：{person.get('name', '')}）。")
        LOG.info("清除分配：窗口 %d", slot.index + 1)

    # ------------------------------------------------------------------
    # 网址 / Edge / 设置
    # ------------------------------------------------------------------

    def _paste_url(self) -> None:
        if self.armed:
            return
        try:
            text = self.root.clipboard_get().strip()
        except Exception:
            text = ""
        if text:
            self.url_var.set(text)
            self._save_url()
            self._set_status("已从剪贴板粘贴网址。")
        else:
            self._set_status("剪贴板里没有文本。")

    def _save_url(self) -> None:
        if self.armed:
            return
        self.config["url"] = self.url_var.get().strip()
        self._save_config()

    def _icbc_fill_options(self) -> dict:
        return {
            "province": self.icbc_province_var.get().strip(),
            "city": self.icbc_city_var.get().strip(),
            "county": self.icbc_county_var.get().strip(),
            "branch": self.icbc_branch_var.get().strip(),
            "quantity": self.icbc_quantity_var.get().strip() or "10",
            "exchange_day": "first",
        }

    def _save_icbc_settings(self) -> None:
        if self.armed:
            return
        self.config["icbc_fill"] = self._icbc_fill_options()
        self._save_config()

    def _on_count_changed(self, _event: Any = None) -> None:
        if self.busy or self.armed:
            self.count_var.set(str(self.window_count))
            return
        try:
            new_count = int(self.count_var.get())
        except Exception:
            self.count_var.set(str(self.window_count))
            return
        if new_count == self.window_count:
            return
        if new_count not in LAYOUTS:
            self.count_var.set(str(self.window_count))
            return
        if any(s.state in (STATE_RUNNING, STATE_STARTING, STATE_CLOSING) for s in self.slots):
            self.count_var.set(str(self.window_count))
            messagebox.showwarning(
                "请先关闭窗口",
                "还有预约窗口正在运行。\n请先点“全部关闭”，再修改窗口数量。",
                parent=self.root,
            )
            return
        if new_count < self.window_count:
            dropped = [s for s in self.slots[new_count:] if s.person_id]
            if dropped:
                names = "、".join(
                    self.people_map().get(s.person_id, {}).get("name", "") for s in dropped
                )
                if not messagebox.askyesno(
                    "减少窗口",
                    f"减少窗口会移除这些窗口的分配：{names}。\n（不会删除预约人员）\n\n是否继续？",
                    parent=self.root,
                ):
                    self.count_var.set(str(self.window_count))
                    return
        old_count = self.window_count
        self.window_count = new_count
        old_assignments = [s.person_id for s in self.slots]
        for old_slot in self.slots:
            if old_slot.cdp:
                try:
                    old_slot.cdp.close()
                except Exception:
                    pass
        self.slots = [WindowSlot(index=i) for i in range(new_count)]
        for i in range(min(len(old_assignments), new_count)):
            self.slots[i].person_id = old_assignments[i]
        self._sync_assignments()
        self._save_config()
        self._refresh_windows_tree()
        self._refresh_people_tree()
        self.selected_slot = None
        self.selected_person_id = None
        self._render_detail()
        self._update_counts()
        self._update_action_buttons()
        self._update_layout_label()
        self._set_status(f"窗口数量：{old_count} → {new_count}。")
        LOG.info("窗口数量调整为 %d", new_count)

    def _update_edge_mode_hint(self) -> None:
        if not hasattr(self, "edge_mode_hint"):
            return
        if self.edge_mode == EDGE_MODE_SHARED:
            self.edge_mode_hint.configure(
                text="所有窗口共用默认 Edge 登录（首次需关闭 Edge 复制一次，之后可同时使用）"
            )
        elif self.edge_mode == EDGE_MODE_NORMAL:
            self.edge_mode_hint.configure(
                text="普通窗口：不用调试端口、不复制；Win32 截图取点，9 窗口约 0.5～2 秒顺序点击"
            )
        else:
            self.edge_mode_hint.configure(
                text="每个窗口独立配置，需要各自登录；不会使用你的默认账号"
            )

    def _on_edge_mode_changed(self, _event: Any = None) -> None:
        if self.armed or self.busy:
            self.edge_mode_var.set(EDGE_MODE_LABELS[self.edge_mode])
            return
        if any(s.state in (STATE_RUNNING, STATE_STARTING, STATE_CLOSING) for s in self.slots):
            self.edge_mode_var.set(EDGE_MODE_LABELS[self.edge_mode])
            messagebox.showwarning(
                "请先关闭窗口",
                "修改 Edge 登录方式前，请先关闭全部 Edge 窗口。",
                parent=self.root,
            )
            return
        mode = EDGE_MODE_BY_LABEL.get(self.edge_mode_var.get().strip(), EDGE_MODE_SHARED)
        if mode == self.edge_mode:
            return
        self.edge_mode = mode
        # CDP 坐标与普通窗口坐标不是同一坐标系，切换模式后必须重新取点
        try:
            self.click_x_var.set("")
            self.click_y_var.set("")
            self.target_desc_var.set("尚未取点")
            cfg = self.config.setdefault("click", {})
            cfg["x"] = None
            cfg["y"] = None
            cfg["viewport_w"] = None
            cfg["viewport_h"] = None
            cfg["target_desc"] = ""
            cfg["target_sig"] = ""
            cfg["scroll_x"] = 0
            cfg["scroll_y"] = 0
        except Exception:
            pass
        self._save_config()
        self._update_edge_mode_hint()
        self._update_edge_status()
        self._refresh_click_ready()
        if mode == EDGE_MODE_SHARED:
            self._set_status("已切换为共用本机 Edge 登录；第一次启动会复制登录状态（需关闭 Edge 一次）。")
        elif mode == EDGE_MODE_NORMAL:
            self._set_status("已切换为普通窗口模式；不用调试端口，但会按顺序点击，需重新取点。")
        else:
            self._set_status("已切换为独立配置；每个窗口需要单独登录。")

    def _on_compat_toggle(self) -> None:
        self.compat_disable_gpu = bool(self.compat_gpu_var.get())
        self.config["compat_disable_gpu"] = self.compat_disable_gpu
        self._save_config()
        if self.compat_disable_gpu:
            self._set_status("已启用兼容模式：Edge 将禁用 GPU 硬件加速。")

    def _on_topmost(self) -> None:
        value = bool(self.topmost_var.get())
        try:
            self.root.attributes("-topmost", value)
        except Exception:
            pass
        self.config["topmost"] = value
        self._save_config()

    def _on_close_exit_toggle(self) -> None:
        self.config["close_on_exit"] = bool(self.close_exit_var.get())
        self._save_config()

    def _redetect_edge(self) -> None:
        self.edge_path = find_edge()
        self._update_edge_status()
        self._save_config()
        if self.edge_path:
            messagebox.showinfo("已找到 Edge", f"Microsoft Edge 路径：\n{self.edge_path}", parent=self.root)
        else:
            messagebox.showwarning(
                "未找到 Edge",
                "没有在常见位置找到 msedge.exe。\n请点击“工具 → 手动选择 Edge 程序…”指定。",
                parent=self.root,
            )

    def _choose_edge(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,
            title="选择 Microsoft Edge 程序（msedge.exe）",
            filetypes=[("Microsoft Edge", "msedge.exe"), ("可执行程序", "*.exe")],
            initialdir=os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        )
        if not path:
            return
        if Path(path).name.lower() != "msedge.exe":
            if not messagebox.askyesno(
                "确认路径", "选择的文件不是 msedge.exe，仍要使用它吗？", parent=self.root
            ):
                return
        self.edge_path = path
        self.config["edge_path"] = path
        self._save_config()
        self._update_edge_status()
        self._set_status("已更新 Edge 程序路径。")

    def _ensure_edge(self) -> bool:
        if self.edge_path and Path(self.edge_path).is_file():
            return True
        self.edge_path = find_edge()
        if self.edge_path:
            self._update_edge_status()
            self._save_config()
            return True
        if messagebox.askyesno(
            "未找到 Microsoft Edge",
            "没有找到 msedge.exe。\n是否现在手动选择 Edge 程序？\n\n"
            "通常在：C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
            parent=self.root,
        ):
            self._choose_edge()
        return bool(self.edge_path and Path(self.edge_path).is_file())

    # ------------------------------------------------------------------
    # 启动 / 关闭窗口
    # ------------------------------------------------------------------

    def _collect_launch_indices(self) -> Optional[list[int]]:
        allocated = [s.index for s in self.slots if s.person_id]
        if not allocated:
            if self.people:
                if messagebox.askyesno(
                    "还没有分配",
                    "还没有把预约人分配到窗口。\n是否现在自动分配，然后启动？",
                    parent=self.root,
                ):
                    self._auto_assign()
                    allocated = [s.index for s in self.slots if s.person_id]
                else:
                    return None
            else:
                messagebox.showwarning(
                    "没有预约人员",
                    "请先点“新增”录入，或用“导入 CSV”批量导入预约人员。",
                    parent=self.root,
                )
                return None
        if not allocated:
            return None
        empty = [s.index for s in self.slots if not s.person_id]
        if empty and len(allocated) < len(self.slots):
            names = "、".join(str(i + 1) for i in empty)
            if not messagebox.askyesno(
                "部分窗口未分配",
                f"窗口 {names} 还没有分配预约人，不会启动。\n\n只启动已分配的 {len(allocated)} 个窗口吗？",
                parent=self.root,
            ):
                return None
        return allocated

    def _launch_all(self) -> None:
        if self.busy or self.armed:
            return
        indices = self._collect_launch_indices()
        if indices:
            self._start_launch(indices, single=False)

    def _open_selected_slot(self) -> None:
        if self.busy or self.armed:
            return
        if self.selected_slot is None:
            messagebox.showinfo("请选择窗口", "请先在窗口列表中选择一行。", parent=self.root)
            return
        self._start_launch([self.selected_slot], single=True)

    def _start_launch(self, indices: list[int], single: bool) -> None:
        if self.busy or self.armed:
            return
        url = normalize_url(self.url_var.get())
        if not url:
            messagebox.showwarning(
                "缺少网址",
                "请先填写银行预约页面的网址，例如：\nhttps://www.example.com/booking",
                parent=self.root,
            )
            self.url_entry.focus_set()
            return
        if not valid_url(url):
            if not messagebox.askyesno(
                "网址看起来不完整",
                f"网址“{url}”可能无法打开。\n仍要尝试启动吗？",
                parent=self.root,
            ):
                return
        self.url_var.set(url)
        self._save_url()
        if not self._ensure_edge():
            return
        if self.busy or self.armed:
            return

        clean_indices = []
        for idx in indices:
            slot = self.slots[idx]
            if slot.state in (STATE_RUNNING, STATE_STARTING, STATE_CLOSING):
                continue
            clean_indices.append(idx)
        if not clean_indices:
            messagebox.showinfo("窗口已在运行", "所选窗口都已经打开。", parent=self.root)
            return

        empties = [i for i in clean_indices if not self.slots[i].person_id]
        if empties and single:
            names = "、".join(str(i + 1) for i in empties)
            if not messagebox.askyesno(
                "未分配预约人",
                f"窗口 {names} 还没有分配预约人。\n仍要以“窗口 {names}”配置打开空白预约页吗？",
                parent=self.root,
            ):
                return

        area = get_work_area(self.root.winfo_id())
        rects, _cols, _rows = tile_rects(self.window_count, area)
        pmap = self.people_map()
        if self.edge_mode == EDGE_MODE_NORMAL:
            normal_plan = []
            for idx in clean_indices:
                person = pmap.get(self.slots[idx].person_id) if self.slots[idx].person_id else None
                display = _display_for_person(person, self.people) if person else f"窗口 {idx + 1}"
                normal_plan.append(
                    {
                        "index": idx,
                        "display": display,
                        "rect": rects[idx] if idx < len(rects) else rects[-1],
                        "person_name": person.get("name", "") if person else "",
                    }
                )
            self._start_normal_launch(normal_plan, url, single)
            return
        if self.edge_mode == EDGE_MODE_SHARED:
            shared_plan = []
            for idx in clean_indices:
                person = pmap.get(self.slots[idx].person_id) if self.slots[idx].person_id else None
                display = _display_for_person(person, self.people) if person else f"窗口 {idx + 1}"
                shared_plan.append(
                    {
                        "index": idx,
                        "display": display,
                        "rect": rects[idx] if idx < len(rects) else rects[-1],
                        "person_name": person.get("name", "") if person else "",
                    }
                )
            self._start_shared_launch(shared_plan, url, single)
            return
        plan = []
        for idx in clean_indices:
            slot = self.slots[idx]
            person = pmap.get(slot.person_id) if slot.person_id else None
            if person:
                display = _display_for_person(person, self.people)
                profile = profile_dir_for_person(person)
            else:
                display = f"窗口 {idx + 1}"
                profile = PROFILE_ROOT / f"窗口_{idx + 1}"
            plan.append(
                {
                    "index": idx,
                    "display": display,
                    "profile": profile,
                    "rect": rects[idx] if idx < len(rects) else rects[-1],
                    "person_name": person.get("name", "") if person else "",
                }
            )
        self._set_busy(True)
        self._set_status(f"正在启动 {len(plan)} 个窗口…")
        LOG.info("开始启动 %d 个窗口，网址：%s", len(plan), url)
        thread = threading.Thread(
            target=self._launch_worker,
            args=(plan, url, single),
            daemon=True,
            name="edge-launcher",
        )
        thread.start()

    # ------------------------------------------------------------------
    # 共享默认 Edge 会话
    # ------------------------------------------------------------------

    def _edge_running(self) -> bool:
        try:
            if list_edge_windows():
                return True
        except Exception:
            pass
        try:
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq msedge.exe"],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
                timeout=5,
            )
            return b"msedge.exe" in (result.stdout or b"").lower()
        except Exception:
            return False

    def _shared_session_page(self) -> Optional[CdpPage]:
        for slot in self.slots:
            if slot.shared and slot.state == STATE_RUNNING and slot.cdp:
                return slot.cdp
        return None

    def _shared_profile_ready(self) -> bool:
        return (SHARED_PROFILE_ROOT / ".copied").exists() and (
            SHARED_PROFILE_ROOT / "Local State"
        ).exists()

    def _wait_edge_stopped(self, timeout: float = 15.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self._edge_running():
                return True
            try:
                subprocess.run(
                    ["taskkill", "/IM", "msedge.exe", "/F"],
                    capture_output=True,
                    creationflags=CREATE_NO_WINDOW,
                    timeout=10,
                )
            except Exception:
                pass
            time.sleep(0.6)
        return not self._edge_running()

    def _copy_default_profile_to_shared(self) -> None:
        """把默认 Edge 的登录状态复制到专用共享配置。

        Edge 136+ 只允许非默认 --user-data-dir 开启远程调试；复制后既能
        保留 Cookie/登录，又能开调试端口，且不会和用户正在用的 Edge 冲突。
        """
        source = default_edge_user_data()
        source_default = source / "Default"
        if not source_default.exists():
            raise RuntimeError(f"没有找到默认 Edge 配置：{source_default}")
        temp = DATA_DIR / "Edge共享配置.tmp"
        last_exc: Optional[Exception] = None
        for attempt in range(1, 4):
            if temp.exists():
                shutil.rmtree(temp, ignore_errors=True)
            temp.mkdir(parents=True, exist_ok=True)
            LOG.info("首次共享模式：复制默认 Edge 登录状态（第 %d 次）", attempt)
            try:
                # 只复制登录/站点会话需要的部分。完整 Default 可能有 2GB 缓存/扩展，
                # 既慢又容易遇到锁定文件；Cookie、Local Storage、IndexedDB 足够保留登录。
                dest_default = temp / "Default"
                dest_default.mkdir(parents=True, exist_ok=True)
                for name in (
                    "Preferences",
                    "Secure Preferences",
                    "Login Data",
                    "Web Data",
                ):
                    src_file = source_default / name
                    if src_file.exists():
                        shutil.copy2(src_file, dest_default / name)
                for name in ("Network", "Local Storage", "Session Storage", "IndexedDB"):
                    src_dir = source_default / name
                    if src_dir.is_dir():
                        shutil.copytree(src_dir, dest_default / name, dirs_exist_ok=True)
                local_state = source / "Local State"
                if local_state.exists():
                    shutil.copy2(local_state, temp / "Local State")
                first_run = source / "First Run"
                if first_run.exists():
                    shutil.copy2(first_run, temp / "First Run")
                cookies = temp / "Default" / "Network" / "Cookies"
                if not cookies.exists():
                    LOG.warning("复制后的共享配置没有 Cookies 文件，可能需要在窗口里登录一次")
                if SHARED_PROFILE_ROOT.exists():
                    shutil.rmtree(SHARED_PROFILE_ROOT, ignore_errors=True)
                temp.replace(SHARED_PROFILE_ROOT)
                (SHARED_PROFILE_ROOT / ".copied").write_text(
                    time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8"
                )
                LOG.info("共享 Edge 登录状态复制完成：%s", SHARED_PROFILE_ROOT)
                return
            except Exception as exc:
                last_exc = exc
                shutil.rmtree(temp, ignore_errors=True)
                if attempt < 3:
                    LOG.warning("复制登录状态被占用，1.5 秒后重试：%s", exc)
                    time.sleep(1.5)
        raise RuntimeError(
            f"复制默认 Edge 登录状态失败：{last_exc}\n"
            "请先完全退出 Edge（包括后台进程）后重试。"
        )

    def _force_close_edge(self) -> None:
        """共享模式启动前关闭所有 Edge；调用前必须已让用户确认。"""
        wins = list_edge_windows()
        LOG.warning("共享模式准备重启 Edge，关闭 %d 个窗口", len(wins))
        for win in wins:
            try:
                post_close(win.hwnd)
            except Exception:
                pass
        time.sleep(1.2)
        try:
            subprocess.run(
                ["taskkill", "/IM", "msedge.exe", "/F"],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
                timeout=15,
            )
        except Exception:
            LOG.exception("结束 Edge 进程失败")
        time.sleep(1.2)

    def _start_normal_launch(self, plan: list[dict], url: str, single: bool) -> None:
        if not plan:
            return
        if str((self.config.get("click") or {}).get("mode", "")) != "normal":
            self._reset_click_point("普通窗口模式需要重新取点（窗口坐标与页面坐标不同）")
        if not self.config.get("normal_nosandbox_warned"):
            if not messagebox.askyesno(
                "普通窗口兼容参数",
                "普通窗口模式会为 Edge 加 --no-sandbox 和 --disable-gpu。\n\n"
                "这能绕过火绒/远程桌面导致的空白页，但会降低浏览器的沙箱隔离保护。\n"
                "如果银行页面要求高安全性，请自行评估；验证码/短信仍需本人处理。\n\n"
                "是否继续使用普通窗口模式？",
                parent=self.root,
            ):
                return
            self.config["normal_nosandbox_warned"] = True
            self._save_config()
        need_copy = not self._shared_profile_ready()
        close_edge = False
        if self._edge_running():
            if not messagebox.askyesno(
                "普通模式需要重启 Edge",
                "普通窗口模式需要让 Edge 使用 --no-sandbox/--disable-gpu 重新启动。\n\n"
                "程序将关闭当前所有 Edge 窗口，请先保存网页；未提交内容可能丢失。\n\n"
                "是否关闭 Edge 并继续？",
                parent=self.root,
            ):
                return
            close_edge = True
        elif need_copy:
            # 没有运行中的 Edge，但仍需要首次复制
            close_edge = False
        if need_copy and self._edge_running():
            close_edge = True
        self.compat_disable_gpu = True
        try:
            self.compat_gpu_var.set(True)
        except Exception:
            pass
        self._set_busy(True)
        self._set_status(
            "正在准备普通窗口（首次复制登录状态）…" if need_copy else f"正在打开 {len(plan)} 个普通窗口…"
        )
        LOG.info(
            "普通窗口模式启动：%d 个窗口，首次复制=%s，关闭 Edge=%s，网址=%s",
            len(plan),
            need_copy,
            close_edge,
            url,
        )
        threading.Thread(
            target=self._normal_launch_worker,
            args=(plan, url, single, need_copy, close_edge),
            daemon=True,
            name="normal-edge-launcher",
        ).start()

    def _wait_new_normal_window(
        self, before_hwnds: set[int], timeout: float = 25.0
    ) -> Optional[WindowInfo]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for win in list_edge_windows():
                if win.hwnd not in before_hwnds and win.visible:
                    return win
            time.sleep(0.3)
        return None

    def _normal_launch_worker(
        self,
        plan: list[dict],
        url: str,
        single: bool,
        need_copy: bool,
        close_edge: bool,
    ) -> None:
        opened = 0
        failed = 0
        errors: list[str] = []
        try:
            if close_edge:
                self._force_close_edge()
            if need_copy:
                if not self._wait_edge_stopped(timeout=15):
                    raise RuntimeError("Edge 仍在运行，无法复制登录状态；请完全退出 Edge 后重试")
                time.sleep(1.0)
                self.event_queue.put(("progress", "首次准备普通窗口：正在复制默认 Edge 登录状态…"))
                self._copy_default_profile_to_shared()
            for n, item in enumerate(plan, start=1):
                if self._shutdown:
                    break
                idx = int(item["index"])
                display = str(item["display"])
                self.event_queue.put(
                    ("progress", f"正在打开普通窗口 {idx + 1}（{n}/{len(plan)}）：{display}…")
                )
                self.event_queue.put(("slot_state", idx, STATE_STARTING, ""))
                before = {w.hwnd for w in list_edge_windows()}
                args = build_normal_edge_args(
                    self.edge_path,
                    url,
                    SHARED_PROFILE_ROOT,
                    self.compat_disable_gpu,
                )
                LOG.info("启动普通 Edge：%s", " ".join(args))
                subprocess.Popen(args, close_fds=True)
                win = self._wait_new_normal_window(before, timeout=25)
                if win is None:
                    failed += 1
                    detail = (
                        f"窗口 {idx + 1}（{display}）没有出现新的 Edge 窗口。\n"
                        "请确认 Edge 能正常打开网页，且没有被安全软件拦截。"
                    )
                    errors.append(detail)
                    self.event_queue.put(("slot_failed", idx, detail))
                    continue
                x, y, w, h = item["rect"]
                user32.ShowWindow(win.hwnd, SW_RESTORE)
                user32.MoveWindow(win.hwnd, int(x), int(y), int(w), int(h), True)
                self.event_queue.put(
                    ("normal_launched", idx, int(win.hwnd), int(win.pid), win.title)
                )
                opened += 1
                time.sleep(0.3)
        except Exception as exc:
            failed = max(failed, len(plan) - opened)
            detail = f"普通窗口启动失败：{exc}"
            errors.append(detail)
            LOG.exception("普通窗口启动失败")
            for item in plan:
                idx = int(item["index"])
                if 0 <= idx < len(self.slots) and self.slots[idx].state != STATE_RUNNING:
                    self.event_queue.put(("slot_failed", idx, detail))
        finally:
            self.event_queue.put(("batch_done", opened, failed, errors, single))

    def _start_shared_launch(self, plan: list[dict], url: str, single: bool) -> None:
        if not plan:
            return
        if str((self.config.get("click") or {}).get("mode", "")) != "cdp":
            self._reset_click_point("共享模式需要重新取点（页面坐标与普通窗口不同）")
        need_copy = not self._shared_profile_ready()
        close_edge = False
        if need_copy and self._edge_running():
            if not messagebox.askyesno(
                "首次启用共享登录",
                "共享模式第一次需要把你的默认 Edge 登录状态复制到程序的专用配置中。\n\n"
                "程序将先关闭当前所有 Edge 窗口，复制完成后用你的登录状态重新打开。\n"
                "请先保存所有网页；未提交的网页内容可能丢失。\n\n"
                "这只在第一次做；以后启动不会再关闭你正在用的 Edge。\n\n"
                "是否关闭 Edge 并继续？",
                parent=self.root,
            ):
                return
            close_edge = True
        elif (
            not need_copy
            and self._shared_session_page() is None
            and self._edge_running()
        ):
            if not messagebox.askyesno(
                "需要重启 Edge",
                "启动共享调试模式需要关闭当前 Edge，再用专用调试参数重新打开。\n\n"
                "请先保存网页；未提交内容可能丢失。\n\n"
                "是否关闭 Edge 并继续？",
                parent=self.root,
            ):
                return
            close_edge = True
        self._set_busy(True)
        if need_copy:
            self._set_status("正在准备共享登录（首次复制默认 Edge 登录状态）…")
        else:
            self._set_status(f"正在启动共享 Edge（{len(plan)} 个窗口）…")
        LOG.info(
            "共享模式启动：%d 个窗口，首次复制=%s，关闭 Edge=%s，兼容模式=%s，网址=%s",
            len(plan),
            need_copy,
            close_edge,
            self.compat_disable_gpu,
            url,
        )
        threading.Thread(
            target=self._shared_launch_worker,
            args=(plan, url, close_edge, single, need_copy),
            daemon=True,
            name="shared-edge-launcher",
        ).start()

    def _connect_shared_control(self, port: int) -> tuple[Optional[CdpPage], bool]:
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                targets = list_targets(port)
            except Exception:
                targets = []
            pages = [
                t
                for t in targets
                if t.get("type") == "page"
                and t.get("webSocketDebuggerUrl")
                and not str(t.get("url", "")).startswith(("chrome-extension://", "devtools://"))
            ]
            blanks = [
                t
                for t in pages
                if str(t.get("url", "")).rstrip("/") in ("about:blank", "edge://newtab")
            ]
            if blanks:
                return CdpPage(port, blanks[0]), True
            if pages:
                return CdpPage(port, pages[0]), False
            time.sleep(0.3)
        return None, False

    def _connect_existing_shared_control(self) -> tuple[Optional[CdpPage], bool]:
        """程序重启后，如果共享 Edge 还在，直接复用，避免再启动一次。"""
        try:
            port = read_debug_port(SHARED_PROFILE_ROOT, timeout=2)
            targets = list_targets(port)
        except Exception:
            return None, False
        pages = [
            t
            for t in targets
            if t.get("type") == "page"
            and t.get("webSocketDebuggerUrl")
            and not str(t.get("url", "")).startswith(("chrome-extension://", "devtools://"))
        ]
        blanks = [
            t
            for t in pages
            if str(t.get("url", "")).rstrip("/") in ("about:blank", "edge://newtab")
        ]
        if blanks:
            return CdpPage(port, blanks[0]), True
        if pages:
            return CdpPage(port, pages[0]), False
        return None, False

    def _wait_shared_page_state(self, page: CdpPage, expected_url: str, timeout: float = 15.0) -> dict:
        from urllib.parse import urlparse as _urlparse

        expected_host = (_urlparse(expected_url).hostname or "").lower()
        deadline = time.time() + timeout
        last: dict = {}
        while time.time() < deadline:
            try:
                state = page.get_state(timeout=2.0)
                last = state
                actual_host = (_urlparse(str(state.get("url", ""))).hostname or "").lower()
                host_ok = (not expected_host) or page_host_equivalent(expected_host, actual_host)
                ready = str(state.get("ready", "")) in ("complete", "interactive")
                if host_ok and ready:
                    return state
            except Exception:
                pass
            time.sleep(0.25)
        return last

    def _wait_window_by_prefix(self, prefix: str, page: CdpPage, target_id: str, timeout: float = 12.0) -> Optional[Any]:
        deadline = time.time() + timeout
        bounds = None
        try:
            info = get_window_for_target(page, target_id)
            bounds = info.get("bounds") or {}
        except Exception:
            pass
        while time.time() < deadline:
            wins = list_edge_windows()
            for win in wins:
                if prefix in win.title:
                    return win
            if bounds:
                for win in wins:
                    x, y, w, h = win.rect
                    if (
                        abs(int(bounds.get("left", x)) - x) <= 15
                        and abs(int(bounds.get("top", y)) - y) <= 15
                        and abs(int(bounds.get("width", w)) - w) <= 15
                        and abs(int(bounds.get("height", h)) - h) <= 15
                    ):
                        return win
            time.sleep(0.3)
        return None

    def _wait_new_window_for_target(
        self,
        before_hwnds: set[int],
        prefix: str,
        page: CdpPage,
        target_id: str,
        timeout: float = 12.0,
    ) -> Optional[Any]:
        """只在“新建前后差集”里找窗口，避免误把控制用的空白窗口当目标。"""
        deadline = time.time() + timeout
        bounds = None
        try:
            info = get_window_for_target(page, target_id)
            bounds = info.get("bounds") or {}
        except Exception:
            pass
        while time.time() < deadline:
            new_wins = [w for w in list_edge_windows() if w.hwnd not in before_hwnds]
            for win in new_wins:
                if prefix in win.title:
                    return win
            if len(new_wins) == 1 and time.time() > deadline - timeout + 2.5:
                # 标题更新可能慢；只有一个新窗口时先绑定，后面标题会由 CDP/Edge 更新
                return new_wins[0]
            if bounds:
                for win in new_wins:
                    x, y, w, h = win.rect
                    if (
                        abs(int(bounds.get("left", x)) - x) <= 15
                        and abs(int(bounds.get("top", y)) - y) <= 15
                        and abs(int(bounds.get("width", w)) - w) <= 15
                        and abs(int(bounds.get("height", h)) - h) <= 15
                    ):
                        return win
            time.sleep(0.3)
        return None

    def _shared_launch_worker(
        self,
        plan: list[dict],
        url: str,
        close_edge: bool,
        single: bool,
        need_copy: bool,
    ) -> None:
        opened = 0
        failed = 0
        errors: list[str] = []
        control: Optional[CdpPage] = None
        control_is_blank = False
        control_port = 0
        edge_proc: Optional[subprocess.Popen] = None
        security = detect_security_software()
        crash_code = ""

        def page_failure(message: str) -> str:
            nonlocal crash_code
            if not crash_code:
                crash_code = recent_edge_crash_code()
            exit_code = edge_proc.poll() if edge_proc is not None else None
            return format_edge_failure(message, exit_code, security, crash_code)

        try:
            if close_edge:
                self._force_close_edge()
            if need_copy:
                if not self._wait_edge_stopped(timeout=15):
                    raise RuntimeError("Edge 仍在运行，无法复制登录状态；请完全退出 Edge 后重试")
                time.sleep(1.0)
                self.event_queue.put(
                    ("progress", "首次准备共享登录：正在复制默认 Edge 登录状态，可能需要几秒…")
                )
                self._copy_default_profile_to_shared()
            control = self._shared_session_page()
            if control is not None:
                control_port = control.port
            if control is None:
                control, control_is_blank = self._connect_existing_shared_control()
                if control:
                    control_port = control.port
                    LOG.info("复用已运行的共享 Edge，端口 %s", control_port)
            if control is None:
                data_dir = SHARED_PROFILE_ROOT
                port_file = data_dir / "DevToolsActivePort"
                try:
                    if port_file.exists():
                        port_file.unlink()
                except Exception:
                    pass
                first_rect = plan[0]["rect"]
                args = build_shared_edge_args(
                    self.edge_path,
                    "about:blank",
                    first_rect,
                    SHARED_PROFILE_ROOT,
                    self.edge_profile_directory,
                    self.compat_disable_gpu,
                )
                LOG.info("启动默认 Edge：%s", " ".join(args))
                edge_proc = subprocess.Popen(args, close_fds=True)
                try:
                    control_port = read_debug_port(data_dir, timeout=30)
                except Exception as exc:
                    detail = page_failure("启动 Edge 后没有读到调试端口")
                    LOG.error(detail)
                    raise RuntimeError(detail) from exc
                control, control_is_blank = self._connect_shared_control(control_port)
                if not control:
                    raise RuntimeError(page_failure("Edge 已启动，但没有找到可控制的页面"))
            else:
                control_port = control.port
            for n, item in enumerate(plan, start=1):
                if self._shutdown:
                    break
                idx = int(item["index"])
                display = str(item["display"])
                prefix = f"【窗口{idx + 1}·{display}】"
                self.event_queue.put(("progress", f"正在打开窗口 {idx + 1}（{n}/{len(plan)}）：{display}…"))
                self.event_queue.put(("slot_state", idx, STATE_STARTING, ""))
                page = None
                try:
                    if not control:
                        raise RuntimeError("没有可用的 Edge 控制页面")
                    before_hwnds = {w.hwnd for w in list_edge_windows()}
                    page, target_id = create_window_target(control, "about:blank", timeout=15)
                    try:
                        page.navigate(url, timeout=10)
                    except Exception as exc:
                        LOG.warning("Page.navigate 首次失败：%s", exc)
                    state = self._wait_shared_page_state(page, url, timeout=15)
                    if not state or not state.get("url"):
                        try:
                            page.navigate(url, timeout=10)
                        except Exception as exc:
                            LOG.warning("Page.navigate 重试失败：%s", exc)
                        state = self._wait_shared_page_state(page, url, timeout=10)
                    if not state or not state.get("url"):
                        raise RuntimeError(page_failure("页面没有加载"))
                    try:
                        page.install_title_prefix(idx + 1, display)
                    except Exception:
                        pass
                    win = self._wait_new_window_for_target(
                        before_hwnds, prefix, page, target_id, timeout=12
                    )
                    if win is None:
                        raise RuntimeError("新窗口已创建，但找不到对应的 Windows 窗口")
                    window_id = 0
                    try:
                        window_id = int(get_window_for_target(page, target_id).get("windowId", 0) or 0)
                    except Exception:
                        pass
                    x, y, w, h = item["rect"]
                    user32.ShowWindow(win.hwnd, SW_RESTORE)
                    user32.MoveWindow(win.hwnd, int(x), int(y), int(w), int(h), True)
                    actual_url = str(state.get("url", ""))
                    warning = ""
                    from urllib.parse import urlparse as _urlparse

                    expected_host = (_urlparse(url).hostname or "").lower()
                    actual_host = (_urlparse(actual_url).hostname or "").lower()
                    if expected_host and not page_host_equivalent(expected_host, actual_host):
                        warning = f"页面域名是 {actual_host or '空白页'}，不是预约网址 {expected_host}"
                    content_type = str(state.get("contentType", "") or "")
                    body = str(state.get("bodyText", "") or "").strip()
                    if "json" in content_type.lower() or body.startswith("{"):
                        warning = "页面内容是 JSON/API，不是可点击的预约网页"
                    self.event_queue.put(
                        (
                            "shared_ready",
                            idx,
                            int(win.hwnd),
                            int(win.pid),
                            win.title,
                            str(target_id),
                            int(window_id),
                            page,
                            int(control_port),
                            actual_url,
                            str(state.get("width", 0)),
                            str(state.get("height", 0)),
                            str(state.get("scrollX", 0)),
                            str(state.get("scrollY", 0)),
                            warning,
                        )
                    )
                    opened += 1
                    if warning:
                        LOG.warning("窗口 %d：%s", idx + 1, warning)
                except Exception as exc:
                    failed += 1
                    detail = f"窗口 {idx + 1}（{display}）打开失败：{exc}"
                    errors.append(detail)
                    self.event_queue.put(("slot_failed", idx, detail))
                    LOG.exception("共享模式打开窗口 %d 失败", idx + 1)
                    if page is not None:
                        try:
                            page.close()
                        except Exception:
                            pass
                time.sleep(0.3)
            if control_is_blank and control:
                try:
                    close_target(control, control.target_id)
                except Exception:
                    pass
                try:
                    control.close()
                except Exception:
                    pass
        except Exception as exc:
            failed = max(failed, len(plan) - opened)
            detail = f"共享 Edge 启动失败：{exc}"
            errors.append(detail)
            LOG.exception("共享 Edge 启动失败")
            for item in plan:
                idx = int(item["index"])
                if 0 <= idx < len(self.slots) and self.slots[idx].state != STATE_RUNNING:
                    self.event_queue.put(("slot_failed", idx, detail))
            if control_is_blank and control:
                try:
                    close_target(control, control.target_id)
                except Exception:
                    pass
                try:
                    control.close()
                except Exception:
                    pass
        finally:
            self.event_queue.put(("batch_done", opened, failed, errors, single))

    def _launch_worker(self, plan: list[dict], url: str, single: bool) -> None:
        opened = 0
        failed = 0
        errors: list[str] = []
        edge = self.edge_path

        def attach_cdp(slot_idx: int, profile_path: Path) -> None:
            try:
                page, port, target = connect_page(profile_path, url, timeout=15)
                state = page.get_state(timeout=3.0)
                # 独立配置由命令行传 URL；Edge 偶尔在 URL 真正加载前先出现
                # about:blank。connect_page 的兜底会在 3 秒后连上空白页，如果
                # 不再主动导航，窗口就会一直停在空白页（交行 SPA 更常见）。
                actual_url = str(state.get("url", "") or "")
                actual_host = (urlparse(actual_url).hostname or "").lower()
                expected_host = (urlparse(url).hostname or "").lower()
                is_blank = (not actual_url) or actual_url.startswith(("about:blank", "edge://newtab"))
                wrong_host = bool(expected_host and actual_host and not page_host_equivalent(expected_host, actual_host))
                if is_blank or wrong_host:
                    LOG.info("窗口 %d 连接时为 %s，主动导航到预约网址", slot_idx + 1, actual_url or "(空)")
                    try:
                        page.navigate(url, timeout=10)
                    except Exception as exc:
                        LOG.warning("窗口 %d 主动导航首次失败：%s", slot_idx + 1, exc)
                    deadline = time.time() + 12.0
                    while time.time() < deadline:
                        try:
                            state = page.get_state(timeout=2.0)
                        except Exception:
                            state = state or {}
                        now_url = str(state.get("url", "") or "")
                        now_host = (urlparse(now_url).hostname or "").lower()
                        if (
                            not now_url.startswith(("about:blank", "edge://newtab"))
                            and (not expected_host or page_host_equivalent(expected_host, now_host))
                            and str(state.get("ready", "")) in ("complete", "interactive")
                        ):
                            break
                        time.sleep(0.25)
                    LOG.info("窗口 %d 主动导航后页面：%s", slot_idx + 1, state.get("url", ""))
                page.install_title_prefix(slot_idx + 1)
                self.event_queue.put(
                    (
                        "cdp_ready",
                        slot_idx,
                        page,
                        int(port),
                        str(state.get("url", "")),
                        str(state.get("width", 0)),
                        str(state.get("height", 0)),
                        str(state.get("scrollX", 0)),
                        str(state.get("scrollY", 0)),
                    )
                )
            except Exception as exc:
                self.event_queue.put(("cdp_failed", slot_idx, str(exc)))

        try:
            for n, item in enumerate(plan, start=1):
                if self._shutdown:
                    break
                idx = int(item["index"])
                display = str(item["display"])
                marker = f" - {display} - Microsoft"
                self.event_queue.put(("progress", f"正在启动窗口 {idx + 1}（{n}/{len(plan)}）：{display}…"))
                self.event_queue.put(("slot_state", idx, STATE_STARTING, ""))
                try:
                    if not edge:
                        raise RuntimeError("未找到 Microsoft Edge 路径")
                    profile = Path(item["profile"])
                    # 如果该预约人的 Edge 窗口已经存在（例如程序重启后未接管成功），直接接管
                    existing = [w for w in list_edge_windows() if marker in w.title]
                    if len(existing) == 1:
                        win = existing[0]
                        self.event_queue.put(
                            ("slot_launched", idx, int(win.hwnd), int(win.pid), win.title)
                        )
                        opened += 1
                        self.event_queue.put(("progress", f"窗口 {idx + 1} 已存在，正在连接定时点击…"))
                        attach_cdp(idx, profile)
                        continue
                    ensure_profile_name(profile, display)
                    before = {w.hwnd for w in list_edge_windows()}
                    args = build_profile_edge_args(
                        edge, profile, url, item["rect"], self.compat_disable_gpu
                    )
                    proc = subprocess.Popen(args, close_fds=True)
                    win = wait_for_edge_window(proc, marker, before)
                    if win:
                        self.event_queue.put(
                            ("slot_launched", idx, int(win.hwnd), int(win.pid), win.title)
                        )
                        opened += 1
                        attach_cdp(idx, profile)
                    else:
                        failed += 1
                        detail = (
                            f"窗口 {idx + 1}（{display}）启动后没有出现 Edge 窗口。\n"
                            "请先手动打开一次 Edge，确认 Edge 能正常显示，然后重试。"
                        )
                        errors.append(detail)
                        self.event_queue.put(("slot_failed", idx, detail))
                        try:
                            if proc.poll() is None:
                                subprocess.run(
                                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                    capture_output=True,
                                    creationflags=CREATE_NO_WINDOW,
                                    timeout=10,
                                )
                        except Exception:
                            pass
                except Exception as exc:
                    failed += 1
                    detail = f"窗口 {idx + 1}（{display}）启动失败：{exc}"
                    errors.append(detail)
                    self.event_queue.put(("slot_failed", idx, detail))
                    LOG.exception("启动窗口 %d 失败", idx + 1)
                time.sleep(0.35)
        finally:
            self.event_queue.put(("batch_done", opened, failed, errors, single))

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "progress":
            self._set_status(str(event[1]))
        elif kind == "slot_state":
            idx, state = int(event[1]), str(event[2])
            if 0 <= idx < len(self.slots):
                self.slots[idx].state = state
                self._update_window_row(idx)
                if self.selected_slot == idx:
                    self._render_detail()
        elif kind == "slot_launched":
            idx, hwnd, pid, title = int(event[1]), int(event[2]), int(event[3]), str(event[4])
            if 0 <= idx < len(self.slots):
                slot = self.slots[idx]
                slot.normal = False
                slot.hwnd = hwnd
                slot.pid = pid
                slot.title = title
                slot.state = STATE_RUNNING
                self._update_window_row(idx)
                if self.selected_slot == idx:
                    self._render_detail()
                self._refresh_click_ready()
                self._set_status(f"窗口 {idx + 1} 已打开：{clean_page_title(title)}")
                LOG.info("窗口 %d 已打开（pid=%s）：%s", idx + 1, pid, title)
        elif kind == "normal_launched":
            idx, hwnd, pid, title = int(event[1]), int(event[2]), int(event[3]), str(event[4])
            if 0 <= idx < len(self.slots):
                slot = self.slots[idx]
                slot.normal = True
                slot.shared = False
                slot.hwnd = hwnd
                slot.pid = pid
                slot.title = title
                slot.state = STATE_RUNNING
                slot.cdp = None
                slot.cdp_ready = False
                slot.cdp_error = ""
                slot.click_state = "普通"
                self._update_window_row(idx)
                if self.selected_slot == idx:
                    self._render_detail()
                self._refresh_click_ready()
                self._set_status(f"窗口 {idx + 1} 已打开（普通窗口）")
                LOG.info("普通窗口 %d 已打开（pid=%s）：%s", idx + 1, pid, title)
        elif kind == "slot_failed":
            idx = int(event[1])
            if 0 <= idx < len(self.slots):
                self.slots[idx].state = STATE_ERROR
                self.slots[idx].hwnd = 0
                self.slots[idx].pid = 0
                self._update_window_row(idx)
                LOG.error("窗口 %d 启动失败：%s", idx + 1, event[2])
        elif kind == "shared_ready":
            idx = int(event[1])
            hwnd = int(event[2])
            pid = int(event[3])
            title = str(event[4])
            target_id = str(event[5])
            window_id = int(event[6] or 0)
            page = event[7]
            port = int(event[8] or 0)
            page_url = str(event[9])
            width = int(float(event[10] or 0))
            height = int(float(event[11] or 0))
            sx = float(event[12] or 0)
            sy = float(event[13] or 0)
            warning = str(event[14] or "")
            if 0 <= idx < len(self.slots):
                slot = self.slots[idx]
                if slot.cdp and slot.cdp is not page:
                    try:
                        slot.cdp.close()
                    except Exception:
                        pass
                slot.shared = True
                slot.normal = False
                slot.hwnd = hwnd
                slot.pid = pid
                slot.title = title
                slot.state = STATE_RUNNING
                slot.cdp = page
                slot.cdp_port = port
                slot.cdp_ready = True
                slot.cdp_error = warning
                slot.target_id = target_id
                slot.window_id = window_id
                slot.page_url = page_url
                slot.viewport = (width, height)
                slot.scroll = (sx, sy)
                slot.click_state = "就绪"
                self._update_window_row(idx)
                self._refresh_click_ready()
                if self.selected_slot == idx:
                    self._render_detail()
                self._set_status(f"窗口 {idx + 1} 已打开：{clean_page_title(title)}")
                LOG.info(
                    "共享窗口 %d 就绪：%s（target=%s，页面=%s）",
                    idx + 1,
                    title,
                    target_id,
                    page_url,
                )
                if warning:
                    LOG.warning("窗口 %d 注意：%s", idx + 1, warning)
        elif kind == "cdp_ready":
            idx = int(event[1])
            page = event[2]
            port = int(event[3])
            page_url = str(event[4])
            width = int(float(event[5] or 0))
            height = int(float(event[6] or 0))
            sx = float(event[7] or 0)
            sy = float(event[8] or 0)
            if 0 <= idx < len(self.slots):
                slot = self.slots[idx]
                if slot.state != STATE_RUNNING:
                    try:
                        page.close()
                    except Exception:
                        pass
                    return
                if slot.cdp and slot.cdp is not page:
                    try:
                        slot.cdp.close()
                    except Exception:
                        pass
                slot.cdp = page
                slot.cdp_port = port
                slot.cdp_ready = True
                slot.cdp_error = ""
                slot.normal = False
                slot.shared = False
                slot.page_url = page_url
                slot.viewport = (width, height)
                slot.scroll = (sx, sy)
                slot.click_state = "就绪"
                self._update_window_row(idx)
                self._refresh_click_ready()
                if self.selected_slot == idx:
                    self._render_detail()
                LOG.info("窗口 %d 定时点击就绪（CDP 端口 %s，页面 %s）", idx + 1, port, page_url)
        elif kind == "cdp_failed":
            idx = int(event[1])
            message = str(event[2])
            if 0 <= idx < len(self.slots):
                slot = self.slots[idx]
                slot.cdp_ready = False
                slot.cdp = None
                slot.cdp_error = message
                slot.click_state = "不支持"
                self._update_window_row(idx)
                self._refresh_click_ready()
                LOG.warning("窗口 %d 定时点击不可用：%s", idx + 1, message)
        elif kind == "click_armed":
            if self.armed and self.armed_job:
                self.click_status_var.set(f"已准备，等待 {event[1]}")
                self._set_status(f"定时点击已准备：{event[1]}")
        elif kind == "fill_armed":
            if self.armed and self.armed_job:
                self.click_status_var.set(f"已准备，等待 {event[1]}")
                self._set_status(f"一键填写已准备：{event[1]}")
        elif kind == "fill_started":
            self.click_status_var.set("到点，正在点击进入页并扫描填写（不点击提交）…")
            self._set_status(self.click_status_var.get())
        elif kind == "fill_result":
            idx = int(event[1])
            result = event[2]
            if 0 <= idx < len(self.slots):
                if getattr(result, "error", ""):
                    self.slots[idx].click_state = "填写失败"
                    LOG.error("窗口 %d 一键填写失败：%s", idx + 1, result.error)
                elif getattr(result, "filled", []):
                    self.slots[idx].click_state = (
                        "已填写" if not getattr(result, "missing", []) else "部分填写"
                    )
                    LOG.info("窗口 %d 已填写：%s", idx + 1, "、".join(result.filled))
                else:
                    self.slots[idx].click_state = "未填写"
                self._update_window_row(idx)
        elif kind in ("fill_done", "fill_failed"):
            results = list(event[1])
            target_text = str(event[2])
            self._finish_click_job()
            ok = [r for r in results if not getattr(r, "error", "") and getattr(r, "filled", [])]
            bad = [r for r in results if getattr(r, "error", "")]
            self.click_status_var.set(
                f"一键填写结束：{len(ok)} 个窗口已填写，{len(bad)} 个失败；请人工核对并提交"
            )
            self._set_status(self.click_status_var.get())
            LOG.info("一键填写结束：已填写 %d，失败 %d（未点击、未提交）", len(ok), len(bad))
            if not self.smoke:
                labels = {
                    "name": "姓名",
                    "id_number": "身份证号",
                    "phone": "手机号",
                    "branch": "预约网点",
                    "exchange_time": "兑换日期",
                    "quantity": "预约数量",
                }
                lines = [
                    f"目标时间：{target_text}",
                    f"已填写：{len(ok)} 个窗口",
                    f"失败：{len(bad)} 个窗口",
                    "",
                    "到点只点击了进入按钮一次；填写完成后没有点击“预约/提交”，也没有绕过验证码、短信或人脸核验。",
                    "请立即到各窗口核对内容并手动提交。",
                ]
                incomplete = [
                    r
                    for r in results
                    if not getattr(r, "error", "") and getattr(r, "missing", [])
                ]
                if incomplete:
                    lines.append("")
                    lines.append("未填完整：")
                    for r in incomplete[:8]:
                        miss = "、".join(labels.get(x, x) for x in r.missing)
                        lines.append(f"窗口 {r.slot_index + 1}：缺少 {miss}")
                if bad:
                    lines.append("")
                    lines.append("失败窗口：")
                    for r in bad[:8]:
                        lines.append(f"窗口 {r.slot_index + 1}：{r.error}")
                if bad or incomplete:
                    messagebox.showwarning("一键填写未完整完成", "\n".join(lines), parent=self.root)
        elif kind == "click_progress":
            self.click_status_var.set(str(event[1]))
            self._set_status(str(event[1]))
        elif kind == "click_partial":
            problems = list(event[1])
            count = int(event[2])
            self.click_status_var.set(f"{count} 个窗口将执行；跳过 {len(problems)} 个未就绪窗口")
            self._set_status(self.click_status_var.get())
            LOG.warning("定时点击跳过未就绪窗口：%s", " | ".join(str(p) for p in problems))
        elif kind == "click_precheck_failed":
            problems = list(event[1])
            self._finish_click_job()
            self.click_status_var.set("预检未通过，未点击。")
            self._set_status("定时点击预检未通过，未点击。")
            if not self.smoke:
                messagebox.showerror(
                    "定时点击未执行",
                    "以下窗口未通过检查，为避免点错，本次未点击：\n\n"
                    + "\n".join(str(p) for p in problems[:8]),
                    parent=self.root,
                )
        elif kind == "click_result":
            idx = int(event[1])
            sent_at = float(event[2] or 0)
            error = str(event[3] or "")
            if 0 <= idx < len(self.slots):
                if error:
                    self.slots[idx].click_state = "点击失败"
                    LOG.error("窗口 %d 定时点击失败：%s", idx + 1, error)
                else:
                    text = datetime.fromtimestamp(sent_at, BEIJING_TZ).strftime("%H:%M:%S.%f")[:-3]
                    self.slots[idx].click_state = f"已点击 {text}"
                    LOG.info("窗口 %d 定时点击已发送：%s", idx + 1, text)
                self._update_window_row(idx)
        elif kind == "click_done":
            results = list(event[1])
            target_text = str(event[2])
            self._finish_click_job()
            ok = [r for r in results if not r.error]
            bad = [r for r in results if r.error]
            spread = ""
            if len(ok) >= 2:
                stamps = [r.sent_at for r in ok]
                spread = f"，发送时间差 {(max(stamps) - min(stamps)) * 1000:.1f} ms"
            self.click_status_var.set(f"执行完成：成功 {len(ok)}，失败 {len(bad)}{spread}")
            self._set_status(self.click_status_var.get())
            LOG.info("定时点击完成：成功 %d，失败 %d%s", len(ok), len(bad), spread)
            if not self.smoke:
                text = f"目标时间：{target_text}\n成功：{len(ok)} 个窗口\n失败：{len(bad)} 个窗口{spread}"
                if bad:
                    text += "\n\n失败窗口：\n" + "\n".join(
                        f"窗口 {r.slot_index + 1}：{r.error}" for r in bad[:8]
                    )
                    messagebox.showwarning("定时点击完成", text, parent=self.root)
                else:
                    messagebox.showinfo("定时点击完成", text, parent=self.root)
        elif kind == "click_cancelled":
            if self.armed:
                self._finish_click_job()
                self.click_status_var.set(f"已取消：{event[1]}")
                self._set_status(f"任务已取消：{event[1]}")
                LOG.info("任务取消：%s", event[1])
        elif kind == "edge_diagnosis":
            report = event[1]
            text = format_edge_diagnosis(report)
            LOG.info("Edge 调试诊断：%s", text.replace("\n", " | "))
            if report.get("security"):
                self.security_software = list(report.get("security") or [])
                self._update_edge_status()
            self._set_status("Edge 调试诊断：" + ("正常" if report.get("ok") else "不可用"))
            if not self.smoke:
                if report.get("ok"):
                    messagebox.showinfo("Edge 调试诊断", text, parent=self.root)
                else:
                    messagebox.showwarning("Edge 调试诊断", text, parent=self.root)
        elif kind == "batch_done":
            opened, failed, errors, single = int(event[1]), int(event[2]), list(event[3]), bool(event[4])
            self._set_busy(False)
            self._update_counts()
            self._refresh_windows_tree()
            self._update_action_buttons()
            self._refresh_click_ready()
            if opened:
                self.root.after(250, self._arrange_silent)
            if failed:
                self._set_status(f"启动完成：成功 {opened} 个，失败 {failed} 个。")
                if not self.smoke:
                    messagebox.showwarning(
                        "部分窗口启动失败",
                        "\n\n".join(errors[:4]) + ("\n\n（更多信息见操作日志）" if len(errors) > 4 else ""),
                        parent=self.root,
                    )
            else:
                self._set_status(f"已成功启动 {opened} 个窗口。可点“置前”切换，或用“重新排列”整理窗口。")
                if single and not self.smoke:
                    pass

    def _close_selected_slot(self) -> None:
        if self.armed:
            return
        if self.selected_slot is None:
            return
        self._close_slot(self.selected_slot)

    def _close_slot(self, idx: int) -> None:
        slot = self.slots[idx]
        if not slot.hwnd or not user32.IsWindow(slot.hwnd):
            if slot.cdp:
                try:
                    slot.cdp.close()
                except Exception:
                    pass
            slot.cdp = None
            slot.cdp_ready = False
            slot.click_state = ""
            slot.hwnd = 0
            slot.pid = 0
            slot.state = STATE_CLOSED
            self._update_window_row(idx)
            return
        if post_close(slot.hwnd):
            slot.state = STATE_CLOSING
            self.close_deadlines[idx] = time.time() + 8.0
            self._update_window_row(idx)
            self._set_status(f"正在关闭窗口 {idx + 1}…")
            LOG.info("发送关闭消息：窗口 %d", idx + 1)
        else:
            self._set_status(f"窗口 {idx + 1} 关闭失败，可稍后重试。")

    def _close_all(self) -> None:
        if self.busy or self.armed:
            return
        running = [s for s in self.slots if s.hwnd and user32.IsWindow(s.hwnd)]
        if not running:
            self._set_status("当前没有打开的窗口。")
            return
        if not messagebox.askyesno(
            "关闭全部窗口",
            f"确定关闭 {len(running)} 个预约窗口吗？\n\n尚未提交的表单内容会丢失。",
            parent=self.root,
        ):
            return
        for slot in running:
            self._close_slot(slot.index)
        LOG.info("请求关闭全部窗口（%d 个）", len(running))
        self._set_status(f"已向 {len(running)} 个窗口发送关闭请求…")

    def _focus_selected_slot(self) -> None:
        if self.selected_slot is None:
            return
        slot = self.slots[self.selected_slot]
        if slot.hwnd and focus_window(slot.hwnd):
            self._set_status(f"已切换到窗口 {slot.index + 1}。")
        else:
            self._set_status("切换失败：窗口可能已经关闭。")

    def _reload_selected_slot(self) -> None:
        if self.armed:
            return
        if self.selected_slot is None:
            return
        slot = self.slots[self.selected_slot]
        if not slot.hwnd or not user32.IsWindow(slot.hwnd):
            self._set_status("窗口未运行，无法刷新。")
            return
        if not messagebox.askyesno(
            "刷新页面",
            f"刷新窗口 {slot.index + 1} 的页面吗？\n已填写但未提交的内容会丢失。",
            parent=self.root,
        ):
            return
        send_f5(slot.hwnd)
        self._set_status(f"已刷新窗口 {slot.index + 1} 的页面。")
        LOG.info("刷新窗口 %d", slot.index + 1)

    def _arrange_silent(self) -> None:
        self._arrange(show_message=False)

    def _scale_all_pages(self, zoom: float) -> None:
        """小窗口（尤其 9 窗口 3x3）里工行页面按钮可能被 overflow-x:hidden 裁掉，缩放页面让按钮进入可视区。"""
        if self.armed or self.busy:
            return
        slots = [s for s in self.slots if s.state == STATE_RUNNING and s.cdp]
        if not slots:
            messagebox.showwarning("没有运行中的窗口", "请先启动窗口。", parent=self.root)
            return
        pct = int(round(float(zoom) * 100))
        ok = 0
        for slot in slots:
            try:
                slot.cdp.evaluate(f"document.body.style.zoom='{float(zoom)}';'ok'", timeout=2.0)
                ok += 1
            except Exception:
                LOG.exception("设置页面缩放失败：窗口 %d", slot.index + 1)
        self._set_status(
            f"已设置 {ok}/{len(slots)} 个窗口页面缩放为 {pct}%；请重新截图取点（缩放后坐标会变化）。"
        )
        self.click_status_var.set(
            f"页面缩放 {pct}%。请重新“截图取点”，否则原坐标会失效。"
        )
        LOG.info("页面缩放：%d%%，%d 个窗口", pct, ok)

    def _arrange(self, show_message: bool = True) -> None:
        if self.armed:
            return
        running = [s for s in self.slots if s.hwnd and user32.IsWindow(s.hwnd)]
        if not running:
            if show_message:
                messagebox.showinfo("没有窗口", "当前没有已打开的预约窗口。", parent=self.root)
            return
        area = get_work_area(self.root.winfo_id())
        rects, cols, rows = tile_rects(self.window_count, area)
        moved = 0
        for slot in self.slots:
            if not slot.hwnd or not user32.IsWindow(slot.hwnd):
                continue
            if slot.index >= len(rects):
                continue
            x, y, w, h = rects[slot.index]
            try:
                if user32.IsIconic(slot.hwnd):
                    user32.ShowWindow(slot.hwnd, SW_RESTORE)
                user32.MoveWindow(slot.hwnd, x, y, w, h, True)
                moved += 1
            except Exception:
                LOG.exception("排列窗口 %d 失败", slot.index + 1)
        self._set_status(f"已按 {cols} 列 × {rows} 行排列 {moved} 个窗口。")
        LOG.info("排列窗口：%d 个，布局 %dx%d", moved, cols, rows)
        if show_message and moved:
            pass

    # ------------------------------------------------------------------
    # 定时器 / 重连
    # ------------------------------------------------------------------

    def _start_cdp_monitor(self) -> None:
        threading.Thread(target=self._cdp_monitor_loop, daemon=True, name="cdp-title-monitor").start()

    def _cdp_monitor_loop(self) -> None:
        while not self._cdp_monitor_stop.wait(3.0):
            if self._shutdown or self.armed:
                continue
            for slot in list(self.slots):
                if slot.state != STATE_RUNNING or not slot.cdp:
                    continue
                try:
                    person = self.person_for_slot(slot.index)
                    display = _display_for_person(person, self.people) if person else f"窗口 {slot.index + 1}"
                    slot.cdp.install_title_prefix(
                        slot.index + 1,
                        display if slot.shared else None,
                        timeout=2.0,
                    )
                except Exception:
                    # 页面导航中或连接断开时忽略，下一次再试
                    pass

    def _timer_tick(self) -> None:
        if self._shutdown:
            return
        try:
            self._refresh_window_states()
            self._check_close_deadlines()
            self._update_counts()
        except Exception:
            LOG.exception("定时刷新失败")
        finally:
            if not self._shutdown:
                self.root.after(1200, self._timer_tick)

    def _refresh_now(self) -> None:
        try:
            self._refresh_window_states()
            self._check_close_deadlines()
            self._update_counts()
            self._update_action_buttons()
            self._set_status("已刷新窗口状态。")
        except Exception:
            LOG.exception("手动刷新失败")

    def _refresh_window_states(self) -> None:
        if not any(s.hwnd for s in self.slots):
            return
        wins = list_edge_windows()
        by_hwnd = {w.hwnd: w for w in wins}
        changed = False
        for slot in self.slots:
            if not slot.hwnd:
                continue
            win = by_hwnd.get(slot.hwnd)
            if win is None:
                if not user32.IsWindow(slot.hwnd):
                    LOG.info("窗口 %d 已关闭", slot.index + 1)
                    slot.hwnd = 0
                    slot.pid = 0
                    slot.state = STATE_CLOSED
                    slot.title = ""
                    if slot.cdp:
                        try:
                            slot.cdp.close()
                        except Exception:
                            pass
                    slot.cdp = None
                    slot.cdp_ready = False
                    slot.click_state = ""
                    self.close_deadlines.pop(slot.index, None)
                    self._update_window_row(slot.index)
                    changed = True
                    if self.selected_slot == slot.index:
                        self._render_detail()
                continue
            if win.title != slot.title:
                slot.title = win.title
                self._update_window_row(slot.index)
                if self.selected_slot == slot.index:
                    self._render_detail()
            if slot.state == STATE_STARTING:
                slot.state = STATE_RUNNING
                self._update_window_row(slot.index)
                changed = True
        if changed:
            self._update_counts()
            self._refresh_click_ready()

    def _check_close_deadlines(self) -> None:
        now = time.time()
        for idx, deadline in list(self.close_deadlines.items()):
            if now < deadline:
                continue
            slot = self.slots[idx]
            if slot.hwnd and user32.IsWindow(slot.hwnd):
                slot.state = STATE_RUNNING
                self._update_window_row(idx)
                self._set_status(
                    f"窗口 {idx + 1} 仍未关闭：Edge 可能弹出了确认对话框，请在窗口中手动确认。"
                )
                LOG.warning("窗口 %d 未在 8 秒内关闭", idx + 1)
            self.close_deadlines.pop(idx, None)

    def _startup_reconnect(self) -> None:
        if self._shutdown or self.edge_mode == EDGE_MODE_NORMAL:
            return
        try:
            wins = list_edge_windows()
            claimed: set[int] = set()
            count = 0
            for slot in self.slots:
                person = self.person_for_slot(slot.index)
                display = _display_for_person(person, self.people) if person else f"窗口 {slot.index + 1}"
                if self.edge_mode == EDGE_MODE_SHARED:
                    marker = f"【窗口{slot.index + 1}·{display}】"
                else:
                    marker = f" - {display} - Microsoft"
                hits = [w for w in wins if marker in w.title and w.hwnd not in claimed]
                if len(hits) == 1:
                    win = hits[0]
                    slot.hwnd = win.hwnd
                    slot.pid = win.pid
                    slot.state = STATE_RUNNING
                    slot.title = win.title
                    claimed.add(win.hwnd)
                    count += 1
                    self._update_window_row(slot.index)
            if count:
                self._update_counts()
                self._refresh_windows_tree()
                self._set_status(f"已接管 {count} 个此前打开的 Edge 窗口。")
                LOG.info("启动时接管 %d 个已有窗口", count)
            if any(s.state == STATE_RUNNING for s in self.slots):
                worker = (
                    self._reconnect_shared_cdp_worker
                    if self.edge_mode == EDGE_MODE_SHARED
                    else self._reconnect_cdp_worker
                )
                threading.Thread(target=worker, daemon=True, name="cdp-reconnect").start()
        except Exception:
            LOG.exception("接管已有窗口失败")

    def _reconnect_shared_cdp_worker(self) -> None:
        try:
            port = read_debug_port(SHARED_PROFILE_ROOT, timeout=4)
            targets = list_targets(port)
        except Exception as exc:
            for slot in list(self.slots):
                if slot.state == STATE_RUNNING:
                    self.event_queue.put(("cdp_failed", slot.index, f"共享 Edge 调试端口不可用：{exc}"))
            return
        for slot in list(self.slots):
            if slot.state != STATE_RUNNING or slot.cdp:
                continue
            person = self.person_for_slot(slot.index)
            display = _display_for_person(person, self.people) if person else f"窗口 {slot.index + 1}"
            prefix = f"【窗口{slot.index + 1}·{display}】"
            target = next((t for t in targets if prefix in str(t.get("title", ""))), None)
            if not target:
                self.event_queue.put(
                    ("cdp_failed", slot.index, "没有找到带窗口编号的页面，请关闭后重新打开")
                )
                continue
            try:
                page = CdpPage(port, target)
                state = page.get_state(timeout=3.0)
                page.install_title_prefix(slot.index + 1, display)
                window_id = 0
                try:
                    window_id = int(
                        get_window_for_target(page, page.target_id).get("windowId", 0) or 0
                    )
                except Exception:
                    pass
                self.event_queue.put(
                    (
                        "shared_ready",
                        slot.index,
                        int(slot.hwnd),
                        int(slot.pid),
                        slot.title or str(target.get("title", "")),
                        page.target_id,
                        window_id,
                        page,
                        int(port),
                        str(state.get("url", "")),
                        str(state.get("width", 0)),
                        str(state.get("height", 0)),
                        str(state.get("scrollX", 0)),
                        str(state.get("scrollY", 0)),
                        "",
                    )
                )
            except Exception as exc:
                self.event_queue.put(("cdp_failed", slot.index, str(exc)))

    def _reconnect_cdp_worker(self) -> None:
        url = self.url_var.get().strip()
        for slot in list(self.slots):
            if slot.state != STATE_RUNNING or slot.cdp:
                continue
            person = self.person_for_slot(slot.index)
            if person:
                profile = profile_dir_for_person(person)
            else:
                profile = PROFILE_ROOT / f"窗口_{slot.index + 1}"
            if not profile.exists():
                self.event_queue.put(("cdp_failed", slot.index, "该窗口不是新版本启动的，没有调试端口"))
                continue
            try:
                page, port, _target = connect_page(profile, url, timeout=4)
                state = page.get_state(timeout=3.0)
                page.install_title_prefix(slot.index + 1)
                self.event_queue.put(
                    (
                        "cdp_ready",
                        slot.index,
                        page,
                        int(port),
                        str(state.get("url", "")),
                        str(state.get("width", 0)),
                        str(state.get("height", 0)),
                        str(state.get("scrollX", 0)),
                        str(state.get("scrollY", 0)),
                    )
                )
            except Exception as exc:
                self.event_queue.put(
                    ("cdp_failed", slot.index, f"{exc}（请关闭窗口后用“启动全部窗口”重新打开）")
                )

    def _maybe_show_welcome(self) -> None:
        if self.config.get("welcome_seen"):
            return
        self.config["welcome_seen"] = True
        self._save_config()
        messagebox.showinfo(
            f"欢迎使用{APP_NAME}",
            "使用流程：\n\n"
            "1. 顶部填写预约页面网址；\n"
            "2. 录入或导入预约人员，并分配到窗口；\n"
            "3. 选择窗口数量（4/6/8/9），点“启动全部窗口”；\n"
            "   共享模式第一次会关闭 Edge 并复制登录状态，之后可同时使用 Edge；\n"
            "4. 定时点击：在每个窗口里手动填好信息，停在预约按钮页面；\n"
            "   到“定时点击”里取点、设北京时间、勾选确认、准备执行；\n"
            "5. 一键填写：在“触发方式”选择“一键填写（到点，不提交）”，\n"
            "   到点先点击进入按钮一次，再自动填写姓名、身份证号、手机号，\n"
            "   然后由本人在各窗口点击提交。\n\n"
            "定时点击会向每个窗口发送一次真实左键点击，可能直接提交预约；\n"
            "一键填写不会点击预约/提交按钮，也不会绕过验证码、短信或人脸核验。\n\n"
            "共享模式下窗口标题会显示【窗口N·姓名】，便于区分。",
            parent=self.root,
        )

    def _warn_no_edge_once(self) -> None:
        if self.edge_path:
            return
        self._set_status("未找到 Microsoft Edge。请点击“工具 → 手动选择 Edge 程序…”。")

    # ------------------------------------------------------------------
    # 导入 / 导出
    # ------------------------------------------------------------------

    def _import_people(self) -> None:
        if self.busy or self.armed:
            return
        path = filedialog.askopenfilename(
            parent=self.root,
            title="导入预约人员 CSV",
            filetypes=[("CSV 文件", "*.csv"), ("文本文件", "*.txt"), ("所有文件", "*.*")],
            initialdir=str(DATA_DIR),
        )
        if not path:
            return
        try:
            raw = Path(path).read_bytes()
        except Exception as exc:
            messagebox.showerror("读取失败", f"无法读取文件：\n{exc}", parent=self.root)
            return
        text = None
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            messagebox.showerror(
                "编码无法识别",
                "无法识别文件编码。\n请在 Excel 中另存为“CSV UTF-8（逗号分隔）”后再导入。",
                parent=self.root,
            )
            return
        try:
            rows = list(csv.reader(io.StringIO(text)))
        except Exception as exc:
            messagebox.showerror("CSV 格式错误", f"无法解析 CSV：\n{exc}", parent=self.root)
            return

        rows = [r for r in rows if any(str(c).strip() for c in r)]
        if not rows:
            messagebox.showinfo("没有数据", "文件里没有可导入的数据。", parent=self.root)
            return

        header_map = self._detect_csv_header(rows[0])
        if header_map is not None:
            data_rows = rows[1:]
        else:
            header_map = {"name": 0, "phone": 1, "id_number": 2, "note": 3}
            data_rows = rows

        added = 0
        skipped = 0
        errors = 0
        for row in data_rows:
            def cell(key: str) -> str:
                idx = header_map.get(key, -1)
                if 0 <= idx < len(row):
                    return str(row[idx]).strip()
                return ""

            name = cell("name")
            if not name:
                skipped += 1
                continue
            phone = re.sub(r"\s+", "", cell("phone"))
            id_number = cell("id_number")
            note = cell("note")
            if len(name) > 30 or len(phone) > 25 or len(id_number) > 40:
                errors += 1
                continue
            duplicate = any(
                p.get("name", "").strip() == name and (
                    (phone and p.get("phone") == phone) or (id_number and p.get("id_number") == id_number)
                )
                for p in self.people
            )
            if duplicate:
                skipped += 1
                continue
            self.people.append(
                {
                    "id": uuid.uuid4().hex,
                    "name": name,
                    "phone": phone,
                    "id_number": id_number,
                    "note": note,
                    "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
            added += 1
        if added:
            self._save_people()
            self._refresh_people_tree()
            self._refresh_windows_tree()
            self._update_counts()
        self._set_status(f"CSV 导入完成：新增 {added} 人，跳过 {skipped} 人，格式异常 {errors} 行。")
        LOG.info("导入 CSV：新增 %d，跳过 %d，异常 %d", added, skipped, errors)
        messagebox.showinfo(
            "导入完成",
            f"新增：{added} 人\n跳过（重复或空行）：{skipped} 人\n格式异常：{errors} 行\n\n"
            "CSV 列顺序应为：姓名, 手机号, 证件号码, 备注",
            parent=self.root,
        )

    def _detect_csv_header(self, row: list[str]) -> Optional[dict[str, int]]:
        aliases = {
            "name": ("姓名", "名字", "预约人", "name"),
            "phone": ("手机号", "手机", "电话", "联系方式", "phone"),
            "id_number": ("证件号码", "身份证号", "身份证", "证件号", "id", "idnumber"),
            "note": ("备注", "说明", "网点", "note"),
        }
        found: dict[str, int] = {}
        for idx, cell in enumerate(row):
            value = str(cell).strip().lower()
            if not value:
                continue
            for key, names in aliases.items():
                if key in found:
                    continue
                if any(value == n.lower() or n.lower() in value for n in names):
                    found[key] = idx
        if "name" in found:
            return found
        return None

    def _export_people(self) -> None:
        if self.armed:
            return
        if not self.people:
            messagebox.showinfo("没有人员", "预约人员名单为空，无需导出。", parent=self.root)
            return
        default_name = f"预约人员_{datetime.now():%Y%m%d}.csv"
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="导出预约人员 CSV",
            defaultextension=".csv",
            initialfile=default_name,
            initialdir=str(DATA_DIR),
            filetypes=[("CSV 文件", "*.csv")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["姓名", "手机号", "证件号码", "备注"])
                for p in self.people:
                    writer.writerow(
                        [p.get("name", ""), p.get("phone", ""), p.get("id_number", ""), p.get("note", "")]
                    )
            self._set_status(f"已导出 {len(self.people)} 位预约人员。")
            LOG.info("导出人员：%d 人 -> %s", len(self.people), path)
            messagebox.showinfo("导出完成", f"已导出 {len(self.people)} 位预约人员：\n{path}", parent=self.root)
        except Exception as exc:
            messagebox.showerror("导出失败", f"无法写入文件：\n{exc}", parent=self.root)

    # ------------------------------------------------------------------
    # 日志 / 帮助
    # ------------------------------------------------------------------

    def _setup_logging_bridge(self) -> None:
        if any(isinstance(h, _UiLogHandler) for h in LOG.handlers):
            return
        handler = _UiLogHandler(self.event_queue)
        handler.setLevel(logging.INFO)
        LOG.addHandler(handler)

    def _pump_events(self) -> None:
        if self._shutdown:
            return
        drained = False
        try:
            while True:
                item = self.event_queue.get_nowait()
                if isinstance(item, tuple) and item and item[0] == "__log__":
                    _, level, msg = item
                    self._append_log(level, msg)
                elif isinstance(item, tuple):
                    self._handle_event(item)
                drained = True
        except queue.Empty:
            pass
        except Exception:
            LOG.exception("处理界面事件失败")
        finally:
            if not self._shutdown:
                self.root.after(120 if drained else 180, self._pump_events)

    def _append_log(self, level: str, msg: str) -> None:
        if not hasattr(self, "log_text"):
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        if level.startswith("WARN"):
            tag = "WARN"
        elif level.startswith("ERR") or level.startswith("CRIT"):
            tag = "ERROR"
        else:
            tag = "INFO"
        try:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", f"[{stamp}] {msg}\n", tag)
            # 只保留最近 500 行
            line_count = int(self.log_text.index("end-1c").split(".")[0])
            if line_count > 500:
                self.log_text.delete("1.0", f"{line_count - 500}.0")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        except Exception:
            pass

    def _clear_log(self) -> None:
        try:
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.configure(state="disabled")
        except Exception:
            pass

    def _open_path(self, path: Path) -> None:
        try:
            if not path.exists():
                path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))  # type: ignore[attr-defined]
            return
        except Exception:
            pass
        # 不再拉起 explorer.exe：部分机器的数据目录 ACL 会让 explorer 启动失败。
        # 退化为复制路径，用户可直接粘贴到资源管理器地址栏。
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(str(path))
        except Exception:
            pass
        messagebox.showinfo(
            "路径已复制",
            f"无法自动打开：\n{path}\n\n"
            "路径已经复制到剪贴板。\n"
            "请打开资源管理器，把路径粘贴到地址栏后回车。",
            parent=self.root,
        )

    def _open_readme(self) -> None:
        if README_FILE.exists():
            try:
                os.startfile(str(README_FILE))  # type: ignore[attr-defined]
                return
            except Exception:
                pass
        messagebox.showinfo(
            "使用说明",
            "未找到“使用说明.txt”。\n\n"
            "基本流程：填写网址 → 录入人员 → 分配窗口 → 启动全部窗口。\n"
            "一键填写只点进入按钮一次，再填姓名/身份证号/手机号，不点击、不提交；验证码和最终提交请本人操作。",
            parent=self.root,
        )

    def _open_windows_apps(self) -> None:
        try:
            os.startfile("ms-settings:appsfeatures")  # type: ignore[attr-defined]
            return
        except Exception:
            pass
        try:
            subprocess.Popen(
                ["cmd.exe", "/c", "start", "", "ms-settings:appsfeatures"],
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as exc:
            messagebox.showinfo(
                "请手动打开",
                "无法自动打开 Windows 应用设置。\n\n"
                "请按 Win+I → 应用 → 安装的应用 → Microsoft Edge → 修改 → 修复。\n"
                f"\n{exc}",
                parent=self.root,
            )

    def _environment_report(self) -> str:
        lines: list[str] = []
        edge_ok = bool(self.edge_path and Path(self.edge_path).is_file())
        lines.append("预约窗口管理助手 环境自检")
        lines.append("=" * 38)
        lines.append(f"版本：v{APP_VERSION}")
        lines.append(f"程序目录：{BASE_DIR}")
        lines.append(f"数据目录：{DATA_DIR}（首次运行自动创建）")
        lines.append(f"Edge：{self.edge_path or '未找到'}")
        lines.append(f"Edge 状态：{'正常' if edge_ok else '未找到，请重新检测/手动选择'}")
        lines.append(f"Edge 登录方式：{EDGE_MODE_LABELS.get(self.edge_mode, self.edge_mode)}")
        lines.append(
            f"点击触发方式：{TRIGGER_MODE_LABELS.get(self._trigger_mode(), self._trigger_mode())}"
        )
        lines.append(f"窗口数量：{self.window_count}；人员：{len(self.people)}")
        lines.append(f"兼容模式（禁用 GPU/no-sandbox）：{'开' if self.compat_disable_gpu else '关'}")
        security = getattr(self, "security_software", [])
        lines.append(f"安全软件：{'、'.join(security) if security else '未检测到'}")
        if security and self.edge_mode != EDGE_MODE_NORMAL:
            lines.append("  提示：安全软件可能拦截 Edge 调试端口，必要时用普通模式或放行。")
        try:
            area = get_work_area()
            lines.append(f"屏幕工作区：{area[2]}×{area[3]}（150% 缩放按物理/逻辑由系统处理）")
            lines.append(f"程序缩放比例：{self.root.winfo_fpixels('1i') / 96:.2f}x")
        except Exception:
            pass
        lines.append(f"数据目录可写：{'是' if os.access(DATA_DIR, os.W_OK) else '否'}")
        shared_copied = (SHARED_PROFILE_ROOT / ".copied").exists()
        lines.append(f"共享登录副本：{'已创建' if shared_copied else '未创建'}")
        port_file = SHARED_PROFILE_ROOT / "DevToolsActivePort"
        lines.append(f"共享配置 DevToolsActivePort：{'有（Edge 可能正在运行）' if port_file.exists() else '没有'}")
        try:
            usage = shutil.disk_usage(str(BASE_DIR))
            free_gb = usage.free / 1024**3
            lines.append(f"程序盘可用空间：{free_gb:.1f} GB")
            if free_gb < 1.0:
                lines.append("  提示：磁盘空间不足 1GB，可能影响 Edge 和便携包。")
        except Exception:
            pass
        try:
            count = sum(1 for n in _process_names_snapshot() if n == "msedge.exe")
            lines.append(f"当前 Edge 进程数：{count}")
        except Exception:
            pass
        lines.append("")
        lines.append("建议检查顺序：")
        lines.append("1. Edge 是否安装、是否能打开网页；")
        lines.append("2. 工具 → Edge 调试诊断，确认端口可用；")
        lines.append("3. 火绒/360 是否拦截调试端口；")
        lines.append("4. 修复 Edge：Win+I → 应用 → Microsoft Edge → 修改 → 修复；")
        lines.append("5. 共享登录异常：关闭 Edge 后删除 data\\Edge共享配置，再启动。")
        return "\n".join(lines)

    def _show_environment_check(self) -> None:
        if self.armed or self.busy:
            messagebox.showinfo("请稍后", "请先取消定时点击或等待启动结束，再做环境自检。", parent=self.root)
            return
        report = self._environment_report()
        win = tk.Toplevel(self.root)
        win.title("环境自检与 Edge 修复")
        win.transient(self.root)
        win.geometry("820x560")
        win.configure(bg=UI_APP_BG)
        win.minsize(680, 420)

        header = tk.Frame(win, bg=UI_SURFACE, padx=16, pady=12)
        header.pack(fill="x")
        tk.Label(
            header,
            text="环境自检",
            bg=UI_SURFACE,
            fg=UI_TEXT,
            font=("Microsoft YaHei UI", 14, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text="不会自动修改系统设置；修复 Edge 会打开 Windows 应用设置。",
            bg=UI_SURFACE,
            fg=UI_TEXT_MUTED,
            font=("Microsoft YaHei UI", 9),
        ).pack(anchor="w", pady=(4, 0))

        text_frame = tk.Frame(win, bg=UI_SURFACE)
        text_frame.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        text = tk.Text(
            text_frame,
            wrap="word",
            font=("Microsoft YaHei UI", 9),
            bg=UI_SURFACE,
            fg=UI_TEXT,
            relief="flat",
            padx=10,
            pady=8,
        )
        text.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(text_frame, orient="vertical", command=text.yview)
        sb.pack(side="right", fill="y")
        text.configure(yscrollcommand=sb.set)
        text.insert("1.0", report)
        text.configure(state="disabled")

        buttons = tk.Frame(win, bg=UI_APP_BG)
        buttons.pack(fill="x", padx=12, pady=(0, 12))

        def copy_report() -> None:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(report)
                self._set_status("环境自检报告已复制。")
            except Exception:
                pass

        ttk.Button(buttons, text="重新检测", command=lambda: (win.destroy(), self._show_environment_check())).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(buttons, text="Edge 调试诊断", command=self._show_edge_diagnosis).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(buttons, text="修复 Edge（应用设置）", command=self._open_windows_apps).pack(
            side="left", padx=(0, 6)
        )
        ttk.Button(buttons, text="复制报告", command=copy_report).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="关闭", command=win.destroy).pack(side="right")

    def _show_edge_diagnosis(self) -> None:
        if self.armed:
            messagebox.showwarning("定时点击已准备", "请先取消定时点击，再做 Edge 调试诊断。", parent=self.root)
            return
        self._set_status("正在诊断 Edge 调试端口…")
        threading.Thread(
            target=self._edge_diagnosis_worker,
            daemon=True,
            name="edge-diagnosis",
        ).start()

    def _edge_diagnosis_worker(self) -> None:
        try:
            report = run_edge_debug_diagnosis(self.edge_path, timeout=15)
        except Exception as exc:
            report = {
                "edge": self.edge_path,
                "security": getattr(self, "security_software", []),
                "crash_code": "",
                "port": 0,
                "port_file": False,
                "http": "",
                "exit_code": None,
                "ok": False,
                "error": f"诊断失败：{exc}",
            }
        self.event_queue.put(("edge_diagnosis", report))

    def _show_environment(self) -> None:
        area = get_work_area(self.root.winfo_id())
        running = sum(1 for s in self.slots if s.state == STATE_RUNNING)
        ready = sum(1 for s in self.slots if s.state == STATE_RUNNING and s.cdp_ready)
        tz_text, _ = system_timezone_text()
        info = (
            f"程序版本：{APP_VERSION}\n"
            f"Python：{sys.version.split()[0]}\n"
            f"Tk：{tk.TkVersion}\n"
            f"系统：{os.name} / Windows\n\n"
            f"北京时间：{beijing_text()}\n"
            f"{tz_text}\n"
            f"Edge 路径：{self.edge_path or '未找到'}\n"
            f"数据目录：{DATA_DIR}\n"
            f"工作区：{area[2]} × {area[3]}\n\n"
            f"预约人员：{len(self.people)} 人\n"
            f"窗口：{running} 运行 / {self.window_count} 配置\n"
            f"Edge 模式：{EDGE_MODE_LABELS.get(self.edge_mode, self.edge_mode)}\n"
            f"定时点击就绪：{ready} 个\n"
            f"网址：{self.url_var.get().strip() or '（未填写）'}"
        )
        messagebox.showinfo("环境检查", info, parent=self.root)

    def _show_about(self) -> None:
        messagebox.showinfo(
            f"关于{APP_NAME}",
            f"{APP_NAME} v{APP_VERSION}\n\n"
            "用于同时管理多个 Microsoft Edge 预约窗口，\n"
            "并在设定的北京时间对所有窗口同步点击一次。\n\n"
            "默认共用本机 Edge 登录状态（所有窗口同一账号）；\n"
            "也可切换为独立配置，或“普通窗口（无调试端口）”。\n"
            "普通窗口模式用 Win32 截图/顺序点击，约 0.5～2 秒，不是毫秒同步。\n"
            "新增“一键填写”：到目标时间点击进入按钮一次，\n"
            "然后自动填写姓名、身份证号、手机号，不点击、不提交，由本人在各窗口核对后手动提交。\n"
            "定时点击仍保留，会真实点击一次并可能直接提交。\n"
            "不会读取或绕过验证码、短信验证、身份核验。\n\n"
            "定时点击是真实鼠标点击，可能直接提交预约；\n"
            "预约规则、账号安全和信息使用请遵守银行规定并取得本人授权。",
            parent=self.root,
        )

    # ------------------------------------------------------------------
    # 事件 / 退出
    # ------------------------------------------------------------------

    def _handle_tk_exception(self, exc: type, val: BaseException, tb: Any) -> None:
        LOG.error("界面操作异常", exc_info=(exc, val, tb))
        try:
            messagebox.showerror(
                "程序错误",
                f"操作时出现错误：\n{val}\n\n详细信息已写入：\n{LOG_FILE}",
                parent=self.root,
            )
        except Exception:
            pass

    def on_close(self) -> None:
        if self.armed:
            if not messagebox.askyesno(
                "定时点击尚未执行",
                "当前还有等待中的定时点击。\n退出会取消本次定时点击，确定退出吗？",
                parent=self.root,
            ):
                return
            if self.armed_job:
                self.armed_job.cancel("程序退出")
            self.armed = False
            self.armed_job = None
        if self.busy:
            if not messagebox.askyesno(
                "正在启动窗口",
                "窗口正在启动中，现在退出可能导致部分窗口未完成打开。\n仍要退出吗？",
                parent=self.root,
            ):
                return
        running = [s for s in self.slots if s.hwnd and user32.IsWindow(s.hwnd)]
        if running and self.close_exit_var.get():
            for s in running:
                post_close(s.hwnd)
            LOG.info("退出并关闭 %d 个窗口", len(running))
        elif running:
            if not messagebox.askyesno(
                "退出程序",
                f"还有 {len(running)} 个预约窗口在运行。\n\n"
                "退出管理程序后，这些 Edge 窗口会保持打开，\n"
                "已登录的状态也会保留在各自配置中。\n\n确定退出吗？",
                parent=self.root,
            ):
                return
        self._shutdown = True
        self._cdp_monitor_stop.set()
        for slot in self.slots:
            if slot.cdp:
                try:
                    slot.cdp.close()
                except Exception:
                    pass
                slot.cdp = None
        LOG.info("程序退出")
        try:
            self.root.destroy()
        except Exception:
            pass


class _UiLogHandler(logging.Handler):
    def __init__(self, q: queue.Queue):
        super().__init__()
        self.q = q

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.q.put(("__log__", record.levelname, msg))
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 自检 / 启动
# ---------------------------------------------------------------------------


def run_self_test() -> int:
    print(f"{APP_NAME} v{APP_VERSION} 环境自检")
    print("-" * 52)
    checks: list[tuple[str, bool, str]] = []

    checks.append(("Windows 系统", os.name == "nt", "Windows" if os.name == "nt" else "非 Windows"))
    edge = find_edge()
    checks.append(("Microsoft Edge", bool(edge), edge or "未找到 msedge.exe"))
    try:
        probe = DATA_DIR / ".self_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(("数据目录可写", True, str(DATA_DIR)))
    except Exception as exc:
        checks.append(("数据目录可写", False, f"{DATA_DIR}（{exc}）"))
    try:
        import tkinter as _tk

        r = _tk.Tk()
        r.withdraw()
        tk_ver = str(_tk.TkVersion)
        r.destroy()
        checks.append(("图形界面 tkinter", True, f"Tk {tk_ver}"))
    except Exception as exc:
        checks.append(("图形界面 tkinter", False, str(exc)))
    try:
        area = get_work_area()
        checks.append(("显示器工作区", area[2] > 800 and area[3] > 600, f"{area[2]} × {area[3]}"))
        rects9, cols9, rows9 = tile_rects(9, area)
        checks.append(
            ("9 窗口布局", len(rects9) == 9 and cols9 == 3 and rows9 == 3, f"{cols9} × {rows9}")
        )
    except Exception as exc:
        checks.append(("显示器工作区", False, str(exc)))
    try:
        now = beijing_now()
        tz_text, _is_bj = system_timezone_text()
        checks.append(("北京时间", bool(now.strftime("%H:%M:%S")), f"{beijing_text(now)} / {tz_text}"))
    except Exception as exc:
        checks.append(("北京时间", False, str(exc)))
    try:
        people = load_json(PEOPLE_FILE, {"people": []})
        count = len(people.get("people", [])) if isinstance(people, dict) else 0
        checks.append(("人员数据读取", True, f"{count} 人"))
    except Exception as exc:
        checks.append(("人员数据读取", False, str(exc)))

    for name, ok, detail in checks:
        print(f"[{'OK' if ok else 'X '}] {name}：{detail}")
    print("-" * 52)
    ok_count = sum(1 for _n, ok, _d in checks if ok)
    print(f"通过 {ok_count}/{len(checks)} 项")
    if ok_count == len(checks):
        print("自检通过，可以启动程序。")
        return 0
    print("有项目未通过，请根据上面的提示处理。")
    return 1


def main() -> int:
    if os.name != "nt":
        print("此程序仅支持 Windows 10/11。")
        return 1
    if "--version" in sys.argv:
        print(f"{APP_NAME} v{APP_VERSION}")
        return 0
    if "--self-test" in sys.argv:
        return run_self_test()
    if "--edge-diagnose" in sys.argv:
        report = run_edge_debug_diagnosis(find_edge(), timeout=15)
        print(format_edge_diagnosis(report))
        return 0 if report.get("ok") else 1
    smoke = "--smoke-test" in sys.argv

    try:
        shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass

    root = tk.Tk()
    root.withdraw()
    mutex = None
    if not smoke:
        try:
            mutex = kernel32.CreateMutexW(None, False, "Local\\YuyueWindowManagerV5")
            if mutex and kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
                messagebox.showinfo(
                    APP_NAME,
                    "预约窗口管理助手已经在运行。\n请在任务栏中切换到已打开的窗口。",
                    parent=root,
                )
                root.destroy()
                return 0
        except Exception:
            pass

    try:
        root.deiconify()
        App(root, smoke=smoke)
        if smoke:
            root.after(2200, root.destroy)
        root.mainloop()
        if smoke:
            print("SMOKE OK")
        return 0
    except Exception as exc:
        LOG.exception("程序启动失败")
        try:
            messagebox.showerror(
                "启动失败",
                f"程序启动失败：\n{exc}\n\n详细信息：\n{LOG_FILE}",
                parent=root,
            )
        except Exception:
            pass
        return 1
    finally:
        if mutex:
            try:
                kernel32.CloseHandle(mutex)
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
