"""直接从源码树启动：python main.py

只负责把 src 挂到模块搜索路径上，程序逻辑全部在 translate_gadget 包内。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from translate_gadget import main  # noqa: E402

if __name__ == "__main__":
    main()
