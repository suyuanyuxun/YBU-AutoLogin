# -*- coding: utf-8 -*-
"""版本元数据一致性：命令行、界面、后端与 Windows 资源不得各说各话。"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ybu_app
import ybu_backend
import ybu_desktop


class VersionTests(unittest.TestCase):
    def test_all_python_components_share_version(self):
        self.assertEqual(ybu_app.APP_VERSION, "2.1.0")
        self.assertEqual(ybu_desktop.APP_VERSION, ybu_app.APP_VERSION)
        self.assertEqual(ybu_backend.APP_VERSION, ybu_app.APP_VERSION)

    def test_windows_version_resource_matches(self):
        text = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
        major, minor, patch, build = map(int, re.search(r"filevers=\((\d+), (\d+), (\d+), (\d+)\)", text).groups())
        self.assertEqual(f"{major}.{minor}.{patch}", ybu_app.APP_VERSION)
        self.assertEqual(build, 0)
        self.assertIn(f"ProductVersion', '{major}.{minor}.{patch}.{build}'", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
