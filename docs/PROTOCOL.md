# 工作方式与安全边界

这份文档写给想读懂、改代码或适配其他 Dr.COM 门户的人。后台实际运行的是 `native/ybu_daemon.c` 编译出的原生内核；Python 核心保留为协议参考、离线工具和源码回退。

## 1. 分层

| 模块 | 职责 |
| --- | --- |
| `native/ybu_daemon.c` | 默认后台守护。C 业务源码用 Zig `cc` 以 freestanding 方式编译，直接连 Winsock、WLAN API、DPAPI；包含配置读取、状态机、心跳与日志，不加载 Python/Tk |
| `ybu_app.py` | 唯一入口。`--watch` 直接调用轻量核心，不导入 Tk；`--demo` 进桌面演示；`--data-dir` 统一选择数据目录 |
| `ybu_autologin.py` | 配置与 DPAPI、Wi-Fi 探测、门户 HTTP、`once`/`watch` 状态机、单实例、日志、计划任务启动 |
| `ybu_backend.py` | 原生桌面调用的业务桥：任务计划查询/注册/停止、心跳读取、凭据/设置保存、暂停/开启/重启、手动补登、日志读取 |
| `ybu_desktop.py` | Tkinter 原生界面（四个页面）、后台线程队列、`DemoBackend` 虚构演示、UI 状态渲染 |
| `packaging/`、`tools/` | 原生内核编译、品牌图标与 PyInstaller 桌面端构建，皆不进入后台运行时依赖 |

没有 HTTP 服务、本地监听端口、浏览器自动化或第三方统计。打开窗口时由桌面进程后台线程查询真实后端；后台守护是独立原生进程，不加载 Python 解释器、Tk 字体、画布或窗口。窗口关闭不停止守护。

## 2. 巡检状态机

```text
watch 启动
  → 单实例互斥，写心跳 status=starting
  → 每轮读取无线网卡与 SSID
      ├─ 不是目标 SSID → 待机（standby），不访问门户、不登录
      └─ 是目标 SSID → portal_status() 查 chkstatus
            ├─ 在线 → 保持安静，只在状态变化时记日志
            └─ 未在线 → perform_login()
                  ├─ 提交一次认证，再复核 chkstatus
                  │     ├─ 成功且复核在线 → 记录成功
                  │     ├─ 账号或密码错误（ret_code=1）→ 冷却 bad_password_retry_seconds（默认 600 秒）
                  │     └─ 其他失败 → 按 offline_retry_backoff_seconds（3/10/30/60/120 秒）退避
                  └─ 网络未就绪或门户不可达 → 记录错误，不提交密码，稍后再探
```

默认参数在 `DEFAULTS`：`ssid=YBU`、`portal_host=10.10.252.1`、`eportal_port=801`、`login_method=1`、`js_version=3.1`、`poll_seconds=5`、`http_timeout_seconds=6`。界面高级设置只改 `ssid`、`portal_host`、`poll_seconds`（3–300 秒）；端口与协议字段留作代码层适配。

守护心跳写 `run_state.json`（临时文件 + 原子替换），包含 pid、开始时间、目标 SSID、Wi-Fi 状态、门户状态、最近动作、错误、脱敏后的账号/IP、失败计数与下一次重试时间。界面读取真实概览时进一步遮蔽账号，并比较 `updated_at` 判断重启后是否收到新心跳；还会用 Win32 `OpenProcess` / `GetExitCodeProcess` 确认心跳里的 PID 还活着，避免暂停后把历史心跳误报成运行中。

原生内核使用 `Local\YBU_AutoLogin_Watcher_v1` 命名互斥保证单实例。每轮巡检结束调用 `HeapCompact` 与 `SetProcessWorkingSetSize((HANDLE)-1, ...)` 归还临时工作集，随后睡眠到下一次巡检；不会空转轮询。短连接 `tcp_get` 优先按 `Content-Length` 读全响应，避免把长连接读超时误判成失败。

## 3. 门户接口

状态探测是只读 GET：

```text
GET http://<portal_host>/drcom/chkstatus?callback=dr<unix_ms>
```

返回 JSONP 或 JSON 文本；`parse_jsonp()` 兼容 UTF‑8 / GB18030、去 BOM、外层 JSON 字符串包裹。`result` 为 `"1"`（也兼容 `"ok"` / `"true"`）视为在线。

提交认证：

