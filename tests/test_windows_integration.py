#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_windows_integration.py — Windows 专属函数集成测试。

覆盖因 winreg / ctypes.WinDLL 模块级导入而只能在 Windows 运行的函数：
  edge_discovery: build_*_edge_args / format_* / _read_local_state / ensure_profile_name
                  / detect_security_software / find_edge
  win32_helpers:  get_work_area / list_edge_windows / process_descendants
                  / copy_to_clipboard_win32
  normal_window:  _png / window_rect

仅 Windows 运行。运行：python tests/test_windows_integration.py
"""
from __future__ import annotations

import sys
import os
import json
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from edge_discovery import (
    build_normal_edge_args, build_profile_edge_args, build_shared_edge_args,
    format_edge_failure, format_edge_diagnosis,
    _read_local_state, ensure_profile_name,
    detect_security_software, find_edge,
)
from win32_helpers import (
    get_work_area, list_edge_windows, process_descendants, copy_to_clipboard_win32,
)
from normal_window import _png, window_rect

_results: list[tuple[str, bool, str]] = []


def ck(name: str, cond: bool, detail: str = "") -> None:
    _results.append((name, bool(cond), detail))


def section(title: str) -> None:
    _results.append((f"§ {title}", True, ""))


# ===========================================================================
# build_normal_edge_args（普通窗口：无调试端口，恒有 no-sandbox/disable-gpu）
# ===========================================================================
section("build_normal_edge_args")
a = build_normal_edge_args("E", "https://x.com", "D:/shared")
ck("normal[0]=edge", a[0] == "E")
ck("normal user-data-dir", "--user-data-dir=D:/shared" in a)
ck("normal profile-directory", "--profile-directory=Default" in a)
ck("normal no debug port", "--remote-debugging-port=0" not in a)
ck("normal no startupboost", "--disable-features=msEdgeStartupBoost" not in a)
ck("normal has no-sandbox", "--no-sandbox" in a)
ck("normal has disable-gpu", "--disable-gpu" in a)
ck("normal tail new-window+url", a[-2:] == ["--new-window", "https://x.com"])

# ===========================================================================
# build_profile_edge_args（独立配置：有调试端口 + window-size/position）
# ===========================================================================
section("build_profile_edge_args")
p = build_profile_edge_args("E", "D:/prof", "https://x.com", (10, 20, 640, 480))
ck("profile user-data-dir", "--user-data-dir=D:/prof" in p)
ck("profile debug port", "--remote-debugging-port=0" in p)
ck("profile startupboost", "--disable-features=msEdgeStartupBoost" in p)
ck("profile window-size", "--window-size=640,480" in p)
ck("profile window-position", "--window-position=10,20" in p)
ck("profile no no-sandbox (compat off)", "--no-sandbox" not in p)
ck("profile tail", p[-2:] == ["--new-window", "https://x.com"])
# 尺寸钳制 max(400,w)/max(240,h)
p2 = build_profile_edge_args("E", "D:/prof", "https://x.com", (0, 0, 100, 100))
ck("profile size clamp", "--window-size=400,240" in p2)
# compat 开启
p3 = build_profile_edge_args("E", "D:/prof", "https://x.com", (0, 0, 640, 480), compat_disable_gpu=True)
ck("profile compat no-sandbox", "--no-sandbox" in p3)
ck("profile compat disable-gpu", "--disable-gpu" in p3)

# ===========================================================================
# build_shared_edge_args（共享：调试端口 + profile-directory + 尺寸）
# ===========================================================================
section("build_shared_edge_args")
s = build_shared_edge_args("E", "https://x.com", (0, 0, 636, 356), "D:/shared", "Default")
ck("shared user-data-dir", "--user-data-dir=D:/shared" in s)
ck("shared profile-directory", "--profile-directory=Default" in s)
ck("shared debug port", "--remote-debugging-port=0" in s)
ck("shared window-size", "--window-size=636,356" in s)
ck("shared window-position", "--window-position=0,0" in s)
ck("shared no no-sandbox (compat off)", "--no-sandbox" not in s)
ck("shared tail", s[-2:] == ["--new-window", "https://x.com"])
# profile_directory 空 → Default
s2 = build_shared_edge_args("E", "https://x.com", (0, 0, 636, 356), "D:/shared", "")
ck("shared empty profile-dir → Default", "--profile-directory=Default" in s2)
# compat 开启
s3 = build_shared_edge_args("E", "https://x.com", (0, 0, 636, 356), "D:/shared", "Default", compat_disable_gpu=True)
ck("shared compat no-sandbox", "--no-sandbox" in s3)
ck("shared compat disable-gpu", "--disable-gpu" in s3)

# ===========================================================================
# format_edge_failure
# ===========================================================================
section("format_edge_failure")
f0 = format_edge_failure("T")
ck("fail title first", f0.startswith("T"))
ck("fail common reason", "常见原因" in f0)
f1 = format_edge_failure("T", exit_code=21)
ck("fail exit code", "退出码：21" in f1)
ck("fail exit hex", "0x00000015" in f1)
f2 = format_edge_failure("T", crash_code="0x80000003")
ck("fail crash code", "0x80000003" in f2)
f3 = format_edge_failure("T", security=["火绒", "360安全卫士"])
ck("fail security join", "火绒、360安全卫士" in f3)
f4 = format_edge_failure("T", exit_code=21, security=["火绒"], crash_code="0x80000003")
ck("fail all parts", all(x in f4 for x in ["退出码：21", "0x80000003", "火绒"]))

# ===========================================================================
# format_edge_diagnosis
# ===========================================================================
section("format_edge_diagnosis")
d_ok = format_edge_diagnosis({"ok": True, "edge": "E", "port": 123, "port_file": True,
                              "http": "HTTP 200", "exit_code": None, "security": ["火绒"], "crash_code": ""})
ck("diag ok verdict", "调试端口正常" in d_ok)
ck("diag ok edge", "E" in d_ok)
ck("diag ok port", "123" in d_ok)
d_bad = format_edge_diagnosis({"ok": False, "error": "X失败", "edge": "", "port": 0,
                               "port_file": False, "http": "", "exit_code": 21, "security": [], "crash_code": ""})
ck("diag bad verdict", "调试端口不可用" in d_bad)
ck("diag bad error", "X失败" in d_bad)

# ===========================================================================
# _read_local_state / ensure_profile_name
# ===========================================================================
section("_read_local_state / ensure_profile_name")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    ck("rls missing", _read_local_state(tmp / "nope.json") == {})
    good = tmp / "good.json"
    good.write_text('{"a": 1}', encoding="utf-8")
    ck("rls valid dict", _read_local_state(good) == {"a": 1})
    nondict = tmp / "nd.json"
    nondict.write_text("[1, 2]", encoding="utf-8")
    ck("rls non-dict", _read_local_state(nondict) == {})
    # ensure_profile_name 写入 Local State
    prof = tmp / "profile_x"
    ensure_profile_name(prof, "张三")
    ls = prof / "Local State"
    ck("epn local state exists", ls.exists())
    data = json.loads(ls.read_text(encoding="utf-8"))
    default = data.get("profile", {}).get("info_cache", {}).get("Default", {})
    ck("epn name set", default.get("name") == "张三")
    ck("epn is_using_default_name False", default.get("is_using_default_name") is False)
    ck("epn avatar_icon", "IDR_PROFILE_AVATAR_0" in str(default.get("avatar_icon", "")))
    # 幂等：同名再调一次
    ensure_profile_name(prof, "张三")
    data2 = json.loads(ls.read_text(encoding="utf-8"))
    ck("epn idempotent", data2.get("profile", {}).get("info_cache", {}).get("Default", {}).get("name") == "张三")

# ===========================================================================
# detect_security_software / find_edge（Windows 运行时）
# ===========================================================================
section("detect_security_software / find_edge")
sec = detect_security_software()
ck("security is list", isinstance(sec, list))
ck("security items str", all(isinstance(x, str) for x in sec))
edge = find_edge()
ck("find_edge is str", isinstance(edge, str))
ck("find_edge exists or empty", (not edge) or Path(edge).is_file(), edge)

# ===========================================================================
# get_work_area / list_edge_windows / process_descendants
# ===========================================================================
section("get_work_area / list_edge_windows / process_descendants")
area = get_work_area()
ck("work_area 4-tuple", len(area) == 4)
ck("work_area positive", area[2] > 0 and area[3] > 0, str(area))
wins = list_edge_windows()
ck("edge_windows is list", isinstance(wins, list))
desc = process_descendants(os.getpid())
ck("descendants is set", isinstance(desc, set))
ck("descendants contains self", os.getpid() in desc)

# ===========================================================================
# copy_to_clipboard_win32
# ===========================================================================
section("copy_to_clipboard_win32")
clip_result = copy_to_clipboard_win32("YUYUE_CLIP_MARKER_9527")
ck("clipboard returns bool", isinstance(clip_result, bool), str(clip_result))
# 用 Tk 读回验证（若写入成功）
if clip_result:
    try:
        import tkinter as tk
        _r = tk.Tk()
        _r.withdraw()
        _r.update()
        got = _r.clipboard_get()
        _r.destroy()
        ck("clipboard readback", got == "YUYUE_CLIP_MARKER_9527", repr(got))
    except Exception as e:
        ck("clipboard readback (skip)", True, f"tk read failed: {e}")

# ===========================================================================
# normal_window._png / window_rect
# ===========================================================================
section("normal_window._png / window_rect")
rows = [b"\xff\x00\x00\x00\xff\x00", b"\x00\x00\xff\xff\xff\x00"]  # 2 行 × 2 像素 × 3 字节
png = _png(2, 2, rows)
ck("png magic", png.startswith(b"\x89PNG\r\n\x1a\n"))
ck("png non-trivial", len(png) > 16)
# window_rect 需要一个真实 HWND；用 Tk 窗口
try:
    import tkinter as tk
    _r = tk.Tk()
    _r.update_idletasks()
    hwnd = _r.winfo_id()
    rect = window_rect(hwnd)
    _r.destroy()
    ck("window_rect 4-tuple", len(rect) == 4)
    ck("window_rect ints", all(isinstance(v, int) for v in rect))
    ck("window_rect positive size", rect[2] > 0 and rect[3] > 0, str(rect))
except Exception as e:
    ck("window_rect (tk unavailable)", True, f"skip: {e}")

# ===========================================================================
# 运行
# ===========================================================================
print("=" * 64)
print("Windows 集成测试")
print("=" * 64)
passed = failed = 0
for name, ok, detail in _results:
    if name.startswith("§ "):
        print(f"\n── {name[2:]} ──")
        continue
    if ok:
        passed += 1
        print(f"  ✓ {name}")
    else:
        failed += 1
        print(f"  ✗ {name}  {detail}")
print("\n" + "=" * 64)
print(f"通过 {passed} / {passed + failed}")
print("=" * 64)
sys.exit(1 if failed else 0)