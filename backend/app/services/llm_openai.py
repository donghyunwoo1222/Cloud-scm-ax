"""OpenAI REST 어댑터 (챗봇 도구 호출 PR1). llm.ask() 만 이 파일을 쓴다. 기능 코드는 이 파일을 직접 부르지 않는다.

llm_gemini.py 와 같은 방식: 새 라이브러리 없이 표준 urllib 로 Chat Completions 를 부르고, 오류는 세 가지로만 나눈다.
- 429·5xx·연결 끊김 → LLMRetryable, 시간 초과 → TimeoutError: llm.ask 가 짧게 다시 시도한다
- 그 밖(400·401·403·404, 이상한 응답, 너무 큰 응답, 리다이렉트) → OpenAIError: 다시 해도 같아 바로 실패한다
키: Authorization 헤더로만 보낸다. 오류 문장에는 상태 코드만 넣고 키·주소·응답 본문은 넣지 않는다.
비용: 응답의 토큰 수 × OPENAI_PRICE_*(100만 토큰당 달러). 단가가 비어 있으면 llm.default_client 가 이 어댑터를 아예 연결하지 않는다.
"""

import json  # 요청·응답 본문 (JSON)
import urllib.error  # HTTP 오류 종류
import urllib.request  # 표준 HTTP 클라이언트 (새 라이브러리 없음)

from app.config import settings  # OPENAI_*·LLM_* 설정
from app.services.llm import LLMReply, LLMRetryable  # 래퍼가 정한 응답 모양·재시도 오류

URL = "https://api.openai.com/v1/chat/completions"  # OpenAI API 주소 (HTTPS 만)


class OpenAIError(Exception):
    """다시 시도해도 같은 오류. status·cause·finish 는 로그용이며 llm.ask 가 허용 목록으로 걸러 남긴다."""

    def __init__(self, message: str = "", *, status: int | None = None, cause: str | None = None, finish=None,
                 stage: str | None = None, origin: str | None = None):
        super().__init__(message)
        self.status, self.cause, self.finish = status, cause, finish
        self.stage, self.origin = stage, origin  # 실패 단계·원래 예외 클래스 이름(진단 로그용. 문장은 남기지 않는다)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """리다이렉트를 따라가지 않는다(헤더의 키가 다른 주소로 가지 않게)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect)  # 이 어댑터 전용 연결 도구. 테스트는 가짜로 바꿔 끼운다


class OpenAIClient:
    def complete(self, system: str, user: str, timeout: float) -> LLMReply:
        """지시(system)와 데이터(user)를 다른 메시지에 담아 한 번 부른다. 재시도는 llm.ask 가 한다."""
        body = {
            "model": settings.openai_model,
            "messages": [{"role": "system", "content": system},  # 지시문·스키마는 system 에만
                         {"role": "user", "content": user}],  # 구분자로 감싼 데이터는 user 에만
            "response_format": {"type": "json_object"},  # JSON 으로만 답하게 한다 (검증은 llm.ask 의 Pydantic)
            "max_completion_tokens": settings.llm_max_output_tokens,  # 출력 길이(=비용) 상한
            "reasoning_effort": settings.llm_reasoning_effort,  # 추론 강도. 기본 low: 추론이 출력 상한을 다 써 빈 응답이 되는 것을 줄인다
        }
        request = urllib.request.Request(
            URL, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {settings.openai_api_key.get_secret_value()}"},  # 키는 헤더로만
            method="POST",
        )
        limit = settings.llm_max_response_bytes
        try:
            with _opener.open(request, timeout=timeout) as response:
                raw = response.read(limit + 1)  # 상한보다 1바이트 더 읽어 넘쳤는지만 본다
        except urllib.error.HTTPError as exc:
            exc.close()  # 오류 응답 본문은 읽지 않는다
            if exc.code == 429 or exc.code >= 500:
                raise LLMRetryable(f"HTTP {exc.code}", status=exc.code, cause="http") from None
            raise OpenAIError(f"HTTP {exc.code}", status=exc.code, cause="http") from None
        except TimeoutError:
            raise TimeoutError("timeout") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise TimeoutError("timeout") from None
            raise LLMRetryable("connection", cause="connection") from None
        except ValueError as exc:  # 헤더 값에 줄바꿈 등이 있으면 http.client 가 연결 전에 거부한다(UnicodeEncodeError 포함). 문장에 키가 섞일 수 있어 이름만 쓴다
            raise OpenAIError("request rejected", cause="bad_request", stage="send", origin=type(exc).__name__) from None
        except OSError:
            raise LLMRetryable("connection", cause="connection") from None
        if len(raw) > limit:
            raise OpenAIError("response too large", cause="too_large")
        finish = None
        try:
            data = json.loads(raw)
            choice = data["choices"][0]
            finish = choice.get("finish_reason")  # stop·length·content_filter 등
            text = choice["message"]["content"]
            if not isinstance(text, str):  # 거절(refusal)·차단이면 content 가 null 이다
                raise TypeError
            usage = data.get("usage") or {}
            tokens_in = int(usage.get("prompt_tokens", 0))
            tokens_out = int(usage.get("completion_tokens", 0))  # 추론(reasoning) 토큰 포함 합계(completion_tokens_details 는 그 내역일 뿐이라 더하지 않는다)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise OpenAIError("unexpected response", cause="bad_shape", finish=finish, stage="parse_response") from None
        cost = (tokens_in * settings.openai_price_input_usd_per_mtok
                + tokens_out * settings.openai_price_output_usd_per_mtok) / 1_000_000  # 예) 입력 2,000·단가 0.25 → $0.0005
        return LLMReply(text=text, cost_usd=cost, finish_reason=finish, tokens_in=tokens_in)
