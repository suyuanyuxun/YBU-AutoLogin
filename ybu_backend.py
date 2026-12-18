#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""YBU AutoLogin 桌面端的本机控制层（不监听端口、不启动网页服务）。

账号密码由 ybu_autologin.py 的 DPAPI 逻辑加密保存，返回给界面的数据永远不带密码或密文。
后台计划任务优先运行原生 YBU-Daemon.exe；源码环境未构建原生内核时回退到 Python 守护。
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from http import HTTPStatus

import ybu_autologin as core

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

BASE_DIR = core.BASE_DIR
TASK_NAME = "YBU-CampusAutoLogin"
NATIVE_GUARD_NAME = "YBU-Daemon.exe"
APP_VERSION = "2.1.0"
IS_WINDOWS = os.name == "nt"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
API_LOCK = threading.RLock()


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def log_info(message: str, *args) -> None:
    core.log.info(message, *args)


# --------------------------------------------------------------------------- #
# 读取状态（只读）
# --------------------------------------------------------------------------- #
def _mask_account(value) -> str:
    s = str(value or "").strip()
    if not s:
        return ""
    if len(s) <= 2:
        return s[0] + "*"
    if len(s) <= 6:
        return s[:1] + "***" + s[-1:]
    return s[:3] + "****" + s[-3:]


def _safe_cfg() -> tuple[dict, bool, str]:
    """返回 (配置, 文件是否存在, 解析错误)。绝不在里面放回传前端的任何密文。"""
    exists = core.CONFIG_PATH.exists()
    try:
        cfg = core.read_config(create_if_missing=False)
    except core.ConfigError as exc:
        cfg = dict(core.DEFAULTS)
        return cfg, exists, str(exc)
    return cfg, exists, ""


def _pid_alive(pid) -> bool:
    """确认心跳里的 PID 仍然存在，暂停守护后界面不会继续显示旧心跳为运行中。"""
    if not IS_WINDOWS:
        return False
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259)
        finally:
            kernel32.CloseHandle(handle)
    except (TypeError, ValueError, OSError):
        return False


def _read_heartbeat() -> dict | None:
    try:
        raw = json.loads(core.STATE_PATH.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return None
    except (OSError, ValueError):
        return None
    try:
        updated = float(raw.get("updated_at", 0))
    except (TypeError, ValueError):
        return None
    age = max(0.0, time.time() - updated)
    try:
        poll = float(core.DEFAULTS.get("poll_seconds", 5))
    except (TypeError, ValueError):
        poll = 5.0
    threshold = max(20.0, poll * 3 + 5)
    alive = age <= threshold and raw.get("status") not in ("stopped",) and _pid_alive(raw.get("pid"))
    # 心跳里的 uid 只在后台进程与本页面之间流转，展示时仍做遮蔽
    safe = {k: raw.get(k) for k in (
        "pid", "started_at", "updated_at_text", "target_ssid", "ssid", "connected", "portal",
        "status", "last_action", "last_error", "ip", "fail_streak", "next_retry_at", "last_login_at",
    )}
    safe["uid"] = _mask_account(raw.get("uid"))
    # 仅用于和上一次心跳比较新旧；不参与展示。等待进程重启时必须带上它，
    # 否则页面永远只能看到脱敏字典，误判成“重启后没收到心跳”。
    safe["updated_at"] = updated
    safe["age_seconds"] = round(age, 1)
    safe["alive"] = alive
    return safe


# --------------------------------------------------------------------------- #
# Windows 计划任务（与命令行版共用 YBU-CampusAutoLogin）
# --------------------------------------------------------------------------- #
def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _run_ps(script: str, timeout: float = 30.0) -> str:
    if not IS_WINDOWS:
        raise ApiError(HTTPStatus.BAD_REQUEST, "计划任务管理仅支持 Windows 10/11")
    preamble = (
        "$ErrorActionPreference = 'Stop'\n"
        "$ProgressPreference = 'SilentlyContinue'\n"
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)\n"
        "$OutputEncoding = [System.Text.UTF8Encoding]::new($false)\n"
    )
    encoded = base64.b64encode((preamble + script).encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
        )
    except FileNotFoundError as exc:
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "找不到 Windows PowerShell，无法管理计划任务") from exc
    except subprocess.TimeoutExpired as exc:
        raise ApiError(HTTPStatus.GATEWAY_TIMEOUT, "Windows 计划任务响应超时，请稍后重试") from exc
    out = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        detail = (err or out or "未知错误").splitlines()[0][:240]
        core.log.warning("桌面端：计划任务命令失败（exit=%s）：%s", proc.returncode, detail)
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, f"计划任务操作失败：{detail}")
    return out


