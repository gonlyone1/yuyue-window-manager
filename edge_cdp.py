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
            const blockedText = /未开始|预约未开始|尚未开始|暂未开始|暂未开放|未开放|即将开始|敬请期待|已结束|已抢完|无库存|预约已结束|已售罄|名额已满/.test(text);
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

    def _evaluate_in_context(
        self, expression: str, context_id: Optional[int] = None, timeout: float = 5.0
    ) -> Any:
        params: dict = {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
            "userGesture": False,
        }
        if context_id is not None:
            params["contextId"] = int(context_id)
        result = self.request("Runtime.evaluate", params, timeout=timeout)
        if "exceptionDetails" in result:
            details = result.get("exceptionDetails") or {}
            text = details.get("text") or "JavaScript 执行失败"
            raise CdpError(str(text))
        value = result.get("result") or {}
        return value.get("value")

    def fill_booking_form(self, person: dict, timeout: float = 4.0) -> dict:
        """一键填写姓名/身份证/手机号；不点击按钮、不提交表单。

        识别同源页面及所有可访问的 iframe 中的可见输入框；只按字段标签/占位符
        关键词匹配，绝不操作验证码、密码、隐藏字段或提交按钮。
        """
        payload = json.dumps(
            {
                "name": str(person.get("name") or ""),
                "phone": str(person.get("phone") or ""),
                "id_number": str(person.get("id_number") or ""),
            },
            ensure_ascii=False,
        )
        expr = self._FILL_BOOKING_FORM_JS.replace("__PERSON__", payload)
        frames: list[dict] = []
        try:
            tree = self.request("Page.getFrameTree", timeout=min(timeout, 2.0))
            frame_tree = tree.get("frameTree") or {}

            def walk(node: dict) -> None:
                if not isinstance(node, dict):
                    return
                frame = node.get("frame") or {}
                if frame.get("id"):
                    frames.append(frame)
                for child in node.get("childFrames") or []:
                    walk(child)

            walk(frame_tree)
        except Exception as exc:
            return {"ok": False, "filled": [], "waiting": [], "ambiguous": [], "errors": [str(exc)]}
        if not frames:
            frames = [{"id": self.target_id, "url": ""}]

        merged = {"ok": True, "filled": [], "waiting": [], "ambiguous": [], "errors": []}
        for idx, frame in enumerate(frames):
            try:
                if idx == 0:
                    value = self.evaluate(expr, timeout=timeout)
                else:
                    frame_id = str(frame.get("id") or "")
                    if not frame_id:
                        continue
                    ctx = self.request(
                        "Page.createIsolatedWorld",
                        {
                            "frameId": frame_id,
                            "worldName": "yuyue_fill",
                            "grantUniveralAccess": True,
                        },
                        timeout=min(timeout, 2.0),
                    )
                    context_id = ctx.get("executionContextId")
                    if not context_id:
                        continue
                    value = self._evaluate_in_context(expr, int(context_id), timeout=timeout)
                data = json.loads(value) if isinstance(value, str) else value
                if not isinstance(data, dict):
                    continue
                for key in ("filled", "waiting", "ambiguous"):
                    for item in data.get(key) or []:
                        if item not in merged[key]:
                            merged[key].append(str(item))
                for item in data.get("errors") or []:
                    if item not in merged["errors"]:
                        merged["errors"].append(str(item))
            except Exception as exc:
                # 某些 about:blank / 沙箱 iframe 不能创建上下文，不影响主页面。
                if str(exc) and "Cannot find context" not in str(exc):
                    merged["errors"].append(str(exc))
        merged["ok"] = not merged["errors"]
        return merged

    _FILL_BOOKING_FORM_JS = r"""(() => {
        const person = __PERSON__;
        const out = {ok: true, filled: [], waiting: [], ambiguous: [], errors: []};
        const values = {name: person.name || "", id_number: person.id_number || "", phone: person.phone || ""};

        function vis(el) {
            try {
                const r = el.getBoundingClientRect();
                const s = window.getComputedStyle(el);
                return r.width > 0 && r.height > 0 && s.display !== "none" && s.visibility !== "hidden" && s.opacity !== "0";
            } catch (e) { return false; }
        }
        function disabled(el) {
            try {
                if (el.disabled || el.readOnly) return true;
                if (el.getAttribute("aria-disabled") === "true") return true;
                const c = String(el.className || "");
                return /(^|[\s_-])(disabled|readonly)([\s_-]|$)/i.test(c);
            } catch (e) { return true; }
        }
        function labelText(el) {
            const parts = [];
            for (const k of ["aria-label", "placeholder", "title", "autocomplete", "name", "id"]) {
                const v = el.getAttribute(k);
                if (v) parts.push(v);
            }
            try {
                if (el.labels) for (const l of el.labels) parts.push(l.innerText || l.textContent || "");
            } catch (e) {}
            let p = el.parentElement;
            for (let d = 0; p && d < 5; d++, p = p.parentElement) {
                const tag = String(p.tagName || "").toLowerCase();
                if (["label", "td", "th", "li", "dd", "dt"].includes(tag)) {
                    parts.push(p.innerText || p.textContent || "");
                    break;
                }
                const cls = String(p.className || "");
                if (/form[-_]?item|form[-_]?group|field|form-row|input-wrap|item-label|weui-cell|van-cell/i.test(cls)) {
                    const txt = String(p.innerText || p.textContent || "").replace(/\s+/g, " ").trim();
                    if (txt.length <= 260) parts.push(txt);
                    else {
                        for (const q of p.querySelectorAll("label,.label,.el-form-item__label,.ant-form-item-label,.van-field__label,.weui-label")) {
                            parts.push(q.innerText || q.textContent || "");
                        }
                    }
                    break;
                }
                if (tag === "form" || tag === "body") break;
            }
            return parts.join(" ").replace(/\s+/g, " ").trim().toLowerCase().slice(0, 600);
        }
        function kind(text) {
            if (/验证码|校验码|动态码|短信码|图形码|密码|password|one-time-code|(?:\botp\b)/.test(text)) return "";
            if (/证件类型|证件类别|idtype|id_type|certtype/.test(text)) return "";
            if (/身份证|证件号码|证件号|身份证明|idcard|id_card|idno|certno|sfzh|zjhm/.test(text)) return "id_number";
            if (/手机|联系电话|电话号码|mobile|phone|cellphone|(?:^|[_\-\s])tel(?:$|[_\-\s])/.test(text)) return "phone";
            if (/姓名|真实姓名|客户姓名|预约人|联系人|applicant|realname|customer_name|custname|fullname|(?:^|[_\-\s])name(?:$|[_\-\s])/.test(text)) return "name";
            return "";
        }
        function setter(el, value) {
            try {
                if (el.tagName === "SELECT") {
                    const d = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
                    if (d && d.set) d.set.call(el, value); else el.value = value;
                } else if (el.tagName === "TEXTAREA") {
                    const d = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value");
                    if (d && d.set) d.set.call(el, value); else el.value = value;
                } else {
                    const d = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
                    if (d && d.set) d.set.call(el, value); else el.value = value;
                }
                el.dispatchEvent(new Event("input", {bubbles: true}));
                el.dispatchEvent(new Event("change", {bubbles: true}));
                el.dispatchEvent(new Event("blur", {bubbles: false}));
            } catch (e) { out.errors.push(String(e)); }
        }

        const all = [];
        try { for (const el of document.querySelectorAll("input,select,textarea")) all.push(el); } catch (e) {}
        // 先处理“证件类型”下拉框，选择身份证（不触碰密码/验证码）。
        for (const el of all) {
            if (el.tagName !== "SELECT") continue;
            const txt = labelText(el);
            if (!/证件类型|证件类别|idtype|id_type|certtype/.test(txt)) continue;
            try {
                const opt = Array.from(el.options || []).find(o => /身份证/.test(String(o.textContent || "")));
                if (opt && el.value !== opt.value) setter(el, opt.value);
            } catch (e) {}
        }
        const candidates = {name: [], id_number: [], phone: []};
        for (const el of all) {
            if (el.tagName === "SELECT") continue;
            const type = String(el.getAttribute("type") || "text").toLowerCase();
            if (["hidden", "password", "checkbox", "radio", "file", "submit", "button", "reset", "image", "date", "datetime-local", "month", "week", "time"].includes(type)) continue;
            if (!vis(el)) continue;
            const typ = kind(labelText(el));
            if (!typ) continue;
            if (typ === "id_number" && type === "number") continue;
            candidates[typ].push(el);
        }
        for (const typ of ["name", "id_number", "phone"]) {
            const val = values[typ];
            if (!val) continue;
            const list = candidates[typ];
            if (!list || !list.length) continue;
            const available = list.filter(el => !disabled(el));
            if (!available.length) {
                if (!out.waiting.includes(typ)) out.waiting.push(typ);
                continue;
            }
            const el = available[0];
            if (String(el.value || "") !== val) setter(el, val);
            if (!out.filled.includes(typ)) out.filled.push(typ);
            if (available.length > 1 && !out.ambiguous.includes(typ)) out.ambiguous.push(typ);
        }
        return JSON.stringify(out);
    })()"""

    def fill_icbc_options(self, options: dict, timeout: float = 8.0) -> dict:
        """自动选工行预约网点（省/市/区县/支行）、兑换首日和数量。

        通过同页 Vue 2 表单实例设置数据并调用页面原有的级联 change 方法，
        让页面自己加载并校验可选网点/日期；绝不调用提交按钮。
        """
        payload = json.dumps(options or {}, ensure_ascii=False)
        expr = self._FILL_ICBC_OPTIONS_JS.replace("__OPTIONS__", payload)
        try:
            value = self.evaluate(expr, timeout=timeout)
            data = json.loads(value) if isinstance(value, str) else value
            if isinstance(data, dict):
                return data
            return {"ok": False, "done": False, "message": "页面没有返回工行选项结果"}
        except Exception as exc:
            return {"ok": False, "done": False, "message": str(exc)}

    _FILL_ICBC_OPTIONS_JS = r"""(async () => {
        const options = __OPTIONS__;
        const sleep = ms => new Promise(r => setTimeout(r, ms));
        const text = v => String(v === undefined || v === null ? "" : v);
        const empty = () => ({ok: true, done: false, branch: false, exchange_time: false, quantity: false, message: ""});

        function findVm() {
            const roots = [];
            const app = document.querySelector("#app");
            if (app && app.__vue__) roots.push(app.__vue__);
            if (!roots.length) {
                try {
                    for (const el of document.querySelectorAll("*")) {
                        if (el.__vue__) { roots.push(el.__vue__); break; }
                    }
                } catch (e) {}
            }
            const seen = new Set();
            function walk(v) {
                if (!v || seen.has(v)) return null;
                seen.add(v);
                try {
                    if (v.$data && v.$data.queryForm &&
                        (typeof v.firstLevelBankChange === "function" ||
                         typeof v.branchChange === "function" ||
                         Array.isArray(v.$data.branchOption))) return v;
                } catch (e) {}
                for (const c of (v.$children || [])) {
                    const r = walk(c);
                    if (r) return r;
                }
                return null;
            }
            for (const root of roots) {
                const r = walk(root);
                if (r) return r;
            }
            return null;
        }
        let vm = null;
        for (let i = 0; i < 12; i++) {
            vm = findVm();
            if (vm) break;
            await sleep(100);
        }
        if (!vm) {
            return JSON.stringify({ok: false, done: false, pending: true, message: "未找到工行填写表单"});
        }
        const q = vm.queryForm;
        if (!q) return JSON.stringify({ok: false, done: false, message: "工行表单数据不存在"});
        const opt = {
            province: text(options.province),
            city: text(options.city),
            county: text(options.county),
            branch: text(options.branch),
        };
        const qty = text(options.quantity || "10");
        function optText(o) { return text(o && (o.optionValue || o.label)); }
        function same(a, b) {
            const norm = s => text(s).replace(/(省|市|区|县|自治区|自治州|自治县)$/g, "");
            const x = norm(a), y = norm(b);
            return x.includes(y) || y.includes(x);
        }
        function selectedLabel(list, value) {
            const o = (list || []).find(x => String(x.compareKey) === String(value));
            return o ? optText(o) : "";
        }
        function findOption(list, wanted) {
            return (list || []).find(o => !o.isDisabled && same(optText(o), wanted));
        }
        const out = empty();

        if (q.coinType === undefined || q.coinType === null || String(q.coinType) === "") {
            out.message = "当前页面还没有选择预约币种";
            return JSON.stringify(out);
        }

        if (!same(selectedLabel(vm.firstBranchOption, q.province), opt.province)) {
            const a = findOption(vm.firstBranchOption, opt.province);
            if (!a) { out.message = "未找到省份：" + opt.province; return JSON.stringify(out); }
            vm.$set(q, "province", a.compareKey);
            if (typeof vm.firstLevelBankChange === "function") vm.firstLevelBankChange();
            await sleep(120);
        }
        if (!same(selectedLabel(vm.secondBranchOption, q.city), opt.city)) {
            const a = findOption(vm.secondBranchOption, opt.city);
            if (!a) { out.message = "未找到城市：" + opt.city; return JSON.stringify(out); }
            vm.$set(q, "city", a.compareKey);
            if (typeof vm.secondLevelBankChange === "function") vm.secondLevelBankChange();
            await sleep(120);
        }
        if (!same(selectedLabel(vm.countyBranchOption, q.county), opt.county)) {
            const a = findOption(vm.countyBranchOption, opt.county);
            if (!a) { out.message = "未找到区县：" + opt.county; return JSON.stringify(out); }
            vm.$set(q, "county", a.compareKey);
            if (typeof vm.thirdLevelBankChange === "function") vm.thirdLevelBankChange();
            await sleep(120);
        }
        if (!same(selectedLabel(vm.branchOption, q.internetSite), opt.branch)) {
            const a = findOption(vm.branchOption, opt.branch);
            if (!a) { out.message = "未找到网点：" + opt.branch; return JSON.stringify(out); }
            vm.$set(q, "internetSite", a.compareKey);
            if (typeof vm.branchChange === "function") vm.branchChange();
            // branchChange 会请求可选兑换日期；等 exchangeDate 出现。
            for (let i = 0; i < 45; i++) {
                if (Array.isArray(vm.exchangeDate) && vm.exchangeDate.length) break;
                await sleep(100);
            }
        }
        out.branch = same(selectedLabel(vm.branchOption, q.internetSite), opt.branch);
        if (!out.branch) { out.message = "网点选择尚未完成"; return JSON.stringify(out); }

        if (!Array.isArray(vm.exchangeDate) || !vm.exchangeDate.length) {
            out.message = "网点兑换日期还在加载";
            return JSON.stringify(out);
        }
        const firstDate = vm.exchangeDate.find(x => !x.isDisabled) || vm.exchangeDate[0];
        if (firstDate && q.exchangeTime !== firstDate.value) {
            vm.$set(q, "exchangeTime", firstDate.value);
            if (typeof vm.exchangeDateChange === "function") vm.exchangeDateChange();
        }
        out.exchange_time = !!(firstDate && String(q.exchangeTime) === String(firstDate.value));

        const numQty = Number(qty);
        if (String(q.exchangeQuanlity) !== qty) {
            vm.$set(q, "exchangeQuanlity", Number.isFinite(numQty) ? numQty : qty);
        }
        out.quantity = String(q.exchangeQuanlity) === qty;
        out.done = out.branch && out.exchange_time && out.quantity;
        if (!out.done) {
            out.message = out.exchange_time ? "预约数量尚未设置成功" : "兑换日期尚未设置成功";
        }
        out.date = text(q.exchangeTime);
        return JSON.stringify(out);
    })()"""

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
