"""把一次异步翻译调用搬到独立线程里执行的通用 Worker"""

import asyncio

from PySide6.QtCore import QThread, Signal

from translate_gadget.translator import TranslatorBase


class TranslateWorker(QThread):
    """在独立线程的事件循环中运行 async translate，避免阻塞 UI

    翻译器接口是异步的，而 Qt 主线程不跑事件循环，因此每次调用都新开一个循环；
    Worker 归属调用方持有（主线程必须留在 self._worker 上，否则线程对象会被回收）。
    """

    finished = Signal(str)
    error = Signal(str)

    def __init__(
        self,
        translator: TranslatorBase,
        text: str,
        source_lang: str,
        target_lang: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._translator = translator
        self._text = text
        self._source_lang = source_lang
        self._target_lang = target_lang

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            result = loop.run_until_complete(
                self._translator.translate(self._text, self._source_lang, self._target_lang)
            )
        except Exception as exc:
            self.error.emit(str(exc))
        else:
            self.finished.emit(result)
        finally:
            loop.close()
