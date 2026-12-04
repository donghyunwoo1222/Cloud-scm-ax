"""OpenAI 어댑터·제공자 선택 테스트. 연결 도구(_opener)를 가짜로 바꿔 끼워 실제 네트워크·실제 키는 쓰지 않는다."""

import io  # 가짜 응답 본문
import json  # 요청·응답 본문
import logging  # caplog
import urllib.error  # 가짜 HTTP 오류

import pytest  # 테스트 도구
from pydantic import SecretStr  # 가짜 키를 설정에 넣는 모양

from app.config import Settings, settings  # 설정 (운영 점검은 Settings 를 새로 만들어 본다)
from app.services import llm, llm_openai  # 래퍼와 어댑터
from app.services.llm import LLMOutput, LLMRetryable, LLMUnavailable
from app.services.llm_openai import OpenAIClient, OpenAIError

FAKE_KEY = "sk-fake-test-key-NOT-REAL-0001"  # 테스트 전용 가짜 키 (실제 키 아님)


def openai_body(text='{"column": "B"}', usage=None, finish="stop"):
    """Chat Completions 응답 모양을 흉내 낸 본문."""
    body = {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": finish}]}
    if usage is not None:
        body["usage"] = usage
    return json.dumps(body).encode()


class FakeOpener:
    """정해 둔 순서대로 응답하거나 오류를 던진다. 받은 요청과 timeout 을 기록한다."""

    def __init__(self, steps):
        self.steps, self.requests = list(steps), []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, BaseException):
            raise step
        return io.BytesIO(step)


def http_error(code):
    """오류 본문에 키가 들어 있어도 어댑터가 읽지 않는지 보려고 일부러 넣는다."""
    return urllib.error.HTTPError("https://example.invalid", code, "error", {}, io.BytesIO(b"body " + FAKE_KEY.encode()))


@pytest.fixture
def openai(monkeypatch):
    for name, value in (("llm_provider", "openai"), ("openai_api_key", SecretStr(FAKE_KEY)), ("openai_model", "test-model"),
                        ("openai_price_input_usd_per_mtok", 0.25), ("openai_price_output_usd_per_mtok", 2.0),
                        ("llm_max_output_tokens", 256), ("llm_max_response_bytes", 10_000)):
        monkeypatch.setattr(settings, name, value)


def use(monkeypatch, steps):
    fake = FakeOpener(steps)
    monkeypatch.setattr(llm_openai, "_opener", fake)
    return fake


def test_request_shape_and_cost(openai, monkeypatch):
    fake = use(monkeypatch, [openai_body(usage={"prompt_tokens": 2000, "completion_tokens": 500})])
    reply = OpenAIClient().complete("지시문", "<data-x>\n{}\n</data-x>", timeout=7.5)
    assert reply.text == '{"column": "B"}' and reply.tokens_in == 2000 and reply.finish_reason == "stop"
    assert reply.cost_usd == pytest.approx((2000 * 0.25 + 500 * 2.0) / 1_000_000)  # 0.0005 + 0.001
    request, timeout = fake.requests[0]
    assert timeout == 7.5 and request.full_url == llm_openai.URL and FAKE_KEY not in request.full_url
    assert request.get_header("Authorization") == f"Bearer {FAKE_KEY}"  # 키는 헤더로만
    body = json.loads(request.data)
    assert body["model"] == "test-model" and body["response_format"] == {"type": "json_object"}
    assert body["messages"] == [{"role": "system", "content": "지시문"}, {"role": "user", "content": "<data-x>\n{}\n</data-x>"}]
    assert body["max_completion_tokens"] == 256 and FAKE_KEY not in request.data.decode()


@pytest.mark.parametrize("code", [429, 500, 503])
def test_retryable_status(openai, monkeypatch, code):
    use(monkeypatch, [http_error(code)])
    with pytest.raises(LLMRetryable) as exc:
        OpenAIClient().complete("s", "u", timeout=1)
    assert exc.value.status == code and FAKE_KEY not in str(exc.value)


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_permanent_status(openai, monkeypatch, code):
    use(monkeypatch, [http_error(code)])
    with pytest.raises(OpenAIError) as exc:
        OpenAIClient().complete("s", "u", timeout=1)
    assert str(exc.value) == f"HTTP {code}" and exc.value.__cause__ is None  # 오류 본문·키는 따라가지 않는다