def _query_task() -> dict:
    script = f"""
$t = Get-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -ErrorAction SilentlyContinue
if ($null -eq $t) {{
    @{{installed=$false; task_state='Absent'; task_running=$false; execute=''; arguments=''}} | ConvertTo-Json -Compress
}} else {{
    $action = $t.Actions | Select-Object -First 1
    @{{installed=$true; task_state=[string]$t.State; task_running=($t.State -eq 'Running'); execute=[string]$action.Execute; arguments=[string]$action.Arguments}} | ConvertTo-Json -Compress
}}
"""
    try:
        raw = _run_ps(script, timeout=15.0)
        data = json.loads(raw.splitlines()[-1]) if raw else {}
        return {
            "installed": bool(data.get("installed", False)),
            "task_state": str(data.get("task_state") or "Unknown"),
            "task_running": bool(data.get("task_running", False)),
            "execute": str(data.get("execute") or ""),
            "arguments": str(data.get("arguments") or ""),
        }
    except ApiError as exc:
        return {"installed": False, "task_state": "Unknown", "task_running": False, "error": exc.message}
    except Exception as exc:  # noqa: BLE001
        core.log.warning("桌面端：读取计划任务状态失败：%s", exc)
        return {"installed": False, "task_state": "Unknown", "task_running": False, "error": "读取计划任务状态失败"}


def _pythonw_path() -> str:
    exe = Path(sys.executable)
    cand = exe.with_name("pythonw.exe")
    return str(cand if cand.exists() else exe)


def _native_guard_path() -> Path | None:
    """返回可长期运行的原生守护路径；单文件版首次使用时把内置内核放到数据目录。"""
    if not IS_WINDOWS:
        return None
    if getattr(sys, "frozen", False):
        sibling = Path(sys.executable).resolve().with_name(NATIVE_GUARD_NAME)
        if sibling.is_file():
            return sibling
        extracted = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)) / "assets" / NATIVE_GUARD_NAME
        dest_dir = core.BASE_DIR / "bin"
        dest = dest_dir / NATIVE_GUARD_NAME
        if not extracted.is_file():
            return dest if dest.is_file() else None
        try:
            data = extracted.read_bytes()
            if dest.is_file():
                try:
                    if dest.read_bytes() == data:
                        return dest
                except OSError:
                    pass
            dest_dir.mkdir(parents=True, exist_ok=True)
            tmp = dest_dir / f"{NATIVE_GUARD_NAME}.{os.getpid()}.tmp"
            tmp.write_bytes(data)
            os.replace(tmp, dest)
            return dest
        except OSError as exc:
            core.log.warning("桌面端：释放原生守护失败，将回退 Python 守护：%s", exc)
            fallback = dest_dir / NATIVE_GUARD_NAME
            return fallback if fallback.is_file() else None
    source_build = Path(__file__).resolve().parent / "native" / "build" / NATIVE_GUARD_NAME
    return source_build if source_build.is_file() else None


def _guard_launch_spec() -> tuple[str, str]:
    native = _native_guard_path()
    if native is not None:
        return str(native.resolve()), f'--watch --data-dir "{core.BASE_DIR}"'
    if getattr(sys, "frozen", False):
        executable = str(Path(sys.executable).resolve())
        arguments = f'--watch --data-dir "{core.BASE_DIR}"'
    else:
        executable = _pythonw_path()
        script_path = str((core.BASE_DIR / "ybu_autologin.py").resolve())
        arguments = f'-X utf8 "{script_path}" watch'
    return executable, arguments


def _task_matches_expected(task: dict) -> bool:
    executable, arguments = _guard_launch_spec()
    actual_exe = str(task.get("execute") or "")
    actual_args = " ".join(str(task.get("arguments") or "").split())
    expected_args = " ".join(arguments.split())
    same_exe = os.path.normcase(os.path.abspath(actual_exe)) == os.path.normcase(os.path.abspath(executable))
    return same_exe and actual_args.casefold() == expected_args.casefold()


