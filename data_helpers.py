# -*- coding: utf-8 -*-
"""
数据与文本辅助（纯函数，跨平台）
================================

从主程序拆出的无 Win32 依赖工具：
  * 原子 JSON 写入 / 容错读取（损坏自动备份）；
  * URL 规范化与校验；
  * 手机号 / 身份证 / 备注脱敏；
  * 页面标题清洗、域名等价判断、预约人显示名；
  * 窗口平铺几何 tile_rects。

仅用标准库，Linux / Windows 均可导入与测试。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

LOG = logging.getLogger("yuyue")


# 窗口布局：窗口数 -> (列, 行)
LAYOUTS = {2: (2, 1), 4: (2, 2), 6: (3, 2), 8: (3, 3), 9: (3, 3)}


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