@pytest.mark.parametrize("error", [TimeoutError(), urllib.error.URLError(TimeoutError())])
def test_timeout(openai, monkeypatch, error):
    use(monkeypatch, [error])
    with pytest.raises(TimeoutError):
        OpenAIClient().complete("s", "u", timeout=1)


def test_connection_error_is_retryable(openai, monkeypatch):
    use(monkeypatch, [urllib.error.URLError("refused")])
    with pytest.raises(LLMRetryable):
        OpenAIClient().complete("s", "u", timeout=1)


@pytest.mark.parametrize("raw", [b"not json", b"{}", b'{"choices": []}',
                                 openai_body(text=None, finish="content_filter")])  # 차단: content 가 null
def test_bad_shape(openai, monkeypatch, raw):
    use(monkeypatch, [raw])
    with pytest.raises(OpenAIError) as exc:
        OpenAIClient().complete("s", "u", timeout=1)
    assert exc.value.cause == "bad_shape"


def test_too_large(openai, monkeypatch):
    monkeypatch.setattr(settings, "llm_max_response_bytes", 10)
    use(monkeypatch, [openai_body()])
    with pytest.raises(OpenAIError) as exc:
        OpenAIClient().complete("s", "u", timeout=1)
    assert exc.value.cause == "too_large"


# ----- llm.ask 를 거친 흐름 (한도·형식 검사·로그) -----

class Out(LLMOutput):
    column: str


@pytest.fixture
def wired(openai, monkeypatch):
    llm.reset()
    llm.PROMPTS["test_openai"] = "열 이름을 고른다."
    for name, value in (("llm_enabled", True), ("llm_daily_calls_per_company", 10), ("llm_monthly_budget_usd", 1.0),
                        ("llm_max_retries", 1), ("llm_retry_wait_seconds", 0)):
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(llm, "client", OpenAIClient())
    monkeypatch.setattr(llm, "sleep", lambda s: None)
    monkeypatch.setattr(llm.log, "disabled", False)  # 테스트 DB 를 만든 alembic 의 fileConfig 가 꺼 둔 로거를 다시 켠다
    yield
    llm.reset()
    llm.PROMPTS.pop("test_openai", None)


def test_ask_success_counts_attempt_and_cost(wired, monkeypatch):
    use(monkeypatch, [openai_body(usage={"prompt_tokens": 100, "completion_tokens": 10})])
    assert llm.ask(1, "test_openai", {"a": 1}, Out).column == "B"
    assert llm._daily[1][1] == 1 and llm._monthly[1] > 0  # 한 번 시도 = 1번, 비용이 월 합계에 더해진다


def test_ask_bad_json_is_bad_output(wired, monkeypatch):
    use(monkeypatch, [openai_body(text='{"col": "B"}')])
    with pytest.raises(LLMUnavailable) as exc:
        llm.ask(1, "test_openai", {}, Out)
    assert exc.value.reason == "BAD_OUTPUT"


def test_ask_retries_then_fails_without_leaking_key(wired, monkeypatch, caplog):
    fake = use(monkeypatch, [http_error(503)])
    with caplog.at_level(logging.INFO, logger="app.services.llm"), pytest.raises(LLMUnavailable) as exc:
        llm.ask(1, "test_openai", {}, Out)
    assert exc.value.reason == "UPSTREAM" and len(fake.requests) == 2 and llm._daily[1][1] == 2  # 재시도도 1번씩 센다
    assert FAKE_KEY not in caplog.text and "http=503" in caplog.text


def test_ask_permanent_error_logs_finish_only(wired, monkeypatch, caplog):
    use(monkeypatch, [openai_body(text=None, finish="content_filter")])
    with caplog.at_level(logging.INFO, logger="app.services.llm"), pytest.raises(LLMUnavailable):
        llm.ask(1, "test_openai", {}, Out)
    assert "finish=content_filter" in caplog.text and FAKE_KEY not in caplog.text


def test_ask_budget_exhausted_blocks_next_call(wired, monkeypatch):
    monkeypatch.setattr(settings, "llm_monthly_budget_usd", 0.0001)
    use(monkeypatch, [openai_body(usage={"prompt_tokens": 1000, "completion_tokens": 0})])  # 1,000 × 0.25 / 100만 = $0.00025
    llm.ask(1, "test_openai", {}, Out)
    with pytest.raises(LLMUnavailable) as exc:
        llm.ask(1, "test_openai", {}, Out)
    assert exc.value.reason == "BUDGET"