def _register_and_start_task() -> None:
    executable, arguments = _guard_launch_spec()
    script = f"""
$name = {_ps_quote(TASK_NAME)}
$dir = {_ps_quote(str(core.BASE_DIR))}
$action = New-ScheduledTaskAction -Execute {_ps_quote(executable)} -Argument {_ps_quote(arguments)} -WorkingDirectory $dir
$user = "$env:USERDOMAIN\\$env:USERNAME"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description '连接校园网 YBU 时检测 Dr.COM 门户登录状态，未登录则自动认证并复核；每 5 秒巡检。' -Force | Out-Null
Start-ScheduledTask -TaskName $name
'scheduled'
"""
    _run_ps(script, timeout=35.0)


def _stop_task(timeout: float = 8.0) -> None:
    _run_ps(
        f"$t = Get-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -ErrorAction SilentlyContinue\n"
        f"if ($null -ne $t) {{ Stop-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -ErrorAction SilentlyContinue }}\n"
        "'stopped'\n",
        timeout=15.0,
    )
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not _query_task().get("task_running"):
            return
        time.sleep(0.25)
    raise ApiError(HTTPStatus.GATEWAY_TIMEOUT, "后台守护没有在预期时间内停止，请在任务计划程序中查看 YBU-CampusAutoLogin")


def _unregister_task() -> None:
    _run_ps(
        f"$t = Get-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -ErrorAction SilentlyContinue\n"
        f"if ($null -ne $t) {{ Unregister-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -Confirm:$false }}\n"
        "'removed'\n",
        timeout=15.0,
    )


def _start_task_only() -> None:
    _run_ps(
        f"$t = Get-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -ErrorAction SilentlyContinue\n"
        f"if ($null -eq $t) {{ throw '计划任务不存在' }}\n"
        f"Start-ScheduledTask -TaskName {_ps_quote(TASK_NAME)}\n"
        "'started'\n",
        timeout=15.0,
    )


def _wait_new_heartbeat(previous_updated: float, timeout: float = 9.0) -> dict | None:
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        hb = _read_heartbeat()
        last = hb
        if hb and hb.get("alive"):
            try:
                fresh = float(hb.get("updated_at") or 0) > previous_updated
            except (TypeError, ValueError):
                fresh = False
            if fresh:
                return hb
        time.sleep(0.25)
    core.log.warning("桌面端：等待守护心跳超时，last=%s", {k: (last or {}).get(k) for k in ("alive", "status", "updated_at_text", "last_error")})
    return None


def _heartbeat_updated(hb: dict | None) -> float:
    if not hb:
        return 0.0
    try:
        raw = json.loads(core.STATE_PATH.read_text(encoding="utf-8-sig"))
        return float(raw.get("updated_at") or 0)
    except Exception:  # noqa: BLE001
        return 0.0


# --------------------------------------------------------------------------- #
# 业务操作（写操作均串行）
# --------------------------------------------------------------------------- #
def _clean_text(value, field: str, minimum: int, maximum: int) -> str:
    if not isinstance(value, str):
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{field}格式不对")
    s = value.strip()
    if len(s) < minimum or len(s) > maximum:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{field}长度需在 {minimum}–{maximum} 个字符之间")
    if any(ord(ch) < 32 for ch in s):
        raise ApiError(HTTPStatus.BAD_REQUEST, f"{field}里有不可见的控制字符")
    return s


def save_credentials(payload: dict) -> dict:
    with API_LOCK:
        username = _clean_text(payload.get("username"), "账号", 1, 64)
        password = payload.get("password", "")
        if password is None:
            password = ""
        if not isinstance(password, str):
            raise ApiError(HTTPStatus.BAD_REQUEST, "密码格式不对")
        if len(password) > 256:
            raise ApiError(HTTPStatus.BAD_REQUEST, "密码过长（最多 256 个字符）")
        if "\x00" in password:
            raise ApiError(HTTPStatus.BAD_REQUEST, "密码里有无效字符")
        try:
            cfg = core.read_config(create_if_missing=True)
        except core.ConfigError as exc:
            raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, f"配置文件异常：{exc}") from exc
        has_existing = str(cfg.get("password_dpapi") or "").startswith("dpapi:")
        if not password and not has_existing:
            raise ApiError(HTTPStatus.BAD_REQUEST, "请填写校园网密码")
        cfg["username"] = username
        if password:
            try:
                cfg["password_dpapi"] = core.dpapi_encrypt(password)
            except Exception as exc:  # noqa: BLE001
                core.log.exception("桌面端：DPAPI 加密失败：%s", type(exc).__name__)
                raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "密码加密失败：DPAPI 仅能在保存它的 Windows 用户下使用") from exc
        cfg.pop("password", None)
        try:
            core.write_config(cfg)
        except OSError as exc:
            raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, f"写入配置失败：{exc}") from exc
        log_info("桌面端：账号与凭据已保存（password_changed=%s，DPAPI 加密）", bool(password))
        # 守护进程只在启动时读取配置；正在跑就重启让新凭据立刻生效
        restarted = False
        task = _query_task()
        if task.get("task_running"):
            hb_old = _read_heartbeat()
            old_updated = _heartbeat_updated(hb_old)
            _stop_task()
            _register_and_start_task()
            if not _wait_new_heartbeat(old_updated, timeout=9.0):
                raise ApiError(HTTPStatus.GATEWAY_TIMEOUT, "新凭据已保存，但守护重启后没有收到心跳，请稍后刷新或查看运行日志")
            restarted = True
        return {"ok": True, "restarted": restarted, "username": username, "password_changed": bool(password)}


