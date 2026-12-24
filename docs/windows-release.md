适用于 Windows 10/11 x64。基于上游 20260914 运行包，更新了外部 Python 代码和默认配置。模型单独下载。

本版默认开启听写自动补句号，短句和微信也生效。已有的问号、感叹号和省略号会保留。旧配置无需修改。要恢复原有去标点规则，在 `config_client.py` 的 `ClientConfig` 中设置 `add_final_period = False` 并重启客户端。

1. 解压 `CapsWriter-ZH-Win64.zip` 到可写的新目录。首次使用双击 `download-models.cmd`，中断后再次运行可继续。已有增强版可将原来的 `models` 文件夹复制过来，下载器会复用已有权重。
2. 启动 `start_server.exe`，再启动 `start_client.exe`。按住 CapsLock、F13 或鼠标侧键 X2 说话，松开上屏。F13 不拦截按键。
3. 默认关闭麦克风录音和听写日记归档。词表预置了编译器、硬件、编程、Git 和智能助手等常用词。Qwen 智能热词读取服务端目录的 `hot.txt`。独立的 Qwen3-4B 模型只复核麦克风输入中的疑似口语重复，缺少校正权重时仍可听写。

[模型分卷与校验值](https://github.com/sjfeng1999/CapsWriter-Offline/releases/tag/models-q8-v1) · [安装与备用下载地址](https://github.com/sjfeng1999/CapsWriter-Offline/blob/master/docs/Windows.md)

服务端与客户端仍采用上游启动程序。新逻辑已在 Linux CPU 上做定向验证，Windows AMD 驱动、快捷键和实际桌面行为尚待实机验证。
