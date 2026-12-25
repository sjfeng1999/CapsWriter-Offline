# CapsWriter-Offline（中文听写增强分支）

> 本仓库 Fork 自 [HaujetZhao/CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline)，并在此基础上针对**中英混合离线听写**与 **Windows x64 / Apple Silicon macOS 双端日常使用**持续独立重构与演进。

**[Windows 发布包](https://github.com/sjfeng1999/CapsWriter-Offline/releases/latest) · [Q8 模型权重](https://github.com/sjfeng1999/CapsWriter-Offline/releases/tag/models-q8-v1) · [Windows 详细文档](docs/Windows.md) · [macOS 详细文档](docs/macOS.md)**

---

## 快速开始（新环境一键启动）

克隆仓库后，在两个平台上均只需一条命令即可自动完成「检查/安装运行环境 → 下载并校验模型权重（支持断点续传）→ 启动服务端并等待就绪 → 启动客户端」：

### Windows 10/11 (x64, PowerShell)

```powershell
git clone https://github.com/sjfeng1999/CapsWriter-Offline.git
cd CapsWriter-Offline
.\start-windows.ps1
```

> 若新电脑默认执行策略拦截本地脚本，改用：
> ```powershell
> powershell -ExecutionPolicy Bypass -File .\start-windows.ps1
> ```
> 也可以从 [Release 页面](https://github.com/sjfeng1999/CapsWriter-Offline/releases/latest) 下载 `CapsWriter-ZH-Win64.zip` 解压后直接运行 `.\start-windows.ps1`。默认按住 **`CapsLock`**、**`F13`** 或 **鼠标侧键 `X2`** 说话，松开上屏。

### macOS (Apple Silicon / M 系列)

前置依赖：`uv`（`brew install uv`）与 Xcode Command Line Tools（`xcode-select --install`）。

```bash
git clone https://github.com/sjfeng1999/CapsWriter-Offline.git
cd CapsWriter-Offline
bash start-macos.sh
```

> 首次配置完成后，日常也可直接点击 `/Applications/CapsWriter.app`（会自动拉起本地服务端并在顶部菜单栏常驻）。按菜单栏引导授予「麦克风」「辅助功能」「输入监控」权限，并在系统设置中将「按下 🌐 键时」设为「不执行任何操作」，即可默认长按 **`Fn (🌐)`**、**`F13`** 或 **鼠标侧键 `X2`** 说话，松开上屏。

### 常用管理命令

| 操作 | Windows (PowerShell) | macOS (Terminal) |
| --- | --- | --- |
| 一键安装并启动 | `.\start-windows.ps1` | `bash start-macos.sh` |
| 查看运行状态 | `.\start-windows.ps1 status` | `bash start-macos.sh status` |
| 重启（改配置后） | `.\start-windows.ps1 restart` | `bash start-macos.sh restart` |
| 停止服务与客户端 | `.\start-windows.ps1 stop` | `bash start-macos.sh stop` |
| 仅初始化环境与模型 | `.\start-windows.ps1 setup` | `bash start-macos.sh setup` |
| 切换模型下载源 | `.\start-windows.ps1 -Source github` | `bash start-macos.sh --source github` |
| macOS 环境与权限诊断 | — | `bash start-macos.sh doctor` |

---

## 本分支核心特性

### 1. 双模型本地听写流水线（完全离线）

默认采用 **`Qwen3-ASR-1.7B Q8_0`** + **`Qwen3-4B-Instruct-2507 Q8_0`**（均通过 `llama.cpp` 走 Windows Vulkan / macOS Metal 本地 GPU 加速），共用同一套可校验分卷权重：

- **录音特征复用智能热词**（[热词说明](docs/热词功能如何使用.md)）：命中 `hot.txt` 近音候选时，复用本段音频特征由 `Qwen3-ASR` 做二次解码确认，仅接受位置匹配的改写。
- **本地 Qwen3-4B 统一听写后处理**（[详细说明](docs/Windows.md#整句语义校正)）：
  - 单套提示词与 KV-cache 统一处理**上下文数字格式**（区分「二次矫正 / 第二个模型 / 十分重要」与「2026年12月25日 / 35% / 10分钟 / 连续测了3次」，自动绕开规则正则数字替换）、**中文同音错字**、**跨语种英文技术术语**（如 `拍森 → Python`、`酷达 → CUDA`）与**口语卡壳去重**（如 `我我我想看看 → 我想看看`，保留正常叠词）；
  - 采用**原文草稿并行校验解码**（Prompt Lookup Decoding），逐 token 等价于完整 greedy 生成，无改动句子只需 1 次并行前向；
  - 配备确定性输出护栏（`edit_guard.py`）：校验数字等值（保留符号、小数精度、前导零与量级）、保护否定与极性词不被反转、保护引号与代码片段，英文术语改动须通过本段音频二次复核；
  - **统一内存自动预加载**：Windows AMD 8840U 与 Apple Silicon Mac 在可用内存充足（≥ 8 GiB）时自动预加载并预热 4B 模型。
- **句末标点与中英间距**：默认听写自动补句号并保留已有问号/感叹号（`add_final_period = True`），自动调整中英文间距并合并碎片拼读。

### 2. 双端原生工程体验

- **Apple Silicon macOS 原生适配**：
  - Quartz `CGEventTap` 全局监听（默认长按 `Fn`，按住期间触发组合键自动取消录音，启动活体 ping 校验与系统禁用/超时恢复）；
  - 按需开关麦克风（`macos_open_stream_on_demand = True`，空闲时不亮橙色指示灯、不拉低蓝牙耳机音质），支持菜单栏切换输入设备与全采样率低通抗混叠重采样；
  - 嵌入式 CPython 原生菜单栏 `.app` 启动器（带构建指纹缓存与可选本地稳定签名证书，重跑安装脚本不丢 TCC 权限）；
  - `NSPasteboard` 富媒体剪贴板快照还原（兼容纯文本、HTML、图片、文件 URL，并防止粘贴期间覆盖用户新复制内容）；
  - `fcntl.flock` 文件锁进程管理，防止重复启动与 PID 复用误杀。
- **Windows 10/11 x64**：
  - 兼容上游预构建便携运行时，提供 PowerShell 一键脚本（`start-windows.ps1`）、批处理脚本（`setup-windows.cmd`）及轻量增量更新包（`CapsWriter-Update.zip` / `CapsWriter-Server.zip`）。

### 3. 安全、隐私与可靠性

- 服务端默认仅绑定本机 `127.0.0.1:6016`（如需局域网共享可在 `config_server.py` 手动调整）；
- 取消录音时客户端通过协议 `cancelled` 标志通知服务端立即丢弃旧音频缓冲，消除跨会话串音；
- 默认关闭录音与听写日记归档（`save_audio = False`），运行日志仅记录文本长度与耗时，不落盘听写明文；
- 运行库与模型分卷均强制 SHA-256 校验，支持多源（ModelScope / HuggingFace / GitHub）断点续传。

---

## 平台支持

| 平台 | 支持状态 | 推理加速 | 默认触发键 | 说明文档 |
| --- | --- | --- | --- | --- |
| **Windows 10/11 (x64)** | 完整支持 | Vulkan / DirectML / CPU | `CapsLock` / `F13` / 鼠标 `X2` | [docs/Windows.md](docs/Windows.md) |
| **macOS 13+ (Apple Silicon `arm64`)** | 完整支持 | Metal / CPU | `Fn (🌐)` / `F13` / 鼠标 `X2` | [docs/macOS.md](docs/macOS.md) |
| **Linux** | 未打包测试 | — | — | 仅用于部分服务端核心回归测试 |

---

## 配置与文档目录

所有运行参数集中在根目录的 `config_server.py`（模型引擎、4B 校正开关、预加载策略、端口地址）和 `config_client.py`（触发快捷键、上屏方式、按需开麦、热词与归档开关），修改后重启生效。

- [Windows 安装、升级与配置说明](docs/Windows.md)
- [macOS (Apple Silicon) 安装、权限与 CLI 说明](docs/macOS.md)
- [中文优先听写设计与验证基线](docs/中文优先听写.md)
- [热词与规则替换使用说明](docs/热词功能如何使用.md)
- [LLM 角色功能说明](docs/角色功能如何使用.md)
- [文件转录与字幕生成说明](docs/文件转录功能如何使用.md)
- [识别语言配置](docs/识别语言如何配置.md)
- [环境依赖安装说明（VC++ / FFmpeg）](docs/环境依赖安装说明.md)
- [显卡加速与模型下载常见问题](docs/显卡加速的若干问题.md) · [模型下载](docs/模型下载的若干问题.md) · [FAQ](docs/常见问题.md)

---

## 致谢与上游说明

- 衷心感谢原作者 **[HaujetZhao](https://github.com/HaujetZhao)** 开源的 **[CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline)** 项目，本仓库的整体 C/S 架构、基础引擎接入、热词框架、文件转录与 Windows 运行时打包均建立在原作者的工作之上。
- 本分支后续的功能重构、双端适配、本地双模型后处理与发布包均在当前 Fork 独立维护，相关问题与反馈请直接在本仓库提交，避免打扰上游原作者。
- 同时感谢以下底层开源项目与模型：
  - [llama.cpp](https://github.com/ggml-org/llama.cpp)
  - [Qwen3-ASR](https://huggingface.co/Qwen) & [Qwen3](https://huggingface.co/Qwen)
  - [Sherpa-ONNX](https://github.com/k2-fsa/sherpa-onnx)
  - [FunASR](https://github.com/alibaba-damo-academy/FunASR)
