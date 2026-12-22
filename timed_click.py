# -*- coding: utf-8 -*-
"""
定时同步点击引擎
=================

* 北京时间（UTC+8）换算、解析与显示；
* 多窗口 CDP 点击的预检、倒计时、Barrier 同步和结果收集；
* 只点击一次，不自动重试；可随时取消。

点击本身由 edge_cdp.CdpPage.click() 完成；本模块不直接操作 Tk。
"""

from __future__ import annotations

import ctypes
import json
import logging
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlparse

from edge_cdp import CdpPage

BEIJING_TZ = timezone(timedelta(hours=8), "北京时间")

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def beijing_now() -> datetime:
    """当前北京时间（UTC+8），不依赖系统时区设置。"""
    return datetime.now(timezone.utc).astimezone(BEIJING_TZ)


def beijing_text(dt: Optional[datetime] = None, millis: bool = False) -> str:
    value = dt or beijing_now()
    if value.tzinfo is None:
        value = value.replace(tzinfo=BEIJING_TZ)
    value = value.astimezone(BEIJING_TZ)
    if millis:
        return value.strftime("%Y-%m-%d %H:%M:%S.") + f"{value.microsecond // 1000:03d}"
    return value.strftime("%Y-%m-%d %H:%M:%S")


def system_timezone_text() -> tuple[str, bool]:
    """返回系统时区描述和是否为中国标准时间（UTC+8）。"""
    try:
        local = datetime.now().astimezone()
        offset = local.utcoffset() or timedelta(0)
        total_minutes = int(offset.total_seconds() // 60)
        sign = "+" if total_minutes >= 0 else "-"
        hours, minutes = divmod(abs(total_minutes), 60)
        text = f"系统时区：UTC{sign}{hours:02d}:{minutes:02d}"
        if total_minutes == 480:
            return text + "（北京时间）", True
        return text + "（程序已自动按北京时间换算）", False
    except Exception:
        return "系统时区：未知（程序按北京时间换算）", False


def parse_beijing_time(text: str) -> datetime:
    """把 'YYYY-MM-DD HH:MM:SS[.fff]' 解析为北京时间。"""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("请填写执行时间")
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(raw, fmt)
            return dt.replace(tzinfo=BEIJING_TZ)
        except ValueError:
            continue
    raise ValueError("时间格式应为：YYYY-MM-DD HH:MM:SS（可带 .毫秒）")


def format_countdown(seconds: float) -> str:
    if seconds <= 0:
        return "00:00:00.000"
    total_ms = int(seconds * 1000)
    h, rem = divmod(total_ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _set_awake(active: bool) -> None:
    try:
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if active else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


@dataclass
class ClickParticipant:
    slot_index: int
    page: CdpPage
    x: int
    y: int
    target_desc: str = ""
    target_sig: str = ""
    viewport: tuple[int, int] = (0, 0)
    scroll: tuple[float, float] = (0.0, 0.0)
    url: str = ""

    @property
    def label(self) -> str:
        return f"窗口 {self.slot_index + 1}"


@dataclass
class ClickResult:
    slot_index: int
    sent_at: float = 0.0
    error: str = ""


@dataclass
class FillParticipant:
    """一键填写参与者：只提供页面和预约人资料，不需要点击坐标。"""

    slot_index: int
    page: CdpPage
    name: str
    id_number: str
    phone: str = ""
    note: str = ""
    expected_url: str = ""
    click1: tuple[int, int] = (0, 0)
    click2: tuple[int, int] = (0, 0)
    click1_sig: str = ""
    click2_sig: str = ""
    click1_scroll: tuple[float, float] = (0.0, 0.0)
    click2_scroll: tuple[float, float] = (0.0, 0.0)
    viewport: tuple[int, int] = (0, 0)
    zoom: str = ""
    scroll_containers: tuple[tuple[float, float], ...] = ()
    icbc_options: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"窗口 {self.slot_index + 1}"


@dataclass
class FillResult:
    slot_index: int
    at: float = 0.0
    error: str = ""
    filled: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    waiting: list[str] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.error and bool(self.filled) and not self.missing


class TimedFillJob:
    """到目标时间点击进入填写页一次，再扫描并填写姓名/身份证/手机号，绝不点击提交。"""

    FIELD_LABELS = {"name": "姓名", "id_number": "身份证号", "phone": "手机号"}

    def __init__(
        self,
        participants: list[FillParticipant],
        target_dt: datetime,
        event_queue: queue.Queue,
        logger: Optional[logging.Logger] = None,
        fill_timeout: float = 8.0,
        poll_interval: float = 0.25,
        entry_timeout: float = 8.0,
        entry_poll_interval: float = 0.15,
        step_delay: float = 0.35,
    ):
        self.participants = list(participants)
        self.target_dt = target_dt
        self.target_epoch = target_dt.timestamp()
        self.target_text = beijing_text(target_dt, millis=True) + "（一键填写，不提交）"
        self.event_queue = event_queue
        self.logger = logger or logging.getLogger("yuyue")
        self.fill_timeout = float(fill_timeout)
        self.poll_interval = float(poll_interval)
        self.entry_timeout = float(entry_timeout)
        self.entry_poll_interval = float(entry_poll_interval)
        self.step_delay = float(step_delay)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._started = False
        self._done = False
        self.results: dict[int, FillResult] = {}

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="timed-fill", daemon=True)
        self._thread.start()

    def cancel(self, reason: str = "用户取消") -> bool:
        # 开始填写之后不能撤销已经输入的内容。
        if self._started:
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

    @staticmethod
    def _required(p: FillParticipant) -> list[str]:
        required = ["name", "id_number"]
        if (p.phone or "").strip():
            required.append("phone")
        if p.icbc_options:
            required.extend(["branch", "exchange_time", "quantity"])
        return required

    def _attempt(self, p: FillParticipant) -> FillResult:
        required = self._required(p)
        now = time.time()
        try:
            data = p.page.fill_booking_form(
                {"name": p.name, "phone": p.phone, "id_number": p.id_number},
                timeout=4.0,
            )
            if not isinstance(data, dict):
                return FillResult(p.slot_index, now, "页面没有返回填写结果", [], required)
            filled = [str(x) for x in (data.get("filled") or [])]
            waiting = [str(x) for x in (data.get("waiting") or [])]
            ambiguous = [str(x) for x in (data.get("ambiguous") or [])]
            text_required = [x for x in required if x in ("name", "id_number", "phone")]
            if p.icbc_options and all(x in filled for x in text_required):
                extra = p.page.fill_icbc_options(p.icbc_options, timeout=6.0)
                if isinstance(extra, dict):
                    for key in ("branch", "exchange_time", "quantity"):
                        if extra.get(key) or extra.get("done"):
                            filled.append(key)
            filled = [x for x in filled if x in required]
            missing = [x for x in required if x not in filled]
            return FillResult(
                p.slot_index,
                now,
                "",
                filled,
                missing,
                [x for x in waiting if x in required],
                [x for x in ambiguous if x in required],
            )
        except Exception as exc:
            return FillResult(p.slot_index, now, str(exc), [], required)

    def _scroll_to(self, p: FillParticipant, scroll: tuple[float, float]) -> None:
        if not scroll:
            return
        try:
            p.page.evaluate(
                f"window.scrollTo({float(scroll[0])}, {float(scroll[1])});'ok'",
                timeout=1.5,
            )
            time.sleep(0.08)
        except Exception:
            pass

    def _apply_inner_scrolls(self, p: FillParticipant) -> None:
        """工行预约列表在 div.main 等内部容器滚动；只 window.scrollTo 不会动它。"""
        if not p.scroll_containers:
            return
        states = json.dumps([list(x) for x in p.scroll_containers])
        expr = (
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
        try:
            p.page.evaluate(expr, timeout=1.5)
        except Exception:
            pass

    def _ready_click(self, p: FillParticipant, step: int) -> str:
        """等待第 step 个按钮可点击后再点击；返回空字符串表示成功。"""
        if step == 1:
            x, y = p.click1
            sig, scroll = p.click1_sig, p.click1_scroll
            label = "第1次点击（进入填写页）"
        else:
            x, y = p.click2
            sig, scroll = p.click2_sig, p.click2_scroll
            label = "第2次点击（填写前）"
        deadline = time.time() + self.entry_timeout
        reason = "页面元素尚未出现"
        while time.time() < deadline:
            if self._stop.is_set():
                return "已取消"
            if getattr(p, "zoom", ""):
                try:
                    p.page.evaluate(
                        f"document.body.style.zoom={json.dumps(str(p.zoom))};'ok'",
                        timeout=1.5,
                    )
                except Exception:
                    pass
            self._scroll_to(p, scroll)
            self._apply_inner_scrolls(p)
            try:
                info = p.page.target_ready(int(x), int(y), sig, timeout=1.5)
            except Exception as exc:
                info = {"ready": False, "reason": str(exc)}
            if info.get("ready"):
                try:
                    p.page.click(int(x), int(y), timeout=5.0)
                    return ""
                except Exception as exc:
                    return f"{label}失败：{exc}"
            reason = str(info.get("reason") or "尚未就绪")
            if self._stop.wait(self.entry_poll_interval):
                return "已取消"
        return f"{label}超时：{reason}"

    def _enter(self, p: FillParticipant) -> str:
        if any(p.viewport):
            try:
                state = p.page.get_state(timeout=2.0)
                if (
                    abs(int(state.get("width", 0) or 0) - int(p.viewport[0])) > 4
                    or abs(int(state.get("height", 0) or 0) - int(p.viewport[1])) > 4
                ):
                    return (
                        f"窗口可视区变化：现在 {state.get('width')}×{state.get('height')}，"
                        f"取点时 {p.viewport[0]}×{p.viewport[1]}，请重新取两个点击位置"
                    )
            except Exception as exc:
                return f"无法读取窗口：{exc}"
        error = self._ready_click(p, 1)
        if error:
            return error
        # 点击进入填写页后留一点页面加载时间，随后由 _run 的扫描循环识别字段。
        if self._stop.wait(self.step_delay):
            return "已取消"
        return ""

    def _run(self) -> None:
        _set_awake(True)
        try:
            self._emit("fill_armed", self.target_text)
            self._log(
                logging.INFO,
                "一键填写已准备：%s，%d 个窗口；到点先点击进入页一次，再扫描填写，不提交",
                self.target_text,
                len(self.participants),
            )
            while time.time() < self.target_epoch:
                if self._stop.is_set():
                    return
                self._stop.wait(min(0.05, max(0.0, self.target_epoch - time.time())))
            if self._stop.is_set():
                return
            self._started = True
            self._emit("fill_started", self.target_text)

            # 第一阶段：并发等待并点击“进入填写页”按钮（只点一次）。
            # 提交按钮/预约按钮不在这里点击，由操作人员最后手动点击。
            with ThreadPoolExecutor(
                max_workers=max(1, min(9, len(self.participants)))
            ) as pool:
                entry_errors = list(pool.map(self._enter, self.participants))
            pending: list[FillParticipant] = []
            for p, err in zip(self.participants, entry_errors):
                if err:
                    self.results[p.slot_index] = FillResult(
                        p.slot_index, time.time(), err, [], self._required(p)
                    )
                    self._log(logging.WARNING, "窗口 %d 进入填写页失败：%s", p.slot_index + 1, err)
                else:
                    pending.append(p)

            # 第二阶段：进入页面后反复扫描字段并填写；不点击任何提交按钮。
            deadline = time.time() + self.fill_timeout
            while pending:
                if self._stop.is_set():
                    return
                with ThreadPoolExecutor(
                    max_workers=max(1, min(9, len(pending)))
                ) as pool:
                    for p, result in zip(pending, pool.map(self._attempt, pending)):
                        self.results[p.slot_index] = result
                pending = [
                    p
                    for p in pending
                    if self.results[p.slot_index].missing
                ]
                if not pending or time.time() >= deadline:
                    break
                self._stop.wait(self.poll_interval)
            for p in self.participants:
                r = self.results.get(p.slot_index) or FillResult(
                    p.slot_index, time.time(), "填写线程未返回结果", [], self._required(p)
                )
                self._emit("fill_result", r.slot_index, r)
            self._emit("fill_done", [self.results[p.slot_index] for p in self.participants], self.target_text)
        except Exception as exc:
            self._log(logging.ERROR, "一键填写异常：%s", exc)
            self._emit(
                "fill_failed",
                [FillResult(p.slot_index, time.time(), str(exc), [], self._required(p)) for p in self.participants],
                self.target_text,
            )
        finally:
            self._done = True
            _set_awake(False)


def element_signature(desc: dict) -> str:
    """用于判断取点位置是否仍是同一类元素。

    不把按钮文字纳入签名：银行的“立即预约/剩余3秒”等文字可能动态变化，
    文字变化不应导致定时点击被误取消；位置、滚动、viewport 仍会校验。
    """
    if not desc or not desc.get("ok"):
        return ""
    return f"{desc.get('tag','')}|{desc.get('id','')}"


def describe_element(desc: dict) -> str:
    if not desc or not desc.get("ok"):
        return "未识别到元素"
    tag = str(desc.get("tag", "") or "").lower()
    text = str(desc.get("text", "") or "").strip()
    text = text.replace("\n", " ")[:30]
    if text:
        return f"{tag}「{text}」"
    return tag or "未知元素"


def precheck_participant(p: ClickParticipant) -> tuple[list[str], dict, dict]:
    """检查单个窗口；返回 (问题列表, 页面状态, 目标描述)。"""
    problems: list[str] = []
    # 用户可能在不同窗口里滚到了不同位置；点击前统一回到取点时的滚动位置，
    # 这样同一个视口坐标在 9 个窗口里都指向同一个按钮。
    if p.scroll:
        try:
            p.page.evaluate(
                f"window.scrollTo({float(p.scroll[0])}, {float(p.scroll[1])});"
                "'ok'",
                timeout=2.0,
            )
            time.sleep(0.08)
        except Exception:
            pass
    try:
        state = p.page.get_state(timeout=2.0)
    except Exception as exc:
        return ([f"无法连接页面：{exc}"], {}, {})
    if state.get("ready") not in ("complete", "interactive"):
        problems.append(f"页面未加载完成（{state.get('ready')}）")
    width = int(state.get("width", 0) or 0)
    height = int(state.get("height", 0) or 0)
    if not (0 <= int(p.x) < width and 0 <= int(p.y) < height):
        problems.append(f"坐标 ({p.x},{p.y}) 超出可视区 {width}×{height}")
    if p.viewport and (
        abs(width - int(p.viewport[0])) > 4
        or abs(height - int(p.viewport[1])) > 4
    ):
        problems.append(f"窗口可视区变化：{width}×{height}，取点时是 {p.viewport[0]}×{p.viewport[1]}")
    if p.scroll:
        if abs(float(state.get("scrollX", 0)) - float(p.scroll[0])) > 4 or abs(
            float(state.get("scrollY", 0)) - float(p.scroll[1])
        ) > 4:
            problems.append("页面滚动位置已变化，请重新取点")
    if p.url:
        expected_host = (urlparse(p.url).hostname or "").lower().removeprefix("www.")
        actual_host = (urlparse(str(state.get("url", ""))).hostname or "").lower().removeprefix("www.")
        if expected_host and not (
            actual_host == expected_host or actual_host.endswith("." + expected_host)
        ):
            problems.append(f"页面域名不是预约网址（{actual_host or '空白页'}）")
    try:
        desc = p.page.describe_point(p.x, p.y, timeout=2.0)
    except Exception as exc:
        desc = {"ok": False}
        problems.append(f"无法读取点击位置：{exc}")
    if not desc.get("ok"):
        problems.append("点击位置没有可点击元素")
    else:
        sig = element_signature(desc)
        if p.target_sig and sig and sig != p.target_sig:
            problems.append(f"目标元素已变化（现在：{describe_element(desc)}）")
    return problems, state, desc


class ReadyClickJob:
    """页面就绪触发：目标时间后轮询按钮，全部/部分就绪再点击。"""

    def __init__(
        self,
        participants: list[ClickParticipant],
        target_dt: datetime,
        event_queue: queue.Queue,
        logger: Optional[logging.Logger] = None,
        ready_timeout: float = 8.0,
        monitor_lead: float = 10.0,
    ):
        self.participants = list(participants)
        self.target_dt = target_dt
        self.target_epoch = target_dt.timestamp()
        self.target_text = beijing_text(target_dt, millis=True) + "（页面就绪触发）"
        self.event_queue = event_queue
        self.logger = logger or logging.getLogger("yuyue")
        self.ready_timeout = float(ready_timeout)
        self.monitor_lead = float(monitor_lead)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._fired = False
        self._done = False
        self.results: dict[int, ClickResult] = {}

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="ready-click", daemon=True)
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

    def _check_ready(self, p: ClickParticipant) -> tuple[bool, str]:
        try:
            if p.scroll:
                p.page.evaluate(
                    f"window.scrollTo({float(p.scroll[0])}, {float(p.scroll[1])});'ok'",
                    timeout=1.5,
                )
            info = p.page.target_ready(p.x, p.y, p.target_sig, timeout=1.5)
            return bool(info.get("ready")), str(info.get("reason", ""))
        except Exception as exc:
            return False, str(exc)

    def _run(self) -> None:
        _set_awake(True)
        try:
            self._emit("click_armed", self.target_text)
            self._log(
                logging.INFO,
                "页面就绪触发已准备：%s，%d 个窗口，监测到 %s 后超时",
                self.target_text,
                len(self.participants),
                self.ready_timeout,
            )
            monitor_at = self.target_epoch - self.monitor_lead
            while True:
                remain = monitor_at - time.time()
                if remain <= 0:
                    break
                if self._stop.wait(min(0.5, remain)):
                    return
            deadline = self.target_epoch + self.ready_timeout
            ready: list[ClickParticipant] = []
            reasons: dict[int, str] = {}
            while True:
                if self._stop.is_set():
                    return
                with ThreadPoolExecutor(
                    max_workers=max(1, min(9, len(self.participants)))
                ) as pool:
                    futures = {pool.submit(self._check_ready, p): p for p in self.participants}
                    ready = []
                    reasons = {}
                    for future, p in futures.items():
                        try:
                            ok, reason = future.result(timeout=2.0)
                        except Exception as exc:
                            ok, reason = False, str(exc)
                        if ok:
                            ready.append(p)
                        else:
                            reasons[p.slot_index] = reason
                now = time.time()
                if now >= self.target_epoch and len(ready) == len(self.participants):
                    break
                if now >= deadline:
                    break
                self._stop.wait(0.12)
            if self._stop.is_set():
                return
            if not ready:
                text = "；".join(
                    f"{p.label}：{reasons.get(p.slot_index, '未就绪')}" for p in self.participants
                )
                self._emit(
                    "click_precheck_failed",
                    [f"到 {beijing_text(datetime.fromtimestamp(deadline, BEIJING_TZ), millis=True)} 仍无窗口就绪：{text}"],
                    self.target_text,
                )
                self._log(logging.ERROR, "页面就绪触发超时：%s", text)
                return
            if len(ready) < len(self.participants):
                problems = [
                    f"{p.label}：{reasons.get(p.slot_index, '未就绪')}"
                    for p in self.participants
                    if p not in ready
                ]
                self._emit("click_partial", problems, len(ready), self.target_text)
                self._log(
                    logging.WARNING,
                    "超时只点击已就绪的 %d 个窗口；未就绪：%s",
                    len(ready),
                    " | ".join(problems),
                )
            self.participants = ready
            # 等目标时间；页面提前就绪时也不提前点。
            while time.time() < self.target_epoch:
                if self._stop.is_set():
                    return
                self._stop.wait(min(0.05, max(0.0, self.target_epoch - time.time())))

            # 再给所有已就绪窗口一个统一的起跑点。
            click_at = time.time() + 0.15
            barrier = threading.Barrier(len(self.participants) + 1, timeout=5.0)
            results: dict[int, ClickResult] = {}
            result_lock = threading.Lock()
            threads: list[threading.Thread] = []

            def fire(p: ClickParticipant) -> None:
                try:
                    barrier.wait()
                except Exception:
                    return
                sent_at = time.time()
                error = ""
                try:
                    p.page.click(p.x, p.y, timeout=5.0)
                except Exception as exc:
                    error = str(exc)
                with result_lock:
                    results[p.slot_index] = ClickResult(p.slot_index, sent_at, error)

            for p in self.participants:
                th = threading.Thread(
                    target=fire, args=(p,), name=f"ready-click-{p.slot_index+1}", daemon=True
                )
                th.start()
                threads.append(th)
            while True:
                if self._stop.is_set():
                    return
                remain = click_at - time.time()
                if remain <= 0.002:
                    break
                self._stop.wait(min(0.02, max(0.001, remain)))
            self._fired = True
            try:
                barrier.wait()
            except Exception:
                pass
            for th in threads:
                th.join(timeout=6.0)
            self._done = True
            self.results = results
            for p in self.participants:
                r = results.get(p.slot_index) or ClickResult(
                    p.slot_index, 0.0, "点击线程未返回结果"
                )
                self._emit("click_result", r.slot_index, r.sent_at, r.error)
            self._emit("click_done", list(results.values()), self.target_text)
            stamps = [r.sent_at for r in results.values() if r.sent_at and not r.error]
            if stamps:
                spread_ms = (max(stamps) - min(stamps)) * 1000
                self._log(logging.INFO, "页面就绪触发完成，实际发送时间差 %.1f ms", spread_ms)
            else:
                self._log(logging.ERROR, "页面就绪触发完成，但没有成功发送的窗口")
        except Exception as exc:
            self._log(logging.ERROR, f"页面就绪触发异常：{exc}")
            self._emit("click_precheck_failed", [f"程序异常：{exc}"], self.target_text)
        finally:
            _set_awake(False)
            self._done = True


class TimedClickJob:
    """一次性定时点击任务。"""

    def __init__(
        self,
        participants: list[ClickParticipant],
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
        self._done = False
        self.results: dict[int, ClickResult] = {}

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="timed-click", daemon=True)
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
            self._log(logging.INFO, "定时点击已准备：%s，%d 个窗口", self.target_text, len(self.participants))

            # 先等到 T-4 秒，再做一次并行预检
            precheck_at = self.target_epoch - 4.0
            while True:
                remain = precheck_at - time.time()
                if remain <= 0:
                    break
                if self._stop.wait(min(0.5, remain)):
                    self._log(logging.INFO, "定时点击在倒计时中取消")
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
            valid: list[ClickParticipant] = []
            with ThreadPoolExecutor(max_workers=max(1, min(9, len(self.participants)))) as pool:
                futures = {pool.submit(precheck_participant, p): p for p in self.participants}
                for future, p in futures.items():
                    try:
                        issues, _state, _desc = future.result(timeout=2.5)
                    except Exception as exc:
                        issues = [f"检查超时或失败：{exc}"]
                    if issues:
                        problems.append(f"{p.label}：" + "；".join(issues))
                    else:
                        valid.append(p)
            if self._stop.is_set():
                return
            if not valid:
                self._emit("click_precheck_failed", problems or ["没有可执行窗口"], self.target_text)
                self._log(logging.ERROR, "定时点击预检失败：%s", " | ".join(problems))
                return
            if problems:
                self._emit("click_partial", problems, len(valid), self.target_text)
                self._log(
                    logging.WARNING,
                    "以下窗口预检失败已跳过，继续点击其余 %d 个：%s",
                    len(valid),
                    " | ".join(problems),
                )
            self.participants = valid
            self._emit("click_progress", f"预检通过，{len(valid)} 个窗口等待执行")

            # 等到 T-0.4 秒再创建线程，减少空转
            start_threads_at = self.target_epoch - 0.4
            while True:
                remain = start_threads_at - time.time()
                if remain <= 0:
                    break
                if self._stop.wait(min(0.1, remain)):
                    return
            if self._stop.is_set():
                return

            barrier = threading.Barrier(len(self.participants) + 1, timeout=5.0)
            results: dict[int, ClickResult] = {}
            result_lock = threading.Lock()
            threads: list[threading.Thread] = []

            def fire(p: ClickParticipant) -> None:
                try:
                    barrier.wait()
                except Exception:
                    return
                sent_at = time.time()
                error = ""
                try:
                    p.page.click(p.x, p.y, timeout=5.0)
                except Exception as exc:
                    error = str(exc)
                with result_lock:
                    results[p.slot_index] = ClickResult(p.slot_index, sent_at, error)

            for p in self.participants:
                th = threading.Thread(target=fire, args=(p,), name=f"click-{p.slot_index+1}", daemon=True)
                th.start()
                threads.append(th)

            # 精确等到目标时刻
            target_mono = time.monotonic() + (self.target_epoch - time.time())
            while True:
                if self._stop.is_set():
                    return
                remain = target_mono - time.monotonic()
                if remain <= 0.002:
                    break
                if remain > 0.05:
                    time.sleep(min(0.02, remain - 0.02))
            while time.monotonic() < target_mono:
                pass

            self._fired = True
            try:
                barrier.wait()
            except Exception:
                pass
            for th in threads:
                th.join(timeout=6.0)
            self._done = True

            self.results = results
            for p in self.participants:
                r = results.get(p.slot_index)
                if r is None:
                    r = ClickResult(p.slot_index, 0.0, "点击线程未返回结果")
                self._emit("click_result", r.slot_index, r.sent_at, r.error)
            self._emit("click_done", list(results.values()), self.target_text)
            stamps = [r.sent_at for r in results.values() if r.sent_at and not r.error]
            if stamps:
                spread_ms = (max(stamps) - min(stamps)) * 1000
                self._log(logging.INFO, "定时点击完成，实际发送时间差 %.1f ms", spread_ms)
            else:
                self._log(logging.ERROR, "定时点击完成，但没有成功发送的窗口")
        except Exception as exc:
            self._log(logging.ERROR, f"定时点击异常：{exc}")
            self._emit("click_precheck_failed", [f"程序异常：{exc}"], self.target_text)
        finally:
            _set_awake(False)
            self._done = True