# ----- 제공자 선택·운영 점검 -----

def test_default_provider_is_gemini():
    assert Settings.model_fields["llm_provider"].default == "gemini"  # 기본값은 기존 동작 그대로


def test_openai_client_needs_key_model_and_prices(openai, monkeypatch):
    assert isinstance(llm.default_client(), OpenAIClient)
    for name, empty in (("openai_api_key", SecretStr("")), ("openai_model", ""),
                        ("openai_price_input_usd_per_mtok", 0.0), ("openai_price_output_usd_per_mtok", 0.0)):
        with monkeypatch.context() as m:
            m.setattr(settings, name, empty)
            assert llm.default_client() is None  # 하나라도 비면 연결하지 않는다(= 꺼짐). 단가가 비면 예산을 셀 수 없어 보수적으로 끈다


PROD = {"app_env": "production", "cookie_secure": True, "secret_key": "x" * 40, "app_base_url": "https://scm.example.com",
        "database_url": "postgresql+psycopg://u:prod-pw@db/scm", "admin_otp_enabled": False}


def test_production_rejects_openai_without_key_model_or_prices():
    with pytest.raises(ValueError) as exc:
        Settings(**PROD, llm_enabled=True, llm_provider="openai")
    text = str(exc.value)
    assert "OPENAI_API_KEY" in text and "OPENAI_MODEL" in text and "OPENAI_PRICE" in text


def test_production_accepts_complete_openai_and_ignores_when_off():
    Settings(**PROD, llm_enabled=True, llm_provider="openai", openai_api_key="k", openai_model="m",
             openai_price_input_usd_per_mtok=0.25, openai_price_output_usd_per_mtok=2.0)
    Settings(**PROD, llm_enabled=False, llm_provider="openai")  # 꺼져 있으면 점검하지 않는다


# ----- 추론 모델이 출력 상한을 다 쓴 경우 (설정은 그대로, 기존 실패 처리) -----

@pytest.mark.parametrize(("content", "reason"), [("", "BAD_OUTPUT"), (None, "UPSTREAM")])
def test_length_cutoff_empty_reply_is_unavailable(wired, monkeypatch, caplog, content, reason):
    """finish_reason=length 로 내용이 빈 글자면 BAD_OUTPUT, null 이면 모양 오류(UPSTREAM). 둘 다 503 이고 다시 시도하지 않는다."""
    fake = use(monkeypatch, [openai_body(text=content, finish="length",
                                         usage={"prompt_tokens": 50, "completion_tokens": 256})])
    with caplog.at_level(logging.INFO, logger="app.services.llm"), pytest.raises(LLMUnavailable) as exc:
        llm.ask(1, "test_openai", {}, Out)
    assert exc.value.reason == reason and exc.value.status == 503 and exc.value.message.startswith("지금은")
    assert len(fake.requests) == 1 and "finish=length" in caplog.text


# ----- 추론 강도·출력 상한·추론 토큰 비용 (PR1.5) -----

def sent_body(monkeypatch):
    fake = use(monkeypatch, [openai_body(usage={"prompt_tokens": 10, "completion_tokens": 10})])
    OpenAIClient().complete("s", "u", timeout=5)
    return json.loads(fake.requests[0][0].data)


def test_reasoning_effort_default_is_low_and_sent_as_chat_completions_name(openai, monkeypatch):
    assert Settings.model_fields["llm_reasoning_effort"].default == "low"
    assert sent_body(monkeypatch)["reasoning_effort"] == "low"  # Chat Completions 의 이름 (Responses 의 reasoning.effort 아님)


@pytest.mark.parametrize("effort", ["none", "low", "medium", "high"])
def test_reasoning_effort_setting_reaches_request(openai, monkeypatch, effort):
    monkeypatch.setattr(settings, "llm_reasoning_effort", effort)
    assert sent_body(monkeypatch)["reasoning_effort"] == effort


@pytest.mark.parametrize("bad", ["xhigh", "max", "LOW", "", "fast"])
def test_reasoning_effort_rejects_other_values(bad):
    with pytest.raises(ValueError):
        Settings(**PROD, llm_reasoning_effort=bad)