def save_settings(payload: dict) -> dict:
    with API_LOCK:
        try:
            cfg = core.read_config(create_if_missing=True)
        except core.ConfigError as exc:
            raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, f"配置文件异常：{exc}") from exc
        changed = False
        if "ssid" in payload:
            ssid = _clean_text(payload.get("ssid"), "Wi-Fi 名称", 1, 32)
            if cfg.get("ssid") != ssid:
                cfg["ssid"] = ssid
                changed = True
        if "portal_host" in payload:
            host = _clean_text(payload.get("portal_host"), "门户地址", 1, 253).lower()
            labels = host.split(".")
            if len(host) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in labels):
                raise ApiError(HTTPStatus.BAD_REQUEST, "门户地址只填主机名或 IP，例如 10.10.252.1，不要带 http:// 或路径")
            if cfg.get("portal_host") != host:
                cfg["portal_host"] = host
                changed = True
        if "poll_seconds" in payload:
            try:
                poll = float(payload.get("poll_seconds"))
            except (TypeError, ValueError) as exc:
                raise ApiError(HTTPStatus.BAD_REQUEST, "巡检间隔需为数字") from exc
            if not (3 <= poll <= 300):
                raise ApiError(HTTPStatus.BAD_REQUEST, "巡检间隔需在 3–300 秒之间")
            poll_out = int(poll) if poll == int(poll) else round(poll, 1)
            if cfg.get("poll_seconds") != poll_out:
                cfg["poll_seconds"] = poll_out
                changed = True
        if changed:
            try:
                core.write_config(cfg)
            except OSError as exc:
                raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, f"写入配置失败：{exc}") from exc
            log_info("桌面端：高级设置已更新（SSID=%s，门户=%s，轮询=%s 秒）", cfg.get("ssid"), cfg.get("portal_host"), cfg.get("poll_seconds"))
        restarted = False
        task = _query_task()
        if changed and task.get("task_running"):
            old_updated = _heartbeat_updated(_read_heartbeat())
            _stop_task()
            _register_and_start_task()
            if not _wait_new_heartbeat(old_updated, timeout=9.0):
                raise ApiError(HTTPStatus.GATEWAY_TIMEOUT, "新设置已保存，但守护重启后没有收到心跳，请稍后刷新或查看运行日志")
            restarted = True
        return {"ok": True, "changed": changed, "restarted": restarted}


def _require_credentials(cfg: dict) -> None:
    if not str(cfg.get("username") or "").strip() or not str(cfg.get("password_dpapi") or "").startswith("dpapi:"):
        raise ApiError(HTTPStatus.BAD_REQUEST, "先保存校园网账号和密码，再开启守护")


def control_daemon(action: str) -> dict:
    with API_LOCK:
        if action not in ("start", "stop", "restart"):
            raise ApiError(HTTPStatus.BAD_REQUEST, "未知的守护操作")
        task = _query_task()
        if action == "stop":
            if task.get("installed"):
                if task.get("task_running"):
                    _stop_task()
                _unregister_task()
                log_info("桌面端：自动守护已暂停，开机自启已移除")
            return {"ok": True, "changed": True}
        if action in ("start", "restart"):
            cfg, _, err = _safe_cfg()
            _require_credentials(cfg)
            old_updated = _heartbeat_updated(_read_heartbeat())
            if action == "restart":
                if task.get("task_running"):
                    _stop_task()
                _register_and_start_task()
                hb = _wait_new_heartbeat(old_updated, timeout=10.0)
                if not hb:
                    raise ApiError(HTTPStatus.GATEWAY_TIMEOUT, "守护重启后没有收到心跳，请查看运行日志")
                log_info("桌面端：自动守护已重启")
                return {"ok": True, "changed": True}
            if task.get("installed") and task.get("task_running"):
                hb = _read_heartbeat()
                if hb and hb.get("alive") and _task_matches_expected(task):
                    return {"ok": True, "changed": False}
                # 旧版任务或已失联的守护：换成当前内核重新注册并启动
                _stop_task()
            _register_and_start_task()
            hb = _wait_new_heartbeat(old_updated, timeout=10.0)
            if not hb:
                raise ApiError(HTTPStatus.GATEWAY_TIMEOUT, "守护已启动但暂未收到心跳，请稍候刷新或查看运行日志")
            log_info("桌面端：自动守护已开启（pid=%s）", hb.get("pid"))
            return {"ok": True, "changed": True}
        raise ApiError(HTTPStatus.BAD_REQUEST, "未知的守护操作")


