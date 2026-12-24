"""从本次 llama.cpp 模型加载的回调中提取实际设备和量化信息。"""
import re
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class ModelInfo:
    use_gpu: bool
    name: str = "GGUF"
    quantization: str = "量化格式未知"
    devices: dict[str, str] = field(default_factory=dict)
    layers: dict[int, str] = field(default_factory=dict)

    def observe(self, message: str) -> None:
        if match := re.search(r": general\.name\s*=\s*(.+)", message):
            self.name = match[1]
        elif match := re.search(r": file type\s*=\s*(.+)", message):
            self.quantization = match[1]
        elif match := (
            re.search(r": using device (\S+) \((.+)\) \([^)]*\) - ", message)
            or re.search(r": using device (\S+) \((.+)\) - ", message)
        ):
            self.devices[match[1]] = match[2]
        elif match := re.search(r"layer\s+(\d+) assigned to device ([^,\s]+)", message):
            self.layers[int(match[1])] = match[2]

    def __str__(self) -> str:
        # b10621 在纯 CPU 路径也可能打印 offloaded N/N，按逐层设备分配统计。
        names = dict.fromkeys(self.layers.values()) or self.devices
        devices = "、".join(f"{d} ({self.devices[d]})" if d in self.devices else d for d in names)
        if not devices:
            devices = "设备未报告" if self.use_gpu else "CPU"
        layers = ""
        if self.layers:
            gpu = sum(d != "CPU" for d in self.layers.values())
            layers = f" · GPU 层数 {gpu}/{len(self.layers)}"
        return f"{self.name} · {self.quantization} · {devices}{layers}"


loading_model: ContextVar[ModelInfo | None] = ContextVar("loading_model", default=None)
