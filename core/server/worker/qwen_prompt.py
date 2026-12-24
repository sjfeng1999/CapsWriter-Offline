"""本地 Qwen 校正任务共享权重，各自缓存固定的对话前缀。"""
import ctypes

import numpy as np

CONTEXT_SIZE = 2048


class CachedPrompt:
    def __init__(self, model, instruction, examples):
        from ..engines.llama import llama

        self.model = model
        self.context = llama.LlamaContext(model, n_ctx=CONTEXT_SIZE, n_batch=CONTEXT_SIZE)
        history = f"<|im_start|>system\n{instruction}<|im_end|>\n"
        for source, target in examples:
            history += f"<|im_start|>user\n{source}<|im_end|>\n<|im_start|>assistant\n{target}<|im_end|>\n"
        self.prefix = model.tokenize(history + "<|im_start|>user\n")
        self.suffix = model.tokenize("<|im_end|>\n<|im_start|>assistant\n")
        self.prefix_cached = self._decode(self.prefix)

    def _decode(self, tokens, outputs=1) -> bool:
        from ..engines.llama import llama

        # llama_batch_get_one 借用输入内存，直到 decode 返回前需保留数组。
        buf = (llama.llama_token * len(tokens))(*tokens)
        batch = llama.llama_batch_get_one(buf, len(tokens))
        if outputs > 1:
            flags = (ctypes.c_int8 * len(tokens))()
            flags[-outputs:] = [1] * outputs
            batch.logits = flags
        if self.context.decode(batch) == 0:
            return True
        self.context.clear_kv_cache()
        self.prefix_cached = False
        return False

    def _logits(self, index=-1):
        from ..engines.llama import llama

        return np.ctypeslib.as_array(
            self.context.get_logits_ith(index), shape=(llama.llama_vocab_n_tokens(self.model.vocab),)
        )

    def _restore(self):
        if self.prefix_cached:
            self.prefix_cached = self.context.keep_prefix(len(self.prefix))
