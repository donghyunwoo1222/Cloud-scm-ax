"""POST /chat/tools 의 with_guide 옵션: GUIDE 질문 하나를 한 요청(분당 1칸·회사 상한 1칸·통계 1칸)으로 안내 답까지 준다.

LLM 은 가짜 클라이언트만 쓴다(실제 외부 호출 없음). with_guide 를 안 켠 요청은 지금과 완전히 같아야 한다.
"""

import json  # 응답 전체를 글자로

import pytest  # 테스트 도구
from sqlalchemy import select  # 통계 행 읽기

from app.config import settings  # 스위치·한도
from app.models import ChatDailyStat  # 통계 행
from app.services import chat_guide, chat_tools, llm  # 한도 기록, GUIDE_TEXT, LLM 래퍼
from tests.helpers import login_as  # 로그인 도우미
from tests.test_chat_guide_api import reply  # 안내 LLM 의 가짜 답 (ANSWER)
from tests.test_chat_tools import FORBIDDEN_KEYS, choice, data, fake  # 같은 도우미 재사용
from tests.test_chat_tools import stats as base_stats
from tests.test_dashboard import add_move, add_product  # 다른 회사 데이터 준비

URL = "/api/v1/chat/tools"
pytestmark = pytest.mark.usefixtures("on")  # 아래 on(챗봇·LLM 켬)을 모든 테스트에 적용


@pytest.fixture
def on(monkeypatch):
    llm.reset()
    chat_guide.reset()
    for name, value in (("llm_enabled", True), ("llm_daily_calls_per_company", 1000), ("llm_monthly_budget_usd", 10.0),
                        ("llm_max_retries", 0), ("chat_guide_enabled", True), ("chat_tools_enabled", True),
                        ("chat_guide_per_minute", 100), ("chat_guide_daily_per_company", 100)):
        monkeypatch.setattr(settings, name, value)
    yield
    llm.reset()
    chat_guide.reset()


def ask(client, with_guide=None, question="발주서는 어떻게 승인해?"):
    body = {"question": question}
    if with_guide is not None:
        body["with_guide"] = with_guide
    return client.post(URL, json=body)


def stats(session, company):
    row = base_stats(session, company)  # 기존 칸 + 입력 토큰
    row["tokens_in"] = session.scalar(select(ChatDailyStat.tokens_in).where(ChatDailyStat.company_id == company.id))
    return row


def slots() -> int:
    return sum(len(v) for v in chat_guide._recent.values())  # 분당 한도에서 쓴 칸


def llm_calls(world) -> int:
    return llm._daily.get(world["a_company"].id, (None, 0))[1]  # LLM 하루 호출 수


# ----- with_guide=false(기본)는 지금과 같다 -----

@pytest.mark.parametrize("flag", [None, False])
def test_without_with_guide_unchanged(client, world, session, monkeypatch, flag):
    llm_client = fake(monkeypatch, choice(kind="GUIDE"))
    login_as(client)
    body = data(ask(client, flag))
    assert set(body) == {"kind", "message", "result", "candidates"}  # guide 칸 없음
    assert body["kind"] == "GUIDE" and body["message"] == chat_tools.GUIDE_TEXT
    assert len(llm_client.calls) == 1 and slots() == 1 and llm_calls(world) == 1
    row = stats(session, world["a_company"])
    assert (row["requests"], row["data_question"], row["failed"]) == (1, 1, 0)


# ----- with_guide=true, GUIDE -----

def test_guide_answer_in_one_request(client, world, session, monkeypatch):
    llm_client = fake(monkeypatch, choice(kind="GUIDE"), reply())
    login_as(client)
    body = data(ask(client, True))
    assert body["kind"] == "GUIDE" and body["result"] is None
    guide = body["guide"]
    assert guide["kind"] == "ANSWER" and guide["sources"][0]["id"] == "G-PO-APPROVE"
    assert guide["sources"][0]["path"] and body["message"] == guide["answer"]
    assert len(llm_client.calls) == 2
    assert slots() == 1 and llm_calls(world) == 2  # 분당 1칸, LLM 자체 호출 수만 2
    row = stats(session, world["a_company"])
    assert (row["requests"], row["answered"], row["data_question"], row["not_found"], row["failed"]) == (1, 1, 0, 0, 0)
    assert row["tokens_in"] == 2468  # 두 호출 입력 토큰 합


