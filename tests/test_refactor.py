#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_refactor.py — 架构拆分后的纯函数全量测试。

覆盖 data_helpers / timed_click / edge_cdp 中所有跨平台可测的函数，
逐分支验证。在 Linux 与 Windows 上均可运行（不依赖 WinDLL/winreg/tkinter）。

运行：python3 tests/test_refactor.py
"""
from __future__ import annotations

import sys
import json
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

# 让 tests/ 下的文件能 import 上级目录的模块
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data_helpers import (
    atomic_write_json, load_json, normalize_url, valid_url,
    mask_phone, mask_id, mask_note, clean_page_title,
    page_host_equivalent, _display_for_person, tile_rects, LAYOUTS,
)
from timed_click import (
    beijing_now, beijing_text, parse_beijing_time, format_countdown,
    system_timezone_text, element_signature, describe_element, BEIJING_TZ,
)
from edge_cdp import page_host, _same_url, _target_score, select_target

# ---------------------------------------------------------------------------
# 极简测试框架
# ---------------------------------------------------------------------------
_results: list[tuple[str, bool, str]] = []


def ck(name: str, cond: bool, detail: str = "") -> None:
    _results.append((name, bool(cond), detail))


def section(title: str) -> None:
    _results.append((f"§ {title}", True, ""))


# ===========================================================================
# data_helpers.normalize_url
# ===========================================================================
section("normalize_url")
ck("empty", normalize_url("") == "")
ck("whitespace", normalize_url("   ") == "")
ck("https kept", normalize_url("https://x.com/a") == "https://x.com/a")
ck("http kept", normalize_url("http://x.com") == "http://x.com")
ck("no scheme prepend", normalize_url("x.com/a") == "https://x.com/a")
ck("about kept", normalize_url("about:blank") == "about:blank")
ck("edge kept", normalize_url("edge://settings") == "edge://settings")
ck("upper scheme kept", normalize_url("FTP://x.com") == "FTP://x.com")
ck("digit-first scheme prepended", normalize_url("123abc://x") == "https://123abc://x")

# ===========================================================================
# data_helpers.valid_url
# ===========================================================================
section("valid_url")
ck("https ok", valid_url("https://x.com") is True)
ck("https path query", valid_url("http://x.com/a?b=c") is True)
ck("about ok", valid_url("about:blank") is True)
ck("file ok", valid_url("file:///c:/x") is True)
ck("https no netloc", valid_url("https://") is False)
ck("space in netloc", valid_url("http://x co m") is False)
ck("ftp rejected", valid_url("ftp://x.com") is False)
ck("empty rejected", valid_url("") is False)
ck("plain text rejected", valid_url("not a url") is False)

# ===========================================================================
# data_helpers.mask_phone
# ===========================================================================
section("mask_phone")
ck("empty", mask_phone("") == "")
ck("len4 all star", mask_phone("1234") == "****")
ck("len8 mid", mask_phone("12345678") == "12****78")
ck("len11 phone", mask_phone("15398090482") == "153****0482")
ck("strip", mask_phone("  15398090482  ") == "153****0482")
ck("len5", mask_phone("12345") == "12*45")

# ===========================================================================
# data_helpers.mask_id
# ===========================================================================
section("mask_id")
ck("empty", mask_id("") == "")
ck("len6 all star", mask_id("123456") == "******")
ck("len10", mask_id("1234567890") == "12******90")
ck("len18 idcard", mask_id("110108199001011234") == "110108********1234")
ck("len7", mask_id("1234567") == "12***67")
ck("strip", mask_id(" 110108199001011234 ") == "110108********1234")

# ===========================================================================
# data_helpers.mask_note
# ===========================================================================
section("mask_note")
ck("empty", mask_note("") == "")
ck("short kept", mask_note("short") == "short")
ck("len20 trunc", mask_note("A" * 20) == "A" * 15 + "…")
ck("strip+newline", mask_note("  a\nb  ") == "a b")
ck("custom limit", mask_note("A" * 10, limit=5) == "AAAA…")

# ===========================================================================
# data_helpers.clean_page_title
# ===========================================================================
section("clean_page_title")
ck("strip edge suffix", clean_page_title("预约 - Microsoft Edge") == "预约")
ck("trailing space", clean_page_title("预约 - Microsoft Edge ") == "预约")
ck("no suffix", clean_page_title("预约") == "预约")
ck("empty", clean_page_title("") == "（无标题）")
ck("display name strip", clean_page_title("预约 - 张三 - Microsoft Edge", "张三") == "预约")
ck("zero-width space", clean_page_title("\u200b预约\u200b - Microsoft Edge") == "预约")
ck("only suffix (strip quirk)", clean_page_title(" - Microsoft Edge") == "- Microsoft Edge")  # strip 去前导空格后 endswith 失配

# ===========================================================================
# data_helpers.page_host_equivalent
# ===========================================================================
section("page_host_equivalent")
ck("exact", page_host_equivalent("x.com", "x.com") is True)
ck("www strip both", page_host_equivalent("x.com", "www.x.com") is True)
ck("www strip left", page_host_equivalent("www.x.com", "x.com") is True)
ck("subdomain", page_host_equivalent("x.com", "a.x.com") is True)
ck("different host", page_host_equivalent("x.com", "y.com") is False)
ck("suffix attack", page_host_equivalent("x.com", "x.com.evil.com") is False)
ck("empty expected", page_host_equivalent("", "x.com") is False)
ck("empty actual", page_host_equivalent("x.com", "") is False)
ck("case insensitive", page_host_equivalent("x.com", "X.COM") is True)

# ===========================================================================
# data_helpers._display_for_person
# ===========================================================================
section("_display_for_person")
p1 = {"name": "张三", "phone": "15398090482", "id": "aaa1111"}
p2 = {"name": "李四", "phone": "13800138000", "id": "bbb2222"}
ck("unique name", _display_for_person(p1, [p1, p2]) == "张三")
ck("empty name", _display_for_person({"name": "", "phone": "", "id": "x"}, [{"name": ""}]) == "未命名")
ck("newline in name", _display_for_person({"name": "张\n三", "phone": "", "id": "x"}, [{"name": "张\n三"}]) == "张 三")
ck("long name trunc20", _display_for_person({"name": "A" * 25, "phone": "", "id": "x"}, [{"name": "A" * 25}]) == "A" * 20)
# 重名 + 手机号后四位
d1 = {"name": "张三", "phone": "15398090482", "id": "aaa1111"}
d2 = {"name": "张三", "phone": "13800138000", "id": "bbb2222"}
ck("dup phone suffix", _display_for_person(d1, [d1, d2]) == "张三·0482")
# 重名 + 短手机号 → 用 id 前四位
s1 = {"name": "张三", "phone": "123", "id": "abcdef123"}
s2 = {"name": "张三", "phone": "456", "id": "zzzz9999"}
ck("dup short phone id suffix", _display_for_person(s1, [s1, s2]) == "张三·abcd")
ck("strip name spaces", _display_for_person({"name": "  张三 ", "phone": "", "id": "x"}, [{"name": "  张三 "}]) == "张三")

# ===========================================================================
# data_helpers.tile_rects
# ===========================================================================
section("tile_rects")
AREA = (0, 0, 1920, 1080)
for cnt in (2, 4, 6, 8, 9):
    rects, cols, rows = tile_rects(cnt, AREA)
    ck(f"count={cnt} len", len(rects) == cnt, f"got {len(rects)}")
    ck(f"count={cnt} cols*rows>=cnt", cols * rows >= cnt, f"{cols}x{rows}")
    ck(f"count={cnt} all positive", all(w > 0 and h > 0 for _x, _y, w, h in rects))
# 9 窗口固定 3x3
r9, c9, rw9 = tile_rects(9, AREA)
ck("9 forced 3x3", (c9, rw9) == (3, 3), f"{c9}x{rw9}")
# 2 窗口 2x1
r2, c2, rw2 = tile_rects(2, AREA)
ck("2 is 2col", (c2, rw2) == (2, 1), f"{c2}x{rw2}")
# 窄屏减列：1000 宽 6 窗口 → cols 降到 1
rn, cn, rown = tile_rects(6, (0, 0, 1000, 800))
ck("narrow reduce cols", cn == 1, f"cols={cn}")
ck("narrow rows=6", rown == 6, f"rows={rown}")
# 窄屏 9 窗口仍 3 列
rn9, cn9, _ = tile_rects(9, (0, 0, 1000, 800))
ck("narrow 9 still 3col", cn9 == 3, f"cols={cn9}")
# 最后一列/行贴合右/底边
r2b, _, _ = tile_rects(2, AREA)
last_x, last_y, last_w, last_h = r2b[1]
ck("last col fits right", last_x + last_w == 1920, f"{last_x}+{last_w}={last_x+last_w}")
ck("last row fits bottom", last_y + last_h == 1080, f"{last_y}+{last_h}={last_y+last_h}")
# cell 最小尺寸
rmin, _, _ = tile_rects(9, (0, 0, 700, 500))
ck("min cell w>=320", all(w >= 320 for _x, _y, w, _h in rmin))
ck("min cell h>=200", all(h >= 200 for _x, _y, _w, h in rmin))
# LAYOUTS 常量
ck("LAYOUTS keys", set(LAYOUTS.keys()) == {2, 4, 6, 8, 9})

# ===========================================================================
# data_helpers.atomic_write_json / load_json
# ===========================================================================
section("atomic_write_json / load_json")
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    # 写入 + 读回
    f = tmp / "sub" / "data.json"  # 子目录不存在，应自动创建
    atomic_write_json(f, {"a": 1, "列表": [1, 2, 3]})
    ck("write creates parent", f.exists())
    ck("roundtrip", load_json(f, None) == {"a": 1, "列表": [1, 2, 3]})
    ck("no tmp leftover", not (tmp / "sub" / "data.json.tmp").exists())
    # 缺失文件 → default
    ck("missing default", load_json(tmp / "nope.json", {"d": 1}) == {"d": 1})
    # 损坏文件 → default + 备份
    bad = tmp / "bad.json"
    bad.write_text("{corrupt!!!", encoding="utf-8")
    ck("corrupt default", load_json(bad, {"d": 2}) == {"d": 2})
    backups = list(tmp.glob("bad.json.损坏-*"))
    ck("corrupt backup created", len(backups) == 1, f"{len(backups)} backups")
    # 覆盖写
    atomic_write_json(f, {"a": 99})
    ck("overwrite", load_json(f, None) == {"a": 99})

# ===========================================================================
# timed_click 时间函数
# ===========================================================================
section("beijing / time")
now = beijing_now()
ck("beijing_now tz+8", now.utcoffset() == timedelta(hours=8), str(now.utcoffset()))
dt = datetime(2026, 12, 14, 9, 0, 0, 500000, tzinfo=BEIJING_TZ)
ck("beijing_text no ms", beijing_text(dt) == "2026-12-14 09:00:00")
ck("beijing_text ms", beijing_text(dt, millis=True) == "2026-12-14 09:00:00.500")
naive = datetime(2026, 12, 14, 9, 0, 0)
ck("beijing_text naive", beijing_text(naive) == "2026-12-14 09:00:00")
ck("parse no ms", parse_beijing_time("2026-12-14 09:00:00") == dt.replace(microsecond=0))
ck("parse ms", parse_beijing_time("2026-12-14 09:00:00.500") == dt)
ck("parse tz beijing", parse_beijing_time("2026-12-14 09:00:00").utcoffset() == timedelta(hours=8))
try:
    parse_beijing_time("")
    ck("parse empty raises", False)
except ValueError:
    ck("parse empty raises", True)
try:
    parse_beijing_time("garbage")
    ck("parse garbage raises", False)
except ValueError:
    ck("parse garbage raises", True)
ck("countdown 0", format_countdown(0) == "00:00:00.000")
ck("countdown neg", format_countdown(-5) == "00:00:00.000")
ck("countdown 3661.5", format_countdown(3661.5) == "01:01:01.500")
ck("countdown 0.5", format_countdown(0.5) == "00:00:00.500")
ck("countdown 3600", format_countdown(3600) == "01:00:00.000")
tz_text, is_bj = system_timezone_text()
ck("sys_tz returns tuple", isinstance(tz_text, str) and isinstance(is_bj, bool))
ck("sys_tz has UTC", "UTC" in tz_text)

# ===========================================================================
# timed_click 元素签名/描述
# ===========================================================================
section("element_signature / describe_element")
ck("sig empty", element_signature({}) == "")
ck("sig no ok", element_signature({"tag": "button"}) == "")
ck("sig button|go", element_signature({"ok": True, "tag": "button", "id": "go"}) == "button|go")
ck("sig excludes text", element_signature({"ok": True, "tag": "button", "id": "go", "text": "立即预约"}) == "button|go")
ck("sig no id", element_signature({"ok": True, "tag": "div", "id": ""}) == "div|")
ck("desc no ok", describe_element({}) == "未识别到元素")
ck("desc button text", describe_element({"ok": True, "tag": "button", "text": "预约"}) == "button「预约」")
ck("desc div no text", describe_element({"ok": True, "tag": "div"}) == "div")
ck("desc text newline", describe_element({"ok": True, "tag": "a", "text": "预\n约"}) == "a「预 约」")
ck("desc text trunc30", describe_element({"ok": True, "tag": "a", "text": "X" * 40}) == "a「" + "X" * 30 + "」")

# ===========================================================================
# edge_cdp 纯函数
# ===========================================================================
section("edge_cdp page_host / _same_url / _target_score / select_target")
ck("page_host www", page_host("https://www.x.com/a") == "www.x.com")
ck("page_host sub", page_host("https://a.b.x.com/") == "a.b.x.com")
ck("page_host empty", page_host("") == "")
ck("same_url exact", _same_url("https://x.com/a", "https://x.com/a") is True)
ck("same_url diff path", _same_url("https://x.com/a", "https://x.com/b") is False)
ck("same_url diff host", _same_url("https://x.com", "https://y.com") is False)
ck("same_url case", _same_url("https://X.COM/a", "https://x.com/a") is True)
# _target_score
ck("score empty url", _target_score({"url": ""}, "https://x.com") == -100)
ck("score extension", _target_score({"url": "chrome-extension://abc/"}, "https://x.com") == -100)
ck("score page+http", _target_score({"type": "page", "url": "https://x.com/"}, "") == 25)  # 10+10(path)+5
ck("score same url", _target_score({"type": "page", "url": "https://x.com/a"}, "https://x.com/a") == 165)  # 10+100+40+10+5
ck("score same host", _target_score({"type": "page", "url": "https://x.com/other"}, "https://x.com/a") == 55)  # 10+40+5
# select_target
ck("select empty", select_target([], "https://x.com") is None)
ck("select no ws url", select_target([{"type": "page", "url": "https://x.com"}], "https://x.com") is None)
t_best = {"type": "page", "url": "https://x.com/a", "webSocketDebuggerUrl": "ws://h/p1"}
t_worse = {"type": "page", "url": "https://y.com/a", "webSocketDebuggerUrl": "ws://h/p2"}
picked = select_target([t_worse, t_best], "https://x.com/a")
ck("select picks best", picked is t_best)
# 无 page 类型时回退到任意有 ws url 的
t_svc = {"type": "service_worker", "url": "https://x.com/", "webSocketDebuggerUrl": "ws://h/p3"}
picked2 = select_target([t_svc], "https://x.com/")
ck("select fallback non-page", picked2 is t_svc)

# ===========================================================================
# 运行
# ===========================================================================
print("=" * 64)
print("纯函数全量测试")
print("=" * 64)
passed = failed = 0
cur_section = ""
for name, ok, detail in _results:
    if name.startswith("§ "):
        cur_section = name[2:]
        print(f"\n── {cur_section} ──")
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