def login_now() -> dict:
    with API_LOCK:
        try:
            cfg = core.read_config()
            username, password = core.load_credentials(cfg)
        except core.ConfigError as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        target = cfg["ssid"]
        info = core.pick_wifi(target, core.get_wifi())
        if info.get("ssid") != target:
            raise ApiError(HTTPStatus.CONFLICT, f"当前没有连着 {target}，连上后再试")
        try:
            st = core.portal_status(cfg)
        except Exception as exc:  # noqa: BLE001
            raise ApiError(HTTPStatus.BAD_GATEWAY, f"门户状态查询失败：{core._safe_exc(exc)}") from exc
        if core.is_online(st):
            return {"ok": True, "already_online": True, "message": "当前已经在线，不需要重新登录"}
        log_info("桌面端：手动触发一次补登")
        res = core.perform_login(cfg, username, password, info, st)
        if res.get("ok"):
            log_info("桌面端：手动补登成功，复核在线")
            return {"ok": True, "already_online": False, "message": "登录成功，已复核在线"}
        msg = core.describe_failure(res)
        log_info("桌面端：手动补登未成功：%s", msg)
        return {"ok": False, "already_online": False, "ret_code": res.get("ret_code"), "message": f"补登未成功：{msg}"}


def overview() -> dict:
    with API_LOCK:
        cfg, exists, cfg_error = _safe_cfg()
        target = str(cfg.get("ssid") or "YBU")
        info = core.pick_wifi(target, core.get_wifi())
        ssid = str(info.get("ssid") or "")
        connected = ssid == target
        local_ip = core._local_ip(str(cfg.get("portal_host") or "10.10.252.1"))
        network = {"ssid": ssid, "target": target, "connected": connected, "ip": local_ip if connected else ""}
        portal = {"reachable": False, "online": False, "standby": False, "uid": "", "v4ip": "", "error": ""}
        if connected:
            try:
                st = core.portal_status(cfg)
                portal.update(reachable=True, online=core.is_online(st), uid=_mask_account(st.get("uid")),
                              v4ip=str(st.get("v4ip") or st.get("ss5") or local_ip or ""))
            except Exception as exc:  # noqa: BLE001
                portal["error"] = core._safe_exc(exc)[:180]
        else:
            portal["standby"] = True
        heartbeat = _read_heartbeat()
        task = _query_task()
        daemon_running = bool(heartbeat and heartbeat.get("alive"))
        has_password = str(cfg.get("password_dpapi") or "").startswith("dpapi:")
        username = str(cfg.get("username") or "")
        return {
            "ok": True,
            "app": {"name": "YBU AutoLogin", "version": APP_VERSION, "task_name": TASK_NAME},
            "server_time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "configured": bool(username and has_password),
            "config_exists": exists,
            "config_error": cfg_error,
            "account": {"username": username, "masked": _mask_account(username), "has_password": has_password},
            "settings": {
                "ssid": cfg.get("ssid"),
                "portal_host": cfg.get("portal_host"),
                "poll_seconds": cfg.get("poll_seconds"),
            },
            "network": network,
            "portal": portal,
            "daemon": {
                "installed": task.get("installed", False),
                "task_state": task.get("task_state", "Unknown"),
                "task_running": task.get("task_running", False),
                "task_error": task.get("error", ""),
                "running": daemon_running,
                "heartbeat": heartbeat,
            },
        }


def read_logs(limit: int) -> dict:
    limit = max(20, min(int(limit), 400))
    try:
        text = core.LOG_PATH.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()[-limit:]
    except OSError:
        lines = []
    return {"ok": True, "lines": lines, "relative_path": "logs/ybu_autologin.log"}
