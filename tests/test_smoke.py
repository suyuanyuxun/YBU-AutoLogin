# -*- coding: utf-8 -*-
"""离线冒烟测试：不联网、不写配置、不注册计划任务、不读取真实账号。"""
from __future__ import annotations

import os
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ybu_autologin as core
from ybu_backend import ApiError
from ybu_desktop import DemoBackend


class JsonpTests(unittest.TestCase):
    def test_jsonp_utf8_and_trailing_semicolon(self):
        self.assertEqual(core.parse_jsonp(b'dr123({"result":"1","uid":"u"});'), {"result": "1", "uid": "u"})

    def test_plain_json_with_bom_and_nested_string(self):
        raw = b'\xef\xbb\xbf{"result": "ok", "olmac": "aa-bb"}'
        self.assertEqual(core.parse_jsonp(raw)["result"], "ok")
        nested = ("dr(" + json.dumps(json.dumps({"result": "1"})) + ")").encode("utf-8")
        self.assertEqual(core.parse_jsonp(nested)["result"], "1")

    def test_gb18030_chinese_message(self):
        raw = 'dr({"result":"0","msg":"账号或密码错误"})'.encode("gb18030")
        self.assertEqual(core.parse_jsonp(raw)["msg"], "账号或密码错误")

    def test_online_accepts_documented_values(self):
        for value in ("1", 1, "ok", "TRUE"):
            self.assertTrue(core.is_online({"result": value}))
        for value in ("0", "", None, "offline"):
            self.assertFalse(core.is_online({"result": value}))


class WifiTests(unittest.TestCase):
    def test_chinese_netsh_block_uses_adapter_mac_not_bssid(self):
        text = (
            "    名称                   : WLAN\n"
            "    状态                   : 已连接\n"
            "    SSID                   : YBU\n"
            "    BSSID                  : 00-11-22-33-44-55\n"
            "    物理地址               : 7c-fa-80-64-1f-ab\n"
        )
        info = core.pick_wifi("YBU", core.parse_wlan_interfaces(text))
        self.assertEqual(info, {"ssid": "YBU", "mac": "7cfa80641fab"})

    def test_english_netsh_multiple_interfaces(self):
        text = (
            "    Name : Wi-Fi\n"
            "    State : connected\n"
            "    SSID : YBU\n"
            "    BSSID : 00:11:22:33:44:55\n"
            "    Physical address : AA-BB-CC-DD-EE-01\n"
            "\n"
            "    Name : Wi-Fi 2\n"
            "    SSID : Library\n"
            "    Physical address : AA:BB:CC:DD:EE:02\n"
        )
        infos = core.parse_wlan_interfaces(text)
        self.assertEqual([i["ssid"] for i in infos], ["YBU", "Library"])
        self.assertEqual(core.pick_wifi("YBU", infos)["mac"], "aabbccddee01")
        self.assertEqual(core.pick_wifi("missing", [])["ssid"], None)


class CredentialTests(unittest.TestCase):
    def test_error_text_removes_raw_and_url_encoded_password(self):
        password = "demo@ pass#1+"
        exc = RuntimeError(f"bad {password} / demo%40%20pass%231%2B / demo%40+pass%231%2B")
        cleaned = core._safe_exc(exc, password)
        self.assertNotIn(password, cleaned)
        self.assertNotIn("demo%40", cleaned)
        self.assertIn("***", cleaned)

    def test_plaintext_password_field_is_rejected(self):
        with self.assertRaises(core.ConfigError):
            core.load_credentials({"username": "demo", "password": "not-a-secret-used-anywhere"})

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI only")
    def test_dpapi_round_trip_never_exposes_plaintext(self):
        plaintext = "only-a-test-password-7#Q"
        token = core.dpapi_encrypt(plaintext)
        self.assertTrue(token.startswith("dpapi:"))
        self.assertNotIn(plaintext, token)
        self.assertEqual(core.dpapi_decrypt(token), plaintext)
        self.assertEqual(core.load_credentials({"username": "demo", "password_dpapi": token}), ("demo", plaintext))
        with self.assertRaises(core.ConfigError):
            core.dpapi_decrypt("not-a-token")


class DemoBackendTests(unittest.TestCase):
    def test_demo_is_virtual_and_keeps_password_out_of_state(self):
        backend = DemoBackend()
        before = backend.overview()
        self.assertTrue(before["demo"])
        self.assertNotIn("password", backend.__dict__)
        result = backend.save_credentials({"username": "demo-user", "password": "throwaway"})
        self.assertTrue(result["ok"] and result["password_changed"] and result["restarted"])
        self.assertNotIn("password", backend.__dict__)
        self.assertNotIn("throwaway", repr(backend.__dict__))
        self.assertEqual(backend.overview()["account"]["username"], "demo-user")

    def test_pause_start_restart_and_manual_login(self):
        backend = DemoBackend()
        backend.control_daemon("stop")
        self.assertFalse(backend.running)
        self.assertEqual(backend.overview()["daemon"]["heartbeat"]["status"], "stopped")
        backend.control_daemon("start")
        self.assertTrue(backend.running)
        backend.control_daemon("restart")
        self.assertTrue(backend.running)
        self.assertTrue(backend.login_now()["already_online"])
        backend.online = False
        outcome = backend.login_now()
        self.assertEqual(outcome, {"ok": True, "already_online": False, "message": "登录成功，已复核在线"})
        self.assertTrue(backend.online)

    def test_settings_are_validated_before_memory_change(self):
        backend = DemoBackend()
        original = dict(backend.settings)
        for bad in ({"poll_seconds": 2}, {"poll_seconds": "abc"}, {"ssid": ""}, {"portal_host": "http://bad/path"}):
            payload = {"ssid": "YBU", "portal_host": "10.10.252.1", "poll_seconds": 5}
            payload.update(bad)
            with self.assertRaises(ApiError) as caught:
                backend.save_settings(payload)
            self.assertEqual(caught.exception.status, 400)
            self.assertEqual(backend.settings, original)
        result = backend.save_settings({"ssid": "YBU", "portal_host": "10.10.252.1", "poll_seconds": 10})
        self.assertTrue(result["changed"] and result["restarted"])
        self.assertEqual(backend.settings["poll_seconds"], 10)
        self.assertFalse(backend.save_settings(dict(backend.settings))["changed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
