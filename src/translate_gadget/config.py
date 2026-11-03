"""配置管理模块 - 使用 QSettings 持久化存储，配置按翻译引擎分节，敏感字段加密落盘"""

import logging

from PySide6.QtCore import QSettings

from translate_gadget.secret_store import SecretStore
from translate_gadget.translator import DEFAULT_PROVIDER, PROVIDER_SPECS

logger = logging.getLogger(__name__)


class ConfigManager:
    """管理应用配置的读写与持久化

    对翻译引擎不做任何具体了解：键布局为 provider/current（当前引擎名）与
    providers/<引擎>/<字段>（各引擎的配置项），字段清单由 PROVIDER_SPECS 声明。
    声明为 secret 的字段写入前用本地主密钥加密，读出时解密。
    """

    SETTINGS_ORG = "TranslateGadget"
    SETTINGS_APP = "TranslateGadget"

    PROVIDER_KEY = "provider/current"

    def __init__(
        self,
        settings: QSettings | None = None,
        secrets: SecretStore | None = None,
    ) -> None:
        # settings 与 secrets 可注入，仅便于单元测试换成内存实现
        self.settings = (
            settings if settings is not None else QSettings(self.SETTINGS_ORG, self.SETTINGS_APP)
        )
        self.secrets = secrets if secrets is not None else SecretStore()

    def ensure_master_key(self) -> bool:
        """首次启动时生成并保存主密钥，已存在则直接复用；返回加密是否可用"""
        return self.secrets.ensure_key()

    # ── 翻译引擎配置 ────────────────────────────────────

    @staticmethod
    def _section(provider: str) -> str:
        return f"providers/{provider}"

    def load_current_provider(self) -> str:
        """读取当前使用的翻译引擎，未配置或引擎已不存在时回退默认值"""
        provider = self.settings.value(self.PROVIDER_KEY, DEFAULT_PROVIDER, type=str)
        if provider not in PROVIDER_SPECS:
            logger.warning("配置的翻译引擎 %s 不可用，回退到 %s", provider, DEFAULT_PROVIDER)
            return DEFAULT_PROVIDER
        return provider

    def save_current_provider(self, provider: str) -> None:
        self.settings.setValue(self.PROVIDER_KEY, provider)
        self.settings.sync()

    def load_provider_values(self, provider: str) -> dict[str, str]:
        """读取指定引擎的全部配置，缺失或空白项按字段默认值兜底"""
        spec = PROVIDER_SPECS.get(provider)
        if spec is None:
            logger.warning("未知的翻译引擎，无法读取配置: %s", provider)
            return {}

        values: dict[str, str] = {}
        for field in spec.fields:
            key = f"{self._section(provider)}/{field.key}"
            raw = self.settings.value(key, field.default, type=str)
            value = raw.strip() if isinstance(raw, str) else ""
            # 敏感字段落盘的只有密文，解不出来等同于未配置
            if value and field.secret:
                value = self.secrets.decrypt(value)
            values[field.key] = value or field.default
        return values

    def save_provider_values(self, provider: str, values: dict[str, str]) -> None:
        """保存指定引擎的配置，只写入该引擎声明过的字段"""
        spec = PROVIDER_SPECS.get(provider)
        if spec is None:
            logger.warning("未知的翻译引擎，忽略配置保存: %s", provider)
            return

        for field in spec.fields:
            if field.key not in values:
                continue
            value = (values[field.key] or "").strip()
            if value and field.secret:
                encrypted = self.secrets.encrypt(value)
                if encrypted is None:
                    # 密文是唯一可落盘的形式：加密不可用就跳过，保留原有配置不覆盖
                    logger.warning("无法加密 %s/%s，本次不写入", provider, field.key)
                    continue
                value = encrypted
            self.settings.setValue(f"{self._section(provider)}/{field.key}", value)
        self.settings.sync()

    # ── 调试 ────────────────────────────────────────────

    def save_debug_config(self, show_sample_border: bool, log_api: bool) -> None:
        self.settings.setValue("debug/show_sample_border", show_sample_border)
        self.settings.setValue("debug/log_api", log_api)
        self.settings.sync()

    def load_debug_config(self) -> dict:
        return {
            "show_sample_border": self.settings.value("debug/show_sample_border", False, type=bool),
            "log_api": self.settings.value("debug/log_api", False, type=bool),
        }
