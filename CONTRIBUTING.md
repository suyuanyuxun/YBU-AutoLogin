# 参与 YBU AutoLogin

谢谢愿意一起把它做好。这个项目很小，目标很清楚：**在 Windows 上安静、可靠、轻量地完成 YBU 校园网的门户登录**。欢迎修 Bug、改进原生界面、补测试、完善适配文档。

## 先了解结构

| 路径 | 职责 |
| --- | --- |
| `native/ybu_daemon.c` | 默认后台守护的 C 源码，Zig 编译为无额外运行库依赖的 Windows EXE；性能与内存改动优先放这里，并补离线可验证的协议用例 |
| `ybu_app.py` | 唯一推荐入口。`--watch` 只进轻量后端，不导入 Tk；其余进原生桌面端 |
| `ybu_autologin.py` | 配置、DPAPI、Wi-Fi 探测、Dr.COM 门户 HTTP、`once/watch` 状态机、单实例、日志 |
| `ybu_backend.py` | 桌面端与守护之间的桥：选择/释放原生内核、迁移任务计划、心跳与 PID 存活检查、保存设置/凭据、暂停/重启/手动补登；演示模式不会调用它 |
| `ybu_desktop.py` | 原生 Tk 窗口、四个页面、内存 `DemoBackend`。无 Web 服务、无本地端口 |
| `assets/` | 程序图标；`tools/make_icon.py` 可重建 PNG/ICO |
| `packaging/`、`tools/build_native.ps1`、`tools/build_windows.ps1` | Zig 原生内核编译、PyInstaller 桌面端构建、Release 压缩包与校验和 |
| `docs/PROTOCOL.md` | 门户协议、状态机、数据保护、自启和排障原理 |
| `tests/` | 不联网、不碰真实账号的离线回归测试 |

最终用户的运行时保持零第三方依赖：后台是原生 EXE，界面由 PyInstaller 打包。跟 Windows 系统 API 交互的地方继续用 Win32 / `ctypes` / 标准库，别为了小功能拖进浏览器内核或大框架。构建时需要 `requirements-build.txt` 里的 PyInstaller、Pillow、Zig。

## 本地开发

Windows 10/11，Python 3.10+（推荐 3.12）。源码运行不需要 `pip install`，但要有 Tcl/Tk（python.org 标准安装自带）。

```powershell
# 安全预览原生界面：虚构账号、只改内存、不联网、不写配置或任务计划
python ybu_app.py --demo

# 离线测试
python -m unittest discover -s tests -v
```

`DemoBackend` 故意没有真实凭据、任务计划、文件和网络能力。改界面优先在演示模式看实际效果。要测真实后端请用临时目录 `--data-dir` 并自行承担对真实网络/计划任务的副作用，别在公开演示或 CI 里读写真实配置。

## 改代码时请守住

- **隐私不进库。** 不提交 `ybu_config.json`、`run_state.json`、`logs/`、真实门户抓包账号、密码、内网 IP、登录 cookie 或真实环境截图。提交 Issue 的日志先脱敏，截图用 `--demo`。
- **密码不落明文。** 密码用 DPAPI 密文保存；日志、异常、调试输出、界面回显都不能带密码或密文。写新日志前想一遍它会不会泄露。
- **认证幂等。** 在线就不重复登录；手动补登仍由后端确认状态，不靠前端猜。失败先复核 `chkstatus`，不要用返回码单独宣称成功。
- **轻量路径不加载 Python/Tk。** 默认常驻是 `YBU-Daemon.exe`，不得为了新功能把 Python 解释器或 GUI 框架重新拖进后台；Python `--watch` 只作协议参考与回退。真正常驻的是原生守护，新增功能先想私有提交、工作集与系统调用成本；别引入忙等或轮询风暴，也别拿打开 GUI 的占用冒充后台常驻。
- **原生优先。** 继续优化 Tk 窗口与轻量 EXE，不重新引入本地网页前端作为主入口。
- **图标用矢量/圆弧采样绘制。** Tk 那个圆角实现踩过坑：给少量角点开 `smooth=True` 会把卡片吹出边界，`_rr_points` 的采样逻辑不是多余代码。
- **改配置写盘保持原子性**，保留临时文件 + `os.replace`；不要绕过校验把用户输入直接拼 PowerShell 或 URL。
- **窗口、字体、布局在 1180×780 设计尺寸下检查**，修改文案后注意卡片内换行与截断。界面文案用简体中文、直白、不夸张。

## 提交前

1. 至少跑过 `python -m unittest discover -s tests -v` 与 `python ybu_app.py --demo`。
2. 改了冻结相关逻辑，在普通用户目录实跑构建产物，别只跑源码。工作区可能是低完整性，单文件 PyInstaller 的外壳在那种目录解包会报错，复制到 `%TEMP%` 或普通安装目录再验。
3. 改了后台逻辑，分清楚原生守护的 Working Set / 私有内存和前台窗口开销，别把 GUI 或单文件外壳的占用说成后台占用。改了 `native/ybu_daemon.c` 后从源码重建 `tools\build_native.ps1`，再重打包并实测版本资源、图标、任务迁移与内存。
4. 改图标后运行 `python tools/make_icon.py`，确认重新构建后的 EXE 与窗口标题栏图标一致。
5. PR 写清楚动机、改了什么、怎么验证的和实际结果；UI 改动用虚构数据的截图。

## 构建与发布

构建步骤、两种打包选择的说明与后台占用实测见 [README](README.md)。构建依赖固定在 `packaging/requirements-build.txt`；`build_windows.ps1` 会先调用 `build_native.ps1` 编译后台，再把 `YBU-Daemon.exe` 分别打进两个下载包。

发布 workflow `.github/workflows/release.yml` 在 Windows runner 上测试并构建 `dist/YBU-AutoLogin-Lite-win64.zip`、`dist/YBU-AutoLogin.exe` 和 `dist/SHA256SUMS.txt`。推 `v*` 标签才会发布 Release；普通分支改动只跑构建与测试，不上传 Release。

维护者发布前核对版本号（`ybu_app.py`、`packaging/version_info.txt`）、CHANGELOG/Release Notes、SHA256 和干净工作树。`dist/`、`build/`、虚拟环境不入库。

## 报告问题

带上系统版本、应用版本、是轻量版还是单文件版、复现步骤、预期与实际；日志只贴脱敏后的相关几行。学校门户改版请附门户公开页面返回特征，不要附自己的账号、密码或带 session 的完整请求。
