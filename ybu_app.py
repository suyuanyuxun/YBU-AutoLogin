#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""YBU AutoLogin 的统一入口：后台守护走轻量路径，不加载 Tk；只有打开窗口才加载界面。"""
from __future__ import annotations

import argparse
import sys

import ybu_autologin as core

APP_NAME = "YBU AutoLogin"
APP_VERSION = "2.1.0"


def main(argv=None):
    parser = argparse.ArgumentParser(description="YBU AutoLogin · 延边大学校园网自动登录")
    parser.add_argument("--watch", action="store_true", help="作为后台守护运行（由登录计划任务调用）")
    parser.add_argument("--demo", action="store_true", help="只用内存里的虚构数据预览桌面界面")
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
        # 关键：后台常驻全程不 import tkinter，不加载字体、画布或任何窗口对象。
        return core.main(["watch"])
    from ybu_desktop import main as gui_main
    return gui_main(["--demo"] if args.demo else [])


if __name__ == "__main__":
    sys.exit(main())
