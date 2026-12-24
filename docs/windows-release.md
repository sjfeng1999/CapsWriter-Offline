适用于 Windows 10/11 x64。基于上游 20260914 运行包，更新了外部 Python 代码和默认配置。模型单独下载。

**新增本地整句语义校正**。松开听写键后，Qwen3-4B 会根据本次完整语句复核中文同音错字，再单独判断卡壳。智能热词开启时，它还会提出遗漏的英文术语，由 Qwen3-ASR 复核原音。每次中文听写会增加一次评分，涉及术语时可能增加一次解码。无需新模型或额外服务。

**已有 zh-v2.6.3 或 zh-v2.6.4** 可退出服务端，将 `CapsWriter-Server.zip` 解压到 `start_server.exe` 所在目录并覆盖服务端脚本，然后重新启动。个人配置、热词和模型均保留。旧配置开启卡壳校正时也会启用整句校正。若想只保留卡壳校正，请在 `config_server.py` 的 `ServerConfig` 内添加 `correct_semantics = False`。

**首次使用** 请下载完整程序包。

1. 解压 `CapsWriter-ZH-Win64.zip` 到可写的新目录。首次使用双击 `download-models.cmd`，中断后再次运行可继续。已有增强版可将原来的 `models` 文件夹复制过来，下载器会复用已有权重。
2. 启动 `start_server.exe`，再启动 `start_client.exe`。按住 CapsLock、F13 或鼠标侧键 X2 说话，松开上屏。F13 不拦截按键。
3. 默认关闭麦克风录音和听写日记归档。词表预置了编译器、硬件、编程、Git 和智能助手等常用词。Qwen 智能热词读取服务端目录的 `hot.txt`。缺少校正权重时仍可听写。

[模型分卷与校验值](https://github.com/sjfeng1999/CapsWriter-Offline/releases/tag/models-q8-v1) · [安装与备用下载地址](https://github.com/sjfeng1999/CapsWriter-Offline/blob/master/docs/Windows.md)

服务端与客户端仍采用上游启动程序。新逻辑已在 Linux CPU 上做定向验证，Windows AMD 驱动、快捷键和实际桌面行为尚待实机验证。
