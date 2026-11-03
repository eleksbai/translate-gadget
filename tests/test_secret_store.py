"""凭证加密存储与配置层集成的单元测试"""

import stat
from secrets import token_bytes

from translate_gadget.config import ConfigManager
from translate_gadget.secret_store import KEY_BYTES, SecretStore, default_key_path
from translate_gadget.translator import PROVIDER_DEEPSEEK

PLAINTEXT = "sk-deepseek-very-secret-key"
API_KEY_FIELD = f"providers/{PROVIDER_DEEPSEEK}/api_key"


class FakeSettings:
    """代替 QSettings 的内存实现，用于检查真正落盘的值"""

    def __init__(self):
        self.data = {}
        self.sync_count = 0

    def value(self, key, default=None, type=None):  # noqa: A002 - 对齐 QSettings 签名
        return self.data.get(key, default)

    def setValue(self, key, value):  # noqa: N802 - 对齐 QSettings 命名
        self.data[key] = value

    def sync(self):
        self.sync_count += 1


def make_store(tmp_path) -> SecretStore:
    return SecretStore(key_path=tmp_path / "secret.key")


def test_encrypt_output_has_no_format_marker(tmp_path):
    stored = make_store(tmp_path).encrypt(PLAINTEXT)
    assert PLAINTEXT not in stored
    # 不带前缀/版本头，也没有 base64 填充尾巴
    assert not stored.startswith(("enc", "gAAAA", "v1"))
    assert "=" not in stored


def test_same_secret_encrypts_to_unrelated_values(tmp_path):
    store = make_store(tmp_path)
    first = store.encrypt(PLAINTEXT)
    second = store.encrypt(PLAINTEXT)
    # 随机 nonce 让同一凭证每次落盘结果都不同，无法用固定特征串匹配
    assert first != second
    assert first[:8] != second[:8]
    assert store.decrypt(first) == store.decrypt(second) == PLAINTEXT


def test_key_file_is_raw_bytes_with_private_permission(tmp_path):
    store = make_store(tmp_path)
    store.encrypt(PLAINTEXT)
    assert len(store.key_path.read_bytes()) == KEY_BYTES
    assert stat.S_IMODE(store.key_path.stat().st_mode) == 0o600

    # 已存在密钥时必须复用，否则重新生成会让历史密文永远解不开
    make_store(tmp_path).encrypt(PLAINTEXT)
    assert len(store.key_path.read_bytes()) == KEY_BYTES


def test_key_path_follows_xdg_config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_key_path() == tmp_path / "TranslateGadget" / "secret.key"


def test_ensure_key_generates_once_and_reuses(tmp_path):
    store = make_store(tmp_path)
    assert not store.key_path.exists()
    assert store.ensure_key() is True
    generated = store.key_path.read_bytes()

    assert make_store(tmp_path).ensure_key() is True
    assert store.key_path.read_bytes() == generated


def test_ensure_key_reports_unavailable(tmp_path):
    blocked = tmp_path / "blocker"
    blocked.write_text("占位文件，使其子目录无法创建")
    assert SecretStore(key_path=blocked / "secret.key").ensure_key() is False


def test_config_manager_ensure_master_key(tmp_path):
    manager = ConfigManager(settings=FakeSettings(), secrets=make_store(tmp_path))
    assert manager.ensure_master_key() is True
    assert manager.secrets.key_path.is_file()


def test_decrypt_rejects_hand_written_plaintext(tmp_path):
    # 配置中只接受密文：手写明文不再被当作凭证使用
    assert make_store(tmp_path).decrypt(PLAINTEXT) == ""
    assert make_store(tmp_path).decrypt("") == ""


def test_decrypt_returns_empty_when_key_replaced(tmp_path):
    store = make_store(tmp_path)
    stored = store.encrypt(PLAINTEXT)
    store.key_path.write_bytes(token_bytes(KEY_BYTES))
    assert make_store(tmp_path).decrypt(stored) == ""


def test_decrypt_detects_tampering(tmp_path):
    store = make_store(tmp_path)
    stored = store.encrypt(PLAINTEXT)
    # GCM 认证标签保证篡改不会解出垃圾，而是明确失败
    tampered = stored[:-2] + ("AB" if not stored.endswith("AB") else "CD")
    assert store.decrypt(tampered) == ""


def test_invalid_key_length_makes_encryption_unavailable(tmp_path):
    path = tmp_path / "secret.key"
    path.write_bytes(b"too-short")
    store = SecretStore(key_path=path)
    # 密钥不可用绝不退化成存明文，而是让调用方放弃写入
    assert store.ensure_key() is False
    assert store.encrypt(PLAINTEXT) is None
    assert store.decrypt("anything") == ""


def test_unwritable_key_path_does_not_raise(tmp_path):
    blocked = tmp_path / "blocker"
    blocked.write_text("占位文件，使其子目录无法创建")
    store = SecretStore(key_path=blocked / "secret.key")
    assert store.encrypt(PLAINTEXT) is None
    assert store.decrypt("abcdefghij") == ""


def test_config_manager_stores_secret_field_encrypted(tmp_path):
    settings = FakeSettings()
    manager = ConfigManager(settings=settings, secrets=make_store(tmp_path))
    manager.save_provider_values(PROVIDER_DEEPSEEK, {"api_key": PLAINTEXT, "model": ""})

    assert PLAINTEXT not in settings.data[API_KEY_FIELD]
    assert settings.data[API_KEY_FIELD] != PLAINTEXT
    # 非敏感字段保持明文，便于排查
    assert settings.data[f"providers/{PROVIDER_DEEPSEEK}/model"] == ""
    assert manager.load_provider_values(PROVIDER_DEEPSEEK)["api_key"] == PLAINTEXT


def test_config_manager_survives_restart(tmp_path):
    # 模拟进程重启：新的 ConfigManager/SecretStore 实例仍解出原凭证
    settings = FakeSettings()
    ConfigManager(settings=settings, secrets=make_store(tmp_path)).save_provider_values(
        PROVIDER_DEEPSEEK, {"api_key": PLAINTEXT}
    )
    reloaded = ConfigManager(settings=settings, secrets=make_store(tmp_path))
    assert reloaded.load_provider_values(PROVIDER_DEEPSEEK)["api_key"] == PLAINTEXT


def test_config_manager_keeps_ciphertext_when_key_unavailable(tmp_path):
    settings = FakeSettings()
    ConfigManager(settings=settings, secrets=make_store(tmp_path)).save_provider_values(
        PROVIDER_DEEPSEEK, {"api_key": PLAINTEXT}
    )
    stored = settings.data[API_KEY_FIELD]

    # 加密不可用时的保存：既不写明文，也不覆盖已有密文
    blocked = tmp_path / "blocker"
    blocked.write_text("占位文件，使其子目录无法创建")
    broken = ConfigManager(settings=settings, secrets=SecretStore(key_path=blocked / "k"))
    broken.save_provider_values(PROVIDER_DEEPSEEK, {"api_key": "sk-should-not-be-written"})
    assert settings.data[API_KEY_FIELD] == stored
    assert "sk-should-not-be-written" not in settings.data[API_KEY_FIELD]


def test_config_manager_keeps_empty_secret_empty(tmp_path):
    settings = FakeSettings()
    manager = ConfigManager(settings=settings, secrets=make_store(tmp_path))
    manager.save_provider_values(PROVIDER_DEEPSEEK, {"api_key": "  ", "model": ""})

    # 空凭证不产生密文，保持未配置状态
    assert settings.data[API_KEY_FIELD] == ""
    assert manager.load_provider_values(PROVIDER_DEEPSEEK)["api_key"] == ""
