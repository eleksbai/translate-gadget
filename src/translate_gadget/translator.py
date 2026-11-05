"""翻译 API 接口与具体引擎实现（阿里云机器翻译 / DeepSeek 大模型翻译 / 千问大模型翻译）"""

import json
import logging
import os
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from alibabacloud_alimt20181012 import models as alimt_models
from alibabacloud_alimt20181012.client import Client as AlimtClient
from alibabacloud_tea_openapi import models as open_api_models

logger = logging.getLogger(__name__)


def _json_line(data: object) -> str:
    """把请求/响应压成单行 JSON 写日志

    ensure_ascii=False 保留中文可读；紧凑分隔符 + json 自身的转义保证
    正文里的换行只会以 \\n 字面量出现，一行一条便于请求与响应对照。
    """
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


def _response_line(response: httpx.Response) -> str:
    """响应能按 JSON 解析就压成单行，否则退回原始文本（截断防溢出）"""
    try:
        return _json_line(response.json())
    except ValueError:
        return response.text[:500]


# 代理环境变量：httpx 与阿里云 SDK（darabonba）都会读取
PROXY_ENV_VARS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


def disable_proxy_env() -> None:
    """清除代理环境变量，让所有翻译请求直连

    阿里云 SDK 的 darabonba 运行时直接读取 HTTP(S)_PROXY 且没有关闭开关，
    无法像 httpx 那样用 trust_env=False 忽略，只能在进程入口统一移除。
    """
    for name in PROXY_ENV_VARS:
        os.environ.pop(name, None)


# 短语言代码 → 阿里云 ALMT 语言代码
LANG_MAP = {
    "zh": "zh",
    "en": "en",
    "ja": "ja",
    "ko": "ko",
    "fr": "fr",
    "de": "de",
    "es": "es",
    "ru": "ru",
}

# 短语言代码 → 大模型提示词中使用的语言名（DeepSeek / 千问共用）
LLM_LANG_NAMES = {
    "zh": "Chinese",
    "en": "English",
    "ja": "Japanese",
    "ko": "Korean",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "ru": "Russian",
}

# ── 引擎标识 ─────────────────────────────────────────────
PROVIDER_ALI = "ali"
PROVIDER_DEEPSEEK = "deepseek"
PROVIDER_QWEN = "qwen"
DEFAULT_PROVIDER = PROVIDER_ALI

SYSTEM_PROMPT = (
    "你是专业译者。把用户输入的 {src} 文本翻译成 {tgt}。"
    "只输出译文本身，不要解释、不要加引号、不要添加格式标记。"
)

# ── DeepSeek 常量 ────────────────────────────────────────
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_DEFAULT_MODEL = "deepseek-flash"
DEEPSEEK_TIMEOUT = 20.0
DEEPSEEK_SYSTEM_PROMPT = SYSTEM_PROMPT

# ── 千问常量 ──────────────────────────────────────────────
QWEN_BASE_URL = "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1"
QWEN_DEFAULT_MODEL = "qwen3.7-flash"
QWEN_TIMEOUT = 20.0
QWEN_SYSTEM_PROMPT = SYSTEM_PROMPT


class TranslatorBase(ABC):
    """翻译服务基类，所有翻译实现需继承此类"""

    @abstractmethod
    async def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        """
        翻译文本

        Args:
            text: 待翻译的源文本
            source_lang: 源语言代码（如 'zh', 'en'）
            target_lang: 目标语言代码（如 'zh', 'en'）

        Returns:
            翻译后的文本
        """
        raise NotImplementedError


class AliTranslator(TranslatorBase):
    """基于阿里云机器翻译 (ALMT) 的翻译实现"""

    def __init__(self, app_id: str, secret_key: str, region_id: str = "cn-hangzhou") -> None:
        config = open_api_models.Config()
        config.access_key_id = app_id
        config.access_key_secret = secret_key
        config.region_id = region_id or "cn-hangzhou"
        self._client = AlimtClient(config)

    async def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        src = LANG_MAP.get(source_lang, source_lang)
        tgt = LANG_MAP.get(target_lang, target_lang)

        request = alimt_models.TranslateGeneralRequest(
            format_type="text",
            source_language=src,
            target_language=tgt,
            source_text=text,
        )
        # DEBUG 日志只写业务参数，凭证在客户端 Config 里不会进入日志
        logger.debug("阿里云请求: %s", _json_line(request.to_map()))
        response = await self._client.translate_general_async(request)
        logger.debug("阿里云响应: %s", _json_line(response.body.to_map()))
        return response.body.data.translated


# ── DeepSeek 请求/响应处理（纯函数，便于单测） ────────────


def build_messages(
    text: str, source_lang: str, target_lang: str, system_prompt: str | None = None
) -> list[dict]:
    """构造提示消息：源/目标语言用英文名写进 system 提示

    system_prompt 可注入自定义模板，留空回落 DeepSeek 默认模板（千问与 DeepSeek 提示词相同）。
    """
    src = LLM_LANG_NAMES.get(source_lang, source_lang)
    tgt = LLM_LANG_NAMES.get(target_lang, target_lang)
    prompt = system_prompt or DEEPSEEK_SYSTEM_PROMPT
    return [
        {"role": "system", "content": prompt.format(src=src, tgt=tgt)},
        {"role": "user", "content": text},
    ]


