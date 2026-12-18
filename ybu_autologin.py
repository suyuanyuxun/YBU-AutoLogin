#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""延边大学 YBU 校园网自动登录脚本（Windows）。

日常由计划任务在登录 Windows 后自动以 pythonw 常驻，无需手动运行：
    pythonw ybu_autologin.py watch          常驻：连着 YBU 就巡检，未登录自动登录
    python  ybu_autologin.py once           手动检查一次，未登录则尝试登录一次
    python  ybu_autologin.py status         查看当前 SSID、IP、门户登录状态
    python  ybu_autologin.py set-password [--username 账号] [--stdin]
                                             把密码用 Windows DPAPI 加密后写进配置

只对配置里的目标 SSID（默认 YBU）生效，其他网络下待机、不发起登录。
日志：logs/ybu_autologin.log（自动轮转，不记录密码）。
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import getpass
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from ctypes import wintypes

def _default_base_dir() -> Path:
    """Portable EXE keeps its data beside itself; source runs stay in the repo.

    YBU_DATA_DIR is an explicit override for tests and advanced portable setups.
    """
    override = os.environ.get("YBU_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def use_data_dir(path) -> Path:
    """Select where config, logs and the heartbeat live (call before logging)."""
    global BASE_DIR, CONFIG_PATH, LOG_DIR, LOG_PATH, STATE_PATH
    BASE_DIR = Path(path).expanduser().resolve()
    CONFIG_PATH = BASE_DIR / "ybu_config.json"
    LOG_DIR = BASE_DIR / "logs"
    LOG_PATH = LOG_DIR / "ybu_autologin.log"
    STATE_PATH = BASE_DIR / "run_state.json"
    return BASE_DIR


BASE_DIR = _default_base_dir()
CONFIG_PATH = BASE_DIR / "ybu_config.json"
LOG_DIR = BASE_DIR / "logs"
LOG_PATH = LOG_DIR / "ybu_autologin.log"
STATE_PATH = BASE_DIR / "run_state.json"

DEFAULTS = {
    "ssid": "YBU",
    "portal_host": "10.10.252.1",
    "eportal_port": 801,
    "login_method": "1",
    "js_version": "3.1",
    "poll_seconds": 5,
    "http_timeout_seconds": 6,
    "offline_retry_backoff_seconds": [3, 10, 30, 60, 120],
    "bad_password_retry_seconds": 600,
}

RET_CODE_HINTS = {
    0: "登录成功",
    1: "账号或密码不对",
    2: "IP 已经在线",
    3: "系统忙",
    4: "未知错误",
    5: "REQ_CHALLENGE 失败",
    6: "超时",
    7: "认证失败",
    8: "认证超时",
    9: "下线失败",
    10: "下线超时",
    11: "其他错误",
}

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
CREATION_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
log = logging.getLogger("ybu")


class ConfigError(Exception):
    pass


# --------------------------------------------------------------------------- #
# 日志与配置
# --------------------------------------------------------------------------- #
def setup_logging(console: bool = True) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.INFO)
    log.propagate = False
    if not log.handlers:
        fmt_file = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
        fh = RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt_file)
        log.addHandler(fh)
    if console and sys.stderr is not None and not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler) for h in log.handlers):
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(sh)


def _write_run_state(state: dict) -> None:
    """给本地控制台页面写心跳；失败不能影响自动登录本身。"""
    try:
        tmp = STATE_PATH.with_name(f"{STATE_PATH.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, STATE_PATH)
    except Exception:  # noqa: BLE001
        pass


def write_config(cfg: dict) -> None:
    tmp = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)


def read_config(create_if_missing: bool = False) -> dict:
    cfg = {}
    if CONFIG_PATH.exists():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        except Exception as exc:  # noqa: BLE001
            raise ConfigError(f"配置文件解析失败：{exc}") from exc
        if not isinstance(cfg, dict):
            raise ConfigError("配置文件格式不对（应为 JSON 对象）")
    elif not create_if_missing:
        raise ConfigError(f"找不到配置文件 {CONFIG_PATH}，请先运行 set-password 命令")
    merged = dict(DEFAULTS)
    merged.update(cfg)
    if create_if_missing and not CONFIG_PATH.exists():
        write_config(merged)
    return merged


