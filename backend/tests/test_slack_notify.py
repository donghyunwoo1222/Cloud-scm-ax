"""외부 예약 슬랙 알림 테스트 (#314). 슬랙에는 보내지 않는다: 가짜 클라이언트가 기록만 한다. 날짜는 TODAY 로 고정."""

import logging  # 로그에 토큰·원문이 없는지 확인
from contextlib import nullcontext  # 테스트 세션을 닫지 않고 빌려주기
from datetime import UTC, datetime, time, timedelta  # 만든 시각·회신 시각

import pytest  # 테스트 도구
from pydantic import SecretStr  # 설정의 비밀 글자 타입

from app.clock import SEOUL  # 서울 시간대
from app.config import settings  # INTERNAL_NOTIFY_TOKEN·SLACK_*
from app.models import PoChangeLog, PurchaseOrder, Supplier  # 발주서, 변경 이력, 공급업체
from app.services import slack_client, slack_digest, slack_notify  # 검사 대상
from tests.helpers import FakeSlackClient  # 가짜 슬랙
from tests.test_recommendations import TODAY  # 고정 날짜
from tests.test_slack_digest import TEAM, link  # 슬랙 연결 만들기

TOKEN = "t" * 40  # 테스트용 공유 비밀 (32자 이상)
URL = "/api/v1/internal/slack/notify"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def fake(monkeypatch):
    client = FakeSlackClient()
    monkeypatch.setattr(slack_client, "get_client", lambda: client)  # 외부 호출 0번
    return client


@pytest.fixture
def on(monkeypatch, session, fake, caplog):
    monkeypatch.setattr(settings, "slack_enabled", True)
    monkeypatch.setattr(settings, "slack_team_id", TEAM)
    monkeypatch.setattr(settings, "app_base_url", "https://scm.example.com")
    monkeypatch.setattr(settings, "internal_notify_token", SecretStr(TOKEN))
    monkeypatch.setattr("app.api.internal_notify.seoul_today", lambda: TODAY)  # 날짜 고정
    for mod in (slack_digest, slack_notify):  # 개발 DB 대신 테스트 세션
        monkeypatch.setattr(mod, "SessionLocal", lambda: nullcontext(session))
        monkeypatch.setattr(mod, "ReadSessionLocal", lambda: nullcontext(session))
    monkeypatch.setattr(slack_notify.log, "disabled", False)  # alembic fileConfig 가 꺼 둔 로거를 다시 켠다
    caplog.set_level(logging.INFO)


def po(session, world, key: str, number: str, status: str, **over) -> PurchaseOrder:
    """회사 key(a/b)의 발주서 한 장. 납기·만든 시각은 over 로 정한다."""
    fields = {"supplier_id": world[f"{key}_supplier"].id} | over  # 공급업체는 기본 A업체/B업체, over 로 바꿀 수 있다
    order = PurchaseOrder(company_id=world[f"{key}_company"].id, po_number=number, status=status,
                          created_by=world[f"{key}_admin"].id, **fields)
    session.add(order)
    session.commit()
    return order


def overdue(session, world, key="a", number="PO-OVER-1"):  # 납기 3일 지난 ORDERED
    return po(session, world, key, number, "ORDERED", due_date=TODAY - timedelta(days=3))


def call(client, headers=AUTH):
    return client.post(URL, headers=headers)


# ----- 문 (토큰) -----

def test_closed_when_token_not_set(client, on, monkeypatch, fake):
    monkeypatch.setattr(settings, "internal_notify_token", SecretStr(""))
    assert call(client).status_code == 404
    monkeypatch.setattr(settings, "internal_notify_token", SecretStr("short"))  # 너무 짧은 토큰도 닫힘
    assert call(client, {"Authorization": "Bearer short"}).status_code == 404
    assert fake.sent == []


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}, {"Authorization": f"Bearer {TOKEN}x"}])
def test_missing_or_wrong_token_rejected(client, session, world, on, fake, caplog, headers):
    overdue(session, world)
    link(session, world, "a_staff", "UA1")
    assert call(client, headers).status_code == 401
    assert fake.sent == []
    assert TOKEN not in caplog.text


def test_get_not_allowed(client, on):
    assert client.get(URL, headers=AUTH).status_code == 405  # 상태를 바꾸는 호출이라 POST 만


# ----- 보내기 -----