def build_payload(
    text: str,
    source_lang: str,
    target_lang: str,
    model: str,
    system_prompt: str | None = None,
    extra_body: dict | None = None,
) -> dict:
    """构造 Chat Completions 请求体

    thinking 必须显式关闭：DeepSeek 默认开启思考模式且 effort 为 high，
    直译场景会先输出思维链，延迟与费用都不可接受。
    关闭思考模式后 temperature 才生效，取 0 保证译文稳定。
    extra_body 用于注入引擎特有参数（如千问的 enable_thinking）。
    """
    payload = {
        "model": model,
        "messages": build_messages(text, source_lang, target_lang, system_prompt),
        "temperature": 0,
        "thinking": {"type": "disabled"},
        "stream": False,
    }
    if extra_body:
        payload.update(extra_body)
    return payload


def extract_content(data: dict) -> str:
    """从响应 JSON 中取出译文正文，异常结构统一抛错"""
    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        message = choices[0].get("message") or {}
        content = message.get("content")
        if content:
            return str(content)
    error = data.get("error")
    message = error.get("message") if isinstance(error, dict) else None
    raise RuntimeError(message or "DeepSeek 响应格式异常")


def clean_translation(text: str) -> str:
    """兜底清理模型偶尔添加的代码围栏与包裹引号"""
    result = text.strip()
    if result.startswith("```"):
        lines = result.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        result = "\n".join(lines).strip()
    for left, right in (('"', '"'), ("“", "”"), ("「", "」")):
        if len(result) >= 2 and result.startswith(left) and result.endswith(right):
            result = result[1:-1].strip()
            break
    return result


def _error_detail(response: httpx.Response) -> str:
    """从失败响应中提取可读的错误说明"""
    try:
        data = response.json()
    except ValueError:
        return response.text[:200]
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if data.get("message"):
            return str(data["message"])
    return response.text[:200]


