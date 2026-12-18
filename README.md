<p align="center">
  <img src="assets/icon.png" width="92" alt="YBU AutoLogin 图标">
</p>

<h1 align="center">YBU AutoLogin</h1>

<p align="center">连上 YBU，剩下的交给它。<br>一个安静、轻量、开源的延边大学校园网自动登录桌面工具。</p>

<p align="center">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-315BFF.svg"></a>
  <img alt="Windows 10 / 11 x64" src="https://img.shields.io/badge/Windows-10%20%7C%2011%20x64-101C36.svg">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-d9f36b.svg">
  <img alt="Runtime dependencies: none" src="https://img.shields.io/badge/runtime-zero%20dependencies-147358.svg">
  <img alt="Version 2.1.0" src="https://img.shields.io/badge/version-2.1.0-68758B.svg">
</p>

<p align="center">
  <img src="docs/screenshots/dashboard.png" width="900" alt="YBU AutoLogin 原生桌面控制台，演示数据">
</p>

> 截图来自内置演示模式，账号、IP、日志均为虚构数据。

## 它替你做什么

每次连上名为 **YBU** 的校园网，它在后台确认门户是否已经登录。已经在线就保持安静；确认未登录才替你提交认证，并再次核对结果。

- **原生 Windows 桌面端**：Tkinter 绘制，一个可以直接双击的 EXE，不起本地网页、不占端口、不开浏览器。
- **后台常驻只有原生内核**：`YBU-Daemon.exe` 用 C 写业务、Zig 编译为无运行库依赖的原生程序，不加载 Python、Tk 或浏览器。关闭窗口后它继续值守，登录 Windows 也会自动拉起；实测空闲时工作集 **约 0.18 MiB**、私有内存 **约 1.20 MiB**，而且始终只有一个后台进程。
- **密码留在本机**：Windows DPAPI 绑定当前用户加密保存，界面和日志不显示密码，程序不连接任何作者服务器。
- **只认你的校园网**：默认只在 SSID 为 `YBU` 时巡检；换成宿舍外的 Wi-Fi 或手机热点就待机，不访问门户、不尝试登录。
- **有分寸的重试**：连续失败会退避；账号或密码错误后冷却一段时间，避免反复撞库式提交。
- **四个页面，一眼看懂**：控制台、账号与设置、运行日志、使用指引，重要操作都有明确结果提示。

## 下载哪个版本

发布页提供两个 Windows x64 构建，功能完全一样，也都内置同一个原生轻量守护。区别主要在界面是怎么打包的：**长期使用推荐轻量目录版，单文件版适合收藏一个 EXE。**

