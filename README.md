# SoundRoute

SoundRoute 是一个 Windows 本地音频路由工具。它通过 Web 界面管理音频输出/输入设备，并按**音频会话**（应用进程）单独指定设备；设置会保存在本地 `config.json`。本机访问无需登录；服务同时监听所有 IPv4 / IPv6 地址，局域网/外网访问需管理密码（未登录只读）。

## 功能

- 实时列出输出设备和输入设备，一键切换系统默认输出/输入。
- 按音频会话单独指定输出设备，也可为使用麦克风的应用指定输入设备。
- “记住并自动套用”：新出现的音频会话会自动应用已保存的设备选择。
- 手动添加会话、调节会话/设备音量、静音控制。
- “全部恢复默认”清除已保存的路由规则。
- 同时监听外网 IPv4 与 IPv6；任何人可查看状态，修改需管理密码。
- 系统托盘图标：菜单可设置开机自启、退出程序，双击图标重新打开窗口。

## 环境要求

- Windows（依赖系统 Core Audio / `AudioPolicyConfig` 接口）。
- Python 3.10 或更高版本（代码使用了 `X | Y` 类型语法）。
- Edge 或 Chrome（默认套壳窗口用 `--app` 模式加载 Web 界面；用 `--browser` 时任意现代浏览器均可）。
- 运行时无需第三方 Python 依赖，全部使用标准库与 `ctypes` 调用系统 API；编译 exe 时才需要 PyInstaller（`build.py` 会自动安装）。
- 直接用 exe 运行时无需安装 Python。

## 运行

双击 `启动工具.vbs`（推荐：完全无控制台窗口），或双击 `启动工具.bat`（同样无窗口），或在项目目录执行：

```bat
python server.py
```

默认打开一个**套壳窗口**（系统 Edge / Chrome 的 `--app` 模式：无地址栏与标签页，外观是独立应用窗口），加载原 Web 界面；使用独立浏览器用户目录，不影响日常浏览器。也可在普通浏览器访问 `http://127.0.0.1:<端口>/`，局域网内其他设备访问需管理密码。端口从 `8787` 开始查找第一个可用端口（最多尝试到 `8816`）。

**本机访问（`127.0.0.1` / `::1` / `::ffff:127.0.0.1`）无需登录，可直接操作。** 通过局域网 / 外网 IP 访问时默认为只读（可查看设备和会话状态），修改设置会弹出密码框：首次使用先设置一次管理密码（至少 6 位，salted PBKDF2 哈希保存在 `config.json`，不存明文），之后输入该密码验证，通过后解锁会话（7 天有效），也可点右上角「退出登录」回到只读模式。登录失败超过 10 次/分钟会临时限流。可通过托盘菜单「重置管理密码」清除密码，下次远程修改时重新设置。

程序启动后会在系统托盘显示图标，右键菜单：

- **显示窗口**：打开套壳窗口；若窗口已存在则置前
- **右下角小窗**：把套壳窗口缩到屏幕右下角并临时置顶；再点恢复原位置和大小，菜单项带勾选状态。勾选状态保存到 `config.json`，下次启动或重新打开窗口时沿用；窗口未打开时勾选会先打开再切到小窗
- **静音**：勾选后静音所有输出设备；再点取消静音，菜单项带勾选状态
- **显示浏览器**：二级菜单列出 `127.0.0.1:端口`、本机 `IPv4:端口`，以及本机所有 IPv6 地址的 `[地址]:端口`，用系统默认浏览器打开对应地址；IPv4 不可用时该项置灰
- **开机自启**：勾选后登录 Windows 时自动启动（写入当前用户注册表 Run 项）
- **重置管理密码**：点击后弹窗确认（默认“否”）；确认后清除密码并使当前登录会话失效，路由规则保留，下次远程修改时需重新设置密码
- **退出**：停止服务并退出

双击托盘图标等同于“显示窗口”。

如果不用套壳窗口、改为普通浏览器打开：

```bat
python server.py --browser
```

若只启动服务、不自动打开浏览器（仅配合 `--browser` 生效）：