```text
GET http://<portal_host>:<eportal_port>/eportal/?
    c=Portal&a=login&callback=dr<unix_ms>
    &login_method=1
    &user_account=<账号>
    &user_password=<URL 编码的密码>
    &wlan_user_ip=<本机 WLAN IPv4>
    &wlan_user_ipv6=
    &wlan_user_mac=<去分隔符的 WLAN MAC>
    &wlan_ac_ip=&wlan_ac_name=
    &jsVersion=3.1
```

请求带常见浏览器 UA、`Referer: http://<portal_host>/`，直连不走系统代理，读取响应上限 256 KB。`ret_code` 含义：0 成功、1 账号或密码不对、2 已在线、3 系统忙、4 未知错误、5–11 认证/超时/下游等其他错误；除明确密码错误外，是否成功最终仍以复核 `chkstatus` 为准。

> 原门户使用 HTTP，登录参数在 URL 查询串里。项目沿用门户页面的协议，不宣称传输加密；只在可信校园网里使用，不要将 `portal_host` 指向不受信任地址。日志不打印完整请求 URL、密码或密文；`_safe_exc()` 尽量去掉异常文本里出现的密码。

## 4. 配置、密文与数据位置

运行时生成 `ybu_config.json`，结构来自 `DEFAULTS` 加上：

- `username`：门户账号，明文保存以便显示与认证。
- `password_dpapi`：形如 `dpapi:<base64>`，由 `CryptProtectData` 用当前 Windows 用户与附加熵 `YBU-AutoLogin-v1` 加密。没有可逆主密码，只由 DPAPI 保护。
- 若发现旧字段 `password` 明文，`load_credentials()` 会拒绝加载并提示清理，不会静默使用。
- `core.write_config()` 用临时文件 + `os.replace` 原子替换，不把半截配置留盘。

换 Windows 用户或机器无法解密，需重新保存。设置界面密码留空沿用旧密文，只有输入新密码才覆盖。

数据目录选择顺序：显式 `--data-dir`（入口最早处理）或 `YBU_DATA_DIR` 环境变量；打包运行时默认 EXE 所在目录；源码运行时默认仓库目录。

| 文件 | 内容 |
| --- | --- |
| `ybu_config.json` | 账号、DPAPI 密文、SSID/门户/轮询设置；绝不应提交或包含在 Release |
| `run_state.json` | 最近心跳；可能含原账号、内网 IP、门户状态 |
| `logs/ybu_autologin.log` | 轮转运行日志；不记录密码但含账号与内网信息 |

真实配置、日志、心跳和缓存被 `.gitignore` 排除。桌面的演示模式只存在于内存，永远不会读写这些文件。

## 5. 原生界面与操作语义

- **控制台**：只读概览显示当前 SSID、认证状态、本机 IP、门户地址、遮蔽账号与守护心跳；按钮提供暂停/开启、重启、手动补登。后台线程查询后把结果放回 Tk 主线程队列更新界面，网络等待不冻结窗口。
- **账号与设置**：学分账号与密码输入、密码不回显且可切换显示、DPAPI 保存；高级设置校验后写盘。保存时守护正在跑则重启并等待新的心跳，界面提示真实结果；没收到新心跳时明确告知已保存但重启异常。
- **运行日志**：读取真实日志尾部，支持刷新与打开日志目录；演示模式只显示虚构的样例日志。
- **使用指引**：原生绘制的三步上手与注意事项，不需要联网加载文档。
- **DemoBackend**：只存在内存里的虚构数据，用于预览与界面测试；演示模式不调用真实 core 或 backend，不联网、不写配置、不碰计划任务，也不会提交真实账号密码。

业务写操作由 `ybu_backend.API_LOCK` 串行。任务计划实际使用哪个内核由 `_guard_launch_spec()` 决定：桌面端优先选择内置的原生守护，缺失时才回退 Python。保存凭据或修改设置时，如果配置已写盘但重启后未等到新心跳，会抛出 `ApiError(504)` 并明确说明“已保存但未收到心跳”，不假装成功。

## 6. 自启、打包与排障

