"""开机自启动：把启动项登记到系统，用户进入桌面时自动拉起程序

各平台用其原生机制，不引入第三方依赖：
- Windows：HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run 下的注册表值，
  只影响当前用户，不需要管理员权限；
- Linux：XDG 自动启动规范，$XDG_CONFIG_HOME/autostart/translate-gadget.desktop；
- 其余平台（含 macOS）没有可靠的无依赖做法，由 is_supported() 告知调用方不要提供入口。

勾选状态不另外存一份配置：注册表值 / autostart 文件本身就是事实来源，
菜单每次弹出时按实际状态回显，用户在系统设置里改动也能同步看到。
"""

import logging
import os
import shutil
import site
import stat
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

# 已安装启动器的命令名，同时用作 Linux autostart 文件名
APP_ID = "translate-gadget"
APP_NAME = "Translate Gadget"

WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WINDOWS_VALUE_NAME = "TranslateGadget"


def is_supported() -> bool:
    return sys.platform in ("win32", "linux")


def launcher_command() -> list[str]:
    """自启动时执行的命令，指向当前这份已安装的代码"""
    if getattr(sys, "frozen", False):  # PyInstaller 之类的打包产物，解释器即程序本身
        return [sys.executable]
    if sys.platform == "win32":
        # python.exe 会在每次登录时留下一个控制台窗口，换用同目录的无控制台解释器
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if pythonw.exists():
            return [str(pythonw), "-m", "translate_gadget"]
    script = _installed_script()
    if script:
        return [script]
    return [sys.executable, "-m", "translate_gadget"]


def _trusted_roots() -> list[str]:
    """安装可能落地的目录：解释器所在目录、各安装前缀、用户级安装位置"""
    roots = {
        str(Path(sys.executable).parent),
        sys.prefix,
        getattr(sys, "base_prefix", sys.prefix),
        site.getuserbase(),
    }
    return [os.path.realpath(root) for root in roots]


def _installed_script() -> str | None:
    """PATH 上解析到的命令，仅当它确实属于当前这套安装时才采信

    这条命令会被登记成每次登录自动执行的内容，而 shutil.which 只保证「存在且可执行」：
    PATH 里排在前面的、别人能写的目录，或旧安装留下的垫片，都能把它指向别处，
    于是启动项长期执行一份不属于本安装、也不受我们控制的代码。
    """
    script = shutil.which(APP_ID)
    if script is None:
        return None
    real = os.path.realpath(script)
    parent = os.path.dirname(real)
    if not any(_is_within(parent, root) for root in _trusted_roots()):
        logger.info("忽略安装目录之外的启动器: %s", script)
        return None
    if _replaceable_by_others(real) or _replaceable_by_others(parent):
        logger.info("忽略他人可改写的启动器: %s", script)
        return None
    return script


