# -*- coding: utf-8 -*-
"""
Edge CDP 轻量客户端
=====================

只使用 Python 标准库，实现：
  * 从 Edge profile 的 DevToolsActivePort 读取远程调试端口；
  * 通过 /json/list 选择页面目标；
  * 原生 WebSocket（握手、掩码帧、分片、ping/pong）；
  * Runtime.evaluate / Page.captureScreenshot / Input.dispatchMouseEvent；
  * 页面标题注入、点击坐标描述、红点预览。

本模块只连接 127.0.0.1 上由本程序启动的 Edge，不访问外网。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse


class CdpError(RuntimeError):
    """CDP 连接、协议或执行错误。"""


def _ws_accept(key: str) -> str:
    raw = (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
    return base64.b64encode(hashlib.sha1(raw).digest()).decode("ascii")


class _WebSocket:
    """最小 WebSocket 客户端，只用于本地 CDP。"""

    def __init__(self, ws_url: str, timeout: float = 5.0):
        parsed = urlparse(ws_url)
        if parsed.scheme != "ws" or not parsed.hostname:
            raise CdpError(f"不支持的 WebSocket 地址：{ws_url}")
        self.host = parsed.hostname
        self.port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        self.sock = socket.create_connection((self.host, self.port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = bytearray()
        self._lock = threading.Lock()
        self.closed = False
        try:
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            request = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                "\r\n"
            ).encode("ascii")
            self.sock.sendall(request)
            header = b""
            while b"\r\n\r\n" not in header:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise CdpError("WebSocket 握手连接被关闭")
                header += chunk
            header_part, _, rest = header.partition(b"\r\n\r\n")
            self._buf.extend(rest)
            lines = header_part.split(b"\r\n")
            status_line = lines[0].decode("latin-1", errors="replace")
            parts = status_line.split()
            if len(parts) < 2 or parts[1] != "101":
                raise CdpError(f"WebSocket 握手失败：{status_line}")
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if b":" in line:
                    k, v = line.split(b":", 1)
                    headers[k.decode("latin-1").strip().lower()] = v.decode("latin-1").strip()
            if headers.get("sec-websocket-accept") != _ws_accept(key):
                raise CdpError("WebSocket 握手校验失败")
        except Exception:
            self.sock.close()
            raise

    def _send_frame(self, payload: bytes, opcode: int = 0x1) -> None:
        if self.closed:
            raise CdpError("WebSocket 已关闭")
        header = bytearray([0x80 | (opcode & 0x0F)])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise CdpError("WebSocket 连接已断开")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _recv_frame(self) -> tuple[bool, int, bytes]:
        b1, b2 = self._recv_exact(2)
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8))[0]
        if length > 64 * 1024 * 1024:
            raise CdpError("WebSocket 消息过大")
        mask_key = self._recv_exact(4) if masked else b""
        payload = self._recv_exact(length) if length else b""
        if masked and mask_key:
            payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        if opcode == 0x9:  # ping
            try:
                self._send_frame(payload, 0xA)  # pong
            except Exception:
                pass
            return self._recv_frame()
        if opcode == 0xA:  # pong
            return self._recv_frame()
        if opcode == 0x8:
            self.closed = True
            raise CdpError("WebSocket 已关闭")
        return fin, opcode, payload

    def send_text(self, text: str, timeout: float = 5.0) -> None:
        with self._lock:
            self.sock.settimeout(timeout)
            self._send_frame(text.encode("utf-8"), 0x1)

    def recv_text(self, timeout: float = 5.0) -> str:
        with self._lock:
            self.sock.settimeout(timeout)
            parts: list[bytes] = []
            while True:
                fin, opcode, payload = self._recv_frame()
                if opcode == 0x1:
                    parts = [payload]
                elif opcode == 0x0:
                    parts.append(payload)
                else:
                    continue
                if fin:
                    return b"".join(parts).decode("utf-8", errors="replace")

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.close()
        except Exception:
            pass


class CdpPage:
    """一个 Edge 页面目标的 CDP 连接。"""

    def __init__(self, port: int, target: dict):
        self.port = int(port)
        self.target = dict(target)
        self.target_id = str(target.get("id", ""))
        self.ws_url = str(target.get("webSocketDebuggerUrl", ""))
        if not self.ws_url:
            raise CdpError("页面目标没有 webSocketDebuggerUrl")
        self.ws = _WebSocket(self.ws_url)
        self._id = 0
        self._lock = threading.Lock()

    def request(self, method: str, params: Optional[dict] = None, timeout: float = 5.0) -> dict:
        with self._lock:
            self._id += 1
            msg_id = self._id
            self.ws.send_text(
                json.dumps({"id": msg_id, "method": method, "params": params or {}}, ensure_ascii=False),
                timeout=timeout,
            )
            deadline = time.time() + timeout
            while True:
                remain = max(0.1, deadline - time.time())
                raw = self.ws.recv_text(timeout=remain)
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if msg.get("id") != msg_id:
                    continue
                if "error" in msg:
                    err = msg.get("error") or {}
                    raise CdpError(f"{method}: {err.get('message') or err}")
                result = msg.get("result")
                return result if isinstance(result, dict) else {}

    def evaluate(self, expression: str, timeout: float = 5.0) -> Any:
        result = self.request(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
                "userGesture": False,
            },
            timeout=timeout,
        )
        if "exceptionDetails" in result:
            details = result.get("exceptionDetails") or {}
            text = details.get("text") or "JavaScript 执行失败"
            raise CdpError(str(text))
        value = result.get("result") or {}
        return value.get("value")

    def get_state(self, timeout: float = 3.0) -> dict:
        expr = """(() => ({
            url: location.href,
            title: document.title || "",
            ready: document.readyState,
            width: window.innerWidth,
            height: window.innerHeight,
            dpr: window.devicePixelRatio || 1,
            scrollX: window.scrollX || 0,
            scrollY: window.scrollY || 0,
            contentType: document.contentType || "",
            bodyText: String((document.body && document.body.innerText) || "").slice(0, 200)
        }))()"""
        value = self.evaluate(expr, timeout=timeout)
        if not isinstance(value, dict):
            raise CdpError("无法读取页面状态")
        return value

    def navigate(self, url: str, timeout: float = 10.0) -> dict:
        result = self.request("Page.navigate", {"url": url}, timeout=timeout)
        error_text = str(result.get("errorText", "") or "")
        if error_text:
            raise CdpError(f"页面导航失败：{error_text}")
        return result

    def install_title_prefix(self, slot_no: int, person_name: Optional[str] = None, timeout: float = 3.0) -> str:
        label = f"窗口{slot_no}"
        if person_name:
            label += f"·{person_name}"
        prefix = json.dumps(f"【{label}】", ensure_ascii=False)
        expr = f"""(() => {{
            const prefix = {prefix};
            function fixTitle() {{
                let t = document.title || "预约页面";
                t = String(t).replace(/^【窗口\\d+(?:·[^】]*)?】/, "");
                if (!t) t = "预约页面";
                const next = prefix + t;
                if (document.title !== next) document.title = next;
            }}
            fixTitle();
            if (!window.__yuyue_title_timer) {{
                window.__yuyue_title_timer = setInterval(fixTitle, 1000);
            }}
            if (!window.__yuyue_title_observer) {{
                try {{
                    const target = document.documentElement || document;
                    const observer = new MutationObserver(fixTitle);
                    observer.observe(target, {{subtree: true, childList: true, characterData: true}});
                    window.__yuyue_title_observer = observer;
                }} catch (e) {{}}
            }}
            return document.title;
        }})()"""
        value = self.evaluate(expr, timeout=timeout)
        return str(value or "")

    def describe_point(self, x: int, y: int, timeout: float = 3.0) -> dict:
        expr = f"""(() => {{
            const x = {int(x)}, y = {int(y)};
            const el = document.elementFromPoint(x, y);
            if (!el) return JSON.stringify({{ok: false, x, y}});
            const r = el.getBoundingClientRect();
            const text = String(el.innerText || el.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 80);
            return JSON.stringify({{
                ok: true, x, y,
                tag: String(el.tagName || "").toLowerCase(),
                id: String(el.id || ""),
                cls: String(el.className || "").slice(0, 120),
                text,
                rect: [r.left, r.top, r.width, r.height],
                scrollX: window.scrollX || 0,
                scrollY: window.scrollY || 0,
                width: window.innerWidth,
                height: window.innerHeight,
                title: document.title || "",
                url: location.href,
                ready: document.readyState
            }});
        }})()"""
        value = self.evaluate(expr, timeout=timeout)
        if isinstance(value, str):
            try:
                data = json.loads(value)
            except json.JSONDecodeError:
                data = {"ok": False}
        elif isinstance(value, dict):
            data = value
        else:
            data = {"ok": False}
        return data

    def target_ready(self, x: int, y: int, target_sig: str = "", timeout: float = 2.0) -> dict:
        """检查取点位置的目标是否已经可点击（CDP 页面就绪触发）。"""
        sig = json.dumps(str(target_sig or ""))
        expr = f"""(() => {{
            const x = {int(x)}, y = {int(y)};
            const expected = {sig};
            const el = document.elementFromPoint(x, y);
            if (!el) return JSON.stringify({{ready: false, reason: "no_element"}});
            const holder = el.closest('button,a,[role="button"],input[type="button"],input[type="submit"],label') || el;
            const style = window.getComputedStyle(holder);
            const cls = String(holder.className || "");
            const disabled = !!(
                holder.disabled ||
                holder.getAttribute('disabled') !== null ||
                holder.getAttribute('aria-disabled') === 'true' ||
                style.pointerEvents === 'none' ||
                /(^|[\\s_-])(disabled|inactive|gray|grey)([\\s_-]|$)/i.test(cls)
            );
            const text = String(holder.innerText || holder.textContent || el.innerText || "").replace(/\\s+/g, " ").trim();
            const blockedText = /未开始|预约未开始|暂未开放|未开放|已结束|已抢完|无库存|预约已结束|已售罄/.test(text);
            const sigNow = String(el.tagName || "").toLowerCase() + "|" + String(el.id || "");
            const sigOk = !expected || sigNow === expected;
            return JSON.stringify({{
                ready: (!disabled && !blockedText && sigOk),
                disabled, blockedText, sigOk,
                sig: sigNow,
                tag: String(el.tagName || "").toLowerCase(),
                id: String(el.id || ""),
                text: text.slice(0, 80),
                reason: disabled ? "disabled" : (blockedText ? "not_open" : (sigOk ? "ready" : "element_changed"))
            }});
        }})()"""
        value = self.evaluate(expr, timeout=timeout)
        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return {"ready": False, "reason": "invalid_json"}
        return value if isinstance(value, dict) else {"ready": False, "reason": "invalid"}

    def preview_point(self, x: int, y: int, timeout: float = 3.0) -> bool:
        expr = f"""(() => {{
            const x = {int(x)}, y = {int(y)};
            const old = document.getElementById("__yuyue_click_mark");
            if (old) old.remove();
            const d = document.createElement("div");
            d.id = "__yuyue_click_mark";
            d.style.cssText = "position:fixed;left:" + x + "px;top:" + y +
                "px;width:18px;height:18px;margin-left:-9px;margin-top:-9px;" +
                "border:3px solid #e11d48;border-radius:50%;z-index:2147483647;" +
                "pointer-events:none;box-shadow:0 0 0 2px #fff, 0 0 8px #e11d48;";
            (document.body || document.documentElement).appendChild(d);
            setTimeout(() => d.remove(), 2600);
            return true;
        }})()"""
        return bool(self.evaluate(expr, timeout=timeout))

    def click(self, x: int, y: int, timeout: float = 5.0) -> None:
        base = {"x": int(x), "y": int(y), "button": "left", "clickCount": 1, "pointerType": "mouse"}
        self.request(
            "Input.dispatchMouseEvent",
            dict(base, type="mousePressed", buttons=1),
            timeout=timeout,
        )
        self.request(
            "Input.dispatchMouseEvent",
            dict(base, type="mouseReleased", buttons=0),
            timeout=timeout,
        )

    def screenshot(self, timeout: float = 8.0) -> tuple[bytes, int, int]:
        metrics = self.request("Page.getLayoutMetrics", timeout=timeout)
        viewport = metrics.get("cssLayoutViewport") or metrics.get("layoutViewport") or {}
        width = int(float(viewport.get("clientWidth", 0) or 0))
        height = int(float(viewport.get("clientHeight", 0) or 0))
        if width <= 0 or height <= 0:
            state = self.get_state(timeout=timeout)
            width = int(state.get("width", 0) or 0)
            height = int(state.get("height", 0) or 0)
        if width <= 0 or height <= 0:
            raise CdpError("无法读取页面可视区尺寸")
        # clip 使用的是“页面坐标”，不是“视口坐标”；页面横向/纵向滚动后
        # 必须加上 scrollX/scrollY，否则截到的是页面左上角，和用户看到的区域不一致。
        scroll_x = 0.0
        scroll_y = 0.0
        try:
            state = self.get_state(timeout=timeout)
            scroll_x = float(state.get("scrollX", 0) or 0)
            scroll_y = float(state.get("scrollY", 0) or 0)
        except Exception:
            pass
        result = self.request(
            "Page.captureScreenshot",
            {
                "format": "png",
                "fromSurface": True,
                "captureBeyondViewport": False,
                "clip": {
                    "x": scroll_x,
                    "y": scroll_y,
                    "width": width,
                    "height": height,
                    "scale": 1,
                },
            },
            timeout=timeout,
        )
        data = result.get("data")
        if not data:
            raise CdpError("截图返回为空")
        return base64.b64decode(data), width, height

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 发现与连接
# ---------------------------------------------------------------------------


def read_debug_port(profile_dir: Path, timeout: float = 15.0) -> int:
    port_file = Path(profile_dir) / "DevToolsActivePort"
    deadline = time.time() + timeout
    last_err: Optional[Exception] = None
    while time.time() < deadline:
        try:
            if port_file.exists():
                lines = port_file.read_text(encoding="utf-8", errors="replace").splitlines()
                if lines:
                    port = int(lines[0].strip())
                    if 0 < port < 65536:
                        return port
        except Exception as exc:
            last_err = exc
        time.sleep(0.2)
    detail = f"（{last_err}）" if last_err else ""
    raise CdpError(f"没有读到 Edge 调试端口：{port_file}{detail}")


def _http_json(port: int, path: str, timeout: float = 3.0) -> Any:
    url = f"http://127.0.0.1:{int(port)}{path}"
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    return json.loads(raw.decode("utf-8", errors="replace"))


def list_targets(port: int, timeout: float = 3.0) -> list[dict]:
    data = _http_json(port, "/json/list", timeout=timeout)
    return data if isinstance(data, list) else []


def _same_url(a: str, b: str) -> bool:
    try:
        pa, pb = urlparse(a), urlparse(b)
        return (
            pa.scheme.lower() == pb.scheme.lower()
            and pa.netloc.lower() == pb.netloc.lower()
            and (pa.path or "/") == (pb.path or "/")
        )
    except Exception:
        return False


def _target_score(target: dict, expected_url: str) -> int:
    url = str(target.get("url", "") or "")
    if not url:
        return -100
    if url.startswith(("chrome-extension://", "devtools://", "edge://")):
        return -100
    score = 0
    if target.get("type") == "page":
        score += 10
    if expected_url and _same_url(url, expected_url):
        score += 100
    try:
        pe, pt = urlparse(expected_url), urlparse(url)
        if pe.hostname and pt.hostname and pe.hostname.lower() == pt.hostname.lower():
            score += 40
        if (pe.path or "/") == (pt.path or "/"):
            score += 10
    except Exception:
        pass
    if url.startswith(("http://", "https://", "file://")):
        score += 5
    return score


def select_target(targets: list[dict], expected_url: str) -> Optional[dict]:
    candidates = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    if not candidates:
        candidates = [t for t in targets if t.get("webSocketDebuggerUrl")]
    if not candidates:
        return None
    return max(candidates, key=lambda t: _target_score(t, expected_url))


def connect_page(
    profile_dir: Path,
    expected_url: str,
    timeout: float = 20.0,
) -> tuple[CdpPage, int, dict]:
    port = read_debug_port(profile_dir, timeout=min(timeout, 15.0))
    deadline = time.time() + timeout
    fallback_at = time.time() + 3.0
    last_target: Optional[dict] = None
    while time.time() < deadline:
        try:
            targets = list_targets(port)
        except Exception:
            targets = []
        page_targets = [
            t
            for t in targets
            if t.get("type") == "page"
            and t.get("webSocketDebuggerUrl")
            and not str(t.get("url", "")).startswith(("chrome-extension://", "devtools://"))
        ]
        # 每个独立 profile 通常只有一个页面；先连上，避免等待 URL 匹配而卡住启动
        if len(page_targets) == 1:
            target = page_targets[0]
            target_url = str(target.get("url", "") or "")
            if (
                target_url.startswith(("http://", "https://", "file://"))
                or expected_url.startswith(("about:", "file:"))
                or time.time() >= fallback_at
            ):
                page = CdpPage(port, target)
                return page, port, target
        target = select_target(targets, expected_url)
        if target:
            last_target = target
            score = _target_score(target, expected_url)
            if score >= 50 or expected_url.startswith(("about:", "file:")):
                page = CdpPage(port, target)
                return page, port, target
        time.sleep(0.25)
    if last_target:
        page = CdpPage(port, last_target)
        return page, port, last_target
    raise CdpError("Edge 调试端口已打开，但没有找到页面目标")


def page_host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def default_edge_user_data() -> Path:
    """Edge 默认用户数据目录（DevToolsActivePort 在这个目录下）。"""
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Microsoft" / "Edge" / "User Data"


def connect_target(port: int, target_id: str, timeout: float = 10.0) -> CdpPage:
    """按 targetId 找到页面目标并建立连接。"""
    deadline = time.time() + timeout
    last_err: Optional[Exception] = None
    while time.time() < deadline:
        try:
            targets = list_targets(port)
            for target in targets:
                if str(target.get("id")) == str(target_id) and target.get("webSocketDebuggerUrl"):
                    return CdpPage(port, target)
        except Exception as exc:
            last_err = exc
        time.sleep(0.2)
    detail = f"（{last_err}）" if last_err else ""
    raise CdpError(f"没有找到新的页面目标：{target_id}{detail}")


def create_window_target(page: CdpPage, url: str, timeout: float = 10.0) -> tuple[CdpPage, str]:
    """在共享 Edge 进程里创建一个新窗口，并连接它的页面目标。"""
    result = page.request("Target.createTarget", {"url": url, "newWindow": True}, timeout=timeout)
    target_id = str(result.get("targetId", "") or "")
    if not target_id:
        raise CdpError("Target.createTarget 没有返回 targetId")
    new_page = connect_target(page.port, target_id, timeout=timeout)
    return new_page, target_id


def activate_target(page: CdpPage, target_id: str) -> None:
    page.request("Target.activateTarget", {"targetId": target_id}, timeout=3.0)


def close_target(page: CdpPage, target_id: str) -> None:
    page.request("Target.closeTarget", {"targetId": target_id}, timeout=5.0)


def get_window_for_target(page: CdpPage, target_id: str) -> dict:
    return page.request("Browser.getWindowForTarget", {"targetId": target_id}, timeout=3.0)


def set_window_bounds(page: CdpPage, window_id: int, rect: tuple[int, int, int, int]) -> None:
    x, y, w, h = rect
    page.request(
        "Browser.setWindowBounds",
        {
            "windowId": int(window_id),
            "bounds": {
                "left": int(x),
                "top": int(y),
                "width": int(w),
                "height": int(h),
                "windowState": "normal",
            },
        },
        timeout=3.0,
    )


def describe_target(target: dict) -> str:
    title = str(target.get("title", "") or "").strip()
    url = str(target.get("url", "") or "").strip()
    if title and url:
        return f"{title}（{url}）"
    return title or url or "页面"