@pytest.mark.parametrize(("second", "column"), [
    (reply("NOT_FOUND", "", ()), "not_found"),
    (reply("DATA_QUESTION", "", ("G-START",)), "data_question"),
])
def test_guide_other_kinds_counted_once(client, world, session, monkeypatch, second, column):
    fake(monkeypatch, choice(kind="GUIDE"), second)
    login_as(client)
    assert data(ask(client, True))["guide"]["kind"] in ("NOT_FOUND", "DATA_QUESTION")
    row = stats(session, world["a_company"])
    assert row["requests"] == 1 and row[column] == 1
    assert row["answered"] + row["not_found"] + row["data_question"] + row["failed"] == 1  # 등식 유지


def test_second_llm_failure_gives_fixed_text(client, world, session, monkeypatch):
    fake(monkeypatch, choice(kind="GUIDE"), "형식이 아닌 글")
    login_as(client)
    body = data(ask(client, True))
    assert body["kind"] == "GUIDE" and body["guide"] is None and body["message"] == chat_tools.GUIDE_TEXT
    row = stats(session, world["a_company"])
    assert (row["requests"], row["failed"], row["data_question"]) == (1, 1, 0)
    assert row["tokens_in"] == 2468  # 실패한 호출 토큰도 센다


def test_no_time_left_skips_second_call(client, world, session, monkeypatch):
    llm_client = fake(monkeypatch, choice(kind="GUIDE"), reply())
    clock = [0.0]
    monkeypatch.setattr(llm, "now", lambda: clock[0])
    real = llm_client.complete

    def slow(system, user, timeout):
        clock[0] += 100  # 첫 호출이 마감(기본 20초)보다 오래 걸린 셈
        return real(system, user, timeout)

    monkeypatch.setattr(llm_client, "complete", slow)
    login_as(client)
    body = data(ask(client, True))
    assert body["guide"] is None and body["message"] == chat_tools.GUIDE_TEXT
    assert len(llm_client.calls) == 1 and llm_calls(world) == 1  # 두 번째는 부르지도 않았다
    assert stats(session, world["a_company"])["failed"] == 1


def test_deadline_argument_limits_llm_ask(monkeypatch):
    llm_client = fake(monkeypatch, reply())
    with pytest.raises(llm.LLMUnavailable) as exc:
        llm.ask(1, "chat_guide", {"question": "q", "history": []}, chat_guide.GuideAnswer, deadline=0)
    assert exc.value.reason == "TIMEOUT" and llm_client.calls == []


# ----- with_guide 와 무관한 종류 -----

@pytest.mark.parametrize("step", [choice("stock"), choice(kind="NEED_INFO"), choice(kind="UNSUPPORTED")])
def test_other_kinds_same_with_or_without(client, world, session, monkeypatch, step):
    results = []
    for flag in (False, True):
        chat_guide.reset()
        llm.reset()
        llm_client = fake(monkeypatch, step)
        login_as(client)
        results.append((data(ask(client, flag, "재고 보여줘")), len(llm_client.calls), slots(), llm_calls(world)))
    assert results[0] == results[1] and results[0][1] == 1 and "guide" not in results[0][0]


# ----- 개인정보 원칙(#256) -----

def test_second_call_sends_only_question_and_history(client, world, session, monkeypatch):
    theirs = add_product(session, world, "b", "B-SECRET")
    add_move(session, world, "b", theirs, "RECEIPT", "IN", 9, 1)
    session.commit()
    llm_client = fake(monkeypatch, choice(kind="GUIDE"), reply())
    login_as(client)
    history = [{"question": "이전 질문", "sources": ["G-START", "X-NOT-REAL"]}]
    assert client.post(URL, json={"question": "승인은 어떻게 해?", "with_guide": True, "history": history}).status_code == 200
    assert llm_client.data(1) == {"question": "승인은 어떻게 해?",
                                  "history": [{"question": "이전 질문", "sources": ["G-START"]}]}  # 모르는 근거 ID 는 뺀다
    sent = "".join(system + user for system, user in llm_client.calls)
    assert "B-SECRET" not in sent and not any(key in llm_client.calls[1][1].lower() for key in FORBIDDEN_KEYS)


def test_response_has_no_forbidden_keys(client, world, monkeypatch):
    fake(monkeypatch, choice(kind="GUIDE"), reply())
    login_as(client)
    text = json.dumps(data(ask(client, True)), ensure_ascii=False)
    assert "company_id" not in text and "user_id" not in text