- 任务名 `YBU-CampusAutoLogin`，登录当前 Windows 用户时触发。允许电池运行、不因切电池停止、无执行时长上限、多实例忽略新触发。
- 原生内核注册：`<安装目录>\YBU-Daemon.exe --watch --data-dir "<数据目录>"`，目录版与安装后的源码版都走这一条。
- 原生入口解析 `--data-dir` 时只跳过前导空白，遇到起始双引号后读到配对的结束引号，路径内部空格保留。安装目录 `YBU AutoLogin` 正好带空格：若把引号也当普通空白吞掉，路径会被截成 `...\YBU`，守护虽能启动却写不了心跳和日志。改动这段解析后，必须用带空格的临时数据目录实际启动并确认 `run_state.json`、日志和匹配 PID 的心跳都正常。
- 单文件便携版的界面首次需要守护时，把打包在资源里的 `YBU-Daemon.exe` 释放到数据目录的 `bin\`，再注册并启动；以后即使关闭界面或搬走整个目录，原生内核仍在后台值班。
- 纯 Python 回退（仅未构建原生内核的源码运行）：`pythonw.exe -X utf8 <绝对路径>\ybu_autologin.py watch`。旧版任务若指向 `YBU-AutoLogin.exe --watch` 或 Python，新版控制层在启动、重启或保存时会改为原生内核任务。
- 界面「开启守护」会确保凭据存在并注册预期内核；若任务已经运行同路径、同参数的原生守护且心跳存活，不重复重启。「暂停守护」停止任务、移除登录自启并保留配置密文，旧心跳因 PID 已退出立即判为非运行。「重启」总是重新注册并等待新心跳。
- 单实例由命名互斥保护，重复触发不会多开常驻守护。
- 日志按大小轮转，默认 1 MB × 3 份；自启与排查优先看 `logs/ybu_autologin.log`。
- 门户账号或密码错误：先在官方门户确认账号正常，再到账号页更新，避免频繁手动重试。
- 若保存时报告计划任务失败：确认当前用户能注册计划任务，或用源码 `once` 区分认证问题与系统策略问题。
- 若认证在线但打不开外网：检查计费、出口、DNS 或代理，本工具只负责门户认证。

桌面端有两种打包形态：`--onefile` 单文件便携与 `--onedir` 目录 zip，都内置同一个原生守护。目录版打开窗口时是 Tk 界面与后台原生进程；单文件版在打开界面时还多一个 PyInstaller 自解压外壳，关闭后只剩独立原生守护。两种下载的**后台占用相同**，不是把 GUI 的内存算进常驻。冻结逻辑只对 Windows 生效，其他平台仅供阅读代码。

## 7. 不碰真实账号的验证方法

- `python ybu_app.py --demo`（或打包 `YBU-AutoLogin.exe --demo`）：只说内存虚构数据，所有按钮只有演示语义。
- `python -m unittest discover -s tests -v`：标准库测试覆盖 JSONP、SSID 选择、DPAPI 往返（Windows）、安全异常脱敏、桌面 DemoBackend 状态语义，以及原生守护选择、单文件释放、任务匹配与 PID 存活；不访问真实网络或注册真实任务。
- 原生内核曾在隔离的本机 Dr.COM 兼容门户夹具做过完整离线到在线流程验证：检查只读离线、提交账号密码与 URL 编码、不串改 IP/MAC、认证后复核、心跳状态推进与错误退避。夹具只用临时数据目录与临时端口，不写进仓库。真实注销响应未使当前会话失效，不把该实验当作完整掉线重登实测。
- 安装版另做过成品实跑：在普通用户目录双击构建产物，界面点「开启守护」后由任务计划拉起同目录 `YBU-Daemon.exe --watch --data-dir "<含空格的真实安装目录>"`；确认任务运行、心跳更新且账号在线，关闭窗口后只剩一个原生守护持续写心跳。同一构建在空闲期取 24 次样本，工作集约 0.18 MiB、私有内存约 1.20 MiB，巡检门户的瞬时工作集峰值约 6.4 MiB。
- 后端集成测试请把 `core.CONFIG_PATH`、`core.STATE_PATH`、`core.LOG_PATH` 指向临时目录并替换任务计划/网络函数为假实现；真实构建后必须在独立 `--data-dir` 或临时副本里测，别拿正在常驻的真实配置做破坏性试验。
- 界面回归主要看四页在 1180×780 的截图与演示交互（保存、切页、显示密码、调间隔、暂停/开启、手动补登、日志刷新、打开目录提示）。演示模式以外的真实写操作要明确知道它会影响本机自启状态。
- 冻结产物实际运行需要普通可写的用户目录。若仓库处于低完整性或受限沙箱，单文件外壳往 `%TEMP%` 解包可能失败；把产物复制到普通目录，或选轻量 zip。
