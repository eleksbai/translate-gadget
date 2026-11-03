"""敏感凭证的本地加密存储

规则只有三条，不做任何兼容与降级：
1. 进出本模块的一律是明文，落盘的一律是密文，配置里不存在明文凭证这条路径；
2. 解密失败（手写值、密文被改、主密钥丢失或更换）一律返回空串，表现为「未配置」，重新填即可；
3. 主密钥首次启动时随机生成并复用，代码中不硬编码任何密钥；密钥不可用时不写入凭证，
   保留原有密文不动，绝不退化成明文存储。

算法：AES-256-GCM，每次随机 12 字节 nonce，存储值 = base64url(nonce ‖ 密文 ‖ 认证标签)。
无前缀、无版本标记、无时间戳，同一凭证每次保存结果都不同。

定位：这是便利性混淆，不是强安全。主密钥与密文同机存放，能读用户配置目录的进程同样能读到
密钥；要更强保护请接系统密钥环、TPM 或用户口令派生密钥。
"""

import base64
import logging
import os
import sys
from pathlib import Path
from secrets import token_bytes

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger(__name__)

KEY_BYTES = 32
NONCE_BYTES = 12

APP_DIR_NAME = "TranslateGadget"
KEY_FILE_NAME = "secret.key"


def default_key_path() -> Path:
    """主密钥文件路径

    Linux/macOS 走 $XDG_CONFIG_HOME（默认 ~/.config），Windows 走 %LOCALAPPDATA%。
    每次调用都重新读环境变量，便于测试时重定向。
    """
    if sys.platform == "win32":
        root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        root = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(root) / APP_DIR_NAME / KEY_FILE_NAME


class SecretStore:
    """用本地主密钥加解密凭证"""

    def __init__(self, key_path: Path | None = None) -> None:
        self._key_path = key_path or default_key_path()
        self._cipher: AESGCM | None = None

    @property
    def key_path(self) -> Path:
        return self._key_path

    def ensure_key(self) -> bool:
        """确保主密钥就绪（缺失则生成并落盘），返回加密是否可用；启动时调用一次"""
        return self._get_cipher() is not None

    def encrypt(self, plaintext: str) -> str | None:
        """把明文加密成密文；空值返回空串，密钥不可用返回 None（调用方应放弃写入）"""
        if not plaintext:
            return ""
        cipher = self._get_cipher()
        if cipher is None:
            return None
        nonce = token_bytes(NONCE_BYTES)
        sealed = cipher.encrypt(nonce, plaintext.encode("utf-8"), None)
        return self._encode(nonce + sealed)

    def decrypt(self, stored: str) -> str:
        """把密文还原成明文；只要解不出来就返回空串（等同于未配置）"""
        if not stored:
            return ""
        cipher = self._get_cipher()
        if cipher is None:
            logger.warning("主密钥不可用，无法解密已保存的凭证: %s", self._key_path)
            return ""
        try:
            raw = self._decode(stored)
            return cipher.decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], None).decode("utf-8")
        except (InvalidTag, ValueError):
            logger.warning("凭证无法解密（内容非法或主密钥已更换），请重新填写: %s", self._key_path)
            return ""

    @staticmethod
    def _encode(raw: bytes) -> str:
        """base64url 并去掉填充，避免留下可识别的定长尾巴"""
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @staticmethod
    def _decode(text: str) -> bytes:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))

    def _get_cipher(self) -> AESGCM | None:
        if self._cipher is None:
            key = self._load_or_create_key()
            if len(key) == KEY_BYTES:
                self._cipher = AESGCM(key)
            elif key:
                logger.warning("主密钥文件长度非法，凭证无法加解密: %s", self._key_path)
        return self._cipher

    def _load_or_create_key(self) -> bytes:
        """读已有密钥；文件不存在则生成并以 0600 落盘；失败返回空字节串"""
        try:
            return self._key_path.read_bytes()
        except FileNotFoundError:
            pass  # 首次启动，下面生成
        except OSError as exc:
            logger.warning("主密钥文件读取失败: %s（%s）", self._key_path, exc)
            return b""

        try:
            self._key_path.parent.mkdir(parents=True, exist_ok=True)
            key = token_bytes(KEY_BYTES)
            # O_EXCL：并发启动时只保留先落盘的那份，否则两边密文互不可解
            fd = os.open(self._key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(key)
            logger.info("已生成本地主密钥: %s", self._key_path)
            return key
        except FileExistsError:
            return self._read_existing_key()
        except OSError as exc:
            logger.warning("主密钥文件创建失败: %s（%s）", self._key_path, exc)
            return b""

    def _read_existing_key(self) -> bytes:
        try:
            return self._key_path.read_bytes()
        except OSError:
            return b""