| | 轻量安装版（推荐） | 单文件便携版 |
| --- | --- | --- |
| 下载文件 | `YBU-AutoLogin-Lite-win64.zip` | `YBU-AutoLogin.exe` |
| 使用方式 | 解压后保留整个文件夹，双击里面的 `YBU-AutoLogin.exe` | 把单个 EXE 放到固定位置，双击即可 |
| 打开窗口时 | 直接启动目录里的界面；原生守护另在后台 | PyInstaller 自解压外壳 + 实际界面；原生守护另在后台 |
| 关闭窗口以后 | 只剩一个 `YBU-Daemon.exe` | 外壳与界面退出，只剩释放到 `bin\` 的 `YBU-Daemon.exe` |
| 后台常驻内存* | **约 1.20 MiB 私有内存 / 0.18 MiB 工作集** | 同一个原生守护，占用相同 |
| 适合 | 放固定目录长期挂着，启动最快，作为默认推荐 | 喜欢只下载单个文件、偶尔临时打开界面 |

\* 数值是 2.1.0 原生内核在 Windows 11 x64 上由任务计划实际拉起后的实测近似值（单位按 1024 换算）。在 12 秒内取 24 次样本，空闲工作集稳定在 0.18 MiB，私有内存在 1.19–1.20 MiB；巡检门户时工作集瞬时峰值约 6.4 MiB，结束后压缩堆并释放工作集。打开真实窗口时前台 Python/Tk 界面另有约 58 MiB 工作集、30 MiB 私有内存，关掉窗口即全部归还；**后台数字只算原生守护，不把界面算进去**。不同 Windows 版本和内存压力下数值会有浮动；没有安装 Python 的电脑也能直接运行打包后的原生守护与界面。

轻量目录版解压后类似这样，`_internal` 是桌面界面运行库，**不要只把 EXE 单独拖出来**：

```text
YBU-AutoLogin/
├─ YBU-AutoLogin.exe
├─ YBU-Daemon.exe        ← 独立的原生后台守护
├─ _internal/            ← 必须和 EXE 放在一起
├─ README.md
└─ LICENSE
```

> 目前没有购买代码签名证书，Windows SmartScreen 首次可能提示未知发布者。可以核对发布页的 `SHA256SUMS.txt`，或按下方步骤从源码自行构建。

## 三步开始用

1. **下载并放到固定目录。** 轻量版解压到例如 `%LOCALAPPDATA%\Programs\YBU AutoLogin`，不要放在下载目录或只读目录。也可以直接进入 Release 下载页拿最新资产。
2. **打开 `YBU-AutoLogin.exe`。** 首次显示控制台，点引导按钮到「账号与设置」；想先看效果，可在命令行加 `--demo`，演示模式只用内存里的虚构数据，不联网、不读写真实配置。
3. **填写学号 / 上网账号和密码，点「保存修改并重启守护」。** 保存时自动开启后台守护并注册 Windows 登录自启。之后连上 YBU 就不用再开这个窗口。

<p align="center">
  <img src="docs/screenshots/account.png" width="820" alt="账号与设置页，演示数据">
</p>

单文件版第一次真正开启守护时，会在 EXE 同目录建一个 `bin\` 子目录并把内置原生守护释放进去；这个目录之后只占几十 KiB，**更新或移动时保留它即可**，不放心的新位置首次启动会重新释放。

保存后回到控制台，看右上「自动守护」是否显示**运行中**，以及运行手记里的真实心跳。开关的含义：

| 操作 | 会发生什么 |
| --- | --- |
| 直接点关闭按钮 `×` | 只关闭窗口，后台守护继续；这是日常用法 |
| 「暂停守护」 | 停止后台守护并移除 Windows 登录自启，账号密文仍留在本机 |
| 之后「开启守护」 | 重新注册登录自启并拉起后台；若密钥绑定失效需重新填密码 |
| 手动补登 | 由后端确认已连目标 Wi-Fi 且确实未在线才提交，不盲目重复登录 |

### 页面预览

| 运行日志 | 使用指引 |
| --- | --- |
| <img src="docs/screenshots/logs.png" width="410" alt="运行日志页，演示数据"> | <img src="docs/screenshots/guide.png" width="410" alt="使用指引页，演示数据"> |

## 它是怎么工作的

```text
登录 Windows → 任务计划启动原生守护 YBU-Daemon.exe ──每 poll_seconds 秒──▶ 读取无线网卡
                                                            │
                      当前不是目标 SSID ──▶ 安静待机，不访问门户
                                                            │
                      当前是目标 SSID ──▶ 只读查询门户 chkstatus
                                              │                    │
                                            已在线              未在线
                                              │                    │
                                       保持安静，不重复登录     提交一次认证 → 复核在线
                                                                   │          │
                                                                成功        失败：退避 / 密码错误冷却
