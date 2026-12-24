**中文听写 zh-v2.6.6** 保留 Qwen3-ASR 1.7B 和 Qwen3-4B Instruct 两份 Q8 模型。整句校正增加数字等值检查、否定和强调保护。英文术语替换需要本段录音支持。取消录音后丢弃服务端缓冲，修复按键监听中断后继续录音等问题。

**Windows 从 zh-v2.6.3 至 zh-v2.6.5 升级**　退出两个程序，将 `CapsWriter-Update.zip` 解压到 `start_server.exe` 所在目录并覆盖，先启动服务端再启动客户端。仅更新独立服务端可用 `CapsWriter-Server.zip`。两种升级包均保留配置、热词和模型。新安装默认只监听本机，沿用旧配置的用户可将 `ServerConfig.addr` 从 `0.0.0.0` 改为 `127.0.0.1` 限制访问。

**Apple Silicon macOS 14 及以上**　从源码安装。已装早期 Mac 版请先退出旧应用，更新后运行 `bash setup-macos.sh --skip-models`，旧登录自启请按[升级说明](https://github.com/sjfeng1999/CapsWriter-Offline/blob/zh-v2.6.6/docs/macOS.md)重新注册。命令行停止操作会验证进程身份。安装脚本校验 Metal 运行库。

**Windows 首次使用** 请下载完整程序包。

1. 解压 `CapsWriter-ZH-Win64.zip` 到可写的新目录。首次使用双击 `download-models.cmd`，中断后再次运行可继续。已有增强版可将原来的 `models` 文件夹复制过来，下载器会复用已有权重。
2. 启动 `start_server.exe`，再启动 `start_client.exe`。按住 CapsLock、F13 或鼠标侧键 X2 说话，松开上屏。F13 不拦截按键。
3. 默认关闭麦克风录音和听写日记归档。词表预置了编译器、硬件、编程、Git 和智能助手等常用词。Qwen 智能热词读取服务端目录的 `hot.txt`。缺少校正权重时仍可听写。

[模型分卷与校验值](https://github.com/sjfeng1999/CapsWriter-Offline/releases/tag/models-q8-v1) · [安装与备用下载地址](https://github.com/sjfeng1999/CapsWriter-Offline/blob/master/docs/Windows.md)

服务端与客户端仍采用上游启动程序。新逻辑已在 Linux CPU 上做定向验证，Windows AMD 驱动、Mac Metal 和实际桌面行为尚待实机验证。