class DeepSeekTranslator(TranslatorBase):
    """基于 DeepSeek Chat Completions 接口（OpenAI 兼容格式）的大模型翻译实现"""

    def __init__(
        self,
        api_key: str,
        model: str = DEEPSEEK_DEFAULT_MODEL,
        base_url: str = DEEPSEEK_BASE_URL,
        timeout: float = DEEPSEEK_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model or DEEPSEEK_DEFAULT_MODEL
        self._url = (base_url or DEEPSEEK_BASE_URL).rstrip("/") + "/chat/completions"
        self._timeout = timeout
        # 仅为单元测试注入 httpx.MockTransport 使用，正常构造不传
        self._transport = transport

    async def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        payload = build_payload(text, source_lang, target_lang, self._model)
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        # client 必须按需创建：翻译在工作线程的新事件循环中运行，跨循环复用会出错
        logger.debug("DeepSeek 请求: %s %s", self._url, _json_line(payload))
        async with httpx.AsyncClient(
            timeout=self._timeout, transport=self._transport, trust_env=False
        ) as client:
            response = await client.post(self._url, headers=headers, json=payload)
        # 只记录请求体与响应正文，Authorization 请求头不写入日志
        logger.debug("DeepSeek 响应 %s: %s", response.status_code, _response_line(response))
        if response.status_code >= 400:
            detail = _error_detail(response)
            raise RuntimeError(f"DeepSeek API 错误 {response.status_code}: {detail}")
        return clean_translation(extract_content(response.json()))


class QwenTranslator(TranslatorBase):
    """基于千问大模型 Chat Completions 接口（OpenAI 兼容格式）的翻译实现

    千问 API 与 DeepSeek 同为 OpenAI 兼容格式，但思考模式开关参数不同：
    千问使用 extra_body.enable_thinking 控制，翻译场景必须关闭以避免思维链输出。
    """

    def __init__(
        self,
        api_key: str,
        model: str = QWEN_DEFAULT_MODEL,
        base_url: str = QWEN_BASE_URL,
        timeout: float = QWEN_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model or QWEN_DEFAULT_MODEL
        self._url = (base_url or QWEN_BASE_URL).rstrip("/") + "/chat/completions"
        self._timeout = timeout
        self._transport = transport

    async def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        # 千问关闭思考模式：enable_thinking=False，否则 temperature 不生效
        payload = build_payload(
            text,
            source_lang,
            target_lang,
            self._model,
            system_prompt=QWEN_SYSTEM_PROMPT,
            extra_body={"enable_thinking": False},
        )
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        logger.debug("千问请求: %s %s", self._url, _json_line(payload))
        async with httpx.AsyncClient(
            timeout=self._timeout, transport=self._transport, trust_env=False
        ) as client:
            response = await client.post(self._url, headers=headers, json=payload)
        logger.debug("千问响应 %s: %s", response.status_code, _response_line(response))
        if response.status_code >= 400:
            detail = _error_detail(response)
            raise RuntimeError(f"千问 API 错误 {response.status_code}: {detail}")
        return clean_translation(extract_content(response.json()))


# ── 引擎注册表 ───────────────────────────────────────────


@dataclass(frozen=True)
class ProviderField:
    """单个配置项

    key 三者合一：既是 QSettings 的子键名，也是翻译器构造函数的参数名，
    新增引擎时务必让工厂函数的形参与之同名，否则 create_translator 会报错。

    secret 仅表示该字段是凭证、需要加密落盘；设置对话框不按它做输入掩码。
    """

    key: str
    label: str
    default: str = ""
    secret: bool = False
    placeholder: str = ""
    required: bool = True


@dataclass(frozen=True)
class ProviderSpec:
    """翻译引擎自描述：显示名称、配置字段清单、构造入口与官方接口文档

    docs_url/docs_label 只给设置对话框渲染可点击链接，翻译层本身不用它们；
    留空表示该引擎暂无文档链接，对话框会整行不显示。
    """

    name: str
    label: str
    fields: tuple[ProviderField, ...]
    factory: Callable[..., TranslatorBase]
    docs_url: str = ""
    docs_label: str = ""


# 字典顺序即设置对话框中引擎下拉框的顺序
PROVIDER_SPECS: dict[str, ProviderSpec] = {
    PROVIDER_ALI: ProviderSpec(
        name=PROVIDER_ALI,
        label="阿里云机器翻译",
        fields=(
            ProviderField(key="app_id", label="AccessKey ID"),
            ProviderField(key="secret_key", label="AccessKey Secret", secret=True),
            ProviderField(key="region_id", label="地域", default="cn-hangzhou", required=False),
        ),
        factory=AliTranslator,
        docs_url=(
            "https://help.aliyun.com/zh/machine-translation/"
            "developer-reference/api-alimt-2018-10-12-translategeneral"
        ),
        docs_label="TranslateGeneral 接口文档",
    ),
    PROVIDER_DEEPSEEK: ProviderSpec(
        name=PROVIDER_DEEPSEEK,
        label="DeepSeek",
        fields=(
            ProviderField(
                key="api_key",
                label="API Key",
                secret=True,
                placeholder="在 platform.deepseek.com/api_keys 申请",
            ),
            ProviderField(
                key="model",
                label="模型",
                default=DEEPSEEK_DEFAULT_MODEL,
                placeholder="deepseek-flash / deepseek-v4-pro",
            ),
            ProviderField(
                key="base_url",
                label="服务地址",
                default=DEEPSEEK_BASE_URL,
                required=False,
            ),
        ),
        factory=DeepSeekTranslator,
        docs_url="https://api-docs.deepseek.com/api/create-chat-completion",
        docs_label="Chat Completions 接口文档",
    ),
    PROVIDER_QWEN: ProviderSpec(
        name=PROVIDER_QWEN,
        label="千问",
        fields=(
            ProviderField(
                key="api_key",
                label="API Key",
                secret=True,
                placeholder="在阿里云百炼平台获取 API Key",
            ),
            ProviderField(
                key="model",
                label="模型",
                default=QWEN_DEFAULT_MODEL,
                placeholder="qwen3.7-flash / qwen-max / qwen-plus",
            ),
            ProviderField(
                key="base_url",
                label="服务地址",
                default=QWEN_BASE_URL,
                required=False,
            ),
        ),
        factory=QwenTranslator,
        docs_url="https://www.qianwenai.com/models/qwen3.7-flash",
        docs_label="千问模型官方文档",
    ),
}


def _resolved_values(provider: str, values: dict[str, str]) -> dict[str, str]:
    """把配置值整理成 {字段: 值}，空白回落到字段默认值（有默认值的必填项不填也合法）"""
    spec = PROVIDER_SPECS[provider]
    return {
        field.key: (values.get(field.key) or "").strip() or field.default for field in spec.fields
    }


def missing_required_fields(provider: str, values: dict[str, str]) -> list[str]:
    """返回缺失的必填项标签，供设置界面给出具体提示"""
    if provider not in PROVIDER_SPECS:
        return ["翻译引擎"]
    resolved = _resolved_values(provider, values)
    spec = PROVIDER_SPECS[provider]
    return [field.label for field in spec.fields if field.required and not resolved[field.key]]


def create_translator(provider: str, values: dict[str, str]) -> TranslatorBase | None:
    """按引擎名与配置值创建翻译器，未知引擎或必填凭证缺失时返回 None"""
    spec = PROVIDER_SPECS.get(provider)
    if spec is None:
        logger.warning("未知的翻译引擎: %s", provider)
        return None

    kwargs = _resolved_values(provider, values)
    missing = [field.key for field in spec.fields if field.required and not kwargs[field.key]]
    if missing:
        logger.warning("翻译引擎 %s 缺少必填配置 %s", spec.label, ", ".join(missing))
        return None
    return spec.factory(**kwargs)
