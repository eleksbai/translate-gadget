"""autostart 模块单元测试

只直接测各平台的实现细节与命令拼装，公开入口按 sys.platform 分派，
放在同一个用例里跑会因为开发者所在平台不同而飘移。
"""

import os
import subprocess
import sys
from pathlib import Path

from translate_gadget import autostart


def _install_fake_script(monkeypatch, tmp_path: Path, mode: int = 0o755) -> Path:
    """在受信任的用户级安装目录里放一个已安装命令，并让 which 找得到它"""
    script = tmp_path / "bin" / autostart.APP_ID
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(mode)
    monkeypatch.setattr(autostart.site, "getuserbase", lambda: str(tmp_path))
    monkeypatch.setattr(autostart.shutil, "which", lambda name: str(script))
    return script


class TestLauncherCommand:
    """启动命令解析测试"""

    def test_prefers_installed_script(self, monkeypatch, tmp_path) -> None:
        script = _install_fake_script(monkeypatch, tmp_path)
        monkeypatch.setattr(sys, "platform", "linux")
        assert autostart.launcher_command() == [str(script)]

    def test_installed_script_may_be_symlinked_into_place(self, monkeypatch, tmp_path) -> None:
        """uv tool install 之类会把真身放在用户级目录下，软链进 PATH，仍应采信"""
        target = tmp_path / "tools" / "pkg" / "bin" / autostart.APP_ID
        target.parent.mkdir(parents=True)
        target.write_text("#!/bin/sh\n", encoding="utf-8")
        target.chmod(0o755)
        link = tmp_path / "bin" / autostart.APP_ID
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        monkeypatch.setattr(autostart.site, "getuserbase", lambda: str(tmp_path))
        monkeypatch.setattr(autostart.shutil, "which", lambda name: str(link))
        monkeypatch.setattr(sys, "platform", "linux")
        assert autostart.launcher_command() == [str(link)]

    def test_script_outside_install_dirs_is_ignored(self, monkeypatch, tmp_path) -> None:
        """PATH 上排在前面的一份同名文件，不属于本安装就不能登记"""
        alien = Path("/opt/somebody-elses-bin") / autostart.APP_ID
        monkeypatch.setattr(autostart.shutil, "which", lambda name: str(alien))
        monkeypatch.setattr(autostart.site, "getuserbase", lambda: str(tmp_path))
        monkeypatch.setattr(sys, "platform", "linux")
        assert autostart.launcher_command() == [sys.executable, "-m", "translate_gadget"]

    def test_world_writable_script_is_ignored(self, monkeypatch, tmp_path) -> None:
        _install_fake_script(monkeypatch, tmp_path, mode=0o757)
        monkeypatch.setattr(sys, "platform", "linux")
        assert autostart.launcher_command() == [sys.executable, "-m", "translate_gadget"]

    def test_script_in_world_writable_dir_is_ignored(self, monkeypatch, tmp_path) -> None:
        _install_fake_script(monkeypatch, tmp_path)
        (tmp_path / "bin").chmod(0o777)
        monkeypatch.setattr(sys, "platform", "linux")
        assert autostart.launcher_command() == [sys.executable, "-m", "translate_gadget"]

    def test_group_writable_by_own_group_is_accepted(self, monkeypatch, tmp_path) -> None:
        """Ubuntu 下 ~/.local 是 775 且属组即自己的私有组，不该因此误判"""
        script = _install_fake_script(monkeypatch, tmp_path, mode=0o775)
        os.chmod(script, 0o775)
        monkeypatch.setattr(sys, "platform", "linux")
        assert autostart.launcher_command() == [str(script)]

    def test_dangling_script_is_ignored(self, monkeypatch, tmp_path) -> None:
        """旧虚拟环境删干净后留下的空链接，登记了也起不来"""
        link = tmp_path / "bin" / autostart.APP_ID
        link.parent.mkdir(parents=True)
        link.symlink_to(tmp_path / "gone" / autostart.APP_ID)
        monkeypatch.setattr(autostart.site, "getuserbase", lambda: str(tmp_path))
        monkeypatch.setattr(autostart.shutil, "which", lambda name: str(link))
        monkeypatch.setattr(sys, "platform", "linux")
        assert autostart.launcher_command() == [sys.executable, "-m", "translate_gadget"]

    def test_falls_back_to_module(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(autostart.shutil, "which", lambda name: None)
        monkeypatch.setattr(sys, "platform", "linux")
        assert autostart.launcher_command() == [sys.executable, "-m", "translate_gadget"]

    def test_frozen_build_runs_itself(self, monkeypatch) -> None:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        assert autostart.launcher_command() == [sys.executable]

    def test_windows_uses_consoleless_interpreter(self, monkeypatch, tmp_path) -> None:
        pythonw = tmp_path / "pythonw.exe"
        pythonw.write_bytes(b"")
        monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
        monkeypatch.setattr(sys, "platform", "win32")
        assert autostart.launcher_command() == [str(pythonw), "-m", "translate_gadget"]


class TestDesktopEntry:
    """Linux XDG autostart 测试"""

    def test_path_follows_xdg_config_home(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        assert autostart.desktop_entry_path() == tmp_path / "autostart" / "translate-gadget.desktop"

    def test_path_falls_back_to_home(self, monkeypatch, tmp_path) -> None:
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        assert autostart.desktop_entry_path() == tmp_path / ".config" / "autostart" / (
            "translate-gadget.desktop"
        )

    def test_enable_writes_entry(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        script = _install_fake_script(monkeypatch, tmp_path)

        assert autostart._linux_set_enabled(True) is True
        text = autostart.desktop_entry_path().read_text(encoding="utf-8")
        assert "Type=Application" in text
        assert f"Exec={script}" in text
        assert "X-GNOME-Autostart-enabled=true" in text

    def test_enable_then_disable(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        assert autostart._linux_set_enabled(True) is True
        assert autostart._linux_is_enabled() is True
        assert autostart._linux_set_enabled(False) is True
        assert not autostart.desktop_entry_path().exists()
        assert autostart._linux_is_enabled() is False

    def test_disable_without_entry_is_success(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        assert autostart._linux_set_enabled(False) is True

    def test_missing_entry_is_disabled(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        assert autostart._linux_is_enabled() is False

    def test_entry_disabled_by_desktop_environment(self, monkeypatch, tmp_path) -> None:
        """启动应用程序管理器可能只把开关置 false 而不删文件，此时应显示为未启用"""
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        path = autostart.desktop_entry_path()
        path.parent.mkdir(parents=True)
        path.write_text(
            "[Desktop Entry]\nType=Application\nX-GNOME-Autostart-enabled=false\n",
            encoding="utf-8",
        )
        assert autostart._linux_is_enabled() is False

    def test_hidden_entry_counts_as_disabled(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        path = autostart.desktop_entry_path()
        path.parent.mkdir(parents=True)
        path.write_text("[Desktop Entry]\nType=Application\nHidden=false\n", encoding="utf-8")
        assert autostart._linux_is_enabled() is True

        path.write_text("[Desktop Entry]\nType=Application\nHidden=true\n", encoding="utf-8")
        assert autostart._linux_is_enabled() is False

    def test_unwritable_config_dir_reports_failure(self, monkeypatch, tmp_path) -> None:
        blocker = tmp_path / "blocked"
        blocker.write_text("not a directory", encoding="utf-8")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(blocker))
        assert autostart._linux_set_enabled(True) is False

    def test_exec_quoting(self) -> None:
        assert autostart._desktop_exec(["/home/u/.local/bin/translate-gadget"]) == (
            "/home/u/.local/bin/translate-gadget"
        )
        assert (
            autostart._desktop_exec(["/home/u/my bin/tg", "-m", "pkg"])
            == '"/home/u/my bin/tg" -m pkg'
        )

    def test_exec_escapes_special_characters(self) -> None:
        """引号内的空白保持原样，其余保留字符加反斜杠"""
        assert autostart._desktop_token(r'/home/a"b`c$d \e') == r'"/home/a\"b\`c\$d \\e"'


class TestWindowsRegistry:
    """Windows 注册表启动项测试，用假 winreg 覆盖，非 Windows 平台也能跑"""

    def test_enable_then_disable(self, monkeypatch) -> None:
        # 命令行拼接是本用例的重点，启动器的可信性由 TestLauncherCommand 覆盖；
        # 固定成 linux 分支，免得在 Windows 上改走 pythonw 而对不上
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(
            autostart, "_installed_script", lambda: r"C:\Tools\translate-gadget.exe"
        )
        reg = FakeWinreg()
        assert autostart._windows_is_enabled(reg) is False

        assert autostart._windows_set_enabled(True, reg) is True
        assert reg.values[autostart.WINDOWS_VALUE_NAME] == subprocess.list2cmdline(
            [r"C:\Tools\translate-gadget.exe"]
        )
        assert autostart._windows_is_enabled(reg) is True

        assert autostart._windows_set_enabled(False, reg) is True
        assert autostart.WINDOWS_VALUE_NAME not in reg.values
        assert autostart._windows_is_enabled(reg) is False

    def test_disable_absent_value_is_success(self) -> None:
        assert autostart._windows_set_enabled(False, FakeWinreg()) is True

    def test_blank_value_counts_as_disabled(self) -> None:
        reg = FakeWinreg({autostart.WINDOWS_VALUE_NAME: "   "})
        assert autostart._windows_is_enabled(reg) is False

    def test_write_error_reports_failure(self) -> None:
        assert autostart._windows_set_enabled(True, FakeWinreg(fail_on="SetValueEx")) is False

    def test_read_error_counts_as_disabled(self) -> None:
        assert autostart._windows_is_enabled(FakeWinreg(fail_on="QueryValueEx")) is False


class TestSupport:
    """平台支持判定测试"""

    def test_supported_platforms(self, monkeypatch) -> None:
        for platform, expected in (("linux", True), ("win32", True), ("darwin", False)):
            monkeypatch.setattr(sys, "platform", platform)
            assert autostart.is_supported() is expected, platform

    def test_unsupported_platform_set_enabled_fails(self, monkeypatch) -> None:
        monkeypatch.setattr(sys, "platform", "darwin")
        assert autostart.set_enabled(True) is False
        assert autostart.is_enabled() is False


class FakeKey:
    def __init__(self, store: dict[str, str]) -> None:
        self.store = store

    def __enter__(self) -> "FakeKey":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


class FakeWinreg:
    """最小可用的 winreg 替身，只实现 autostart 用到的那几个调用"""

    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1
    KEY_SET_VALUE = 2

    def __init__(
        self,
        values: dict[str, str] | None = None,
        fail_on: str | None = None,
    ) -> None:
        self.values = dict(values or {})
        self.fail_on = fail_on

    def _guard(self, op: str) -> None:
        if self.fail_on == op:
            raise PermissionError(op)

    def OpenKey(self, hive: str, path: str, *rest: object) -> FakeKey:  # noqa: N802
        self._guard("OpenKey")
        if hive != self.HKEY_CURRENT_USER or path != autostart.WINDOWS_RUN_KEY:
            raise FileNotFoundError(path)
        return FakeKey(self.values)

    def CreateKey(self, hive: str, path: str) -> FakeKey:  # noqa: N802
        self._guard("CreateKey")
        return FakeKey(self.values)

    def QueryValueEx(self, key: FakeKey, name: str) -> tuple[str, int]:  # noqa: N802
        self._guard("QueryValueEx")
        if name not in key.store:
            raise FileNotFoundError(name)
        return key.store[name], self.REG_SZ

    def SetValueEx(  # noqa: N802
        self,
        key: FakeKey,
        name: str,
        reserved: int,
        value_type: int,
        value: str,
    ) -> None:
        self._guard("SetValueEx")
        key.store[name] = value

    def DeleteValue(self, key: FakeKey, name: str) -> None:  # noqa: N802
        self._guard("DeleteValue")
        if name not in key.store:
            raise FileNotFoundError(name)
        del key.store[name]
