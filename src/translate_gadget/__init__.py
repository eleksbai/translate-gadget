"""Translate Gadget - 桌面翻译小工具"""

from importlib.metadata import PackageNotFoundError, version

from translate_gadget.utils import ICON_PATH

# 版本号由 git tag 通过 hatch-vcs 推导，无需手工修改
try:
    __version__ = version("translate-gadget")
except PackageNotFoundError:  # 未安装（直接从源码树运行）时的兜底
    __version__ = "0.0.0"


def main() -> None:
    """程序入口，由 __main__.py 或 [project.scripts] 调用"""
    import logging
    import signal
    import sys

    from translate_gadget.translator import disable_proxy_env

    # 桌面工具始终直连：清掉环境里的代理设置，避免翻译请求被系统代理接管
    disable_proxy_env()

    # 恢复 Python 默认的 SIGINT 处理，确保 Ctrl+C 能够正确终止程序
    # Qt 事件循环会拦截系统信号，需要显式设置
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QDialog

    from translate_gadget import autostart
    from translate_gadget.config import ConfigManager
    from translate_gadget.content_window import ContentWindow
    from translate_gadget.settings_dialog import SettingsDialog
    from translate_gadget.translator import create_translator
    from translate_gadget.tray import TrayIcon
    from translate_gadget.window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Translate Gadget")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("TranslateGadget")
    app.setQuitOnLastWindowClosed(False)  # 关闭主窗口时不退出，由托盘控制

    # 设置应用图标（任务栏和窗口标题栏）
    app.setWindowIcon(QIcon(ICON_PATH))

    config_manager = ConfigManager()
    # 首次启动生成并保存本地主密钥（已存在则复用），用于加密存储 API 凭证
    config_manager.ensure_master_key()

    def apply_log_level(debug_cfg: dict) -> None:
        """按调试开关把包内 logger 调到 DEBUG，打印 API 请求/响应"""
        logging.getLogger("translate_gadget").setLevel(
            logging.DEBUG if debug_cfg.get("log_api", False) else logging.INFO
        )

    apply_log_level(config_manager.load_debug_config())

    def build_translator():
        """按当前配置的引擎创建翻译器，凭证缺失时返回 None"""
        provider = config_manager.load_current_provider()
        return create_translator(provider, config_manager.load_provider_values(provider))

    translator = build_translator()

    window = MainWindow(
        translator=translator,
        config_manager=config_manager,
    )
    # 内容翻译弹窗按托盘菜单点击逐个创建，这里持引用防止被回收
    content_windows: list[ContentWindow] = []

    # 设置对话框
    def show_settings():
        dialog = SettingsDialog(config_manager, window)
        result = dialog.exec()
        if result != QDialog.DialogCode.Accepted:
            return
        # 设置保存后按新的引擎与凭证重建翻译器：
        # 凭证不全时得到 None，必须无条件覆盖旧实例，否则会继续沿用上一个引擎
        new_translator = build_translator()
        debug_cfg = config_manager.load_debug_config()
        window.set_translator(new_translator)
        window.sync_debug_config(debug_cfg.get("show_sample_border", False))
        for content in content_windows:
            content.set_translator(new_translator)
        apply_log_level(debug_cfg)

    window._on_settings = show_settings

    # 系统托盘
    def forget_content_window(closed: ContentWindow) -> None:
        """弹窗关闭后摘掉引用；重复的 finished 信号不会摘第二次"""
        if closed in content_windows:
            content_windows.remove(closed)

    def open_content_window() -> None:
        """每次点击「内容翻译」新建一个独立弹窗"""
        content = ContentWindow(translator=build_translator())
        content.finished.connect(lambda _=0, closed=content: forget_content_window(closed))
        content_windows.append(content)
        content.show_and_focus()

    def toggle_window_visible(visible: bool) -> None:
        """按托盘菜单的勾选状态显示或隐藏主窗口"""
        if visible:
            window.show_and_focus()
        else:
            window.hide()

    tray = TrayIcon(
        on_settings=show_settings,
        on_quit=app.quit,
        on_toggle_visible=toggle_window_visible,
        is_visible=window.isVisible,
        on_content=open_content_window,
        # 平台不支持登记启动项时不传回调，菜单里也就不出现该选项
        on_toggle_autostart=autostart.set_enabled if autostart.is_supported() else None,
        is_autostart=autostart.is_enabled if autostart.is_supported() else None,
    )
    tray.show()

    window.show()

    sys.exit(app.exec())
