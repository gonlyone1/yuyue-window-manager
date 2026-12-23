# -*- coding: utf-8 -*-
"""
Edge 发现与启动辅助
===================

从主程序拆出的 Edge 相关工具：
  * msedge.exe 路径查找（注册表 / 安装位置 / PATH）；
  * 安全软件检测（火绒 / 360 / 电脑管家 / 金山）与进程快照；
  * Edge 崩溃异常码读取、调试诊断、失败信息格式化；
  * Edge 配置显示名预置、三种模式的启动参数构建。

依赖 win32_helpers（kernel32 / CREATE_NO_WINDOW）、edge_cdp（read_debug_port）、
data_helpers（atomic_write_json）。仅 Windows 可导入（winreg）。
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
import winreg
from ctypes import wintypes
from pathlib import Path
from typing import Any, Optional

from edge_cdp import read_debug_port
from win32_helpers import kernel32, CREATE_NO_WINDOW
from data_helpers import atomic_write_json

LOG = logging.getLogger("yuyue")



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
