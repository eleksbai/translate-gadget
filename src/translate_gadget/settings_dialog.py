"""设置对话框 - 选择翻译引擎并配置其参数、快捷键与调试项"""

import textwrap

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from translate_gadget.translator import (
    PROVIDER_SPECS,
    create_translator,
    missing_required_fields,
)
from translate_gadget.worker import TranslateWorker

# 连接测试用的固定样本，中英方向与主流程一致，只验证凭证与网络能不能跑通
TEST_SAMPLE = "你好，世界"

# 状态行可见宽度（像素）：译文或接口报错可能很长，可见部分缩略到一行，
# 全文交给悬浮提示，避免标签撑宽对话框把保存/取消按钮挤出去
STATUS_VISIBLE_WIDTH = 240
# 悬浮提示的折行宽度（字符），不折行的超长单行会被屏幕裁掉
STATUS_TOOLTIP_WIDTH = 80


class SettingsDialog(QDialog):
    """设置对话框

    配置字段完全由 PROVIDER_SPECS 声明驱动：切换引擎时按该引擎的字段清单
    重建表单，已输入但未保存的内容缓存在 _draft 中，切回时自动恢复。
    """

    def __init__(self, config_manager, parent=None) -> None:
        super().__init__(parent)
        self.config_manager = config_manager
        self._edits: dict[str, QLineEdit] = {}
        self._draft: dict[tuple[str, str], str] = {}
        self._saved_values: dict[str, dict[str, str]] = {}
        # 当前表单所属引擎；信号触发时 combo 已指向新引擎，不能直接用它归档
        self._form_provider: str | None = None
        self._worker: TranslateWorker | None = None
        self.setWindowTitle("设置")
        self.setMinimumWidth(400)
        self._setup_ui()
        self._load_config()

    def _setup_ui(self) -> None:
        """初始化对话框布局"""
        layout = QVBoxLayout(self)

        # 引擎选择
        provider_form = QFormLayout()
        self.provider_combo = QComboBox()
        for spec in PROVIDER_SPECS.values():
            self.provider_combo.addItem(spec.label, spec.name)
        provider_form.addRow("翻译引擎:", self.provider_combo)
        layout.addLayout(provider_form)

        # 引擎参数（按所选引擎动态生成）
        self.fields_form = QFormLayout()
        layout.addLayout(self.fields_form)

        # 调试选项
        debug_group = QGroupBox("调试")
        debug_layout = QVBoxLayout()
        self.show_border_cb = QCheckBox("显示采样区域边界")
        debug_layout.addWidget(self.show_border_cb)
        self.log_api_cb = QCheckBox("打印 API 请求/响应日志（DEBUG）")
        debug_layout.addWidget(self.log_api_cb)
        debug_group.setLayout(debug_layout)
        layout.addWidget(debug_group)

        # 按钮区域
        btn_layout = QHBoxLayout()

        self.test_btn = QPushButton("测试连接")
        self.test_btn.clicked.connect(self._test_connection)
        btn_layout.addWidget(self.test_btn)

        self.status_label = QLabel()
        btn_layout.addWidget(self.status_label)

        btn_layout.addStretch()

        self.save_btn = QPushButton("保存")
        self.save_btn.clicked.connect(self._save_config)
        btn_layout.addWidget(self.save_btn)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        layout.addLayout(btn_layout)

    def current_provider(self) -> str:
        """当前下拉框选中的引擎名"""
        return self.provider_combo.currentData()

    def _rebuild_form(self, provider: str) -> None:
        """按引擎声明重建参数输入行"""
        while self.fields_form.count():
            item = self.fields_form.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 先 hide 再 deleteLater：延迟删除要到事件循环下一轮才生效，
                # 不隐掉会让上一个引擎的行残留在原位当幽灵
                widget.hide()
                widget.deleteLater()
        self._edits = {}

        spec = PROVIDER_SPECS[provider]
        saved = self._saved_values.get(provider, {})
        for field in spec.fields:
            edit = QLineEdit()
            edit.setPlaceholderText(field.placeholder or field.default)
            # 所有字段一律明文显示，便于核对长串凭证；field.secret 只决定是否加密落盘
            initial = self._draft.get((provider, field.key), saved.get(field.key, field.default))
            edit.setText(initial)
            self.fields_form.addRow(f"{field.label}:", edit)
            self._edits[field.key] = edit

        # 参数行下面挂一行该引擎的官方接口文档链接：只给 QLabel 一个控件时
        # 它会跨满整行，openExternalLinks 把打开动作交给系统浏览器
        if spec.docs_url:
            link = QLabel(f'<a href="{spec.docs_url}">{spec.docs_label} ↗</a>')
            link.setTextFormat(Qt.TextFormat.RichText)
            link.setToolTip(spec.docs_url)
            link.setOpenExternalLinks(True)
            self.fields_form.addRow(link)

        self._form_provider = provider

    def _flush_draft(self) -> None:
        """把表单内容归档到它所属引擎的草稿，避免切换引擎时丢失输入"""
        if self._form_provider is None:
            return
        for key, edit in self._edits.items():
            self._draft[(self._form_provider, key)] = edit.text().strip()

    def _on_provider_changed(self) -> None:
        self._flush_draft()
        self._rebuild_form(self.current_provider())

    def _form_values(self, provider: str) -> dict[str, str]:
        """取某引擎当前表单的值（草稿优先，其次已保存值）"""
        spec = PROVIDER_SPECS[provider]
        saved = self._saved_values.get(provider, {})
        return {
            field.key: self._draft.get((provider, field.key), saved.get(field.key, field.default))
            for field in spec.fields
        }

    def _load_config(self) -> None:
        """从 ConfigManager 加载当前配置到表单"""
        provider = self.config_manager.load_current_provider()
        index = self.provider_combo.findData(provider)
        self.provider_combo.setCurrentIndex(index if index >= 0 else 0)

        # 预读全部引擎的配置，切换引擎时可直接展示各自已保存的值
        for name in PROVIDER_SPECS:
            self._saved_values[name] = self.config_manager.load_provider_values(name)
        self._rebuild_form(self.current_provider())
        # 初始索引设置完成后再连接，避免构建阶段回调读到未就绪的表单
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)

        debug_cfg = self.config_manager.load_debug_config()
        self.show_border_cb.setChecked(debug_cfg.get("show_sample_border", False))
        self.log_api_cb.setChecked(debug_cfg.get("log_api", False))

    def _save_config(self) -> None:
        """保存表单内容到 ConfigManager"""
        self._flush_draft()
        for provider, spec in PROVIDER_SPECS.items():
            values = {
                field.key: self._draft[(provider, field.key)]
                for field in spec.fields
                if (provider, field.key) in self._draft
            }
            if values:
                self.config_manager.save_provider_values(provider, values)
        self.config_manager.save_current_provider(self.current_provider())
        self.config_manager.save_debug_config(
            show_sample_border=self.show_border_cb.isChecked(),
            log_api=self.log_api_cb.isChecked(),
        )
        self.accept()

    # ── 连接测试 ────────────────────────────────────

    def _test_connection(self) -> None:
        """用当前表单里的配置（不必先保存）发一次真实翻译请求"""
        self._flush_draft()
        provider = self.current_provider()
        values = self._form_values(provider)

        missing = missing_required_fields(provider, values)
        if missing:
            self._set_status("配置不完整：" + "、".join(missing) + " 未填写", ok=False)
            return
        translator = create_translator(provider, values)
        if translator is None:
            self._set_status("无法创建翻译器，请检查配置", ok=False)
            return

        self.test_btn.setEnabled(False)
        self.test_btn.setText("测试中…")
        self._set_status("正在测试…", ok=None)
        self._worker = TranslateWorker(translator, TEST_SAMPLE, "zh", "en", parent=self)
        self._worker.finished.connect(lambda text: self._on_test_done(True, text))
        self._worker.error.connect(lambda message: self._on_test_done(False, message))
        self._worker.start()

    def _on_test_done(self, ok: bool, detail: str) -> None:
        self.test_btn.setEnabled(True)
        self.test_btn.setText("测试连接")
        self._set_status(f"连接成功：{detail}" if ok else f"连接失败：{detail}", ok=ok)

    def _set_status(self, text: str, ok: bool | None) -> None:
        """可见区单行省略号截断，全文放悬浮提示里展示"""
        metrics = QFontMetrics(self.status_label.font())
        self.status_label.setText(
            metrics.elidedText(
                " ".join(text.split()), Qt.TextElideMode.ElideRight, STATUS_VISIBLE_WIDTH
            )
        )
        # 逐行折行以保留原文换行（多行译文在提示里依然分行）
        wrapped = "\n".join(textwrap.fill(line, STATUS_TOOLTIP_WIDTH) for line in text.splitlines())
        self.status_label.setToolTip(wrapped or text)
        color = {True: "#2e7d32", False: "#c62828"}.get(ok, "#888888")
        self.status_label.setStyleSheet(f"color: {color};")

    def done(self, result: int) -> None:
        """关闭对话框前等测试线程收尾，避免线程对象先于线程被析构"""
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(5000)
        super().done(result)