```

- 默认目标 SSID `YBU`，门户 `10.10.252.1`，eportal 端口 `801`，巡检间隔 5 秒，可在「账号与设置」调整 SSID、门户主机名或 IP、巡检秒数（3–300）。
- 底层针对延边大学当前 Dr.COM 门户协议适配。学校升级门户后可能需要更新代码，遇到异常以运行日志为准；它不会修改系统网络配置、不绕过计费或认证。
- 自启任务名 `YBU-CampusAutoLogin`，仅登录当前 Windows 用户时运行，不需要管理员权限。
- 原生守护直接调用 Windows 自带的 WLAN API、Winsock 与 DPAPI，由任务计划程序托管；不依赖 Python 或额外 C 运行库，空闲时睡眠等下一次巡检，不忙等占 CPU。
- 更细的模块、协议、状态机和本地存储说明见 [docs/PROTOCOL.md](docs/PROTOCOL.md)。

## 隐私与边界

**留在哪。** 打包后的 EXE 把 `ybu_config.json`、`run_state.json` 和 `logs/` 放在 EXE 所在目录；源码运行放在仓库目录，也可用 `--data-dir DIR` 或 `YBU_DATA_DIR` 改。请把程序放在当前用户可写的固定目录。

**怎么保护。**

- 密码用 `CryptProtectData`（Windows DPAPI）加密，附加应用熵并绑定当前 Windows 用户。复制到另一台电脑或换 Windows 用户后密文解不开，需要重新输入密码。
- 账号名、学号等为了显示和认证需要以明文或运行状态保存在本机；**运行日志和状态文件可能含账号与内网 IP**，分享日志截图前请留意。密码和密文不写入日志，界面不回显已存密码。
- 仓库不附带真实配置或日志。`.gitignore` 排除了本机数据、构建产物与虚拟环境。贡献代码或提 Issue 时请使用 `--demo` 截图并打码。
- 没有遥测、云同步、作者服务器或第三方统计。网络请求只发往配置的校园网门户。

**诚实的技术边界。**

- 学校原门户使用 HTTP，认证字段按门户原本的请求方式提交，传输层不是 HTTPS。只在可信校园网里使用；不要改指到不可信门户，也不要在公共 Wi-Fi 上复用相同密码。
- DPAPI 保护静态文件，不能抵挡已经能以你的身份读文件、调试进程或注入桌面的恶意程序。
- 适配的是 YBU 当前行为；其他学校或其他 Dr.COM 版本仅可作为改写参考，未做兼容保证。
- 仅支持 Windows 10 / 11 x64，依赖系统自带 Tk、DPAPI、任务计划程序与 `netsh` 无线信息；不依赖第三方 Python 包。

## 从源码运行

需要 Windows 10/11 与 Python 3.10 或更新版本（建议 3.12），运行时只用标准库。

```powershell
git clone <你的仓库地址> ybu-net
cd ybu-net

# 只看原生界面：虚构数据、绝不联网、不改配置、不碰任务计划
python ybu_app.py --demo

# 使用真实后端打开桌面端
python ybu_app.py

# 若已构建原生内核，源码桌面端也会自动选它；下面的 --watch 保留为纯 Python 回退入口
python ybu_app.py --watch --data-dir .\scratch-demo

# 查看版本 / 帮助
python ybu_app.py --version
python ybu_app.py --help
```

Windows 下双击 [start.bat](start.bat) 等价于用本机 `py` 或 `python` 启动原生入口，可追加 `--demo`；它会优先用项目 `.venv`，也可用环境变量 `YBU_PYTHON` 指定解释器。也可以直接运行 `python ybu_desktop.py`，统一入口仍是 `ybu_app.py`。

在源码目录直接运行且已构建 `native\build\YBU-Daemon.exe` 时，任务计划会优先启动这个原生守护；否则回退到 `pythonw.exe -X utf8 ybu_autologin.py watch`。打包后的目录版调用同目录的 `YBU-Daemon.exe --watch --data-dir "<数据目录>"`；新版桌面端发现旧任务还指向 Python 或旧的 `YBU-AutoLogin.exe --watch`，会在保存、重启或重新开启守护时自动迁移。原生内核不加载 Tk、不拉起界面，也不会再开一个 Python 进程。

核心模块还能单独作为命令行工具使用；这些命令读写当前数据目录，请不要在公开演示机里填真实密码：

```powershell
python ybu_autologin.py status
python ybu_autologin.py once
python ybu_autologin.py watch
```

## 自己构建发布包

需要 Windows x64 与 Python 3.10+。只有**构建时**需要 PyInstaller、Pillow，以及用 pip 安装的 Zig 编译器（[packaging/requirements-build.txt](packaging/requirements-build.txt) 已固定版本）。普通用户下载 Release 不需要这些；它们也不会进入后台常驻内存。

```powershell
python -m venv .venv-build
.\.venv-build\Scripts\python.exe -m pip install -r packaging\requirements-build.txt

