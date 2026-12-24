# coding: utf-8
"""
文本格式化处理器

负责对识别出的原始文本进行后期处理，如标点补全、ITN转换等。
"""

from core.tools.chinese_itn import chinese_to_num
from core.tools.format_tools import adjust_space
from config_server import ServerConfig as Config
from . import logger


class TextFormatter:
    """
    文本格式化处理器
    
    整合多种文本处理工具，提供统一的格式化接口。
    """
    def __init__(self, punc_model=None):
        """
        初始化格式化器
        
        Args:
            punc_model: 标点预测模型实例（可选）
        """
        self.punc_model = punc_model

    def format(self, text: str, *, format_num: bool | None = None) -> str:
        """
        对输入文本应用一组格式化规则

        流程：
        1. 自动补全标点符号 (punc_model.punctuate)
        2. 处理 ITN (中文数字转阿拉伯数字；已由大模型按上下文处理时跳过)
        3. 调整中英文/数字间的空格 (adjust_space)
        
        Args:
            text: 原始待处理文本
            format_num: 显式覆盖规则 ITN 开关；None 时沿用 Config.format_num

        Returns:
            处理完成的格式化文本
        """
        if not text:
            return ""

        # 1. 增加标点
        if self.punc_model:
            try:
                # 调用标准化 PuncEngine 接口
                text = self.punc_model.punctuate(text)
            except Exception as e:
                logger.warning(f"标点补全失败: {e}")

        # 2. 中文数字转阿拉伯数字（未经过大模型上下文处理时的规则回退）
        apply_num = Config.format_num if format_num is None else format_num
        if apply_num:
            try:
                text = chinese_to_num(text)
            except Exception as e:
                logger.warning(f"ITN 转换失败: {e}")
        
        # 3. 调整中英文空格（ITN 之后，中英边界清晰，一次调整到位）
        if Config.format_spell:
            text = adjust_space(text)

        return text