# --------------------------------------------------------------------------- #
# Windows DPAPI：用当前 Windows 用户的密钥加密密码，换机器/换用户解不开
# --------------------------------------------------------------------------- #
def _dpapi(data: bytes, encrypt: bool) -> bytes:
    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    def make_blob(raw: bytes):
        buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        return DATA_BLOB(len(raw), buf), buf

    in_blob, _in_buf = make_blob(data)
    ent_blob, _ent_buf = make_blob(b"YBU-AutoLogin-v1")
    out_blob = DATA_BLOB()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    fn.argtypes = [
        ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.POINTER(DATA_BLOB),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB),
    ]
    fn.restype = wintypes.BOOL
    ok = fn(ctypes.byref(in_blob), None, ctypes.byref(ent_blob), None, None, 0x1, ctypes.byref(out_blob))
    if not ok:
        raise OSError(f"DPAPI 调用失败：{ctypes.WinError(ctypes.get_last_error())}")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))


def dpapi_encrypt(plaintext: str) -> str:
    token = _dpapi(plaintext.encode("utf-8"), True)
    return "dpapi:" + base64.b64encode(token).decode("ascii")


def dpapi_decrypt(blob: str) -> str:
    if not isinstance(blob, str) or not blob.startswith("dpapi:"):
        raise ConfigError("配置里的密码不是 DPAPI 密文，请重新运行 set-password")
    try:
        raw = base64.b64decode(blob[len("dpapi:"):].encode("ascii"), validate=True)
        return _dpapi(raw, False).decode("utf-8")
    except ConfigError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ConfigError(
            "密码解密失败：这台电脑或这个 Windows 用户与保存凭据时不一致。请在本机重新运行 set-password"
        ) from exc


def load_credentials(cfg: dict) -> tuple[str, str]:
    username = str(cfg.get("username") or "").strip()
    if not username:
        raise ConfigError("配置里没有账号，请运行 set-password --username 账号")
    if "password" in cfg:
        raise ConfigError("配置里出现了明文 password 字段，请删除并只用 set-password 保存密文")
    password = dpapi_decrypt(cfg.get("password_dpapi", ""))
    if not password:
        raise ConfigError("配置里的密码为空，请重新运行 set-password")
    return username, password


