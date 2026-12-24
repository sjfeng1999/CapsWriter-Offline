# 离线模型

推荐使用 Windows 程序包中的 `download-models.cmd`。下载工具按 `core/tools/weights.json` 校验每一份权重。已有相同文件会跳过，不覆盖其他版本。若只需口语校正，可以运行 `download-models.cmd correction`。下载完成后重启服务端。

| 用途 | 安装位置 | 来源 |
| --- | --- | --- |
| Qwen3-ASR-1.7B 编码器 | `models/Qwen3-ASR/Qwen3-ASR-1.7B/qwen3_asr_encoder_*.onnx` | [CapsWriter Models](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/models) 的 Q5_K 包中的两个 ONNX 文件 |
| Qwen3-ASR-1.7B 解码器 | `models/Qwen3-ASR/Qwen3-ASR-1.7B/qwen3_asr_llm.gguf` | [ggml-org Q8_0](https://huggingface.co/ggml-org/Qwen3-ASR-1.7B-GGUF/tree/3b2c29585c2180452ccb14d3b6b58127f352400d) |
| 普通话卡壳校正 | `models/Qwen3-4B-Instruct-2507/Qwen3-4B-Instruct-2507-Q8_0.gguf` | [Unsloth Q8_0](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/tree/a06e946bb6b655725eafa393f4a9745d460374c9) |

原模型为阿里巴巴 Qwen 团队的 [Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) 和 [Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)。权重遵循 [Apache 2.0](LICENSE-Qwen.txt)。本发布复用上述来源已转换或量化的文件，保留内容，按程序所需的路径命名和分卷。分卷不需要单独解压。GitHub 下载后应按编号顺序合并，再与清单的整文件 SHA-256 比较。
