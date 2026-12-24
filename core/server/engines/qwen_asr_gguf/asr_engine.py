# coding=utf-8
from functools import partial
from pathlib import Path
import numpy as np
from typing import Optional, List
from .inference.asr import QwenASREngine as QwenInternalEngine
from .inference.schema import ASREngineConfig
from .hotwords import HotwordIndex, confirmed_text, confirm_edit
from . import logger
from ..base import BaseASREngine, RecognitionStream, EngineCapabilities
from ..language import get_language, ENGINE_QWEN_ASR
from ...state import console


class QwenASRStream(RecognitionStream):
    """Qwen-ASR 识别流结构"""
    def __init__(self, sample_rate=16000):
        super().__init__(sample_rate)
        self.audio_data = None
        self.confirm_edit = None

    def accept_waveform(self, sample_rate, audio):
        self.sample_rate = sample_rate
        self.audio_data = audio.astype(np.float32)


class QwenASREngine(BaseASREngine):
    """Qwen-ASR 推理引擎适配器，实现与 FunASREngine 类似的接口"""

    def __init__(self, config: ASREngineConfig):
        super().__init__(config)
        self.engine = QwenInternalEngine(config)
        self._hotwords = HotwordIndex(Path("hot.txt"))
        provider = self.engine.encoder.sess_be.get_providers()[0]
        status = f"音频编码器  {provider}\n语音识别    {self.engine.model.info}"
        console.print(status, markup=False)
        logger.info(status)

    @property
    def capabilities(self) -> List[EngineCapabilities]:
        """声明具备的能力"""
        return [
            EngineCapabilities.ASR,
            EngineCapabilities.PUNC,
            EngineCapabilities.SMART_HOTWORDS,
        ]

    def create_stream(self, hotwords: Optional[str] = None) -> QwenASRStream:
        """创建识别流"""
        return QwenASRStream()

    def decode_stream(
        self, 
        stream: QwenASRStream, 
        context: Optional[str] = None,
        language: Optional[str] = None,
        temperature: float = 0.0,
        **kwargs
    ):
        """
        解码识别流
        """
        if stream.audio_data is None:
            return

        sr = 16000
        audio_data = stream.audio_data
        
        # 如果长度超过了最大限制，则截断
        max_samples = int(self.config.chunk_size * sr)
        if len(audio_data) > max_samples:
            audio_data = audio_data[:max_samples]

        audio_embd, _ = self.engine.encoder.encode(audio_data)
        mapped_lang = get_language(ENGINE_QWEN_ASR, language) if language else None

        def prompt(hints):
            return self.engine._build_prompt_embd(audio_embd, "", hints, mapped_lang)

        initial = self.engine._safe_decode(
            prompt(context), prefix_text="", rollback_num=5, is_last_chunk=True,
            temperature=temperature, streaming=False,
        )
        stream.result.text = initial.text
        threshold = kwargs.get("hotword_threshold")
        if threshold is None or not initial.text.strip() or initial.is_aborted:
            return

        def review(hints):
            features = prompt(f"{context}\n{hints}" if context else hints)
            if len(features) + len(initial.stable_tokens) + 1 > self.config.n_ctx:
                return ""
            second = self.engine._decode(
                features, prefix_text="", rollback_num=5, is_last_chunk=True,
                temperature=0.0, streaming=False,
            )
            return "" if second.is_aborted else second.text

        try:
            candidates = self._hotwords.candidates(initial.text, threshold)
            if candidates:
                words = list(dict.fromkeys(m.hotword for m in candidates))
                stream.result.text = confirmed_text(initial.text, review("、".join(words)), candidates)
                logger.debug("热词复核候选数 %d，采纳修改 %s", len(words), stream.result.text != initial.text)

            stream.confirm_edit = partial(
                confirm_edit, segment=stream.result.text, index=self._hotwords, review=review
            )
        except Exception:
            logger.warning("热词复核失败，保留首次识别结果", exc_info=True)

    def cleanup(self):
        """释放资源"""
        self.engine.shutdown()

