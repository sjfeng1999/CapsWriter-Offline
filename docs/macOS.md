# CapsWriter 中文听写版（Apple Silicon macOS）

本分支在同一代码库中同时支持 **Windows x64** 与 **Apple Silicon（M1/M2/M3/M4 等 `arm64`）macOS**。macOS 端沿用 `llama.cpp b10621` 原生 Metal 加速，与 Windows 端共用同一套 `models-q8-v1` 模型权重、音频特征复用智能热词和本地 Qwen3-4B 统一听写后处理（上下文数字规范、同音/术语纠错与口语去重）。

## 系统要求

- Apple Silicon Mac（`arm64`），macOS 14 及以上（受当前 ONNX Runtime 依赖限制）
- [uv](https://docs.astral.sh/uv/)（`brew install uv`）
- Xcode Command Line Tools（提供 `clang` 与 `codesign`：`xcode-select --install`）
- 可选：`ffmpeg`（仅音视频文件转录或保存 mp3 录音时需要：`brew install ffmpeg`）

## 第一次安装与一键启动

在仓库根目录直接运行一条命令即可完成「检查/安装环境 → 下载模型 → 启动服务端与 `CapsWriter.app`」：

```bash
bash start-macos.sh
```

如仅需初始化环境与模型而不立即启动，可运行 `bash setup-macos.sh`（或 `bash start-macos.sh setup`）。脚本会自动完成以下工作：

1. 使用 `uv sync` 创建 `.venv`（Python 3.14）并安装 macOS 依赖（`onnxruntime`、PyObjC Quartz/Cocoa/AVFoundation 等）。
2. 下载 `llama.cpp b10621` 的 `macos-arm64`（含 Metal）运行库，核对官方 SHA-256 后提取动态库到 `core/server/engines/llama/bin/`，去除隔离属性、执行 ad-hoc 签名并完成 ctypes ABI 与 Metal 自检。
3. 编译嵌入式 CPython 启动器生成 `CapsWriter.app` 并完成代码签名，使 macOS 隐私权限与菜单栏麦克风胶囊归属到 `CapsWriter`。
4. 安装命令行管理工具到 `~/.local/bin/capswriter`，并在 `/Applications/CapsWriter.app` 创建快捷入口。
5. 调用 `./download-models.sh` 下载并校验 `Qwen3-ASR-1.7B Q8_0` 和 `Qwen3-4B-Instruct-2507 Q8_0`（支持断点续传，已有完整权重会自动跳过；若稍后再下可加 `--skip-models`）。

安装完成后，**直接点击 `/Applications/CapsWriter.app`（或仓库根目录的 `CapsWriter.app`）即可运行完整流程**：App 会自动在后台拉起本地服务端并在菜单栏常驻，退出 App 时也会自动清理其启动的本地服务端。如需开机自启，可在安装时加 `--autostart` 或执行 `capswriter install`。

## 从早期 Mac 版升级

先从菜单栏退出旧版。若旧版注册了登录自启，先执行 `capswriter uninstall` 卸载旧的 LaunchAgent。保留本机配置和热词，更新仓库后在仓库根目录执行 `bash setup-macos.sh --skip-models`。需要恢复登录自启时执行 `capswriter install`。直接打开 CapsWriter.app 即可继续听写，原 Q8 模型无需重新下载。

新安装的服务端默认仅监听本机。旧配置若使用 `0.0.0.0`，个人听写建议改为 `127.0.0.1`。终端诊断日志仍可能包含文字，已生成的历史日志不会自动清除。新客户端会在快捷键监听中断时取消当前录音，服务端也会丢弃被取消任务的音频。请同步更新客户端和服务端。

## 权限与 Fn 键设置

### 1. 系统隐私权限（串行引导与稳定签名）

首次点击 `CapsWriter.app` 后，菜单栏图标会按 **两阶段串行引导**（先「辅助功能」，就绪后再触发「输入监控」），避免并发请求导致输入监控条目不出现，并通过启动活体 ping 探针校验监听真实生效：

- **麦克风**：首次启动自动弹窗，点「允许」。
- **第 1 步 — 辅助功能（Accessibility）**：点菜单栏里的引导项打开系统设置并定位 `CapsWriter.app`，勾选后程序会自动检测并推进。
- **第 2 步 — 输入监控（Input Monitoring）**：按菜单栏引导勾选 `CapsWriter.app`，然后点击菜单栏 → **「重启 CapsWriter」**（不要点系统弹窗里的「退出并重新打开」）。

> **重跑 `setup-macos.sh` 不会丢权限**：构建脚本按源码/Python/签名指纹校验，未改动启动器时自动跳过重签；若后续频繁修改 C 启动器，可运行一次 `bash macos/setup_signing_cert.sh && bash macos/build_launcher.sh --force` 创建本机稳定代码签名证书。该可选步骤会修改当前用户的代码签名信任设置，普通安装无需执行。若遇旧签名失效，可点击菜单栏「重置失效权限记录」或执行 `capswriter reset-permissions`。

### 2. Fn (🌐) 键设置

macOS 默认触发键为 **长按 `Fn`（🌐）说话，松开上屏**，同时启用了 `F13` 与鼠标侧键 `X2`。

- 为避免短按或长按 `Fn` 弹出系统表情面板或切换输入法，请在 **系统设置 → 键盘 → 按下 🌐 键时** 选择 **「不执行任何操作」**，并关闭系统自带的 Fn 听写触发。
- 按住 `Fn` 期间若按下其他键（如 `Fn + Backspace`、`Fn + 方向键`、`Fn + F1~F12`），程序会自动取消本次录音并保留原组合键功能。
- 若想改用 `右 Command`（`cmd_r`）、`右 Option`（`alt_r`）或 `右 Shift`（`shift_r`），直接编辑 `config_client.py` 中的 `shortcuts` 并运行 `capswriter restart`。

## 日常使用与管理命令

```bash
capswriter doctor           # 检查环境、Metal 库、模型文件、权限和 Fn 系统设置
capswriter start            # 启动本地服务端与菜单栏客户端
capswriter stop             # 停止服务端与客户端
capswriter restart          # 重启（修改配置后使用）
capswriter status           # 查看运行状态
capswriter install          # 注册 LaunchAgent（登录自动启动）
capswriter uninstall        # 取消登录自启
capswriter logs server      # 查看服务端日志
capswriter logs client      # 查看客户端日志
capswriter download all     # 单独下载或续传模型
```

将 `export PATH="$HOME/.local/bin:$PATH"` 加入 `~/.zshrc` 后可在任意目录直接执行 `capswriter`。

## 菜单栏、按需开麦与统一内存预加载

- **菜单栏图标**：常驻系统菜单栏（自动适配深浅外观），录音时切换为波形图标；点击可查看连接状态、复制最近结果、切换麦克风设备（跟随系统默认 / 优先 Mac 内建麦克风 / 指定外接麦）、编辑 `hot.txt`、打开日记与日志目录。
- **按需开关麦克风**：`config_client.py` 中 `macos_open_stream_on_demand = True` 默认开启——空闲时关闭麦克风流，避免橙色指示灯常亮以及蓝牙耳机（如 AirPods）长期停留在通话音质模式；仅在按下快捷键期间打开录音流。
- **统一内存预加载与大模型后处理**：Apple Silicon Mac 启用 `ServerConfig.preload_correction_model = 'auto'` 时，主识别模型加载完成后若系统仍有至少 8 GiB 可用内存，服务端会自动预加载并预热 `Qwen3-4B` 模型，通过单套 KV 缓存与原文草稿并行校验解码统一处理上下文数字格式（自动区分「二次矫正 / 第二个模型 / 十分重要」与「2026年12月25日 / 35% / 10分钟 / 连续测了3次」，并跳过规则正则 ITN）、同音错字/英文术语（英文术语改动经本段音频二次复核）与口语重复。程序独立验证候选数字是否等值，并保护常见否定词、强调和标识符。详见[校正开关与回退行为](Windows.md#整句语义校正)。
- **剪贴板安全恢复**：macOS 默认走 `pbcopy` + 进程内 Quartz `Cmd+V` 上屏。发送粘贴按键后按 `macos_paste_restore_delay` 等待，仅在剪贴板未被其他应用修改时恢复备份。备份失败时保留原剪贴板，可从菜单栏复制最近结果；若因缺少辅助功能权限导致粘贴失败，则保留识别结果在剪贴板中，方便手动 `Cmd+V`。
