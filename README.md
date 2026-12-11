# SoundRoute

SoundRoute 是一个 Windows 本地音频路由工具。它通过浏览器界面管理音频输出/输入设备，并按**音频会话**（应用进程）单独指定设备；设置会保存在本地 `config.json`，服务只监听 `127.0.0.1`，不对外网开放。

## 功能

- 实时列出输出设备和输入设备，一键切换系统默认输出/输入。
- 按音频会话单独指定输出设备，也可为使用麦克风的应用指定输入设备。
- “记住并自动套用”：新出现的音频会话会自动应用已保存的设备选择。
- 手动添加会话、调节会话/设备音量、静音控制。
- “全部恢复默认”清除已保存的路由规则。
- 本地 Web 界面，无需额外前端构建步骤。

## 环境要求

- Windows（依赖系统 Core Audio / `AudioPolicyConfig` 接口）。
- Python 3.10 或更高版本（代码使用了 `X | Y` 类型语法）。
- 现代浏览器。
- 无需安装第三方 Python 依赖，全部使用标准库与 `ctypes` 调用系统 API。

## 运行

双击 `启动工具.bat`，或在项目目录执行：

```bat
python server.py
```

启动后会自动打开浏览器；也可手动访问终端显示的 `http://127.0.0.1:<端口>/`。默认从 `8787` 开始查找第一个可用端口（最多尝试到 `8816`）。

如果不想自动打开浏览器：

```bat
python server.py --no-browser
```

也可设置环境变量 `SOUNDSOURCE_NO_BROWSER`。关闭运行服务的终端窗口即可退出。

## 配置

路由规则保存在项目根目录的 `config.json`：

```json
{
  "rules": {
    "msedgewebview2.exe": "{0.0.0.00000000}.{8a2958ad-39d1-4038-9acd-9b4379a58ccb}"
  },
  "input_rules": {},
  "auto_apply": true
}
```

- `rules`：进程名 → 输出设备 ID。
- `input_rules`：进程名 → 输入设备 ID。
- `auto_apply`：新会话出现时是否自动套用已保存规则。

文件不存在或损坏时会自动使用默认配置。修改设备分配后如果声音没有立刻切换，请暂停并重新播放。

## 项目结构

```text
SoundRoute/
├── server.py          # 本地 HTTP 服务与 API
├── audio_core.py      # Windows 音频设备/会话的 ctypes 封装
├── config.json        # 本地路由规则
├── web/               # 前端页面（index.html / app.js / style.css）
└── 启动工具.bat       # Windows 一键启动脚本
```

## API 概览

服务提供以下本地接口，供前端页面调用：

- `GET /api/state`：设备、会话与当前规则状态。
- `GET /api/ping`：连通性检查。
- `GET /api/processes`：可预置的音频会话列表。
- `POST /api/route`、`/api/route-input`：为单个会话设置输出/输入设备。
- `POST /api/route-all`、`/api/route-all-input`：批量设置所有会话。
- `POST /api/volume`、`/api/input-volume`、`/api/device-volume`：音量与静音控制。
- `POST /api/default`、`/api/default-input`：设置系统默认设备。
- `POST /api/reset-all`：清除全部规则。
- `POST /api/rules`：更新保存的规则与自动套用开关。

## 已知限制

- 仅支持 Windows；受保护的系统会话无法设置路由。
- 手动添加会话时，目标应用需要先播放过一次声音，才会出现在可预置列表中。