# 先编译 native\build\YBU-Daemon.exe，再生成两个包与 SHA256SUMS.txt
powershell -ExecutionPolicy Bypass -File .\tools\build_windows.ps1 -Python .\.venv-build\Scripts\python.exe -SkipInstall

# 只构建其中一个
powershell -ExecutionPolicy Bypass -File .\tools\build_windows.ps1 -Python .\.venv-build\Scripts\python.exe -SkipInstall -Variant lite
powershell -ExecutionPolicy Bypass -File .\tools\build_windows.ps1 -Python .\.venv-build\Scripts\python.exe -SkipInstall -Variant single
```

产物在 `dist/`：`YBU-AutoLogin-Lite-win64.zip`（目录版，推荐）、`YBU-AutoLogin.exe`（单文件便携）、`SHA256SUMS.txt`。只编译后台内核可单独运行 `tools\build_native.ps1`，它支持 `-ZigPath` 或 `ZIG_EXE` 指定编译器。图标由 [tools/make_icon.py](tools/make_icon.py) 生成，改设计后重新运行即可。本机若把仓库放在受限沙箱或低完整性目录，PyInstaller 单文件外壳可能不能往临时目录解包；把产物复制到普通用户目录运行，或直接使用目录版。

### 自动发布到 GitHub Release

仓库带好了 [.github/workflows/release.yml](.github/workflows/release.yml)。推到 GitHub 后，创建一个形如 `v2.1.0` 的版本标签并推送（或手动触发 workflow）：

```powershell
git init
git add .
git commit -m "release: YBU AutoLogin 2.1.0"
git branch -M main
git remote add origin <你的 GitHub 仓库地址>
git push -u origin main
git tag v2.1.0
git push origin v2.1.0
```

Windows runner 会自动跑测试、构建两个版本并作为 Release 资产上传。首次开源前建议确认 `.gitignore` 生效，仓库里没有 `ybu_config.json`、`run_state.json`、`logs/` 或真实环境截图。维护与贡献约定见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 常见问题

<details>
<summary>保存后提示已保存，但没有等到新心跳？</summary>

凭据通常已经写入本机，但守护重启失败或被系统拦住了。先看「运行日志」，确认 Windows 任务计划允许当前用户注册计划任务；也可用源码 `python ybu_autologin.py once` 区分认证问题还是任务启动问题。不要把含账号的完整日志直接发到公开 Issue。

</details>

<details>
<summary>换了校园网密码、电脑或 Windows 用户怎么办？</summary>

到「账号与设置」输入新账号或新密码再保存；密码留空表示沿用当前用户可解开的旧密文。换用户或换机器后旧密文解不开，需要重新输入密码。

</details>

<details>
<summary>页面显示在线，但浏览器还是打不开网页？</summary>

本工具只完成校园网门户认证。若认证复核在线仍上不了网，检查账号套餐、欠费、出口、DNS 或代理，不要反复点补登。

</details>

<details>
<summary>为什么打开窗口时能看到不止一个进程？</summary>

目录版打开窗口时是 Python/Tk 界面进程加独立的后台 `YBU-Daemon.exe`；单文件版还多一个 PyInstaller 自解压外壳。它们各司其职，关掉窗口后界面进程会退出，常驻的只有一个约 1.20 MiB 私有内存、空闲工作集约 0.18 MiB 的原生守护。界面占用与后台占用不是一回事。

</details>

<details>
<summary>如何彻底卸载或备份？</summary>

先在界面点「暂停守护」移除登录自启，再删除程序文件夹与桌面快捷方式；单文件版还可用界面「暂停守护」后删掉 EXE 同目录自动生成的 `bin\`。配置、日志与释放的原生内核都在程序目录内，不会写进注册表存凭据。只想备份设置可复制 `ybu_config.json`，但换到别的 Windows 用户仍需重输密码。

</details>

## License

[MIT](LICENSE) © YBU AutoLogin contributors。社区开源项目，与延边大学官方无关；请遵守学校网络使用约定。
