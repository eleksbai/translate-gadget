"""工具函数模块"""

import re


def detect_language(text: str) -> str:
    """
    检测输入文本的主要语言方向

    按计量单位判定：中文字符逐个计数，英文按单词计数，
    中文字符多则判定为中文，英文单词多则判定为英文。

    Args:
        text: 待检测的文本

    Returns:
        语言代码：'zh' 表示中文，'en' 表示英文
    """
    chinese_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    english_words = len(re.findall(r"[a-zA-Z]+", text))

    if chinese_chars == 0 and english_words == 0:
        return "en"
    if chinese_chars >= english_words:
        return "zh"
    return "en"
