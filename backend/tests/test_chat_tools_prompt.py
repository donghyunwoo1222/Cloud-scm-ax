# ruff: noqa: F811  (가져온 fixture on 을 테스트 인자로 받는 pytest 방식)
"""챗봇 조회 도구 프롬프트 보정·로그 테스트. LLM 은 가짜만 쓴다(실제 외부 호출 없음).

확인하는 것: 12개 도구 설명(#432 추천 설명·가정 계산, #435 개선 제안 포함), UNSUPPORTED 우선 문구 제거, 통계 칸 불변, 로그에 인자 값·사용자 글·모르는 이름이 안 남음.
"""

import logging  # 로그 잡기

import pytest  # 테스트 도구

from app.services import chat_tools, llm  # 도구 서비스, 프롬프트 모음
from tests.helpers import login_as  # 로그인
from tests.test_chat_tools import ask, choice, data, fake, on, stats  # noqa: F401  (fixture 포함)

LOGGER = "app.services.chat_tools"
SECRET = "sk-SECRET-value-12345"  # 비밀처럼 보이는 값. 인자 값·사용자 글로 넣어 로그에 없음을 확인한다


def prompt() -> str:
    return llm.PROMPTS["chat_tools"]


def test_prompt_describes_all_tools():
    assert len(chat_tools.TOOLS) == 12  # 9개 + explain_recommendation·what_if (#432) + insights (#435)
    for tool in chat_tools.TOOLS:
        line = next((x for x in prompt().splitlines() if x.startswith(f"- {tool}:")), None)
        assert line is not None and " — " in line, tool  # 이름 + 인자 + 설명(결과 칸·흔한 말)이 한 줄에 있다


def test_prompt_rules_prefer_tool_over_unsupported():
    text = prompt()
    assert "모르면 UNSUPPORTED 또는 NEED_INFO" not in text  # 예전 문구 제거
    assert "반드시 TOOL" in text and "어느 도구에도 해당하지 않을 때만 UNSUPPORTED" in text
    assert "UNSUPPORTED 보다 NEED_INFO 를 먼저" in text
    for unsupported in ("납기 회신 여부", "연락처", "결제 조건", "단가", "원가"):
        assert unsupported in text
    assert 'days="7"' in text and "이번 주 판매량" in text and "공급업체 목록과 리드타임" in text


@pytest.mark.parametrize(("reply", "column"), [(choice(kind="UNSUPPORTED"), "not_found"),
                                               (choice("nope_tool"), "failed"),
                                               (choice("stock", limit=99), "failed")])
def test_stat_columns_unchanged(client, world, session, on, monkeypatch, reply, column):
    fake(monkeypatch, reply)
    login_as(client)
    assert data(ask(client))["kind"] == "UNSUPPORTED"
    s = stats(session, world["a_company"])
    assert s[column] == 1 and s["requests"] == 1


def log_text(caplog) -> str:
    return "\n".join(r.getMessage() for r in caplog.records if r.name == LOGGER)


def test_log_has_kind_tool_and_arg_keys_but_no_values(client, world, session, on, monkeypatch, caplog):
    monkeypatch.setattr(chat_tools.log, "disabled", False)  # alembic 이 꺼 둔 로거를 다시 켠다
    caplog.set_level(logging.INFO)
    fake(monkeypatch, choice("stock", status="SHORTAGE", product=SECRET))
    login_as(client)
    assert data(ask(client, f"{SECRET} 재고"))["kind"] == "TOOL"
    text = log_text(caplog)
    assert "outcome=TOOL" in text and "tool=stock" in text and "arg_keys=product,status" in text
    assert SECRET not in text and "SHORTAGE" not in text and "재고" not in text


def test_log_rejected_reasons_hide_unknown_names(client, world, session, on, monkeypatch, caplog):
    monkeypatch.setattr(chat_tools.log, "disabled", False)  # alembic 이 꺼 둔 로거를 다시 켠다
    caplog.set_level(logging.INFO)
    fake(monkeypatch, choice("evil_tool_xyz", zz_key=SECRET), choice("stock", limit=99, hack_key=SECRET))
    login_as(client)
    ask(client)
    ask(client)
    text = log_text(caplog)
    assert "reason=unknown_tool" in text and "reason=invalid_args" in text and "outcome=REJECTED" in text
    assert "arg_keys=limit" in text  # 아는 키만
    for hidden in (SECRET, "evil_tool_xyz", "zz_key", "hack_key"):
        assert hidden not in text
