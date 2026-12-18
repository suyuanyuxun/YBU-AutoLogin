# -*- coding: utf-8 -*-
"""离线测试原生守护选择、释放、心跳存活和计划任务匹配，不启动真实守护。"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ybu_autologin as core
import ybu_backend as backend


class NativeGuardTests(unittest.TestCase):
    def test_source_mode_prefers_built_native_kernel(self):
        expected = Path(__file__).resolve().parents[1] / "native" / "build" / "YBU-Daemon.exe"
        with mock.patch.object(backend.sys, "frozen", False, create=True):
            self.assertEqual(backend._native_guard_path(), expected if expected.is_file() else None)
        with mock.patch.object(backend, "_native_guard_path", return_value=Path(r"C:\App\YBU-Daemon.exe")):
            executable, arguments = backend._guard_launch_spec()
        self.assertEqual(executable, r"C:\App\YBU-Daemon.exe")
        self.assertEqual(arguments, f'--watch --data-dir "{core.BASE_DIR}"')

    def test_onedir_uses_sibling_native_kernel(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "YBU-AutoLogin.exe"
            guard = Path(tmp) / "YBU-Daemon.exe"
            exe.write_bytes(b"MZ")
            guard.write_bytes(b"native")
            with mock.patch.object(backend.sys, "frozen", True, create=True), mock.patch.object(backend.sys, "executable", str(exe)):
                self.assertEqual(backend._native_guard_path(), guard.resolve())
                self.assertEqual(backend._guard_launch_spec()[0], str(guard.resolve()))

    def test_onefile_releases_bundled_kernel_into_data_dir_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "portable"
            exe = base / "YBU-AutoLogin.exe"
            mei = Path(tmp) / "mei"
            extracted = mei / "assets" / "YBU-Daemon.exe"
            extracted.parent.mkdir(parents=True)
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"MZ")
            extracted.write_bytes(b"MZ-native-v1")
            with mock.patch.object(backend.sys, "frozen", True, create=True), \
                    mock.patch.object(backend.sys, "executable", str(exe)), \
                    mock.patch.object(backend.sys, "_MEIPASS", str(mei), create=True), \
                    mock.patch.object(core, "BASE_DIR", base):
                dest = backend._native_guard_path()
                self.assertEqual(dest, base / "bin" / "YBU-Daemon.exe")
                self.assertEqual(dest.read_bytes(), b"MZ-native-v1")
                extracted.unlink()
                self.assertEqual(backend._native_guard_path(), dest)
                self.assertEqual(dest.read_bytes(), b"MZ-native-v1")

    def test_task_matching_distinguishes_native_from_legacy_python(self):
        spec = (r"C:\Program Files\YBU\YBU-Daemon.exe", r'--watch --data-dir "C:\Users\Alice\AppData\Local\Programs\YBU"')
        with mock.patch.object(backend, "_guard_launch_spec", return_value=spec):
            self.assertTrue(backend._task_matches_expected({
                "execute": r"c:\program files\ybu\ybu-daemon.exe",
                "arguments": r'  --watch   --data-dir "C:\USERS\ALICE\AppData\Local\Programs\YBU" ',
            }))
            self.assertFalse(backend._task_matches_expected({
                "execute": r"C:\Program Files\YBU\pythonw.exe",
                "arguments": r'X utf8 ybu_autologin.py watch',
            }))
            self.assertFalse(backend._task_matches_expected({"execute": "", "arguments": ""}))

    def test_heartbeat_is_not_alive_when_process_has_exited(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "run_state.json"
            state.write_text(json.dumps({"pid": 4321, "status": "online", "updated_at": time.time(),
                                         "poll_seconds": 5, "last_error": ""}), encoding="utf-8")
            with mock.patch.object(core, "STATE_PATH", state):
                with mock.patch.object(backend, "_pid_alive", return_value=True):
                    self.assertTrue(backend._read_heartbeat()["alive"])
                with mock.patch.object(backend, "_pid_alive", return_value=False):
                    self.assertFalse(backend._read_heartbeat()["alive"])
        self.assertFalse(backend._pid_alive(0))
        self.assertFalse(backend._pid_alive("not-a-pid"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
