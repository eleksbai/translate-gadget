"""内容翻译弹窗 - 左栏多行原文、右栏译文、翻译按钮，双栏随弹窗大小伸缩"""

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from translate_gadget.utils import detect_language
from translate_gadget.worker import TranslateWorker

logger = logging.getLogger(__name__)

# 输入栏初始尺寸按 4:3 取，整窗尺寸在此基础上加按钮行、栏间距与边距
PANE_WIDTH = 480
PANE_HEIGHT = PANE_WIDTH * 3 // 4
LAYOUT_MARGIN = 12
LAYOUT_SPACING = 8

PLACEHOLDER = "输入或粘贴要翻译的内容…"
RESULT_PLACEHOLDER = "译文显示在这里"
HINT_UNCONFIGURED = "未配置翻译服务，请在托盘菜单「设置」中配置"
BUTTON_TEXT = "翻译"
BUTTON_TEXT_BUSY = "翻译中…"


class ContentWindow(QDialog):
    """内容翻译弹窗

    走系统默认样式，与主小部件的取色悬浮风格无关：带标题栏，靠标题栏关闭，
    可拖动可缩放。每次从托盘菜单点击都新建一个独立实例。
    """

    def __init__(self, translator=None, parent=None) -> None:
        super().__init__(parent)
        self._translator = translator
        self._worker: TranslateWorker | None = None
        self.setWindowTitle("内容翻译")
        self._setup_ui()
        self._setup_shortcuts()

    def _setup_ui(self) -> None:
        """初始化界面布局"""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(LAYOUT_MARGIN, LAYOUT_MARGIN, LAYOUT_MARGIN, LAYOUT_MARGIN)
        outer.setSpacing(LAYOUT_SPACING)

        bar = QHBoxLayout()
        self.translate_btn = QPushButton(BUTTON_TEXT)
        self.translate_btn.clicked.connect(self._do_translate)
        bar.addWidget(self.translate_btn)
        bar.addStretch()
        outer.addLayout(bar)

        panes = QHBoxLayout()
        panes.setSpacing(LAYOUT_SPACING)
        self.input_edit = QPlainTextEdit()
        self.input_edit.setPlaceholderText(PLACEHOLDER)
        self.result_edit = QPlainTextEdit()
        self.result_edit.setReadOnly(True)
        self.result_edit.setPlaceholderText(RESULT_PLACEHOLDER)
        for edit in (self.input_edit, self.result_edit):
            panes.addWidget(edit)
        outer.addLayout(panes)

        # 初始尺寸让输入栏正好落在 4:3；两栏等分宽度，之后随窗口拉伸
        bar_height = self.translate_btn.sizeHint().height()
        chrome = LAYOUT_SPACING + 2 * LAYOUT_MARGIN
        self.resize(2 * PANE_WIDTH + chrome, PANE_HEIGHT + bar_height + chrome)

        self.input_edit.textChanged.connect(self._update_button_state)
        self._update_button_state()

    def _setup_shortcuts(self) -> None:
        """注册快捷键"""
        # 多行输入框里 Enter 是换行，翻译走 Ctrl+Enter
        seq = QKeySequence(Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_Return)
        QShortcut(seq, self).activated.connect(self._do_translate)

    def set_translator(self, translator) -> None:
        """换用设置页保存后重建的翻译器，凭证不全时为 None"""
        self._translator = translator
        hint = PLACEHOLDER if translator is not None else HINT_UNCONFIGURED
        self.input_edit.setPlaceholderText(hint)
        self._update_button_state()

    def show_and_focus(self) -> None:
        """显示弹窗并聚焦输入框"""
        self.show()
        self.activateWindow()
        self.raise_()
        self.input_edit.setFocus()

    # ── 翻译流程 ─────────────────────────────────────────

    def _update_button_state(self) -> None:
        """没内容或没配置翻译服务时禁用按钮，避免点了没反应"""
        if self.translate_btn.text() == BUTTON_TEXT_BUSY:
            return
        has_text = bool(self.input_edit.toPlainText().strip())
        self.translate_btn.setEnabled(has_text and self._translator is not None)

    def _do_translate(self) -> None:
        """触发翻译：检测语言方向 → 启动异步翻译线程"""
        text = self.input_edit.toPlainText().strip()
        if not text or self._translator is None:
            return
        # Ctrl+Enter 绕过了禁用状态的按钮：上一段没翻完就再起线程会丢掉旧 Worker
        if self._worker is not None and self._worker.isRunning():
            return

        source_lang = detect_language(text)
        target_lang = "en" if source_lang == "zh" else "zh"

        self.translate_btn.setEnabled(False)
        self.translate_btn.setText(BUTTON_TEXT_BUSY)
        self.result_edit.clear()

        # parent=self：线程由弹窗持有，翻译途中不被回收
        self._worker = TranslateWorker(
            self._translator, text, source_lang, target_lang, parent=self
        )
        self._worker.finished.connect(self._on_translate_done)
        self._worker.error.connect(self._on_translate_error)
        self._worker.start()

    def _on_translate_done(self, result: str) -> None:
        """翻译成功回调"""
        self._restore_button()
        self.result_edit.setPlainText(result)

    def _on_translate_error(self, error_msg: str) -> None:
        """翻译失败回调：失败原因直接落在译文栏，不用去翻终端日志"""
        self._restore_button()
        logger.warning("内容翻译失败: %s", error_msg)
        self.result_edit.setPlainText(f"翻译失败：{error_msg}")

    def _restore_button(self) -> None:
        self.translate_btn.setText(BUTTON_TEXT)
        self._update_button_state()

    def done(self, result: int) -> None:
        """关闭前等翻译线程收尾，避免线程对象先于线程被析构"""
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(5000)
        super().done(result)