def test_sends_each_kind_once_and_response_is_numbers_only(client, session, world, on, fake, caplog):
    overdue(session, world)
    other = Supplier(company_id=world["a_company"].id, name="A2업체", lead_time_days=5)  # 공급업체마다 DRAFT 는 하나뿐이라 따로 둔다
    session.add(other)
    session.commit()
    po(session, world, "a", "PO-NEW-1", "DRAFT", supplier_id=other.id)  # 방금 만든 DRAFT 는 승인 대기 아님
    po(session, world, "a", "PO-OLD-1", "DRAFT", created_at=datetime.now(UTC) - timedelta(days=3))
    replied = po(session, world, "a", "PO-REPLY-1", "ORDERED", due_date=TODAY + timedelta(days=5))
    session.add(PoChangeLog(company_id=replied.company_id, purchase_order_id=replied.id, field="supplier_due_date",
                            new_value="2026-12-20", changed_by=None,
                            created_at=slack_notify.reply_window(TODAY)[1] - timedelta(hours=12)))  # 공급업체 회신 (행위자 없음, 기간 안)
    session.commit()
    link(session, world, "a_admin", "UA1")
    link(session, world, "a_staff", "UA2")
    res = call(client)
    assert res.status_code == 200
    assert res.json() == {"data": {"NO_ITEMS": 2, "SENT": 5}}  # 납기 지남 2명 + 승인 대기 관리자 1명 + 회신 2명. 추천은 0개라 요약은 NO_ITEMS
    by_user: dict[str, list[str]] = {}
    for channel, text, _ in fake.sent:
        by_user.setdefault(channel, []).append(text)
    assert len(by_user["UA1"]) == 3 and len(by_user["UA2"]) == 2  # 담당자는 승인 대기를 받지 않는다
    admin = "\n".join(by_user["UA1"])
    assert "PO-OVER-1 · A업체 · 납기" in admin and "(3일 지남)" in admin
    assert "PO-OLD-1" in admin and "PO-NEW-1" not in admin
    assert "PO-REPLY-1 · A업체" in admin
    assert "https://scm.example.com/purchase-orders" in admin
    assert "PO-OVER-1" not in caplog.text and "UA1" not in caplog.text and TOKEN not in caplog.text  # 원문·슬랙 id·토큰 없음
    # 두 번째 호출: 같은 날이라 아무것도 새로 가지 않는다
    assert call(client).json() == {"data": {"NO_ITEMS": 2, "ALREADY_SENT": 5}}
    assert len(fake.sent) == 5


def test_other_company_is_separate(client, session, world, on, fake):
    overdue(session, world, "a", "PO-A-1")
    overdue(session, world, "b", "PO-B-1")
    link(session, world, "a_staff", "UA1")
    link(session, world, "b_staff", "UB1")
    assert call(client).json() == {"data": {"NO_ITEMS": 2, "SENT": 2}}
    sent = {channel: text for channel, text, _ in fake.sent}
    assert "PO-A-1" in sent["UA1"] and "PO-B-1" not in sent["UA1"]
    assert "PO-B-1" in sent["UB1"] and "PO-A-1" not in sent["UB1"]


def test_slack_disabled_or_unlinked_sends_nothing(client, session, world, on, fake, monkeypatch):
    overdue(session, world)
    assert call(client).json() == {"data": {}}  # 연결된 사람 없음
    link(session, world, "a_staff", "UA1")
    monkeypatch.setattr(settings, "slack_enabled", False)
    assert call(client).json() == {"data": {}}
    assert fake.sent == []


def test_one_failure_does_not_block_others(client, session, world, on, monkeypatch, caplog):
    overdue(session, world, "a", "PO-A-1")
    overdue(session, world, "b", "PO-B-1")
    link(session, world, "a_staff", "UA1")
    link(session, world, "b_staff", "UB1")
    real = slack_notify.find_overdue

    def broken(company_id, today):  # 회사 A 조회만 실패
        if company_id == world["a_company"].id:
            raise RuntimeError("boom")
        return real(company_id, today)

    monkeypatch.setattr(slack_notify, "FINDERS", slack_notify.FINDERS | {"overdue": broken})
    assert call(client).json() == {"data": {"NO_ITEMS": 2, "ERROR": 1, "SENT": 1}}
    assert "kind=overdue outcome=ERROR" in caplog.text and "RuntimeError" in caplog.text  # 삼키지 않고 로그


# ----- 순수 함수 -----

def test_list_message_overflow_and_no_link():
    lines = [f"PO-{i}" for i in range(12)]
    msg = slack_notify.build_list_message("제목", lines, "http://localhost:3000", "/purchase-orders")
    assert "12건 있어요." in msg and "· PO-9" in msg and "PO-10" not in msg
    assert msg.endswith("외 2건은 웹의 '발주서' 화면에서 확인해 주세요.")


def test_reply_window_is_fixed_by_date():
    monday = TODAY - timedelta(days=TODAY.weekday())
    start, end = slack_notify.reply_window(monday)
    assert end == datetime.combine(monday, time(0), SEOUL) and end - start == timedelta(days=3)  # 금·토·일
    start2, end2 = slack_notify.reply_window(monday + timedelta(days=1))
    assert (start2, end2) == (end, end + timedelta(days=1))  # 화요일은 월요일 하루: 앞 기간과 이어지고 겹치지 않는다
