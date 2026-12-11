"""슬랙 DM 조회 테스트 (#248·#257 후속). 가짜 슬랙·가짜 LLM, 외부 호출 0번.

품목은 test_slack_order 의 shop 과 같다: 회사 A 에 BOX·ONE (단가 90,000 이 든 박스 품목 포함). OTHER_CO 는 회사 B 담당자.
"""

# ruff: noqa: F811, F401  (다른 테스트 파일의 fixture 를 빌려 쓰는 pytest 의 정상 방식)
import pytest  # 테스트 도구
from sqlalchemy import select  # 행 조회

from app.config import settings  # 스위치
from app.models import IdempotencyKey  # 이벤트 키
from app.services import chat_order, slack_events, slack_lookup  # 검사 대상
from tests.test_chat_tools import choice, on  # 조회 도구 켜기·가짜 답 모양
from tests.test_chat_tools import (
    fake as tools_llm,  # 가짜 LLM 끼우기 (이름이 슬랙 fake 와 겹쳐 바꿔 부른다)
)
from tests.test_slack_order import (  # 슬랙 준비 (서명·연결·가짜 슬랙)
    ADMIN,
    OTHER_CO,
    STAFF,
    clean_memory,
    fake,
    logs,
    send,
    shop,
    slack_on,
)

QUESTION = "부족한 재고 알려줘"


def last_text(fake) -> str:
    return fake.sent[-1][1]


# ----- 의도 분류 (규칙) -----

@pytest.mark.parametrize("text", ["부족한 재고 알려줘", "납기 지난 발주서 보여줘", "이번 주 판매량", "공급업체 목록", "재고 어때?"])
def test_lookup_questions(text):
    assert slack_lookup.is_lookup(text)


@pytest.mark.parametrize("text", ["1번 3박스", "2번 50개", "전부", "검정 M 티셔츠 3개", "부족한 재고 전부 발주해줘", "안녕",
                                  "A 품목 300개", "아무 말"])
def test_order_or_plain_text_stays_order(text):
    assert not slack_lookup.is_lookup(text)  # 기존 발주 흐름 그대로 (안녕·아무 말도 지금처럼 발주 해석)


# ----- 조회 DM -----

def test_lookup_answers_with_blocks_and_no_buttons(client, world, shop, on, fake, monkeypatch):
    llm = tools_llm(monkeypatch, choice("stock"))
    assert send(client, QUESTION).status_code == 200  # 먼저 200, 처리는 뒤에서
    text = last_text(fake)
    assert "*재고 조회*" in text and "BOX 이름" in text and "ONE 이름" in text
    assert "웹에서 보기: https://scm.example.com/inventory" in text and slack_lookup.NO_PRICE in text
    assert [b["type"] for b in fake.blocks[-1]] == ["section", "table", "section"]  # Block Kit(제목·표·맺음 글), 버튼 없음
    assert len(llm.calls) == 1 and llm.data() == {"question": QUESTION, "history": []}  # LLM 에는 질문 글만


def test_lookup_shows_top_rows_and_site_link(client, world, shop, on, fake, monkeypatch):
    monkeypatch.setattr(slack_lookup, "SHOW_ROWS", 1)
    tools_llm(monkeypatch, choice("stock"))
    send(client, QUESTION)
    text = last_text(fake)
    assert text.count("\n• ") == 1 and "나머지 1건은 사이트에서 볼 수 있어요. https://scm.example.com/inventory" in text


def test_llm_never_gets_price_or_contacts(client, world, shop, on, fake, monkeypatch):
    llm = tools_llm(monkeypatch, choice("recommendations"))
    send(client, "지금 발주 추천 품목 알려줘")
    sent_to_llm = "".join(user for _, user in llm.calls)
    for secret in ("90000", "90,000", "1000", "@", "unit_cost", "BOX 이름"):  # 단가·연락처·회사 데이터 모두 안 간다
        assert secret not in sent_to_llm
    assert "90,000" not in last_text(fake) and "90000" not in last_text(fake)  # 답에도 단가 없음


def test_other_company_sees_only_its_own_data(client, world, shop, on, fake, monkeypatch):
    tools_llm(monkeypatch, choice("stock"))
    send(client, QUESTION, user=OTHER_CO)  # 회사 B 사람 (회사 A 에만 품목이 있다)
    text = last_text(fake)
    assert "BOX" not in text and "ONE" not in text and "0개" in text


