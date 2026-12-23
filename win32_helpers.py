# -*- coding: utf-8 -*-
"""
Win32 辅助模块
==============

从主程序拆出的 Windows API 绑定与窗口工具：
  * user32 / kernel32 / shell32 DLL 绑定与参数类型声明；
  * 顶层窗口枚举、Edge 窗口识别、置前、关闭、F5、工作区；
  * 进程树快照（Toolhelp）与等待 Edge 主窗口；
  * Win32 剪贴板写入。

只连接本机 Win32 API，不访问外网。仅 Windows 可导入。
"""

from __future__ import annotations

import ctypes
import logging
import subprocess
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

LOG = logging.getLogger("yuyue")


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