# --------------------------------------------------------------------------- #
# Wi-Fi 状态
# --------------------------------------------------------------------------- #
def _decode_console(raw: bytes) -> str:
    for enc in ("oem", "gb18030", "utf-8"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _norm_mac(mac: str) -> str:
    return re.sub(r"[^0-9a-fA-F]", "", mac or "").lower()


def parse_wlan_interfaces(text: str) -> list[dict]:
    """从 netsh wlan show interfaces 的输出里解析每个无线网卡的 SSID 与 MAC。"""
    mac_line = re.compile(
        r"^\s*(?:Physical address|物理地址|實體位址|MAC address|MAC 地址)\s*:\s*"
        r"([0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5})\s*$",
        re.M | re.I,
    )
    out: list[dict] = []
    for block in re.split(r"\n\s*\n", text):
        m = re.search(r"^\s*SSID\s*:\s*(.*?)\s*$", block, re.M)
        if not m:
            continue
        # 只认本机 Physical address / 物理地址；AP BSSID 是路由器的 MAC，不能拿来当 wlan_user_mac
        mm = mac_line.search(block)
        out.append({"ssid": m.group(1).strip(), "mac": _norm_mac(mm.group(1)) if mm else ""})
    if not out:
        m = re.search(r"^\s*SSID\s*:\s*(.*?)\s*$", text, re.M)
        if m:
            mm = mac_line.search(text)
            out.append({"ssid": m.group(1).strip(), "mac": _norm_mac(mm.group(1)) if mm else ""})
    return out


def get_wifi() -> list[dict]:
    try:
        r = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True, timeout=10, creationflags=CREATION_NO_WINDOW,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("读取 Wi-Fi 状态失败：%s", exc)
        return []
    return parse_wlan_interfaces(_decode_console(r.stdout or b""))


def pick_wifi(target: str, infos: list[dict]) -> dict:
    for info in infos:
        if info.get("ssid") == target:
            return info
    if infos:
        return infos[0]
    return {"ssid": None, "mac": ""}


def _fallback_mac() -> str:
    node = uuid.getnode()
    if (node >> 40) & 0x01:  # 组播位为 1 说明是随机数，不是真实网卡 MAC
        return ""
    return ":".join(f"{(node >> (8 * i)) & 0xFF:02x}" for i in range(5, -1, -1))


def _local_ip(host: str) -> str:
    """取本机访问门户时使用的 IPv4（UDP connect 不发包）。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1.0)
            s.connect((host, 80))
            return s.getsockname()[0]
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# 门户 HTTP 接口（Dr.COM eportal）
# --------------------------------------------------------------------------- #
def now_ms() -> int:
    return int(time.time() * 1000)


def http_get(url: str, cfg: dict) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": f"http://{cfg['portal_host']}/",
            "Connection": "close",
        },
    )
    with _OPENER.open(req, timeout=float(cfg.get("http_timeout_seconds", 6))) as resp:
        return resp.read(262144)


def parse_jsonp(raw: bytes) -> dict:
    text = None
    for enc in ("utf-8", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    text = text.strip().lstrip("\ufeff")
    if text.startswith("{"):
        payload = text
    else:
        m = re.match(r"^[\w$.]+\(\s*(.*?)\s*\)\s*;?\s*$", text, re.S)
        payload = m.group(1) if m else text
    obj = json.loads(payload)
    if isinstance(obj, str):
        obj = json.loads(obj)
    if not isinstance(obj, dict):
        raise ValueError("门户返回的不是 JSON 对象")
    return obj


def _to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def is_online(status: dict) -> bool:
    return str(status.get("result", "")).strip().lower() in ("1", "ok", "true")


def portal_status(cfg: dict) -> dict:
    url = f"http://{cfg['portal_host']}/drcom/chkstatus?callback=dr{now_ms()}"
    return parse_jsonp(http_get(url, cfg))


def portal_login(cfg: dict, username: str, password: str, ip: str, mac: str) -> dict:
    params = [
        ("c", "Portal"),
        ("a", "login"),
        ("callback", f"dr{now_ms()}"),
        ("login_method", str(cfg.get("login_method", "1"))),
        ("user_account", username),
        ("user_password", password),
        ("wlan_user_ip", ip),
        ("wlan_user_ipv6", ""),
        ("wlan_user_mac", mac),
        ("wlan_ac_ip", ""),
        ("wlan_ac_name", ""),
        ("jsVersion", str(cfg.get("js_version", "3.1"))),
    ]
    url = f"http://{cfg['portal_host']}:{cfg['eportal_port']}/eportal/?" + urllib.parse.urlencode(params)
    return parse_jsonp(http_get(url, cfg))


def _safe_exc(exc: BaseException, password: str = "") -> str:
    s = f"{type(exc).__name__}: {exc}"
    if password:
        for variant in {password, urllib.parse.quote(password, safe=""), urllib.parse.quote_plus(password)}:
            if variant:
                s = s.replace(variant, "***")
    return s


def describe_failure(res: dict) -> str:
    stage = res.get("stage")
    if stage in ("network", "portal"):
        return res.get("msg") or "网络异常"
    ret = res.get("ret_code")
    hint = RET_CODE_HINTS.get(ret, "未知返回码")
    msg = res.get("msg") or "空"
    return f"门户返回 ret_code={ret}（{hint}）、result={res.get('result')!r}、msg={msg}；状态复核仍未在线"


def _mac_from_status(status: dict | None) -> str:
    if not isinstance(status, dict):
        return ""
    for key in ("olmac", "mac"):
        m = _norm_mac(str(status.get(key) or ""))
        if len(m) == 12 and m != "0" * 12:
            return m
    return ""


def perform_login(cfg: dict, username: str, password: str, info: dict, status: dict | None = None) -> dict:
    """发起一次登录，再用 chkstatus 复核。返回 {ok, stage, ret_code, msg, result, uid}。"""
    ip = _local_ip(cfg["portal_host"])
    if not ip or ip.startswith("169.254.") or ip.startswith("127.") or ip == "0.0.0.0":
        return {"ok": False, "stage": "network", "ret_code": None, "msg": f"还没拿到有效 IPv4（{ip or '无'}），等网络就绪"}
    mac = _mac_from_status(status) or info.get("mac") or _fallback_mac()
    try:
        resp = portal_login(cfg, username, password, ip, mac)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "stage": "portal", "ret_code": None, "msg": f"登录请求异常：{_safe_exc(exc, password)}"}
    ret = _to_int(resp.get("ret_code"))
    result = resp.get("result")
    msg = str(resp.get("msg") or "").strip()
    log.info("门户登录返回：ret_code=%s（%s），result=%r，ip=%s，mac=%s", ret, RET_CODE_HINTS.get(ret, "未知返回码"), result, ip, mac)
    if ret == 1:
        return {"ok": False, "stage": "verify", "ret_code": ret, "msg": msg, "result": result}
    last = None
    for attempt in range(3):
        time.sleep(0.8 if attempt == 0 else 1.0)
        try:
            last = portal_status(cfg)
        except Exception as exc:  # noqa: BLE001
            log.info("登录后复核状态查询异常：%s", _safe_exc(exc))
            continue
        if is_online(last):
            return {"ok": True, "stage": "done", "ret_code": ret, "msg": msg, "result": result, "uid": last.get("uid")}
    return {"ok": False, "stage": "verify", "ret_code": ret, "msg": msg, "result": result}


# --------------------------------------------------------------------------- #
# 命令
# --------------------------------------------------------------------------- #
def cmd_set_password(args) -> int:
    cfg = read_config(create_if_missing=True)
    if args.stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("输入校园网密码（不回显）：")
    if not password:
        log.error("密码为空，未修改配置")
        return 2
    username = (args.username or cfg.get("username") or "").strip()
    if not username:
        username = input("输入校园网账号：").strip()
    if not username:
        log.error("账号为空，未修改配置")
        return 2
    cfg["username"] = username
    cfg["password_dpapi"] = dpapi_encrypt(password)
    cfg.pop("password", None)
    write_config(cfg)
    log.info("凭据已保存：账号=%s，密码用 Windows DPAPI（当前用户）加密，配置文件=%s", username, CONFIG_PATH)
    return 0


def cmd_status(cfg: dict) -> int:
    target = cfg["ssid"]
    info = pick_wifi(target, get_wifi())
    ssid = info.get("ssid")
    ip = _local_ip(cfg["portal_host"])
    if ssid != target:
        log.info("当前未连接 %s（当前 SSID：%s），自动登录处于待机状态", target, ssid or "未连接")
        return 1
    log.info("当前 SSID：%s，本机 IP：%s，MAC：%s", ssid, ip or "未知", info.get("mac") or "未知")
    try:
        st = portal_status(cfg)
    except Exception as exc:  # noqa: BLE001
        log.info("门户状态查询失败：%s", _safe_exc(exc))
        return 2
    if is_online(st):
        log.info("门户状态：已在线（uid=%s，v4ip=%s，登录时间=%s）", st.get("uid") or "?", st.get("v4ip") or st.get("ss5") or "?", st.get("stime") or "?")
        return 0
    log.info("门户状态：未登录（chkstatus result=%r）", st.get("result"))
    return 1


def cmd_once(cfg: dict) -> int:
    target = cfg["ssid"]
    info = pick_wifi(target, get_wifi())
    ssid = info.get("ssid")
    if ssid != target:
        log.info("当前未连接 %s（当前 SSID：%s），不执行登录", target, ssid or "未连接")
        return 1
    try:
        st = portal_status(cfg)
    except Exception as exc:  # noqa: BLE001
        log.warning("门户状态查询失败：%s", _safe_exc(exc))
        return 2
    if is_online(st):
        log.info("连接 %s 中：当前已在线（uid=%s），无需登录", ssid, st.get("uid") or "?")
        return 0
    log.info("连接 %s 中：当前未登录，开始自动登录", ssid)
    username, password = load_credentials(cfg)
    res = perform_login(cfg, username, password, info, st)
    if res["ok"]:
        log.info("自动登录成功，复核状态：在线（uid=%s）", res.get("uid") or username)
        return 0
    log.warning("自动登录未成功：%s", describe_failure(res))
    return 1


def acquire_single_instance(name: str = "Local\\YBU_AutoLogin_Watcher_v1"):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return None
    return handle


def cmd_watch(cfg: dict) -> int:
    username, password = load_credentials(cfg)
    mutex = acquire_single_instance()
    if mutex is None:
        log.info("已经有一个 YBU 自动登录守护在运行，本实例退出")
        return 0
    target = cfg["ssid"]
    poll = max(1.0, float(cfg.get("poll_seconds", 5)))
    backoff = [max(1.0, float(x)) for x in cfg.get("offline_retry_backoff_seconds") or [3, 10, 30, 60, 120]]
    bad_pw_delay = max(30.0, float(cfg.get("bad_password_retry_seconds", 600)))
    log.info("自动登录守护启动：目标 SSID=%s，账号=%s，轮询=%gs", target, username, poll)
    heartbeat = {
        "pid": os.getpid(),
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "target_ssid": target,
        "ssid": "",
        "connected": False,
        "portal": "unknown",
        "status": "starting",
        "last_action": "starting",
        "last_error": "",
        "uid": "",
        "ip": "",
        "fail_streak": 0,
        "next_retry_at": "",
        "last_login_at": "",
    }

    def beat(**updates) -> None:
        heartbeat.update(updates)
        heartbeat["updated_at"] = round(time.time(), 3)
        heartbeat["updated_at_text"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _write_run_state(heartbeat)

    beat()
    on_target = False
    online = None
    fail_streak = 0
    next_try = 0.0
    last_outside = "<init>"
    while True:
        try:
            info = pick_wifi(target, get_wifi())
            cur = info.get("ssid")
            if cur != target:
                if on_target or last_outside != cur:
                    log.info("当前未连接 %s（当前 SSID：%s），待机中，连上后自动检测", target, cur or "未连接")
                last_outside = cur
                on_target = False
                online = None
                fail_streak = 0
                next_try = 0.0
                beat(status="standby", connected=False, ssid=cur or "", portal="unknown", uid="", ip="",
                     last_action="idle", last_error="", fail_streak=0, next_retry_at="")
                time.sleep(poll)
                continue
            if not on_target:
                log.info("已连接 %s，开始检查登录状态", target)
                on_target = True
                online = None
                fail_streak = 0
                next_try = 0.0
                beat(status="checking", connected=True, ssid=cur, portal="checking", uid="", last_error="",
                     last_action="checking", fail_streak=0, next_retry_at="")
            try:
                st = portal_status(cfg)
            except Exception as exc:  # noqa: BLE001
                log.warning("门户状态查询异常：%s；稍后重试", _safe_exc(exc))
                beat(status="checking", connected=True, ssid=cur, portal="error", last_error=_safe_exc(exc),
                     last_action="retrying")
                time.sleep(min(poll, 3.0))
                continue
            if is_online(st):
                if online is not True:
                    log.info("登录状态：在线（uid=%s，v4ip=%s），无需登录", st.get("uid") or "?", st.get("v4ip") or st.get("ss5") or "?")
                online = True
                fail_streak = 0
                next_try = 0.0
                beat(status="online", connected=True, ssid=cur, portal="online", uid=str(st.get("uid") or ""),
                     ip=str(st.get("v4ip") or st.get("ss5") or ""), last_action="none", last_error="",
                     fail_streak=0, next_retry_at="")
                time.sleep(poll)
                continue
            if online is not False:
                log.info("登录状态：未登录（chkstatus result=%r）", st.get("result"))
            online = False
            if time.monotonic() < next_try:
                beat(status="offline", connected=True, ssid=cur, portal="offline", uid="", fail_streak=fail_streak,
                     last_action="waiting", ip=str(st.get("v4ip") or st.get("ss5") or _local_ip(cfg["portal_host"]) or ""))
                time.sleep(poll)
                continue
            log.info("尝试自动登录 %s ...", username)
            beat(status="offline", connected=True, ssid=cur, portal="offline", uid="", fail_streak=fail_streak,
                 last_action="logging_in", next_retry_at="",
                 ip=str(st.get("v4ip") or st.get("ss5") or _local_ip(cfg["portal_host"]) or ""))
            res = perform_login(cfg, username, password, info, st)
            if res["ok"]:
                log.info("自动登录成功，复核状态：在线（uid=%s）", res.get("uid") or username)
                online = True
                fail_streak = 0
                next_try = 0.0
                beat(status="online", connected=True, ssid=cur, portal="online", uid=str(res.get("uid") or username),
                     ip=_local_ip(cfg["portal_host"]) or "", last_action="login_success", last_error="",
                     fail_streak=0, next_retry_at="", last_login_at=time.strftime("%Y-%m-%d %H:%M:%S"))
            else:
                fail_streak += 1
                delay = bad_pw_delay if res.get("ret_code") == 1 else backoff[min(fail_streak - 1, len(backoff) - 1)]
                next_try = time.monotonic() + delay
                log.warning("自动登录未成功（连续第 %d 次）：%s；%g 秒后再试", fail_streak, describe_failure(res), delay)
                retry_at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + delay))
                beat(status="offline", connected=True, ssid=cur, portal="offline", uid="", fail_streak=fail_streak,
                     last_action="login_failed", last_error=describe_failure(res), next_retry_at=retry_at)
            time.sleep(poll)
        except KeyboardInterrupt:
            log.info("收到中断，自动登录守护退出")
            beat(status="stopped", last_action="stopped", portal="unknown")
            return 0
        except Exception as exc:  # noqa: BLE001
            log.exception("守护循环出现未预期的异常，2 秒后继续：%s", _safe_exc(exc, password))
            beat(status="error", last_action="error", last_error=_safe_exc(exc, password))
            time.sleep(2.0)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="延边大学 YBU 校园网自动登录")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("watch", help="常驻巡检（默认）")
    sub.add_parser("once", help="检查一次，未登录则登录一次")
    sub.add_parser("status", help="查看当前状态")
    sp = sub.add_parser("set-password", help="保存/更新账号密码（DPAPI 加密）")
    sp.add_argument("--username", default=None, help="校园网账号")
    sp.add_argument("--stdin", action="store_true", help="从标准输入读取密码（供脚本调用）")
    args = parser.parse_args(argv)
    cmd = args.command or "watch"
    setup_logging(console=sys.stderr is not None)
    try:
        if cmd == "set-password":
            return cmd_set_password(args)
        cfg = read_config()
        if cmd == "status":
            return cmd_status(cfg)
        if cmd == "once":
            return cmd_once(cfg)
        return cmd_watch(cfg)
    except ConfigError as exc:
        log.error("%s", exc)
        return 2
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
