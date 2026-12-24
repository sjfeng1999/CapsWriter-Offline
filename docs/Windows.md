# CapsWriter 中文听写版

本分支保留上游 Windows x64 启动程序，使用外部 Python 源码实现智能热词和本地口语校正。校正和识别共用 llama.cpp 运行库，无需另外启动推理服务。

## 第一次安装

- **下载程序**　从 [Windows 发布页](https://github.com/sjfeng1999/CapsWriter-Offline/releases/latest) 选择 `CapsWriter-ZH-Win64.zip`。解压到可写的新目录，双击 `download-models.cmd`。
- **从 Git 安装**　克隆 [sjfeng1999/CapsWriter-Offline](https://github.com/sjfeng1999/CapsWriter-Offline) 后，在仓库根目录双击 `setup-windows.cmd`。它会校验官方 20260914 运行包，只提取两个启动程序、内部依赖和 llama.cpp 库，随后安装模型。需要 Windows 自带的 curl、tar 和 PowerShell。
- **已有增强版**　退出旧客户端和服务端，将旧的 `models` 目录复制到新程序目录。若原本可以正常听写，只需运行 `download-models.cmd correction`。旧版 Q5_K 和新版 Q8_0 的解码器同名，安装器保留原文件。若要切换到 Q8_0，请先备份并移走旧的 `qwen3_asr_llm.gguf`，再运行 `download-models.cmd asr`。

安装完毕后先运行 `start_server.exe`，再运行 `start_client.exe`。按住 CapsLock、F13 或鼠标侧键 X2 说话，松开上屏。F13 的按键事件会继续传给当前应用。日常运行可离线。缺少 VC++ 运行库或需要文件转录功能时，请参阅[上游环境说明](环境依赖安装说明.md)。

## 听写句号

`config_client.py` 的 `ClientConfig` 默认启用 `add_final_period = True`。松开快捷键后，中文和中英混合听写补 `。`，纯英文补 `.`。末尾的逗号会改为句号，已有的句号、问号、感叹号和省略号会保留。短句和微信同样生效。文件转录和助手生成的内容沿用各自的格式。

升级时可保留原有的 `config_client.py`，缺少这个字段也默认开启。要恢复原来的短句及指定应用去标点规则，在 `ClientConfig` 中设 `add_final_period = False` 并重启客户端。

## 下载慢或中断

两份 GGUF 权重优先使用 ModelScope，也支持 Hugging Face 和 GitHub 分卷。编码器优先使用本仓库 GitHub Release，失败时尝试从上游 ZIP 按范围取出需要的文件。最多四路并发。缓存保存在模型目录内的 `.partial` 文件夹，重复执行即可续传。每卷和最终文件都校验 SHA-256。安装全套模型约 7.08 GB，首次安装建议预留 13 GB 空间。

在解压目录的命令提示符中可指定首选来源和下载范围。

```bat
download-models.cmd all --source modelscope
download-models.cmd correction --source huggingface
download-models.cmd asr --source github
```

| 文件 | ModelScope | Hugging Face |
| --- | --- | --- |
| Qwen3-ASR-1.7B Q8_0 解码器，2.17 GB | [直接下载](https://modelscope.cn/models/ggml-org/Qwen3-ASR-1.7B-GGUF/resolve/master/Qwen3-ASR-1.7B-Q8_0.gguf) | [直接下载](https://huggingface.co/ggml-org/Qwen3-ASR-1.7B-GGUF/resolve/3b2c29585c2180452ccb14d3b6b58127f352400d/Qwen3-ASR-1.7B-Q8_0.gguf) |
| Qwen3-4B-Instruct-2507 Q8_0 校正模型，4.28 GB | [直接下载](https://modelscope.cn/models/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/master/Qwen3-4B-Instruct-2507-Q8_0.gguf) | [直接下载](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q8_0.gguf) |

手动下载时请对照[文件名和安装路径](../models/README.md)。ASR 解码器需要改名，两个 ONNX 编码器也必须保留。[GitHub 分卷](https://github.com/sjfeng1999/CapsWriter-Offline/releases/tag/models-q8-v1) 附有校验清单。

## 智能热词与口语重复

- [智能热词](热词功能如何使用.md) 默认启用。服务端的 `hot.txt` 已预置编译器、硬件和开发常用词，可以继续添加词语与别名。Qwen 只对命中候选的位置做第二次解码，复用音频特征。空词表也可以正常听写。
- **口语重复**只处理 Qwen 麦克风的最终结果。程序先查找连续重复或逗号隔开的 1 至 4 字中文片段，排除引号内文本、数字、部分易混叠词和否定词。遇到超过四处候选时整句保留。首次需要判断时才加载 4B 指令模型。
- 程序对比原句与少一次重复的写法，按模型在两种写法分歧处的分数作出保守选择。只能在候选处删除一次，无法添加或改写其他词。例子包括将“我我想看看”改为“我想看看”，保留“我想想再说”。模型看的是本次文字，无法听出实际停顿或强调，可能漏掉卡壳或误删。
- 文件转录保留口语重复。需要逐字记录或显存紧张时，将 `config_server.py` 中的 `correct_repetitions` 设为 `False`。缺少校正权重时自动跳过，补装后请重启服务端。
- 默认使用 Vulkan 加速两个 GGUF 模型，ONNX 编码器默认运行在 CPU。若驱动不兼容，将 `Qwen3ASRGGUFArgs.llm_use_gpu` 设为 `False` 后重启。模型加载后会常驻，首次触发会多花一些时间。权重文件大小不能代替显存峰值实测。

客户端默认关闭麦克风录音和听写日记归档。在 `config_client.py` 中设 `save_audio = True` 可开启。日志可能包含识别文字。仅在本机使用时，可以把服务端的 `ServerConfig.addr` 改为 `127.0.0.1`。云端 LLM 角色默认关闭。

## 小样本验证

在 Linux CPU 上使用 15 条 FLEURS 普通话录音，共 445 个参考汉字，比较同一听写流程在口语校正前后的结果。Q8_0 解码器搭配原 ONNX 编码器，未加入个人热词。按[原有的汉字统计方法](中文优先听写.md)计算，校正前 9 处差异，校正后 6 处。两处修改分别为“大气大气条件”改成“大气条件”和“转转送到”改成“转送到”。这批录音曾用于开发，结果只作回归参考。尚未在 Windows AMD 桌面上验证驱动兼容性和交互延迟。