def test_unlinked_user_gets_link_notice_and_no_llm(client, world, shop, on, fake, monkeypatch):
    llm = tools_llm(monkeypatch, choice("stock"))
    send(client, QUESTION, user="U0NOBODY")
    assert fake.sent == [("D1", slack_events.NOT_LINKED, None)] and llm.calls == []


def test_temporary_password_user_is_blocked_like_web(client, session, world, shop, on, fake, monkeypatch):
    llm = tools_llm(monkeypatch, choice("stock"))
    world["a_staff"].must_change_password = True
    session.commit()
    send(client, QUESTION)
    assert last_text(fake) == slack_lookup.NOT_ALLOWED and llm.calls == []


def test_company_switch_off_answers_without_llm(client, world, shop, on, fake, monkeypatch):
    llm = tools_llm(monkeypatch, choice("stock"))
    monkeypatch.setattr(settings, "chat_tools_enabled", False)
    send(client, QUESTION)
    assert llm.calls == [] and last_text(fake) == slack_lookup.TOOLS_OFF  # 슬랙에 맞는 꺼짐 안내


def test_llm_failure_gets_plain_notice(client, world, shop, on, fake, monkeypatch):
    tools_llm(monkeypatch, TimeoutError("slow"))
    send(client, QUESTION)
    assert last_text(fake) == slack_lookup.LLM_DOWN


def test_rate_limit_per_person_applies_to_lookups(client, world, shop, on, fake, monkeypatch):
    llm = tools_llm(monkeypatch, choice("stock"))
    for _ in range(slack_events.RATE_PER_MINUTE + 2):
        send(client, QUESTION)
    assert len(llm.calls) == slack_events.RATE_PER_MINUTE  # 11·12번째는 LLM 까지 안 간다
    assert [s[1] for s in fake.sent].count(slack_events.RATE_LIMITED) == 2
    send(client, QUESTION, user=ADMIN)  # 다른 사람은 따로 센다
    assert len(llm.calls) == slack_events.RATE_PER_MINUTE + 1


def test_lookup_logs_have_no_question_text(client, world, shop, on, fake, logs, monkeypatch):
    monkeypatch.setattr(slack_lookup.log, "disabled", False)  # alembic fileConfig 가 꺼 둔 로거를 다시 켠다
    tools_llm(monkeypatch, choice("stock"))
    send(client, "비밀메모 재고 알려줘")
    assert "slack_lookup outcome=TOOL" in logs() and "outcome=LOOKUP" in logs()
    assert "비밀메모" not in logs() and STAFF not in logs()


# ----- #257: 처리 중 오류 -----

def test_error_after_claim_sends_notice_once(client, session, world, shop, fake, logs, monkeypatch):
    """키를 확정한 뒤 오류가 나면(예: DB 끊김) 무응답 대신 안내 답장을 보내고 키를 푼다(#257).
    그래서 슬랙 재전송은 다시 처리되고, 성공한 뒤의 재전송은 한 번만 처리된다."""
    real = chat_order.propose

    def boom(*args, **kwargs):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(chat_order, "propose", boom)
    send(client, "1번 2박스", event_id="EvErr")
    assert fake.sent == [("D1", slack_events.DM_ERROR, None)]
    assert "outcome=ERROR" in logs() and "db hiccup" not in logs()
    assert session.scalar(select(IdempotencyKey).where(IdempotencyKey.idempotency_key == "EvErr")) is None  # 키를 풀었다
    calls = []
    monkeypatch.setattr(chat_order, "propose", lambda *a, **k: calls.append(1) or real(*a, **k))
    send(client, "1번 2박스", event_id="EvErr")  # 슬랙 재전송: 이번엔 처리된다
    send(client, "1번 2박스", event_id="EvErr")  # 또 재전송: 이미 처리했으니 건너뛴다
    assert len(calls) == 1 and len(fake.sent) == 2
    assert session.scalar(select(IdempotencyKey).where(IdempotencyKey.idempotency_key == "EvErr")) is not None


def test_error_during_lookup_also_sends_notice(client, world, shop, on, fake, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(slack_lookup.chat_tools, "ask_tools", boom)
    send(client, QUESTION)
    assert last_text(fake) == slack_events.DM_ERROR


def test_help_has_lookup_examples():
    for example in ("`부족한 재고 알려줘`", "`납기 지난 발주서 보여줘`", "`이번 주 판매량 알려줘`"):
        assert example in slack_events.HELP
        assert slack_lookup.is_lookup(example.strip("`"))  # 도움말의 예시는 실제로 조회로 간다
