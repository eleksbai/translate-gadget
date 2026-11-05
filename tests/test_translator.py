"""翻译引擎注册表与 DeepSeek / 千问实现的单元测试"""

import asyncio
import inspect
import json
import os

import httpx
import pytest

from translate_gadget.translator import (
    DEEPSEEK_DEFAULT_MODEL,
    PROVIDER_ALI,
    PROVIDER_DEEPSEEK,
    PROVIDER_QWEN,
    PROVIDER_SPECS,
    PROXY_ENV_VARS,
    QWEN_BASE_URL,
    QWEN_DEFAULT_MODEL,
    AliTranslator,
    DeepSeekTranslator,
    QwenTranslator,
    build_payload,
    clean_translation,
    create_translator,
    disable_proxy_env,
    extract_content,
    missing_required_fields,
)


def test_spec_field_keys_match_factory_params():
    """字段 key 必须与构造函数参数名一致，否则 create_translator 会 TypeError"""
    for spec in PROVIDER_SPECS.values():
        params = inspect.signature(spec.factory).parameters
        for field in spec.fields:
            assert field.key in params, f"{spec.name}.{field.key} 不是构造参数"


def test_spec_docs_url_is_absolute_https():
    """接口文档地址会被直接写进 <a href>，非绝对地址或缺标题都会让链接不可点"""
    for spec in PROVIDER_SPECS.values():
        assert spec.docs_url.startswith("https://"), f"{spec.name} 缺少接口文档地址"
        assert spec.docs_label, f"{spec.name} 缺少接口文档标题"
        assert '"' not in spec.docs_url, f"{spec.name} 接口文档地址含双引号"


def test_build_payload_disables_thinking():
    payload = build_payload("今天天气不错", "zh", "en", DEEPSEEK_DEFAULT_MODEL)
    assert payload["model"] == DEEPSEEK_DEFAULT_MODEL
    # DeepSeek 默认开启思考模式，必须显式关闭，否则延迟与费用都不可接受
    assert payload["thinking"] == {"type": "disabled"}
    assert payload["temperature"] == 0
    assert payload["stream"] is False
    assert "English" in payload["messages"][0]["content"]
    assert payload["messages"][1] == {"role": "user", "content": "今天天气不错"}


def test_build_payload_targets_chinese():
    payload = build_payload("Nice weather today", "en", "zh", DEEPSEEK_DEFAULT_MODEL)
    assert "Chinese" in payload["messages"][0]["content"]


def test_extract_content_reads_message_content():
    data = {"choices": [{"message": {"content": "The weather is nice."}}]}
    assert extract_content(data) == "The weather is nice."


def test_extract_content_prefers_api_error_message():
    with pytest.raises(RuntimeError, match="Invalid Authentication"):
        extract_content({"error": {"message": "Invalid Authentication"}})


def test_extract_content_rejects_empty_choices():
    with pytest.raises(RuntimeError, match="响应格式异常"):
        extract_content({"choices": []})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Hello world  ", "Hello world"),
        ("```text\nHello world\n```", "Hello world"),
        ('"Hello world"', "Hello world"),
        ("“Hello world”", "Hello world"),
    ],
)
def test_clean_translation(raw, expected):
    assert clean_translation(raw) == expected


def test_create_translator_ali():
    translator = create_translator(
        PROVIDER_ALI,
        {"app_id": "key-id", "secret_key": "key-secret", "region_id": ""},
    )
    assert isinstance(translator, AliTranslator)


def test_create_translator_deepseek():
    translator = create_translator(
        PROVIDER_DEEPSEEK,
        {"api_key": "sk-deepseek", "model": "", "base_url": ""},
    )
    assert isinstance(translator, DeepSeekTranslator)
    # 空白的可选字段回落默认值，不阻断构造
    assert translator._model == DEEPSEEK_DEFAULT_MODEL
    assert translator._url == "https://api.deepseek.com/chat/completions"


def test_create_translator_qwen():
    translator = create_translator(
        PROVIDER_QWEN,
        {"api_key": "sk-qwen", "model": "", "base_url": ""},
    )
    assert isinstance(translator, QwenTranslator)
    assert translator._model == QWEN_DEFAULT_MODEL
    assert translator._url == QWEN_BASE_URL + "/chat/completions"


def test_create_translator_missing_required_key():
    values = {"api_key": "", "model": "deepseek-flash", "base_url": ""}
    assert create_translator(PROVIDER_DEEPSEEK, values) is None


def test_create_translator_unknown_provider():
    assert create_translator("google", {"api_key": "x"}) is None


def test_missing_required_fields_reports_labels():
    assert missing_required_fields(PROVIDER_DEEPSEEK, {"api_key": ""}) == ["API Key"]
    assert missing_required_fields(PROVIDER_DEEPSEEK, {"api_key": "sk"}) == []
    # 有默认值的字段不填也不算缺失（region_id / base_url 均非必填）
    assert missing_required_fields(PROVIDER_ALI, {"app_id": "id", "secret_key": "sk"}) == []
    assert missing_required_fields("google", {}) == ["翻译引擎"]


def test_disable_proxy_env_removes_all_variants(monkeypatch):
    """httpx 与阿里云 SDK 都读代理环境变量，清空时大小写两种写法都不能漏"""
    for name in PROXY_ENV_VARS:
        monkeypatch.setenv(name, "http://127.0.0.1:7890")

    disable_proxy_env()

    assert [name for name in PROXY_ENV_VARS if name in os.environ] == []


def test_deepseek_translate_posts_expected_request():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello world"}}]})

    translator = DeepSeekTranslator(
        api_key="sk-test",
        base_url="https://api.deepseek.com/",
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(translator.translate("你好世界", "zh", "en"))

    assert result == "Hello world"
    assert captured["url"] == "https://api.deepseek.com/chat/completions"
    assert captured["auth"] == "Bearer sk-test"
    assert captured["payload"]["thinking"] == {"type": "disabled"}


def test_deepseek_translate_raises_on_http_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Invalid Authentication"}})

    translator = DeepSeekTranslator(api_key="sk-bad", transport=httpx.MockTransport(handler))
    with pytest.raises(RuntimeError, match="401: Invalid Authentication"):
        asyncio.run(translator.translate("hello", "en", "zh"))


def test_qwen_translate_posts_expected_request():
    """千问请求必须携带 enable_thinking=False 关闭思考模式"""
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello world"}}]})

    translator = QwenTranslator(
        api_key="sk-test",
        base_url="https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/",
        transport=httpx.MockTransport(handler),
    )
    result = asyncio.run(translator.translate("你好世界", "zh", "en"))

    assert result == "Hello world"
    assert "qianwenaiapi.com" in captured["url"]
    assert captured["auth"] == "Bearer sk-test"
    # 千问必须显式关闭思考模式，否则 temperature 不生效
    assert captured["payload"]["enable_thinking"] is False
    assert captured["payload"]["temperature"] == 0


def test_qwen_translate_raises_on_http_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})

    translator = QwenTranslator(api_key="sk-bad", transport=httpx.MockTransport(handler))
    with pytest.raises(RuntimeError, match="401: Invalid API Key"):
        asyncio.run(translator.translate("hello", "en", "zh"))
