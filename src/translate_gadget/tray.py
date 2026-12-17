"""系统托盘图标与右键菜单"""

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from translate_gadget.utils import ICON_PATH


class TrayIcon(QSystemTrayIcon):
    """系统托盘图标"""

    def __init__(
        self,
        on_settings=None,
        on_quit=None,
        on_toggle_visible=None,
        is_visible=None,
        on_content=None,
        on_toggle_autostart=None,
        is_autostart=None,
    ) -> None:
        """
        Args:
            on_settings: 点击「设置」的回调
            on_quit: 点击「退出」的回调
            on_toggle_visible: 勾选「显示主窗口」的回调，参数为是否显示
            is_visible: 查询主窗口当前是否可见，用于同步菜单勾选状态
            on_content: 点击「内容翻译」的回调，每次点击新建一个翻译弹窗
            on_toggle_autostart: 勾选「开机启动」的回调，参数为是否启用，返回是否改成功
            is_autostart: 查询系统启动项当前状态；不传则菜单里不出现该选项
        """
        super().__init__()
        self._on_settings = on_settings
        self._on_quit = on_quit
        self._on_toggle_visible = on_toggle_visible
        self._is_visible = is_visible
        self._on_content = on_content
        self._on_toggle_autostart = on_toggle_autostart
        self._is_autostart = is_autostart
        self._visible_action: QAction | None = None
        self._autostart_action: QAction | None = None

        # 使用自定义图标
        self.setIcon(QIcon(ICON_PATH))
        self.setToolTip("Translate Gadget")

        self._setup_menu()

    def _setup_menu(self) -> None:
        """创建右键菜单"""
        menu = QMenu()

        # 勾选即显示，取消勾选即隐藏主窗口
        self._visible_action = QAction("显示主窗口", menu)
        self._visible_action.setCheckable(True)
        self._visible_action.setChecked(True)
        self._visible_action.toggled.connect(self._handle_toggle_visible)
        menu.addAction(self._visible_action)

        # 弹窗自带关闭按钮、可开多个，因此不做成勾选态
        content_action = QAction("内容翻译", menu)
        content_action.triggered.connect(self._handle_content)
        menu.addAction(content_action)

        settings_action = QAction("设置", menu)
        settings_action.triggered.connect(self._handle_settings)
        menu.addAction(settings_action)

        # 并非所有平台都能可靠登记启动项，不支持时调用方不传 is_autostart，菜单里就不出现该项
        if self._is_autostart is not None:
            self._autostart_action = QAction("开机启动", menu)
            self._autostart_action.setCheckable(True)
            self._autostart_action.setChecked(bool(self._is_autostart()))
            self._autostart_action.toggled.connect(self._handle_toggle_autostart)
            menu.addAction(self._autostart_action)

        menu.addSeparator()

        quit_action = QAction("退出", menu)
        quit_action.triggered.connect(self._handle_quit)
        menu.addAction(quit_action)

        # 弹出前按真实状态同步勾选（如窗口被其他方式隐藏、启动项被系统设置改动）
        menu.aboutToShow.connect(self._sync_state)

        self.setContextMenu(menu)

    def _sync_state(self) -> None:
        """同步各勾选项的状态，同步过程不触发切换逻辑"""
        if self._is_visible is not None:
            self._set_checked(self._visible_action, bool(self._is_visible()))
        if self._is_autostart is not None:
            self._set_checked(self._autostart_action, bool(self._is_autostart()))

    @staticmethod
    def _set_checked(action: QAction | None, checked: bool) -> None:
        if action is None:
            return
        action.blockSignals(True)
        action.setChecked(checked)
        action.blockSignals(False)

    def _handle_toggle_visible(self, checked: bool) -> None:
        if self._on_toggle_visible is not None:
            self._on_toggle_visible(checked)

    def _handle_toggle_autostart(self, enabled: bool) -> None:
        if self._on_toggle_autostart is None:
            return
        if self._on_toggle_autostart(enabled):
            return
        # 系统侧没改成，勾选就得退回去，否则菜单在说谎
        self._set_checked(self._autostart_action, not enabled)
        self.showMessage(
            "开机启动",
            "修改系统启动项失败，请检查目录权限或手动配置",
            QSystemTrayIcon.MessageIcon.Warning,
            5000,
        )

    def _handle_content(self) -> None:
        if self._on_content is not None:
            self._on_content()

    def _handle_settings(self) -> None:
        if self._on_settings is not None:
            self._on_settings()

    def _handle_quit(self) -> None:
        if self._on_quit is not None:
            self._on_quit()
