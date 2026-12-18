#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""YBU AutoLogin 原生 Windows 桌面端（Tkinter，无网页、无本地端口）。

    YBU-AutoLogin.exe                 打开桌面窗口
    YBU-AutoLogin.exe --watch         后台守护（由“YBU-CampusAutoLogin”计划任务调用）
    YBU-AutoLogin.exe --demo          演示预览，只使用内存里的虚构数据
    YBU-AutoLogin.exe --data-dir DIR  把配置、日志、心跳放到指定目录

源码运行：python ybu_desktop.py
"""
from __future__ import annotations

import argparse
import ctypes
import math
import os
from pathlib import Path
import queue
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont

import ybu_autologin as core

APP_NAME = "YBU AutoLogin"
APP_VERSION = "2.1.0"
IS_WINDOWS = os.name == "nt"

# --------------------------------------------------------------------------- #
# 视觉规范：暖纸色 + 深海军蓝 + 电光蓝 + 荧光黄绿
# --------------------------------------------------------------------------- #
W, H, SIDEBAR = 1180, 780, 224
CREAM = "#F5F0E7"
PAPER = "#FFFDF8"
NAVY = "#101C36"
NAVY_SOFT = "#192D53"
BLUE = "#315BFF"
BLUE_DARK = "#2447D8"
LIME = "#D9F36B"
LIME_PALE = "#EAF7B6"
INK = "#13213C"
MUTED = "#68758B"
LINE = "#E6DFD2"
MINT_BG = "#DFF3EA"
MINT_FG = "#147358"
AMBER_FG = "#99550C"
AMBER_BG = "#FFF0D6"
RED_FG = "#9F3024"
RED_BG = "#FFE3DC"
ICE = "#EAF0FF"

UI = "Microsoft YaHei UI"
MONO = "Consolas"
EN = "Bahnschrift"


def _font(family=UI, size=10, weight="normal"):
    return (family, size, weight) if weight != "normal" else (family, size)


F_TITLE = _font(UI, 23, "bold")
F_H2 = _font(UI, 15, "bold")
F_H3 = _font(UI, 11, "bold")
F_BODY = _font(UI, 10)
F_SMALL = _font(UI, 9)
F_TINY = _font(UI, 8)
F_EN = _font(EN, 8, "bold")
F_BTN = _font(UI, 10, "bold")
F_BIG = _font(UI, 29, "bold")
F_MONO = _font(MONO, 9)
F_LOGLINE = _font(UI, 8)


def _rr_points(x1, y1, x2, y2, r):
    """真正采样四段圆弧，再以普通多边形填充。

    不要给只有几个角点的多边形开 smooth=True：Tk 的样条会把圆角“吹”成
    超出卡片的大色块。这里每一步都落在圆弧上，渲染稳定且仍是矢量清晰度。
    """
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    points = []
    for cx, cy, start in (
        (x1 + r, y1 + r, 180),
        (x2 - r, y1 + r, 270),
        (x2 - r, y2 - r, 0),
        (x1 + r, y2 - r, 90),
    ):
        for i in range(7):
            angle = math.radians(start + i * 15)
            points.extend((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return points


def resource_path(relative: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


# --------------------------------------------------------------------------- #
# 演示后端：只存在于内存，永远不读写真实配置，不联网、不碰计划任务
# --------------------------------------------------------------------------- #
class DemoBackend:
    def __init__(self):
        self.username = "1264000001"
        self.password_set = True
        self.settings = {"ssid": "YBU", "portal_host": "10.10.252.1", "poll_seconds": 5}
        self.online = True
        self.running = True
        now = time.time()
        history = [
            (-62, "INFO", "守护启动 · pid=24680 · 巡检间隔 5 秒"),
            (-62, "INFO", "已连接 YBU · 本机 10.126.18.24"),
            (-61, "INFO", "门户状态：已在线 · uid=126****001"),
            (-54, "INFO", "在线状态正常 · 继续保持关注"),
            (-46, "WARNING", "门户暂时没有回应，稍后重试"),
            (-44, "INFO", "门户状态：已在线 · uid=126****001"),
            (-36, "INFO", "在线状态正常 · 继续保持关注"),
            (-28, "INFO", "发现尚未登录，正在提交认证"),
            (-27, "INFO", "补登成功，已复核在线 · 继续保持关注"),
            (-19, "INFO", "在线状态正常 · 继续保持关注"),
            (-11, "INFO", "在线状态正常 · 继续保持关注"),
            (-4, "INFO", "在线状态正常 · 继续保持关注"),
        ]
        self.logs = [
            f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now + offset))} [{level}] {message}（演示）"
            for offset, level, message in history
        ]

    def _stamp(self):
        return time.strftime("%Y-%m-%d %H:%M:%S")

    def _mask(self, value):
        s = str(value or "")
        if len(s) <= 6:
            return s[:1] + "***" + s[-1:] if len(s) > 2 else s[:1] + "*"
        return s[:3] + "****" + s[-3:]

    def _log(self, message):
        self.logs.append(f"{self._stamp()} [INFO] {message}（演示）")

    def overview(self):
        now = self._stamp()
        settings = dict(self.settings)
        return {
            "ok": True,
            "app": {"name": APP_NAME, "version": APP_VERSION, "task_name": "YBU-CampusAutoLogin"},
            "server_time": now,
            "demo": True,
            "configured": bool(self.username and self.password_set),
            "config_exists": True,
            "config_error": "",
            "account": {"username": self.username, "masked": self._mask(self.username), "has_password": self.password_set},
            "settings": settings,
            "network": {"ssid": "YBU" if self.online else "", "target": settings["ssid"], "connected": self.online, "ip": "10.126.18.24" if self.online else ""},
            "portal": {"reachable": self.online, "online": self.online, "standby": not self.online, "uid": self._mask(self.username) if self.online else "", "v4ip": "10.126.18.24" if self.online else "", "error": ""},
            "daemon": {
                "installed": self.running, "task_state": "Running" if self.running else "Absent", "task_running": self.running,
                "task_error": "", "running": self.running,
                "heartbeat": {
                    "pid": 24680 if self.running else 0, "started_at": now, "updated_at_text": now,
                    "target_ssid": settings["ssid"], "ssid": "YBU" if self.online else "", "connected": self.online,
                    "portal": "online" if self.online else "unknown", "status": "online" if self.running and self.online else ("standby" if self.running else "stopped"),
                    "last_action": "none" if self.running else "stopped", "last_error": "", "ip": "10.126.18.24" if self.online else "",
                    "fail_streak": 0, "next_retry_at": "", "last_login_at": "", "uid": self._mask(self.username) if self.online else "",
                    "age_seconds": 0.8 if self.running else None, "alive": self.running, "updated_at": time.time(),
                },
            },
        }

    def read_logs(self, limit=400):
        return {"ok": True, "lines": self.logs[-limit:], "relative_path": "logs/ybu_autologin.log"}

    def save_credentials(self, payload):
        username = str(payload.get("username") or "").strip()
        password = str(payload.get("password") or "")
        if not username or len(username) > 64:
            raise _api_error(400, "请填写有效的校园网账号")
        if not password and not self.password_set:
            raise _api_error(400, "请填写校园网密码")
        was_running = self.running
        self.username = username
        self.password_set = True
        self._log("演示：账号与凭据已保存（虚构数据，未加密、未落盘）")
        return {"ok": True, "restarted": was_running, "username": username, "password_changed": bool(password)}

    def save_settings(self, payload):
        changed = False
        ssid = str(payload.get("ssid") or "").strip()
        host = str(payload.get("portal_host") or "").strip()
        try:
            poll = float(payload.get("poll_seconds"))
        except (TypeError, ValueError):
            raise _api_error(400, "巡检间隔需为数字")
        if not 1 <= len(ssid) <= 32:
            raise _api_error(400, "Wi-Fi 名称长度需在 1–32 个字符之间")
        if not re.fullmatch(r"[A-Za-z0-9.-]+", host) or len(host) > 253:
            raise _api_error(400, "门户地址只填主机名或 IP，例如 10.10.252.1")
        if not 3 <= poll <= 300:
            raise _api_error(400, "巡检间隔需在 3–300 秒之间")
        poll_out = int(poll) if poll == int(poll) else round(poll, 1)
        for key, value in (("ssid", ssid), ("portal_host", host.lower()), ("poll_seconds", poll_out)):
            if self.settings[key] != value:
                self.settings[key] = value
                changed = True
        if changed:
            self._log("演示：高级设置已更新")
        return {"ok": True, "changed": changed, "restarted": changed and self.running}

    def control_daemon(self, action):
        if action == "stop":
            self.running = False
            self._log("演示：守护已暂停，开机自启已移除")
            return {"ok": True, "changed": True}
        if not (self.username and self.password_set):
            raise _api_error(400, "先保存校园网账号和密码，再开启守护")
        if action == "restart":
            self.running = True
            self._log("演示：守护已重启")
            return {"ok": True, "changed": True}
        if action == "start":
            changed = not self.running
            self.running = True
            if changed:
                self._log("演示：自动守护已开启")
            return {"ok": True, "changed": changed}
        raise _api_error(400, "未知的守护操作")

    def login_now(self):
        if self.online:
            return {"ok": True, "already_online": True, "message": "当前已经在线，不需要重新登录"}
        self.online = True
        self._log("演示：手动补登成功")
        return {"ok": True, "already_online": False, "message": "登录成功，已复核在线"}


def _api_error(status, message):
    try:
        import ybu_backend
        return ybu_backend.ApiError(status, message)
    except Exception:
        return RuntimeError(message)


# --------------------------------------------------------------------------- #
# 原生界面
# --------------------------------------------------------------------------- #
class DesktopApp:
    def __init__(self, root: tk.Tk, control, demo=False):
        self.root = root
        self.control = control
        self.demo = demo
        if demo:
            self.backend = None
        else:
            import ybu_backend as backend_module
            self.backend = backend_module
        self.view = "dashboard"
        self.data = None
        self.logs = []
        self.loading = False
        self.busy = False
        self.notice = None
        self.notice_id = 0
        self.queue = queue.Queue()
        self.inputs = []
        self.vars_ready = False
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.ssid_var = tk.StringVar()
        self.portal_var = tk.StringVar()
        self.poll_var = tk.StringVar()
        self.password_visible = False
        self.tick = 0

        root.title(f"{APP_NAME} · 校园网自动登录")
        root.configure(bg=CREAM)
        root.geometry(f"{W}x{H}+{max(0, (root.winfo_screenwidth() - W) // 2)}+{max(0, (root.winfo_screenheight() - H - 40) // 2)}")
        root.resizable(False, False)
        try:
            icon = resource_path("assets/ybu.ico")
            if icon.exists():
                root.iconbitmap(default=str(icon))
        except Exception:
            pass
        self.canvas = tk.Canvas(root, width=W, height=H, bg=CREAM, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        root.bind("<F5>", lambda _e: self.refresh())
        root.bind("<Control-r>", lambda _e: self.refresh())
        root.protocol("WM_DELETE_WINDOW", self.close)

        if demo:
            self.control = DemoBackend()
            self._ensure_form(self.control.overview(), self.control.read_logs()["lines"])
            self.render()
            self._schedule_refresh()
        else:
            self.render()
            self.refresh()
        self.root.after(30, self._drain_queue)

    # ---- 小工具 ----------------------------------------------------------- #
    def rr(self, x1, y1, x2, y2, r, fill, tags=None, outline=None, width=1):
        tags = tuple(tags) if tags else ()
        return self.canvas.create_polygon(
            _rr_points(x1, y1, x2, y2, r), smooth=False,
            fill=fill, outline=outline or fill, width=width if outline else 0, tags=tags,
        )

    def text(self, x, y, value, font=F_BODY, fill=INK, anchor="w", width=None, tags=None, justify="left"):
        kw = {"font": font, "fill": fill, "anchor": anchor, "tags": tuple(tags) if tags else ()}
        if width:
            kw.update(width=width, justify=justify)
        return self.canvas.create_text(x, y, text=value, **kw)

    def bind(self, tag, command, hover=True):
        self.canvas.tag_bind(tag, "<Button-1>", lambda _e: command())
        if hover:
            self.canvas.tag_bind(tag, "<Enter>", lambda _e: self.canvas.config(cursor="hand2"))
            self.canvas.tag_bind(tag, "<Leave>", lambda _e: self.canvas.config(cursor=""))

    def button(self, x, y, w, h, label, command, tag, fill=BLUE, fg="white", font=F_BTN, outline=None, radius=None, bind=True):
        self.rr(x, y, x + w, y + h, radius if radius is not None else min(14, h // 2), fill, tags=(tag,), outline=outline)
        self.canvas.create_text(x + w / 2, y + h / 2, text=label, font=font, fill=fg, tags=(tag,))
        if bind:
            self.bind(tag, command)

    def chip(self, right, cy, label, bg, fg, tag=None, width=None, height=24, font=F_TINY, dot=None):
        pad = 12
        probe = tkfont.Font(family=font[0], size=font[1], weight=font[2] if len(font) > 2 else "normal")
        tw = probe.measure(label)
        w = width or (tw + pad * 2 + (11 if dot else 0))
        x = right - w
        self.rr(x, cy - height / 2, right, cy + height / 2, height / 2, bg, tags=(tag,) if tag else None)
        tx = x + pad
        if dot:
            self.canvas.create_oval(tx, cy - 3, tx + 6, cy + 3, fill=dot, outline=dot)
            tx += 11
        self.canvas.create_text(tx, cy, text=label, font=font, fill=fg, anchor="w", tags=(tag,) if tag else ())
        return w

    def clip(self, text, max_px, font):
        f = tkfont.Font(family=font[0], size=font[1], weight=font[2] if len(font) > 2 else "normal")
        if f.measure(text) <= max_px:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if f.measure(text[:mid] + "…") <= max_px:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + "…"

    def _clear(self):
        self.canvas.config(cursor="")
        for widget in self.inputs:
            try:
                widget.destroy()
            except Exception:
                pass
        self.inputs = []
        self.canvas.delete("all")

    def _entry(self, x, y, w, h, var, show=None, bg=NAVY_SOFT, fg="#F7FAFF", font=None, tag=None):
        entry = tk.Entry(
            self.canvas, textvariable=var, show=show or "", bd=0, relief="flat", bg=bg, fg=fg,
            insertbackground=LIME, selectbackground=BLUE, selectforeground="white",
            disabledbackground=bg, disabledforeground="#7890B8", highlightthickness=0,
            font=font or _font(UI, 11),
        )
        entry.place(x=x, y=y, width=w, height=h)
        if tag:
            entry.bind("<Button-1>", lambda _e: self.set_notice(None))
        self.inputs.append(entry)
        return entry

    # ---- 状态与线程 ------------------------------------------------------- #
    def _ensure_form(self, data, logs):
        self.data = data
        self.logs = logs or []
        if not self.vars_ready:
            account = data.get("account", {})
            settings = data.get("settings", {})
            self.username_var.set(account.get("username") or "")
            self.password_var.set("")
            self.ssid_var.set(str(settings.get("ssid") or "YBU"))
            self.portal_var.set(str(settings.get("portal_host") or "10.10.252.1"))
            self.poll_var.set(str(settings.get("poll_seconds") or 5))
            self.vars_ready = True

    def _schedule_refresh(self):
        if not self.root.winfo_exists():
            return
        self.root.after(8000, self._timed_refresh)

    def _timed_refresh(self):
        if self.view in ("logs", "account"):
            self._schedule_refresh()
            return  # 日志页独立刷新；账号页不打断输入，也不重建输入框
        self.refresh()
        self._schedule_refresh()

    def refresh(self):
        if self.demo:
            self._ensure_form(self.control.overview(), self.control.read_logs()["lines"])
            self.render()
            return
        if self.loading or self.busy:
            return
        self.loading = True
        if self.data is None:
            self.render()
        control = self.control

        def work():
            try:
                data = control.overview()
                logs = control.read_logs(400).get("lines") or []
                self.queue.put(("refresh", True, (data, logs)))
            except Exception as exc:  # noqa: BLE001
                self.queue.put(("refresh", False, self._error_text(exc)))

        threading.Thread(target=work, daemon=True, name="ybu-overview").start()

    def _error_text(self, exc):
        if self.backend is not None and isinstance(exc, self.backend.ApiError):
            return exc.message
        return str(exc) or type(exc).__name__

    def _spawn_action(self, kind, fn, pending):
        if self.busy:
            self.set_notice("正在处理上一个操作，稍等片刻。", "info")
            return
        self.busy = True
        self.set_notice(pending, "info", force=True)
        self.render()

        def work():
            try:
                value = fn()
                self.queue.put((kind, True, value))
            except Exception as exc:  # noqa: BLE001
                self.queue.put((kind, False, self._error_text(exc)))

        threading.Thread(target=work, daemon=True, name="ybu-action").start()

    def _drain_queue(self):
        try:
            while True:
                kind, ok, payload = self.queue.get_nowait()
                self._on_result(kind, ok, payload)
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(30, self._drain_queue)

    def _on_result(self, kind, ok, payload):
        if kind == "refresh":
            self.loading = False
            if ok:
                self._ensure_form(payload[0], payload[1])
                if self.notice and self.notice.get("pending"):
                    self.notice = None
            else:
                if self.data is None:
                    self.data = {"_error": payload}
                self.set_notice("读取状态失败：" + payload, "error", force=True)
            self.render()
            return
        self.busy = False
        if not ok:
            self.set_notice(payload, "error", force=True)
            self.render()
            self.refresh()
            return
        if kind == "save_credentials":
            saved, start = payload
            self.password_var.set("")
            self.username_var.set(saved.get("username") or self.username_var.get())
            if start.get("error"):
                self.set_notice("凭据已保存，但守护没有启动：" + start["error"], "error", force=True)
            elif saved.get("restarted"):
                self.set_notice("新凭据已加密保存，后台守护已重启并确认在线。", "success", force=True)
            elif start.get("changed"):
                self.set_notice("凭据已安全保存，自动守护已开启。", "success", force=True)
            else:
                self.set_notice("凭据已安全保存，自动守护正在运行。", "success", force=True)
        elif kind == "save_settings":
            self.ssid_var.set(str(payload.get("values", {}).get("ssid", self.ssid_var.get())))
            self.portal_var.set(str(payload.get("values", {}).get("portal_host", self.portal_var.get())))
            self.poll_var.set(str(payload.get("values", {}).get("poll_seconds", self.poll_var.get())))
            if payload.get("changed"):
                if payload.get("restarted"):
                    self.set_notice("高级设置已保存，后台守护已按新设置重启。", "success", force=True)
                else:
                    self.set_notice("高级设置已保存，下次开启守护时生效。", "success", force=True)
            else:
                self.set_notice("设置没有变化，保持原样。", "info", force=True)
        elif kind == "daemon":
            action = payload.get("action")
            if action == "start":
                self.set_notice("自动守护已开启，它会在后台盯着。" if payload.get("result", {}).get("changed") else "自动守护已经在运行。", "success", force=True)
            elif action == "stop":
                self.set_notice("自动守护已暂停，开机自启也已移除。账密仍加密留在本机。", "info", force=True)
            else:
                self.set_notice("自动守护已重启，新的心跳正常。", "success", force=True)
        elif kind == "login_now":
            if payload.get("ok"):
                self.set_notice(payload.get("message") or "补登成功，已复核在线。", "success", force=True)
            else:
                self.set_notice(payload.get("message") or "这次补登没有成功，请稍后再试。", "error", force=True)
        self.render()
        self.refresh()

    def set_notice(self, message, kind="info", force=False):
        if self.busy and not force and message is not None:
            return
        self.notice_id += 1
        token = self.notice_id
        if message is None:
            self.notice = None
            return
        self.notice = {"text": message, "kind": kind}
        self.root.after(9000, lambda: self._expire_notice(token))

    def _expire_notice(self, token):
        if token == self.notice_id and self.notice and not self.busy:
            self.notice = None
            self.render()

    def close(self):
        self.root.destroy()

    # ---- 交互 ------------------------------------------------------------- #
    def navigate(self, view):
        if self.busy and view != self.view:
            return
        self.view = view
        if self.notice and not self.notice.get("pending"):
            self.notice = None
        self.render()
        if view in ("logs", "dashboard") and not self.demo:
            self.refresh()

    def _guard_action(self, action):
        if self.busy:
            return
        if action in ("start", "restart") and not self._configured():
            self.view = "account"
            self.set_notice("先在下面保存账密；保存后会自动替你开启守护。", "info", force=True)
            self.render()
            return
        if self.demo:
            try:
                result = self.control.control_daemon(action)
                self._on_result("daemon", True, {"action": action, "result": result})
            except Exception as exc:  # noqa: BLE001
                self._on_result("daemon", False, self._error_text(exc))
            return
        control = self.control

        def work():
            return {"action": action, "result": control.control_daemon(action)}

        label = {"start": "正在开启守护并等待新心跳…", "stop": "正在暂停守护并移除登录自启…", "restart": "正在重启后台守护…"}[action]
        self._spawn_action("daemon", work, label)

    def _manual_login(self):
        if self.busy:
            return
        if not self._configured():
            self.view = "account"
            self.set_notice("先保存校园网账密，再回来补登。", "info", force=True)
            self.render()
            return
        if self.demo:
            try:
                self._on_result("login_now", True, self.control.login_now())
            except Exception as exc:  # noqa: BLE001
                self._on_result("login_now", False, self._error_text(exc))
            return
        control = self.control
        self._spawn_action("login_now", control.login_now, "正在确认门户状态，需要时才提交一次登录…")

    def _save_credentials(self):
        if self.busy:
            return
        username = self.username_var.get().strip()
        password = self.password_var.get()
        if not username:
            self.set_notice("先填写学号或上网账号。", "error", force=True)
            self.render()
            return
        if not password and not self._has_password():
            self.set_notice("先填写校园网密码；它只会加密保存在这台电脑。", "error", force=True)
            self.render()
            return
        payload = {"username": username, "password": password}
        if self.demo:
            try:
                result = self.control.save_credentials(payload)
                start = {"error": ""}
                try:
                    self.control.control_daemon("start")
                except Exception as exc:  # noqa: BLE001
                    start = {"error": self._error_text(exc)}
                self._on_result("save_credentials", True, (result, start))
            except Exception as exc:  # noqa: BLE001
                self._on_result("save_credentials", False, self._error_text(exc))
            return
        control = self.control

        def work():
            saved = control.save_credentials(payload)
            try:
                control.control_daemon("start")
                return saved, {"error": ""}
            except Exception as exc:  # noqa: BLE001
                return saved, {"error": self._error_text(exc)}

        self._spawn_action("save_credentials", work, "正在用 Windows DPAPI 加密凭据并确认守护状态…")

    def _save_settings(self):
        if self.busy:
            return
        ssid = self.ssid_var.get().strip()
        host = self.portal_var.get().strip()
        raw_poll = self.poll_var.get().strip()
        payload = {"ssid": ssid, "portal_host": host, "poll_seconds": raw_poll}
        if self.demo:
            try:
                result = self.control.save_settings({"ssid": ssid, "portal_host": host, "poll_seconds": raw_poll})
                result["values"] = {"ssid": ssid, "portal_host": host.lower(), "poll_seconds": self.control.settings["poll_seconds"]}
                self._on_result("save_settings", True, result)
            except Exception as exc:  # noqa: BLE001
                self._on_result("save_settings", False, self._error_text(exc))
            return
        control = self.control

        def work():
            result = control.save_settings(payload)
            if result.get("changed"):
                cfg = core.read_config()
                result["values"] = {"ssid": cfg.get("ssid"), "portal_host": cfg.get("portal_host"), "poll_seconds": cfg.get("poll_seconds")}
            return result

        self._spawn_action("save_settings", work, "正在保存高级设置并检查是否需要重启守护…")

    def _open_log_dir(self):
        if self.demo:
            self.set_notice("演示模式不读写本机文件，也不会打开日志目录。", "info", force=True)
            self.render()
            return
        try:
            core.LOG_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(core.LOG_DIR))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            self.set_notice("打开日志目录失败：" + str(exc), "error", force=True)
            self.render()

    def _toggle_password(self):
        self.password_visible = not self.password_visible
        self.render()

    def _configured(self):
        return bool(self.data and self.data.get("configured"))

    def _has_password(self):
        return bool(self.data and self.data.get("account", {}).get("has_password"))

    # ---- 页面调度 --------------------------------------------------------- #
    def render(self):
        self._clear()
        c = self.canvas
        c.create_rectangle(0, 0, W, H, fill=CREAM, outline=CREAM)
        self._sidebar()
        view = {"dashboard": self._dashboard, "account": self._account, "logs": self._logs, "guide": self._guide}.get(self.view, self._dashboard)
        view()
        self._footer()

    def _sidebar(self):
        c = self.canvas
        c.create_rectangle(0, 0, SIDEBAR, H, fill=NAVY, outline=NAVY)
        # 品牌
        self.rr(28, 30, 68, 70, 12, LIME)
        c.create_arc(37, 39, 59, 61, start=45, extent=90, style="arc", outline=NAVY, width=3)
        c.create_arc(41, 46, 55, 62, start=45, extent=90, style="arc", outline=NAVY, width=3)
        c.create_oval(45, 54, 51, 60, fill=NAVY, outline=NAVY)
        self.text(80, 41, "YBU", _font(EN, 14, "bold"), "#FFFFFF")
        self.text(126, 42, "AutoLogin", _font(EN, 10), LIME)
        self.text(80, 63, "校园网自动登录", F_TINY, "#93A9D1")
        self.text(30, 122, "LOCAL DESKTOP", _font(EN, 7, "bold"), "#6883B6")

        items = [("dashboard", "01", "控制台"), ("account", "02", "账号与设置"), ("logs", "03", "运行日志"), ("guide", "04", "使用指引")]
        y = 148
        for key, num, label in items:
            active = self.view == key
            tag = f"nav_{key}"
            if active:
                self.rr(18, y, 206, y + 46, 14, BLUE, tags=(tag,))
            self.text(36, y + 23, num, _font(MONO, 9, "bold" if active else "normal"), LIME if active else "#6883B6", tags=(tag,))
            self.text(68, y + 23, label, _font(UI, 10, "bold" if active else "normal"), "#FFFFFF" if active else "#B8C7E2", tags=(tag,))
            if active:
                c.create_oval(181, y + 20, 187, y + 26, fill=LIME, outline=LIME, tags=(tag,))
            self.bind(tag, lambda k=key: self.navigate(k))
            y += 54

        # 底部：本机运行徽章
        self.rr(18, 602, 206, 716, 16, "#172A4E")
        c.create_oval(36, 626, 43, 633, fill=LIME, outline=LIME)
        self.text(52, 629, "本地原生运行", _font(UI, 9, "bold"), "#F4F8FF")
        self.text(36, 658, "无网页服务 · 无遥测", F_TINY, "#A9BEE3")
        self.text(36, 681, "Tkinter · DPAPI · 本地", F_TINY, "#6E8ABB")
        self.text(30, 748, f"OPEN SOURCE  ·  v{APP_VERSION}", _font(EN, 7, "bold"), "#6E8ABB")

    def _header(self, eyebrow, title):
        self.text(260, 37, eyebrow, F_EN, BLUE)
        self.text(260, 70, title, F_TITLE, INK, anchor="w")
        if self.demo:
            self.chip(1144, 47, "演示预览 · 虚构数据", ICE, BLUE_DARK, width=154)
        elif self.loading:
            self.text(1144, 47, "同步本机状态…", F_TINY, MUTED, anchor="e")

    def _footer(self):
        if self.notice:
            kind = self.notice.get("kind", "info")
            if kind == "success":
                bg, fg, dot = "#E4F6C1", "#25421A", "#4C8C2B"
            elif kind == "error":
                bg, fg, dot = RED_BG, RED_FG, "#C54C3D"
            else:
                bg, fg, dot = ICE, "#2443A6", BLUE
            self.rr(260, 712, 1144, 748, 12, bg)
            self.canvas.create_oval(277, 727, 284, 734, fill=dot, outline=dot)
            msg = str(self.notice.get("text") or "")
            if len(msg) > 110:
                msg = msg[:109] + "…"
            self.text(295, 730, msg, F_SMALL, fg, anchor="w")
        self.text(260, 763, "本机原生运行  ·  DPAPI 加密凭据  ·  不经过任何第三方服务器", F_TINY, MUTED)

    # ---- 控制台 ----------------------------------------------------------- #
    def _dashboard(self):
        c = self.canvas
        self._header("LOCAL DESKTOP  /  DASHBOARD", "守护你的校园网连接。")
        d = self.data
        if d is None:
            self.rr(260, 124, 820, 410, 22, PAPER)
            self.text(302, 210, "正在读取本机状态…", F_H2, INK)
            self.text(302, 242, "很快就好，先帮你看看现在连着哪个网络。", F_SMALL, MUTED)
            self.rr(836, 124, 1144, 410, 22, NAVY)
            self.text(990, 250, "守护状态加载中", F_H2, "#FFFFFF", anchor="center")
            return
        if d.get("_error"):
            self.rr(260, 124, 1144, 420, 22, PAPER)
            self.text(302, 190, "暂时没读到本机状态。", F_H2, INK)
            self.text(302, 226, d["_error"], F_BODY, RED_FG, width=760)
            self.button(302, 280, 130, 40, "再试一次", self.refresh, "retry_dash")
            return

        account = d.get("account", {})
        settings = d.get("settings", {})
        net = d.get("network", {})
        portal = d.get("portal", {})
        daemon = d.get("daemon", {})
        hb = daemon.get("heartbeat") or {}
        configured = bool(d.get("configured"))
        running = bool(daemon.get("running"))
        target = str(net.get("target") or settings.get("ssid") or "YBU")
        ssid = str(net.get("ssid") or "")
        connected = bool(net.get("connected"))
        online = bool(portal.get("online")) and connected

        # 左：当前连接
        self.rr(260, 124, 820, 410, 22, PAPER, outline=LINE)
        self.text(288, 151, "CURRENT CONNECTION", F_EN, MUTED)
        if online:
            state = ("已认证在线", MINT_BG, MINT_FG, "#1C9A73")
        elif connected and portal.get("error"):
            state = ("门户未响应", AMBER_BG, AMBER_FG, "#D88A1C")
        elif connected:
            state = ("尚未登录", RED_BG, RED_FG, "#D05041")
        else:
            state = ("安全待机", ICE, BLUE_DARK, BLUE)
        self.chip(792, 150, state[0], state[1], state[2], dot=state[3])

        cx, cy = 332, 220
        c.create_oval(cx - 43, cy - 43, cx + 43, cy + 43, fill=ICE, outline=ICE)
        c.create_oval(cx - 34, cy - 34, cx + 34, cy + 34, fill=BLUE, outline=BLUE)
        ic_cy = cy + 13
        c.create_arc(cx - 21, ic_cy - 21, cx + 21, ic_cy + 21, start=45, extent=90, style="arc", outline="#FFFFFF", width=3)
        c.create_arc(cx - 13, ic_cy - 13, cx + 13, ic_cy + 13, start=45, extent=90, style="arc", outline="#FFFFFF", width=3)
        c.create_oval(cx - 3, ic_cy - 3, cx + 3, ic_cy + 3, fill=LIME, outline=LIME)

        self.text(392, 182, "当前 Wi-Fi", F_TINY, MUTED)
        self.text(392, 213, ssid or "未连接", F_BIG, INK)
        if online:
            summary = "门户确认你已在线，它会保持安静，不会重复提交登录。"
        elif not connected:
            summary = f"当前不在 {target}，守护会安静待机，不碰门户。"
        elif portal.get("error"):
            summary = "门户暂时没有回应，下一轮巡检会自动再试，不用手动操心。"
        elif running:
            summary = "发现你还没登录，它正在替你补上认证，成功后还会复核一次。"
        else:
            summary = "当前还没有登录，开启守护后它会自动补上认证。"
        self.text(392, 248, summary, F_SMALL, MUTED, anchor="nw", width=390)

        # 三步链路
        self.rr(288, 298, 792, 342, 14, "#F2F0EA")
        s1 = connected
        s2 = s1 and bool(portal.get("reachable"))
        s3 = online
        line_colors = ["#B8C7F5" if s1 and s2 else "#DADDE4", "#B8C7F5" if s2 and s3 else "#DADDE4"]
        c.create_line(420, 320, 496, 320, fill=line_colors[0], width=2)
        c.create_line(620, 320, 662, 320, fill=line_colors[1], width=2)
        for center_x, label, done in ((359, "连上 Wi-Fi", s1), (546, "门户可达", s2), (712, "认证在线", s3)):
            tw = tkfont.Font(family=UI, size=9, weight="bold").measure(label)
            start = center_x - (tw + 24) / 2
            c.create_oval(start, 311, start + 17, 328, fill=BLUE if done else "#D9DDE5", outline=BLUE if done else "#D9DDE5")
            if done:
                c.create_text(start + 8.5, 319, text="✓", font=_font(UI, 8, "bold"), fill="#FFFFFF")
            self.text(start + 25, 320, label, _font(UI, 9, "bold" if done else "normal"), INK if done else MUTED)

        c.create_line(288, 356, 792, 356, fill="#ECE7DD")
        ip_val = str(net.get("ip") or "—") if connected else "—"
        uid_val = str(portal.get("uid") or "—") if online else "—"
        for x, label, value in ((288, "本机 IP", ip_val), (446, "门户地址", str(settings.get("portal_host") or "—")), (618, "在线账号", uid_val)):
            self.text(x, 373, label, F_TINY, MUTED)
            self.text(x, 393, value, _font(MONO, 10, "bold") if value not in ("—",) else F_H3, INK)

        # 在线时不再摆一枚无效的按钮，把空间留给在线账号。
        if not online:
            if connected and configured:
                self.button(678, 373, 114, 32, "立即补登", self._manual_login, "manual_login", fill=ICE, fg=BLUE_DARK, font=F_SMALL, outline="#C9D6FF")
            else:
                self.button(678, 373, 114, 32, "立即补登", lambda: None, "manual_login_off", fill="#EDF0F5", fg="#8792A4", font=F_SMALL, bind=False)

        # 右：自动守护
        self.rr(836, 124, 1144, 410, 22, NAVY)
        self.text(862, 150, "AUTO GUARD", F_EN, "#8FA9D8")
        self.chip(1120, 150, "运行中" if running else "未运行", "#243C66" if not running else "#254232", LIME if running else "#B5C4DD", dot=LIME if running else "#8194B4", height=23, width=74)

        gx, gy = 990, 193
        c.create_oval(gx - 28, gy - 28, gx + 28, gy + 28, fill=LIME if running else "#24395F", outline=LIME if running else "#38527F", width=1)
        shield = [gx, gy - 16, gx + 13, gy - 10, gx + 11, gy + 5, gx + 6, gy + 12, gx, gy + 17, gx - 6, gy + 12, gx - 11, gy + 5, gx - 13, gy - 10]
        c.create_polygon(shield, smooth=True, splinesteps=18, fill=NAVY if running else "", outline=NAVY if running else LIME, width=2)
        c.create_line(gx - 6, gy + 1, gx - 1, gy + 6, gx + 7, gy - 5, fill=LIME if running else LIME, width=2, capstyle="round", joinstyle="round")

        if running:
            title = "它正替你盯着。"
            status = hb.get("status", "online")
            action = hb.get("last_action", "none")
            if status == "online":
                desc = "已经在线，它只看不打扰；\n一旦掉线，会自己把认证补上。"
            elif status == "standby":
                desc = f"当前不在 {target}，它正在安静待机，\n不碰门户。"
            elif action == "logging_in":
                desc = "发现门户还没登录，正在提交认证，\n成功后还会复核。"
            elif action == "login_failed":
                desc = "上次补登没有成功，\n正在等待下一次自动重试。"
            elif status in ("checking", "starting"):
                desc = "正在确认当前网络与门户状态，\n需要时才提交登录。"
            elif hb.get("last_error"):
                desc = "巡检刚刚遇到异常，它会自动再试，\n详情可以看运行日志。"
            else:
                desc = "它正在后台按固定节奏巡检，\n有情况会自己处理。"
        else:
            title = "它还没有开始值班。"
            desc = "保存账密并开启守护，\n登录 Windows 后会自动在后台工作。" if configured else "先到「账号与设置」保存校园网账密，\n再回来开启守护。"
        self.text(gx, 243, title, _font(UI, 15, "bold"), "#FFFFFF", anchor="center")
        self.text(gx, 287, desc, F_TINY, "#B7C7E3", anchor="center", width=280, justify="center")

        main_label = "暂停守护" if running else "开启守护"
        main_action = "stop" if running else "start"
        self.button(862, 324, 150, 34, main_label, lambda: self._guard_action(main_action), "guard_toggle", fill=LIME if running else BLUE, fg=NAVY if running else "#FFFFFF", font=F_BTN)
        self.button(1024, 324, 96, 34, "重启", lambda: self._guard_action("restart"), "guard_restart", fill="#1B3055", fg="#D7E2F6", font=_font(UI, 9, "bold"), outline="#365182")

        poll = settings.get("poll_seconds", 5)
        if running:
            age = hb.get("age_seconds")
            age_text = "刚刚" if age is None or float(age) < 5 else f"{int(float(age))} 秒前"
            caption = f"最近心跳 {age_text}  ·  每 {poll} 秒巡检"
        else:
            caption = f"后台未运行  ·  登录自启已{'暂停' if daemon.get('installed') else '移除'}"
        self.text(gx, 386, caption, F_TINY, "#8FA9D8", anchor="center")

        # 左下：三步清单
        self.rr(260, 427, 684, 691, 22, PAPER, outline=LINE)
        self.text(284, 452, "QUICK START", F_EN, BLUE)
        done_count = sum((configured, connected, running))
        self.chip(660, 452, f"{done_count} / 3", "#ECE9FF", BLUE_DARK, width=52, height=23, font=_font(EN, 8, "bold"))
        self.text(284, 480, "三步，让它正式上岗。", F_H2, INK)
        self.rr(284, 501, 660, 507, 3, "#E6ECF8")
        if done_count:
            self.rr(284, 501, 284 + max(8, int(376 * done_count / 3)), 507, 3, BLUE)

        rows = [
            (configured, "1", "保存校园网账密", "已完成", "待填写"),
            (connected, "2", f"连上 {target} 校园网", "已连接", "待连接"),
            (running, "3", "开启自动守护", "运行中", "未开启"),
        ]
        ry = 539
        for done, num, label, ok_text, wait_text in rows:
            c.create_oval(286, ry - 11, 308, ry + 11, fill=BLUE if done else "#ECE8DF", outline=BLUE if done else "#ECE8DF")
            c.create_text(297, ry, text="✓" if done else num, font=_font(EN if done else UI, 8, "bold"), fill="#FFFFFF" if done else "#8993A4")
            self.text(320, ry, label, _font(UI, 10, "bold" if done else "normal"), INK if done else "#45536B")
            self.chip(660, ry, ok_text if done else wait_text, MINT_BG if done else "#F0ECE4", MINT_FG if done else MUTED, width=58, height=22, font=_font(UI, 8))
            ry += 43
        self.text(284, 667, "配置只留在本机；关掉窗口，后台守护仍会继续工作。", F_TINY, MUTED)

        # 右下：运行手记预览
        self.rr(700, 427, 1144, 691, 22, NAVY)
        for i, color in enumerate(("#FF826F", LIME, "#6D8CFF")):
            c.create_oval(724 + i * 16, 455, 732 + i * 16, 463, fill=color, outline=color)
        self.text(782, 459, "运行手记", F_H3, "#FFFFFF")
        self.chip(1120, 458, "实时日志", "#1B355A", "#B8E4D0", width=68, height=22, font=_font(UI, 8))
        rows = self._recent_log_rows(5)
        if rows:
            for i, (ts, level, msg, raw) in enumerate(rows):
                y = 495 + i * 25
                if ts is not None:
                    self.text(724, y, ts, _font(MONO, 8), "#7992C1")
                    color = "#FFB586" if level in ("WARNING", "ERROR") else "#A6E3C8"
                    self.text(858, y, level, _font(MONO, 8, "bold"), color)
                    self.text(912, y, self.clip(msg, 198, F_LOGLINE), F_LOGLINE, "#E3EBFB")
                else:
                    self.text(724, y, self.clip(raw, 382, F_LOGLINE), F_LOGLINE, "#E3EBFB")
        else:
            self.text(724, 525, "还没有运行记录。", F_BODY, "#E3EBFB")
            self.text(724, 550, "开启守护后，它会把每一次检测写在这里。", F_TINY, "#8FA9D8")
        self.text(1120, 665, "查看全部日志  →", F_SMALL, LIME, anchor="e", tags=("goto_logs",))
        self.bind("goto_logs", lambda: self.navigate("logs"))

    def _recent_log_rows(self, count):
        pattern = re.compile(r"^(\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d)) \[(\w+)\] (.*)$")
        rows = []
        for raw in self.logs[-count:]:
            m = pattern.match(raw)
            if m:
                rows.append((m.group(2), m.group(3), m.group(4), raw))
            else:
                rows.append((None, None, None, raw))
        return rows

    # ---- 账号与设置 ------------------------------------------------------- #
    def _account(self):
        c = self.canvas
        self._header("ACCOUNT & PREFERENCES  /  SETTINGS", "把账密交给它，剩下的少操心。")
        d = self.data or {}
        account = d.get("account", {})
        has_pw = bool(account.get("has_password"))
        daemon = d.get("daemon", {})
        running = bool(daemon.get("running"))
        configured = bool(d.get("configured"))

        # 左：校园网通行证
        self.rr(260, 130, 752, 585, 22, NAVY)
        self.text(288, 160, "YOUR CAMPUS PASS", F_EN, "#8FA9D8")
        self.chip(724, 174, "DPAPI 本地加密", "#203A64", LIME, width=128, height=25, font=F_TINY)
        self.text(288, 193, "校园网通行证", _font(UI, 17, "bold"), "#FFFFFF")
        self.text(288, 223, "保存一次就好。以后连上校园网，后台守护替你完成登录。", F_SMALL, "#B7C7E3")

        self.text(288, 265, "学号 / 上网账号", F_TINY, "#DCE7FA")
        self.rr(288, 278, 724, 320, 12, NAVY_SOFT)
        self._entry(303, 288, 406, 23, self.username_var, bg=NAVY_SOFT, fg="#F7FAFF", tag="username")

        self.text(288, 345, "上网密码", F_TINY, "#DCE7FA")
        self.text(690, 345, "● 已加密保存" if has_pw else "尚未保存", F_TINY, LIME if has_pw else "#FFB586", anchor="e")
        self.rr(288, 358, 690, 400, 12, NAVY_SOFT)
        self._entry(303, 368, 368, 23, self.password_var, show="●" if not self.password_visible else "", bg=NAVY_SOFT, fg="#F7FAFF", tag="password")
        self.text(710, 379, "隐藏" if self.password_visible else "显示", F_TINY, "#B7C7E3", anchor="center", tags=("toggle_pw",))
        self.bind("toggle_pw", self._toggle_password)
        pw_hint = "已加密保存；留空表示沿用旧密文，输入新密码才会覆盖。" if has_pw else "请填写密码；它只会用当前 Windows 用户的密钥加密保存。"
        self.text(288, 419, pw_hint, F_TINY, "#8FA9D8")

        if running:
            save_label = "保存修改并重启守护  →"
        elif configured:
            save_label = "保存修改并开启守护  →"
        else:
            save_label = "加密保存并开启守护  →"
        self.button(288, 441, 436, 48, save_label, self._save_credentials, "save_credentials", fill=LIME, fg=NAVY, font=_font(UI, 11, "bold"), radius=16)
        self.text(506, 513, "密码不回显 · 不进日志 · 只提交给学校门户", F_TINY, "#8FA9D8", anchor="center")
        self.text(506, 541, "凭据修改保存后，正在运行的守护会自动重启并确认新心跳。", F_TINY, "#7E9AC7", anchor="center")

        # 右：高级设置
        self.rr(772, 130, 1144, 585, 22, PAPER, outline=LINE)
        self.text(798, 160, "ADVANCED SETTINGS", F_EN, BLUE)
        self.text(798, 193, "高级设置", _font(UI, 17, "bold"), INK)
        self.text(798, 220, "默认值适用于延边大学 YBU。只在换网络名称或门户地址时调整。", F_TINY, MUTED, anchor="nw", width=314)
        labels = (("校园网 Wi-Fi 名称（SSID）", 270, self.ssid_var, "ssid"), ("门户地址（只填主机名或 IP）", 334, self.portal_var, "portal_host"), ("巡检间隔（秒）", 398, self.poll_var, "poll_seconds"))
        for label, y, var, tag in labels:
            self.text(798, y, label, F_TINY, "#4D5E79")
            self.rr(798, y + 12, 1118, y + 50, 12, "#F4F1EA", outline="#E5DED1")
            self._entry(813, y + 22, 290, 22, var, bg="#F4F1EA", fg=INK, font=_font(UI, 10), tag=tag)
        self.button(798, 480, 320, 40, "保存高级设置", self._save_settings, "save_settings", fill=NAVY, fg=LIME, font=_font(UI, 9, "bold"), radius=13)
        self.text(958, 538, "巡检间隔 3–300 秒，默认 5 秒。", F_TINY, MUTED, anchor="center")
        self.text(958, 558, "错误设置会原样保留，不会写入配置。", F_TINY, MUTED, anchor="center")

        # 提示条
        self.rr(260, 604, 1144, 686, 20, LIME_PALE)
        c.create_oval(286, 631, 318, 663, fill=NAVY, outline=NAVY)
        c.create_text(302, 647, text="i", font=_font(EN, 11, "bold"), fill=LIME)
        self.text(334, 636, "保存之后，不用重启电脑。", _font(UI, 10, "bold"), INK)
        self.text(334, 660, "守护由 Windows 计划任务托管：关掉这个窗口仍继续工作，下次登录 Windows 也会自动上岗。", F_SMALL, "#344459")

    # ---- 运行日志 --------------------------------------------------------- #
    def _logs(self):
        self._header("ACTIVITY LOG  /  LOGS", "每一次巡检，都有迹可循。")
        self.button(1144 - 214, 89, 102, 30, "刷新日志", self.refresh, "refresh_logs", fill="#DCEAFF", fg=BLUE_DARK, font=_font(UI, 9, "bold"), radius=12)
        self.button(1144 - 102, 89, 102, 30, "打开日志目录", self._open_log_dir, "open_log_dir", fill=PAPER, fg=INK, font=_font(UI, 9, "bold"), outline=LINE, radius=12)
        self.rr(260, 130, 1144, 692, 22, NAVY)
        for i, color in enumerate(("#FF826F", LIME, "#6D8CFF")):
            self.canvas.create_oval(286 + i * 16, 154, 294 + i * 16, 162, fill=color, outline=color)
        self.text(346, 158, "ybu_autologin.log", _font(MONO, 9, "bold"), "#E7EEFC")
        self.chip(1120, 157, "自动轮转 · 不记录密码", "#1B355A", "#A9D8D2", width=160, height=23, font=F_TINY)
        self.canvas.create_line(286, 179, 1120, 179, fill="#22385D")
        if not self.logs:
            self.text(702, 388, "还没有运行记录。", _font(UI, 15, "bold"), "#F4F8FF", anchor="center")
            self.text(702, 418, "开启自动守护后，每一次检测、补登与等待重试都会记在这里。", F_SMALL, "#A6B8D8", anchor="center")
            self.text(702, 446, "日志只保存在这台电脑，不会上传。", F_TINY, "#728DBD", anchor="center")
        else:
            lines = self.logs[-25:]
            pattern = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[(\w+)\] (.*)$")
            y = 199
            for raw in lines:
                m = pattern.match(raw)
                if m:
                    self.text(286, y, m.group(1), _font(MONO, 8), "#83A0D2")
                    level = m.group(2)
                    color = {"WARNING": "#FFB36B", "ERROR": "#FF8E7D", "CRITICAL": "#FF8E7D"}.get(level, "#8BE0C0")
                    self.text(474, y, level, _font(MONO, 8, "bold"), color)
                    msg = self.clip(m.group(3), 558, F_LOGLINE)
                    self.text(562, y, msg, F_LOGLINE, "#E6EDFA")
                else:
                    self.text(286, y, self.clip(raw, 820, F_LOGLINE), F_LOGLINE, "#C5D4EC")
                y += 18.4
        self.text(286, 668, "本机文件  logs/ybu_autologin.log  ·  最多保留 4 个轮转文件", F_TINY, "#728DBD")
        self.text(1120, 668, f"显示最近 {len(self.logs[-25:])} 行", F_TINY, "#728DBD", anchor="e")

    # ---- 使用指引 --------------------------------------------------------- #
    def _guide(self):
        c = self.canvas
        self._header("GET STARTED  /  GUIDE", "三步上岗，之后就可以忘掉它。")
        cards = [
            (260, PAPER, LINE, "STEP 01", "前提", "先连上 YBU", "像平时一样连上 YBU 校园网。\n只在这个网络下检查门户，\n其他网络下安静待机。", "其他网络下不碰门户", BLUE, "#FFFFFF"),
            (560, "#E9EFFF", "#D8E2FF", "STEP 02", "约 10 秒", "把账密交给它", "在「账号与设置」填好账密。\n密码经 DPAPI 在本机加密，\n日志里不会出现密码。", "留空密码表示沿用旧值", BLUE, "#FFFFFF"),
            (860, "#DDF379", "#CDE960", "STEP 03", "无需操作", "把剩下的交给守护", "保存后自动开启守护，\n并登记开机自启。掉线才补登，\n成功后还会复核在线。", "关掉窗口也会继续工作", NAVY, LIME),
        ]
        for x, bg, outline, step, tagtext, title, body, foot, chipbg, chipfg in cards:
            self.rr(x, 130, x + 284, 462, 22, bg, outline=outline)
            self.rr(x + 22, 152, x + 106, 176, 8, chipbg)
            c.create_text(x + 64, 164, text=step, font=_font(EN, 8, "bold"), fill=chipfg)
            self.chip(x + 262, 164, tagtext, "#FFFFFF" if bg != PAPER else "#F1ECE1", MUTED, width=58 if len(tagtext) < 4 else 68, height=22, font=_font(UI, 8))
            ix, iy = x + 142, 246
            if step == "STEP 01":
                c.create_oval(ix - 54, iy - 54, ix + 54, iy + 54, fill="#FFFFFF", outline="#DDE7FF", width=1)
                c.create_oval(ix - 36, iy - 36, ix + 36, iy + 36, fill="#E5EDFF", outline="#E5EDFF")
                c.create_oval(ix - 20, iy - 20, ix + 20, iy + 20, fill=BLUE, outline=BLUE)
                c.create_arc(ix - 12, iy - 8, ix + 12, iy + 12, start=45, extent=90, style="arc", outline="#FFFFFF", width=3)
                c.create_arc(ix - 7, iy - 1, ix + 7, iy + 11, start=45, extent=90, style="arc", outline="#FFFFFF", width=3)
                c.create_oval(ix - 2, iy + 4, ix + 2, iy + 8, fill=LIME, outline=LIME)
                self.rr(x + 198, iy + 18, x + 238, iy + 36, 7, NAVY)
                c.create_text(x + 218, iy + 27, text="YBU", font=_font(EN, 7, "bold"), fill=LIME)
            elif step == "STEP 02":
                c.create_oval(ix - 64, iy - 46, ix + 24, iy + 42, fill="#FFFFFF", outline="#F5F1FF", width=1)
                self.rr(ix - 48, iy - 28, ix + 42, iy + 28, 14, NAVY)
                c.create_oval(ix - 34, iy - 14, ix - 26, iy - 6, fill=LIME, outline=LIME)
                c.create_oval(ix - 34, iy + 2, ix - 26, iy + 10, fill="#6D8CFF", outline="#6D8CFF")
                c.create_line(ix - 16, iy - 10, ix + 21, iy - 10, fill="#C4D1EC", width=3)
                c.create_line(ix - 16, iy + 5, ix + 7, iy + 5, fill="#6C82AB", width=3)
                c.create_oval(ix + 20, iy + 6, ix + 58, iy + 44, fill=LIME, outline="#E9EFFF", width=3)
                c.create_rectangle(ix + 34, iy + 24, ix + 44, iy + 34, fill=NAVY, outline=NAVY)
                c.create_arc(ix + 35, iy + 15, ix + 43, iy + 29, start=0, extent=180, style="arc", outline=NAVY, width=2)
                c.create_line(ix + 35, iy + 21, ix + 35, iy + 25, fill=NAVY, width=2)
                c.create_line(ix + 43, iy + 21, ix + 43, iy + 25, fill=NAVY, width=2)
            else:
                c.create_oval(ix - 62, iy - 62, ix + 62, iy + 62, outline="#BBD65A", width=1, dash=(3, 4))
                c.create_arc(ix - 54, iy - 54, ix + 54, iy + 54, start=200, extent=280, style="arc", outline="#F7FFD5", width=1)
                c.create_oval(ix - 42, iy - 42, ix + 42, iy + 42, fill=NAVY, outline=NAVY)
                c.create_oval(ix - 32, iy - 32, ix + 32, iy + 32, outline="#38527D", width=1)
                sh = [ix, iy - 20, ix + 16, iy - 13, ix + 14, iy + 5, ix + 8, iy + 14, ix, iy + 20, ix - 8, iy + 14, ix - 14, iy + 5, ix - 16, iy - 13]
                c.create_polygon(sh, smooth=True, splinesteps=18, outline=LIME, width=2, fill="")
                c.create_line(ix - 7, iy + 1, ix - 2, iy + 7, ix + 8, iy - 7, fill=LIME, width=2, capstyle="round")
                c.create_oval(ix + 38, iy - 36, ix + 44, iy - 30, fill=NAVY, outline=NAVY)
            self.text(x + 24, 337, title, _font(UI, 14, "bold"), INK)
            self.text(x + 24, 359, body, F_TINY, "#2B3B55", anchor="nw", width=240)
            self.text(x + 24, 438, foot, F_TINY, "#475A3E" if bg == "#DDF379" else "#506686")

        self.rr(260, 474, 1144, 558, 20, NAVY)
        c.create_oval(286, 496, 298, 508, fill=LIME, outline=LIME)
        self.text(314, 501, "准备好了吗？先保存你的校园网账密。", _font(UI, 11, "bold"), "#FFFFFF")
        self.text(314, 525, "首页的「立即补登」用于需要时手动补一次；日常交给后台守护就好。", F_TINY, "#A9BEE3")
        self.button(950, 497, 168, 38, "去填写账密  →", lambda: self.navigate("account"), "guide_account", fill=LIME, fg=NAVY, font=_font(UI, 9, "bold"), radius=13)

        self.rr(260, 570, 1144, 692, 20, PAPER, outline=LINE)
        self.text(286, 591, "使用前须知", _font(UI, 9, "bold"), BLUE_DARK)
        notes = [
            "仅支持 Windows 10 / 11，适配延边大学 YBU 当前的 Dr.COM 门户。",
            "这是社区开源工具，不是学校官方软件；门户改版后可能失效，以运行日志为准。",
            "密文绑定当前 Windows 用户，换电脑或换用户后需要重新保存；分享日志前留意账号信息。",
            "它只帮你完成认证，不绕过学校计费与网络策略；能否上网仍取决于你的账号权限。",
        ]
        for i, note in enumerate(notes):
            y = 612 + i * 19
            c.create_oval(289, y - 3, 295, y + 3, fill=BLUE if i % 2 == 0 else "#9FB3E8", outline="")
            self.text(306, y, note, F_TINY, "#3A4B64")


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def _enable_dpi_awareness():
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="YBU AutoLogin 原生桌面端")
    parser.add_argument("--watch", action="store_true", help="作为后台守护运行（由登录计划任务调用）")
    parser.add_argument("--demo", action="store_true", help="只用内存中的虚构数据预览界面")
    parser.add_argument("--data-dir", metavar="DIR", help="指定配置、日志和心跳目录")
    parser.add_argument("--version", action="store_true", help="显示版本号")
    args = parser.parse_args(argv)
    if args.version:
        if sys.stdout is not None:
            print(f"{APP_NAME} {APP_VERSION}")
        return 0
    if args.data_dir:
        core.use_data_dir(args.data_dir)
    if args.watch:
        return core.main(["watch"])
    if not args.demo and os.name != "nt":
        if sys.stderr is not None:
            print("YBU AutoLogin 桌面端仅支持 Windows 10/11。")
        return 2
    _enable_dpi_awareness()
    root = tk.Tk()
    if args.demo:
        app = DesktopApp(root, control=None, demo=True)
    else:
        import ybu_backend as backend
        app = DesktopApp(root, control=backend, demo=False)
    app.root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