def _is_within(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _replaceable_by_others(path: str) -> bool:
    """文件或目录能被别人改写，启动项就随时可能被换掉

    属组可写通常只是自己的私有组（Ubuntu 下组与用户同名），不构成威胁；
    Windows 的访问控制不体现在 st_mode 上，此处放过，靠目录归属判定兜住。
    """
    if sys.platform == "win32":
        return False
    try:
        info = os.stat(path)
    except OSError:
        return True
    if info.st_mode & stat.S_IWOTH:
        return True
    return bool(info.st_mode & stat.S_IWGRP) and info.st_gid != os.getgid()


def desktop_entry_path() -> Path:
    """Linux 自动启动项路径

    每次调用都重新读环境变量，便于测试时重定向。
    """
    root = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(root) / "autostart" / f"{APP_ID}.desktop"


def is_enabled() -> bool:
    """当前是否已登记开机自启动；不支持的平台恒为 False"""
    if sys.platform == "win32":
        return _windows_is_enabled()
    if sys.platform == "linux":
        return _linux_is_enabled()
    return False


def set_enabled(enabled: bool) -> bool:
    """登记或撤销自启动，返回是否成功"""
    if sys.platform == "win32":
        return _windows_set_enabled(enabled)
    if sys.platform == "linux":
        return _linux_set_enabled(enabled)
    logger.warning("当前平台不支持开机自启动: %s", sys.platform)
    return False


# ── Linux ────────────────────────────────────────────────


def _linux_is_enabled() -> bool:
    """启动项存在且没被桌面环境标记停用才算启用

    只看文件存在会撒谎：桌面设置里的开关是改键值而不是删文件，
    Hidden=true 表示条目作废，X-GNOME-Autostart-enabled=false 表示开关关掉。
    """
    try:
        text = desktop_entry_path().read_text(encoding="utf-8")
    except OSError:
        return False
    flags = {
        key.strip().lower(): value.strip().lower()
        for key, sep, value in (line.partition("=") for line in text.splitlines())
        if sep
    }
    if flags.get("hidden") == "true":
        return False
    return flags.get("x-gnome-autostart-enabled", "true") == "true"


def _linux_set_enabled(enabled: bool) -> bool:
    path = desktop_entry_path()
    try:
        if not enabled:
            path.unlink(missing_ok=True)
            logger.info("已移除自动启动项: %s", path)
            return True
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_desktop_content(launcher_command()), encoding="utf-8")
    except OSError as exc:
        logger.warning("写入自动启动项失败: %s（%s）", path, exc)
        return False
    logger.info("已写入自动启动项: %s", path)
    return True


def _desktop_content(command: list[str]) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        "GenericName=翻译工具\n"
        "Comment=桌面翻译小工具\n"
        f"Exec={_desktop_exec(command)}\n"
        "Terminal=false\n"
        # Qt 程序不会回报「启动完成」，关掉启动反馈以免登录后光标一直转圈
        "StartupNotify=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


# 桌面规范里只有这几个字符在双引号内需要反斜杠转义，其余反斜杠是非法写法
_DESKTOP_SPECIAL = ' \t\n\r"`$\\'
_DESKTOP_ESCAPES = str.maketrans(
    {
        "\t": "\\\t",
        "\n": "\\\n",
        "\r": "\\\r",
        '"': '\\"',
        "`": "\\`",
        "$": "\\$",
        "\\": "\\\\",
    }
)


def _desktop_token(token: str) -> str:
    """含空白或特殊字符的参数按桌面规范加引号，否则原样输出"""
    if not any(ch in token for ch in _DESKTOP_SPECIAL):
        return token
    return f'"{token.translate(_DESKTOP_ESCAPES)}"'


def _desktop_exec(command: list[str]) -> str:
    return " ".join(_desktop_token(token) for token in command)


# ── Windows ──────────────────────────────────────────────


def _winreg():
    import winreg

    return winreg


def _windows_is_enabled(winreg_mod=None) -> bool:
    mod = winreg_mod if winreg_mod is not None else _winreg()
    try:
        with mod.OpenKey(mod.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
            value, _ = mod.QueryValueEx(key, WINDOWS_VALUE_NAME)
    except OSError:
        return False
    return bool(str(value).strip())


def _windows_set_enabled(enabled: bool, winreg_mod=None) -> bool:
    mod = winreg_mod if winreg_mod is not None else _winreg()
    try:
        # CreateKey 在键不存在时建键、存在时直接打开，Run 键正常情况下本就存在
        with mod.CreateKey(mod.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
            if enabled:
                mod.SetValueEx(key, WINDOWS_VALUE_NAME, 0, mod.REG_SZ, _windows_command())
                logger.info("已写入开机启动注册表值: %s", _windows_command())
            else:
                try:
                    mod.DeleteValue(key, WINDOWS_VALUE_NAME)
                except FileNotFoundError:
                    pass  # 本就没有启动项，等同于已关闭
                logger.info("已移除开机启动注册表值")
    except OSError as exc:
        logger.warning("修改开机启动注册表值失败: %s（%s）", WINDOWS_RUN_KEY, exc)
        return False
    return True


def _windows_command() -> str:
    """注册表里的命令行，按 Windows 的引号规则拼接"""
    return subprocess.list2cmdline(launcher_command())