def test_max_output_tokens_setting_reaches_request(openai, monkeypatch):
    monkeypatch.setattr(settings, "llm_max_output_tokens", 2048)
    assert sent_body(monkeypatch)["max_completion_tokens"] == 2048
    assert Settings.model_fields["llm_max_output_tokens"].default == 1024  # 기본은 현재 값 유지


def test_reasoning_tokens_are_billed_once_as_output(openai, monkeypatch):
    """completion_tokens(400) 가 추론 300 + 보이는 글 100 의 합이다. 내역(details)을 더하지 않고 합계를 그대로 센다."""
    use(monkeypatch, [openai_body(usage={"prompt_tokens": 1000, "completion_tokens": 400,
                                         "completion_tokens_details": {"reasoning_tokens": 300}})])
    reply = OpenAIClient().complete("s", "u", timeout=5)
    assert reply.cost_usd == pytest.approx((1000 * 0.25 + 400 * 2.0) / 1_000_000)  # 0.00025 + 0.0008


def test_gemini_request_body_unchanged(monkeypatch):
    """Gemini 요청 본문에는 OpenAI 전용 이름이 없다."""
    from app.services import llm_gemini
    fake = FakeOpener([json.dumps({"candidates": [{"content": {"parts": [{"text": "{}"}]}, "finishReason": "STOP"}]}).encode()])
    monkeypatch.setattr(llm_gemini, "_opener", fake)
    monkeypatch.setattr(settings, "llm_api_key", SecretStr("k"))
    monkeypatch.setattr(settings, "llm_model", "m")
    llm_gemini.GeminiClient().complete("s", "u", timeout=5)
    assert "reasoning_effort" not in fake.requests[0][0].data.decode()


# ---- 호출 전 실패 진단 로그 (키 값은 로그에 남지 않는다) ----
BAD_KEY = "sk-fake-bad-key-NOT-REAL-9999\n"  # 줄바꿈이 섞인 가짜 키(환경 변수에 붙여 넣다 생기는 실수)


def test_newline_key_logs_stage_without_key(openai, monkeypatch, caplog):
    """실제 urllib 연결 도구로 줄바꿈 키를 보내면 http.client 가 연결 전에 ValueError 로 거부한다 → stage=send 가 남고 키는 없다."""
    monkeypatch.setattr(llm.log, "disabled", False)  # alembic fileConfig 가 꺼 둔 로거를 다시 켠다(전체 실행에서만 꺼져 있다)
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(BAD_KEY))
    monkeypatch.setattr(llm, "client", OpenAIClient())
    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.setattr(settings, "llm_daily_calls_per_company", 10)
    monkeypatch.setattr(settings, "llm_monthly_budget_usd", 10.0)
    llm.PROMPTS["diag"] = "test"
    llm.reset()
    with caplog.at_level(logging.INFO, logger="app.services.llm"), pytest.raises(LLMUnavailable) as err:
        llm.ask(1, "diag", {"a": 1}, LLMOutput)
    assert err.value.reason == "UPSTREAM"
    line = caplog.records[-1].getMessage()
    assert "error=OpenAIError" in line and "cause=bad_request" in line and "stage=send origin=ValueError" in line
    assert "fake-bad-key" not in caplog.text and "Bearer" not in caplog.text


def test_malformed_key_warns_once_without_value(openai, monkeypatch, caplog):
    monkeypatch.setattr(llm.log, "disabled", False)  # 위와 같은 이유
    monkeypatch.setattr(settings, "openai_api_key", SecretStr(BAD_KEY))
    with caplog.at_level(logging.WARNING, logger="app.services.llm"):
        assert llm.default_client() is not None  # 동작은 그대로(켜진다), 경고만 한 줄
    warns = [r.getMessage() for r in caplog.records if "key looks malformed" in r.getMessage()]
    assert len(warns) == 1 and "whitespace=yes" in warns[0] and "provider=openai" in warns[0]
    assert "fake-bad-key" not in caplog.text and "sk-fake" not in caplog.text


def test_good_key_no_warning(openai, caplog):
    with caplog.at_level(logging.WARNING, logger="app.services.llm"):
        llm.default_client()
    assert "malformed" not in caplog.text
