"""主窗口模块 - 透明背景、置顶、穿透、可拖拽、动态取色"""

import logging

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QFontMetrics, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from translate_gadget.sampler import SAMPLE_MARGIN, BackgroundSampler
from translate_gadget.utils import detect_language
from translate_gadget.worker import TranslateWorker

logger = logging.getLogger(__name__)

# 输入框占位文案：未配置时明确提示去设置页，避免按下回车毫无响应
PLACEHOLDER = "Enter text to translate..."
PLACEHOLDER_UNCONFIGURED = "未配置翻译服务，按 F4 设置"


class MainWindow(QWidget, BackgroundSampler):
    """翻译主窗口"""

    def __init__(self, translator=None, config_manager=None, on_settings=None, parent=None) -> None:
        super().__init__(parent)
        self._translator = translator
        self._config_manager = config_manager
        self._on_settings = on_settings
        self._worker: TranslateWorker | None = None
        self._dragging = False
        self._drag_pos = QPoint()

        # 调试配置
        show_sample_border = False
        if config_manager:
            show_sample_border = config_manager.load_debug_config().get("show_sample_border", False)
        self.init_sampling(show_sample_border)

        self._setup_window_flags()
        self._setup_ui()
        self._setup_shortcuts()
        # 在输入框上安装事件过滤器，用于 Ctrl+左键拖拽窗口
        self.input_edit.installEventFilter(self)

    def _setup_window_flags(self) -> None:
        """配置窗口属性：无边框、置顶、透明"""
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # 确保窗口可以接收输入法事件
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)

    def paintEvent(self, event) -> None:
        """窗口本身不绘制背景；调试模式下绘制采样区边界指示线"""
        super().paintEvent(event)
        if not self.show_sample_border:
            return
        painter = QPainter(self)
        self.paint_sample_border(painter)
        painter.end()

    def showEvent(self, event) -> None:
        """窗口首次显示时启动颜色采样"""
        super().showEvent(event)
        self._adjust_input_width()
        self.start_sampling()

    def hideEvent(self, event) -> None:
        """窗口隐藏时暂停颜色采样，避免在不可见状态下持续抓屏"""
        self.stop_sampling()
        super().hideEvent(event)

    def _setup_ui(self) -> None:
        """初始化界面布局"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SAMPLE_MARGIN, SAMPLE_MARGIN, SAMPLE_MARGIN, SAMPLE_MARGIN)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        # 输入框
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText(self._placeholder())
        self.input_edit.returnPressed.connect(self._do_translate)
        self.input_edit.textChanged.connect(self._adjust_input_width)
        # 显式启用输入法支持， ubuntu 使用 ibus输入法
        # self.input_edit.setInputMethodHints(
        #     Qt.InputMethodHint.ImhNone | Qt.InputMethodHint.ImhPreferLatin
        # )
        layout.addWidget(self.input_edit)

        # 翻译结果区域（初始隐藏，只读单行，无边框全透明，文字可复制）
        self.result_label = QLineEdit()
        self.result_label.setReadOnly(True)
        self.result_label.setVisible(False)
        layout.addWidget(self.result_label)

        # 默认位置：屏幕左上角
        self._move_to_upper_left()
        # 初始化输入框宽度
        self._adjust_input_width()

    def _setup_shortcuts(self) -> None:
        """注册快捷键"""
        # F4 打开设置页面
        shortcut = QShortcut(QKeySequence(Qt.Key.Key_F4), self)
        shortcut.activated.connect(self._open_settings)

        # Ctrl+Enter 清空输入框和翻译结果
        clear_seq = QKeySequence(Qt.KeyboardModifier.ControlModifier | Qt.Key.Key_Return)
        clear_shortcut = QShortcut(clear_seq, self)
        clear_shortcut.activated.connect(self._clear_input)

    def _clear_input(self) -> None:
        """清空输入框和翻译结果"""
        # 保存当前窗口位置，避免清空后布局重算导致窗口偏移
        current_pos = self.pos()
        self.input_edit.clear()
        self.result_label.clear()
        self.result_label.setVisible(False)
        # result_label 隐藏后重新调整窗口尺寸，使窗口收缩到初始状态
        self._adjust_input_width()
        # 恢复窗口到原来的位置
        QTimer.singleShot(50, lambda: self.move(current_pos))

    def _open_settings(self) -> None:
        """打开设置对话框"""
        if self._on_settings is not None:
            self._on_settings()

    def set_translator(self, translator) -> None:
        """换用设置页保存后重建的翻译器，凭证不全时为 None"""
        self._translator = translator
        self.input_edit.setPlaceholderText(self._placeholder())

    def _placeholder(self) -> str:
        return PLACEHOLDER if self._translator is not None else PLACEHOLDER_UNCONFIGURED

    def _move_to_upper_left(self) -> None:
        """将窗口移动到屏幕左上角"""
        from PySide6.QtWidgets import QApplication

        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geometry = screen.availableGeometry()
        self.move(geometry.x(), geometry.y())

    def _adjust_input_width(self) -> None:
        """根据文本内容自动调整输入框宽度，保证内容完整展示"""
        text = self.input_edit.text() or self.input_edit.placeholderText()
        fm = QFontMetrics(self.input_edit.font())
        # 文本宽度 + 内边距(左右各4px) + 边框(左右各1px) + 余量
        text_width = fm.horizontalAdvance(text)
        padding = 4 * 2 + 1 * 2 + 8  # padding + border + 余量
        new_width = max(200, text_width + padding)
        self.input_edit.setFixedWidth(new_width)
        self.adjustSize()

    def _adjust_result_width(self) -> None:
        """根据翻译结果文本内容自动调整结果区域宽度"""
        text = self.result_label.text()
        if not text:
            self.result_label.setFixedWidth(0)
            return
        fm = QFontMetrics(self.result_label.font())
        text_width = fm.horizontalAdvance(text)
        padding = 4 * 2 + 1 * 2 + 8
        self.result_label.setFixedWidth(max(200, text_width + padding))
        self.adjustSize()

    def show_and_focus(self) -> None:
        """显示窗口并聚焦输入框（由热键回调调用）"""
        self.show()
        self.activateWindow()
        self.raise_()
        self.input_edit.setFocus()

    # ── 动态取色 ─────────────────────────────────────────

    def _apply_color_scheme(self) -> None:
        """把采样得到的背景色及其配套文字色应用到各个控件"""
        tc, hc = self.text_color, self.hint_color

        # 窗口本身不绘制背景（全透明），由 paintEvent 留空实现
        self.setStyleSheet("MainWindow { background-color: transparent; }")

        # 输入框：不透明背景（与采样区域颜色一致），无边框
        bg_r, bg_g, bg_b = self.bg_color
        panel_bg = f"rgb({bg_r},{bg_g},{bg_b})"
        input_style = (
            f"QLineEdit {{ background-color: {panel_bg}; border: none;"
            f" border-radius: 4px; padding: 4px; color: {tc}; }}"
            f"QLineEdit::placeholder {{ color: {hc}; }}"
        )
        self.input_edit.setStyleSheet(input_style)

        # 翻译结果区域：与输入框样式保持一致
        self.result_label.setStyleSheet(input_style)
        self._adjust_result_width()
        self.update()

        # 输入框：不透明背景（与采样区域颜色一致），无边框
        panel_bg = f"rgb({bg_r},{bg_g},{bg_b})"
        input_style = (
            f"QLineEdit {{ background-color: {panel_bg}; border: none;"
            f" border-radius: 4px; padding: 4px; color: {tc}; }}"
            f"QLineEdit::placeholder {{ color: {hc}; }}"
        )
        self.input_edit.setStyleSheet(input_style)

        # 翻译结果区域：与输入框样式保持一致
        self.result_label.setStyleSheet(input_style)
        self._adjust_result_width()
        self.update()

    # ── Ctrl+左键拖拽窗口 ─────────────────────────────────

    def eventFilter(self, obj, event) -> bool:
        """拦截输入框的鼠标事件：Ctrl+左键拖拽移动窗口，双击清空输入"""
        if obj is self.input_edit:
            # 确保输入法事件能够正常传递
            if event.type() in (
                QEvent.Type.InputMethod,
                QEvent.Type.InputMethodQuery,
                QEvent.Type.FocusIn,
                QEvent.Type.FocusOut,
                QEvent.Type.FocusAboutToChange,
            ):
                return super().eventFilter(obj, event)
            if event.type() == QEvent.Type.MouseButtonDblClick:
                self._clear_input()
                return True
            if event.type() == QEvent.Type.MouseButtonPress:
                if (
                    event.button() == Qt.MouseButton.LeftButton
                    and event.modifiers() & Qt.KeyboardModifier.ControlModifier
                ):
                    self._dragging = True
                    # 记录鼠标全局位置与窗口位置的偏移
                    self._drag_pos = event.globalPosition().toPoint() - self.pos()
                    return True  # 消费事件，不传给输入框
            elif event.type() == QEvent.Type.MouseMove and self._dragging:
                # 根据鼠标全局位置更新窗口位置
                self.move(event.globalPosition().toPoint() - self._drag_pos)
                return True
            elif event.type() == QEvent.Type.MouseButtonRelease:
                if self._dragging:
                    self._dragging = False
                    return True
        return super().eventFilter(obj, event)

    # ── 翻译流程 ─────────────────────────────────────────

    def _do_translate(self) -> None:
        """触发翻译：检测语言方向 → 启动异步翻译线程"""
        text = self.input_edit.text().strip()
        if not text or self._translator is None:
            return

        source_lang = detect_language(text)
        target_lang = "en" if source_lang == "zh" else "zh"

        self.input_edit.setEnabled(False)
        self.input_edit.setPlaceholderText("Translating...")

        self._worker = TranslateWorker(self._translator, text, source_lang, target_lang)
        self._worker.finished.connect(self._on_translate_done)
        self._worker.error.connect(self._on_translate_error)
        self._worker.start()

    def _on_translate_done(self, result: str) -> None:
        """翻译成功回调"""
        self.input_edit.setEnabled(True)
        self.input_edit.setPlaceholderText(self._placeholder())
        self.result_label.setText(result)
        self.result_label.setVisible(True)
        self._adjust_result_width()

    def _on_translate_error(self, error_msg: str) -> None:
        """翻译失败回调"""
        self.input_edit.setEnabled(True)
        self.input_edit.setPlaceholderText(self._placeholder())
        self.result_label.setText(f"Translation failed: {error_msg}")
        self.result_label.setVisible(True)
        self._adjust_result_width()
