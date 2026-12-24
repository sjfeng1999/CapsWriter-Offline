# CapsWriter 中文听写版

本分支保留上游 Windows x64 启动程序，使用外部 Python 源码实现智能热词和本地口语校正。校正和识别共用 llama.cpp 运行库，无需另外启动推理服务。

## 第一次安装

- **下载程序**　从 [Windows 发布页](https://github.com/sjfeng1999/CapsWriter-Offline/releases/latest) 选择 `CapsWriter-ZH-Win64.zip`。解压到可写的新目录，双击 `download-models.cmd`。
- **从 Git 安装**　克隆 [sjfeng1999/CapsWriter-Offline](https://github.com/sjfeng1999/CapsWriter-Offline) 后，在仓库根目录双击 `setup-windows.cmd`。它会校验官方 20260914 运行包，只提取两个启动程序、内部依赖和 llama.cpp 库，随后安装模型。需要 Windows 自带的 curl、tar 和 PowerShell。
- **从 zh-v2.6.3 或 zh-v2.6.4 升级服务端**　退出服务端，将 [CapsWriter-Server.zip](https://github.com/sjfeng1999/CapsWriter-Offline/releases/download/zh-v2.6.5/CapsWriter-Server.zip) 解压到 `start_server.exe` 所在目录，允许覆盖 `core/server` 下的 Python 文件，然后重新启动服务端。这个包保留模型、配置、热词和客户端。如果自行改过服务端源码，请先备份。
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

## 整句语义校正

中文和中英混合听写默认使用本地 Qwen3-4B-Instruct-2507 Q8_0。麦克风松键后，它会读本次拼接完成的文字，不需要手动提供上下文。它不读取应用窗口或之前的听写，也不调用云端。文件转录和中途回显不经过 4B 校正。

1. Qwen3-ASR 先识别语音，按[智能热词](热词功能如何使用.md)设置复核服务端 `hot.txt` 的候选。
2. **整句语义校正**会检查含汉字且长度至少为 4 个字符的结果。模型先读完整原句，再批量比较各位置的原词和候选词。候选必须是模型首选且分数领先至少 6 个 logit。中文只接受等长、拼音相同（忽略声调）、只改一字的词。例如“修改配制文件”可改为“修改配置文件”，“配制溶液”可以保留。
3. 开启智能热词时，4B 还能从语境推测漏掉的英文术语，即使没有填写对应别名。程序用候选词和附近几个字提示 Qwen3-ASR 复核原音，只有对应位置确认且其他文字一致时才修改。例如“我用酷达编程”可改为“我用 CUDA 编程”。在长听写中，仅末段仍有可用于复核的音频特征。
4. **口语重复校正**单独判断是否删除一次重复。它只检查重复的 1 至 4 字中文片段，允许中间有逗号或空格。超过四处候选时跳过这一步。它可以将“我我想看看”改为“我想看看”，保留“我想想再说”。

两种校正共享一份 4B 权重，分别缓存固定提示。整句校正跳过引号、反引号包围的内容，并限制数字和否定词的改动。一次最多采纳三处，其中英文术语最多复核一处。整句超出 2048 token 的输入及评分预算时跳过。它不能自动恢复所有漏词、区分所有同音人名或理解实际停顿，仍可能误改。普通中文每次会增加评分耗时，术语复核还会增加一次语音解码。服务端日志中的“整句语义校正完成”包含是否修改及耗时。

在 `config_server.py` 的 `ServerConfig` 中设置以下两项，保存后重启服务端。旧配置缺少 `correct_semantics` 时沿用 `correct_repetitions` 的值。缺少校正权重或无法加载时仍可听写。

| 整句校正 `correct_semantics` | 重复校正 `correct_repetitions` | 行为 |
| --- | --- | --- |
| `True` | `True` | 默认，单次统一处理上下文数字规范、同音/术语纠错与口语卡壳去重（自动绕开正则数字替换） |
| `False` | `True` | 仅做口语卡壳去重与上下文数字规范 |
| `True` | `False` | 做同音/术语纠错与上下文数字规范，保留口语重复 |
| `False` | `False` | 不加载 4B，保留原有 ASR、热词流程与规则 ITN |

默认使用 Vulkan 加速两个 GGUF 模型，ONNX 编码器默认运行在 CPU。若驱动不兼容，将 `Qwen3ASRGGUFArgs.llm_use_gpu` 设为 `False` 后重启。模型加载后会常驻，首次触发会多花一些时间。权重文件大小不能代替显存峰值实测。

客户端默认关闭麦克风录音和听写日记归档。在 `config_client.py` 中设 `save_audio = True` 可开启。日志可能包含识别文字。仅在本机使用时，可以把服务端的 `ServerConfig.addr` 改为 `127.0.0.1`。云端 LLM 角色默认关闭。

## Radeon 780M 与校正模型预加载

Ryzen 7 PRO 8840U 的 Radeon 780M 与 CPU 共用系统内存。任务管理器中的共享 GPU 内存额度也占用系统内存。服务端启动时会显示 ONNX 执行提供程序、GGUF 模型名、量化格式和每个模型实际分配到 GPU 的层数。驱动可能把核显显示为 `AMD Radeon(TM) Graphics`。

在 `config_server.py` 的 `ServerConfig` 中设置 `preload_correction_model`，修改后重启服务端。旧配置没有这个字段时使用 `'auto'`。

| 取值 | 启动行为 |
| --- | --- |
| `'auto'` | Windows 检测到 8840U 或 macOS 检测到 Apple Silicon，且主模型就绪后仍有至少 8 GiB 可用系统内存时预加载。其他情况按需加载。 |
| `True` | 在服务端就绪前加载 4B 模型并预热。启动需要多等一会儿，首次校正时不用再加载模型。 |
| `False` | 首次需要语义校正或卡壳判断时加载。加载后仍会常驻。 |

8 GiB 是为约 4 GiB 的 Q8 权重、推理缓冲和桌面应用预留空间的经验值。若想一直省下校正模型的内存，可将上面两个校正开关都设为 `False`。预加载失败时仍可听写并自动回退规则 ITN。校正模型复用固定说明和示例的 KV 缓存，并通过原文草稿并行校验解码降低延迟，每次整理后移除当前语句。查看 `logs/server_latest.log` 中的“听写校正完成”可了解本机校正耗时。

## 小样本验证

在 Linux CPU 上对 25 条 FLEURS 普通话录音的 Q8 听写结果做对照，共 746 个参考汉字。关闭 4B 时有 12 处汉字差异，只做卡壳校正和同时开启整句校正时均有 9 处。语义校正在这批样本上未额外改变文字。另用合成语音和手工错字检查术语及同音词，包含开发时使用的句子，无法据此推算日常准确率。

### 旧版卡壳校正基线

在 Linux CPU 上使用 15 条 FLEURS 普通话录音，共 445 个参考汉字，比较同一听写流程在口语校正前后的结果。Q8_0 解码器搭配原 ONNX 编码器，未加入个人热词。按[原有的汉字统计方法](中文优先听写.md)计算，校正前 9 处差异，校正后 6 处。两处修改分别为“大气大气条件”改成“大气条件”和“转转送到”改成“转送到”。这批录音曾用于开发，结果只作回归参考。尚未在 Windows AMD 桌面上验证驱动兼容性和交互延迟。
