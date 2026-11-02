"""工具函数模块"""

import re
from pathlib import Path

# 包内资源目录，保证从 PyPI 安装后（site-packages）依然能定位到文件
RESOURCE_DIR = Path(__file__).parent / "resources"

# 应用图标与托盘图标路径
ICON_PATH = str(RESOURCE_DIR / "icon.svg")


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