```bat
python server.py --browser --no-browser
```

如果不想显示托盘图标：

```bat
python server.py --no-tray
```

纯后台运行（无窗口、无托盘）可组合使用：

```bat
python server.py --browser --no-browser --no-tray
```

关闭套壳窗口后服务继续在托盘运行，双击托盘图标可重新打开；使用托盘「退出」才会停止服务。加 `--no-tray` 时关闭窗口即退出。

## 配置

路由规则保存在项目根目录的 `config.json`：

```json
{
  "rules": {
    "msedgewebview2.exe": "{0.0.0.00000000}.{8a2958ad-39d1-4038-9acd-9b4379a58ccb}"
  },
  "input_rules": {},
  "auto_apply": true,
  "mini_window": false
}
```

- `rules`：进程名 → 输出设备 ID。
- `input_rules`：进程名 → 输入设备 ID。
- `auto_apply`：新会话出现时是否自动套用已保存规则。
- `mini_window`：是否记住“右下角小窗”模式；由托盘菜单切换时写入。
- `auth`：管理密码的 salt 与 PBKDF2 哈希（由页面首次设置时写入，请勿手改）。

文件不存在或损坏时会自动使用默认配置。修改设备分配后如果声音没有立刻切换，请暂停并重新播放。

## 编译 exe

在项目目录执行（未安装 PyInstaller 时脚本会自动安装，使用仓库自带的 `SoundRoute.spec`）：

```bat
python build.py
```

生成 `dist\SoundRoute.exe`（单文件、无控制台窗口）。exe 文件图标、套壳窗口图标与网页图标统一使用 `app.ico`（蓝色扬声器，网页侧为 `web/favicon.ico`）；exe 版本信息（公司/版权 `RONGLINC93`、版本 `1.0.0.0`）来自 `version.txt`；Web 页面已打包进 exe；`config.json` 会在首次修改设置时生成到 exe 同目录，与源码目录的配置互不影响。

## 项目结构

```text
SoundRoute/
├── server.py          # 本地 HTTP 服务与 API
├── shell.py           # 套壳窗口（Edge/Chrome --app）
├── tray.py            # Windows 系统托盘图标与菜单（ctypes）
├── audio_core.py      # Windows 音频设备/会话的 ctypes 封装
├── build.py           # 一键编译 exe（自动安装 PyInstaller）
├── config.json        # 本地路由规则
├── app.ico            # 应用图标
├── SoundRoute.spec    # PyInstaller 打包配置
├── version.txt        # exe 版本信息（公司/版权/版本）
├── web/               # 前端页面（index.html / app.js / style.css / favicon.ico）
├── 启动工具.vbs       # 无控制台窗口启动（推荐）
└── 启动工具.bat       # Windows 一键启动脚本（无窗口）
```

## API 概览

服务提供以下本地接口，供前端页面调用：

- `GET /api/state`：设备、会话与当前规则状态（公开，只读）。
- `GET /api/ping`：连通性检查。
- `GET /api/processes`：可预置的音频会话列表（公开，只读）。
- `GET /api/auth-status`：查询密码是否已设置、当前是否已登录、是否为本机访问。
- `POST /api/auth-setup`、`/api/auth-login`、`/api/auth-logout`：首次设置密码、登录、退出。
- `POST /api/route`、`/api/route-input`：为单个会话设置输出/输入设备。
- `POST /api/route-all`、`/api/route-all-input`：批量设置所有会话。
- `POST /api/volume`、`/api/input-volume`、`/api/device-volume`：音量与静音控制。
- `POST /api/default`、`/api/default-input`：设置系统默认设备。
- `POST /api/reset-all`：清除全部规则。
- `POST /api/rules`：更新保存的规则与自动套用开关。

## 已知限制

- 仅支持 Windows；受保护的系统会话无法设置路由。
- 手动添加会话时，目标应用需要先播放过一次声音，才会出现在可预置列表中。
- 服务对所有网卡开放，请只在可信网络使用；认证会话依赖内存中的 Cookie，重启服务后需重新登录。
