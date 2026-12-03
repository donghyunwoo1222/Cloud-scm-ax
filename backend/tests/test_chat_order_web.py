"""챗봇 발주 초안(웹) 테스트: POST /chat/orders, /confirm, /cancel. LLM 은 가짜 클라이언트만 쓴다(외부 호출 0번).

품목: 번호 1 = BOX(1박스=100개, 추천 2박스), 번호 2 = ONE(낱개, 추천 160개). 번호는 웹 추천 목록 순서(최신 품목 먼저)다.
슬랙 연결 행은 만들지 않는다(웹은 로그인 사용자만 본다).
"""

import json  # 가짜 LLM 답 만들기
from datetime import UTC, datetime, timedelta  # 만료 흉내

import pytest  # 테스트 도구
from sqlalchemy import func, select  # 개수 세기

from app.config import settings  # 스위치·한도
from app.models import ChatDailyStat, IdempotencyKey, PurchaseOrder, PurchaseOrderItem  # 확인할 표
from app.services import chat_guide, chat_order, chat_order_web, llm  # 대상과 한도 기록
from tests.helpers import login_as  # 로그인
from tests.test_chat_guide_api import FakeLLM, error  # 같은 가짜 LLM·오류 확인 도우미
from tests.test_recommendations import TODAY, stock_50_sold_300  # 추천 대상 품목 준비

URL = "/api/v1/chat/orders"
NOW = datetime(2026, 12, 3, 3, 0, tzinfo=UTC)  # 가짜 지금 시각 (토큰 만료 기준)


def L(n, amount=None, unit="order"):
    return {"n": n, "amount": amount, "unit": unit}


def says(*lines):
    return json.dumps({"lines": list(lines)})


@pytest.fixture
def on(monkeypatch):
    """챗봇·발주 초안·LLM 을 켠 상태(넉넉한 한도). 지금 시각은 NOW 로 고정."""
    llm.reset()
    chat_guide.reset()
    for name, value in (("llm_enabled", True), ("llm_daily_calls_per_company", 1000), ("llm_monthly_budget_usd", 10.0),
                        ("llm_max_retries", 0), ("chat_guide_enabled", True), ("chat_order_enabled", True),
                        ("chat_guide_per_minute", 100), ("chat_guide_daily_per_company", 100)):
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(chat_order_web, "now", lambda: NOW)
    yield
    llm.reset()
    chat_guide.reset()


@pytest.fixture
def shop(session, world):
    """회사 A: BOX(번호 1)·ONE(번호 2) 모두 추천 대상. 공급업체에 연락처·메일을 넣어 LLM 으로 새지 않는지 본다."""
    sup = world["a_supplier"]
    sup.contact_name, sup.phone, sup.email = "김담당", "010-1234-5678", "sales@supplier.example"
    one = stock_50_sold_300(session, world, "ONE")
    box = stock_50_sold_300(session, world, "BOX", units_per_box=100, box_unit_cost=90_000, order_unit="박스")
    session.commit()
    return {"one": one, "box": box}


def fake(monkeypatch, *steps):
    client = FakeLLM(steps)
    monkeypatch.setattr(llm, "client", client)
    return client


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()["data"]


def propose(client, text="발주해 줘"):
    return client.post(URL, json={"question": text})


def confirm(client, token):
    return ok(client.post(f"{URL}/confirm", json={"token": token}))


def cancel(client, token):
    return ok(client.post(f"{URL}/cancel", json={"token": token}))


def orders(session, world, key="a"):
    session.expire_all()
    return list(session.scalars(select(PurchaseOrder).where(PurchaseOrder.company_id == world[f"{key}_company"].id)))


def items_of(session, po):
    return list(session.scalars(select(PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id == po.id)))


def stats(session, world):
    session.expire_all()
    row = session.scalar(select(ChatDailyStat).where(ChatDailyStat.company_id == world["a_company"].id))
    return {n: getattr(row, n) for n in ("requests", "answered", "not_found", "failed", "blocked_pii", "limited")} if row else None


# ----- 정상 흐름 -----

@pytest.mark.parametrize("email, who", [("staff@a.test", "a_staff"), ("admin@a.test", "a_admin")])
def test_propose_then_confirm_makes_draft_only(client, session, world, shop, on, monkeypatch, email, who):
    fake(monkeypatch, says(L(1, 3), L(2)))
    login_as(client, email)
    got = ok(propose(client, "1번 3박스, 2번은 추천대로"))
    assert got["outcome"] == "OK" and got["token"]
    assert got["lines"] == [{"n": 1, "product": "BOX 이름 (BOX)", "quantity": "3 박스(300개)"},
                            {"n": 2, "product": "ONE 이름 (ONE)", "quantity": "160개"}]
    assert datetime.fromisoformat(got["expires_at"]) == NOW + timedelta(minutes=30)
    assert not orders(session, world)  # 제안은 아무것도 만들지 않는다

    done = confirm(client, got["token"])
    [po] = orders(session, world)
    assert done["outcome"] == "OK"
    assert done["purchase_orders"] == [{"id": po.id, "po_number": po.po_number, "path": f"/purchase-orders/{po.id}"}]
    assert po.status == "DRAFT" and po.approved_at is None and po.created_by == world[who].id  # 승인 상태가 아니다
    assert sorted(i.quantity for i in items_of(session, po)) == [160, 300]


def test_cancel_then_confirm_is_refused(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)))
    login_as(client)
    token = ok(propose(client))["token"]
    assert cancel(client, token)["outcome"] == "OK"
    assert confirm(client, token)["outcome"] == "ALREADY_DONE"
    assert not orders(session, world)


def test_double_confirm_makes_one_draft(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)))
    login_as(client)
    token = ok(propose(client))["token"]
    assert confirm(client, token)["outcome"] == "OK"
    second = confirm(client, token)
    assert second["outcome"] == "ALREADY_DONE" and second["purchase_orders"] == []
    assert len(orders(session, world)) == 1


# ----- 토큰 -----

def tamper(token):
    body, sig = token.split(".")
    return f"{body}.{sig[:-1]}{'0' if sig[-1] != '0' else '1'}"


def test_token_tampered_or_garbage(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)))
    login_as(client)
    token = ok(propose(client))["token"]
    data = chat_order._open(token, chat_order.WEB.sign_prefix)
    more = chat_order._seal({**data, "items": [[shop["one"].id, 480, 1]]})  # 슬랙 용도 접두어로 서명: 웹에서는 위조
    for bad in (tamper(token), "garbage", "a.b.c", more):
        assert confirm(client, bad)["outcome"] == "INVALID_TOKEN"
    assert not orders(session, world)


def test_web_and_slack_tokens_do_not_mix(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)))
    login_as(client)
    token = ok(propose(client))["token"]
    user = world["a_staff"]
    slack = chat_order.confirm(session, user.company_id, user.id, token, TODAY, NOW)  # 웹 토큰을 슬랙 확정에 넣어도
    assert slack.outcome == "INVALID_TOKEN"
    assert confirm(client, token)["outcome"] == "OK"  # 웹에서는 그대로 된다
    endpoints = set(session.scalars(select(IdempotencyKey.endpoint)))
    assert endpoints == {"web:chat-order"}  # 슬랙 nonce(slack:confirm)와 다른 이름


def test_token_expired_or_other_day(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)))
    login_as(client)
    token = ok(propose(client))["token"]
    monkeypatch.setattr(chat_order_web, "now", lambda: NOW + timedelta(minutes=30))  # 정확히 30분: 만료
    assert confirm(client, token)["outcome"] == "EXPIRED"
    monkeypatch.setattr(chat_order_web, "now", lambda: NOW)
    monkeypatch.setattr(chat_order_web, "seoul_today", lambda: TODAY + timedelta(days=1))  # 날짜가 바뀜
    assert confirm(client, token)["outcome"] == "EXPIRED"
    assert not orders(session, world)


@pytest.mark.parametrize("email", ["admin@a.test", "staff@b.test"])  # 같은 회사 다른 사람, 다른 회사 사람
def test_token_of_other_user_or_company(client, session, world, shop, on, monkeypatch, email):
    fake(monkeypatch, says(L(2)))
    login_as(client)
    token = ok(propose(client))["token"]
    login_as(client, email)
    assert confirm(client, token)["outcome"] == "WRONG_USER"
    assert cancel(client, token)["outcome"] == "WRONG_USER"  # 남의 토큰은 취소도 못 하고 nonce 도 안 쓴다
    login_as(client)
    assert confirm(client, token)["outcome"] == "OK"  # 원래 사람은 그대로 된다
    assert not orders(session, world, "b")


# ----- 서버 검사 (LLM 출력과 상관없이) -----

@pytest.mark.parametrize("lines, note", [
    ([L(9)], "목록에 없는 번호"),
    ([L(0)], "목록에 없는 번호"),
    ([L(1, 2), L(1, 3)], "같은 번호가 여러 번"),
    ([L(2, 0)], "수량이 올바르지"),
    ([L(2, -5)], "수량이 올바르지"),
    ([L(1, 250, "base")], "박스 수로 보내 주세요"),  # 250개 ÷ 100 = 2.5박스
    ([L(2, 640)], "추천 수량의 3배"),  # LLM 이 추천 160 의 4배를 골라도
    ([L(1, 8)], "추천 수량의 3배"),  # 박스: 추천 2박스의 4배
])
def test_server_rejects_bad_lines(client, session, world, shop, on, monkeypatch, lines, note):
    fake(monkeypatch, says(*lines))
    login_as(client)
    got = ok(propose(client))
    assert got["outcome"] == "NO_LINES" and got["token"] is None and got["lines"] == []
    assert note in got["message"]


def test_item_already_in_draft_is_skipped(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)))
    login_as(client)
    assert confirm(client, ok(propose(client))["token"])["outcome"] == "OK"  # ONE 이 든 초안이 생김
    again = ok(propose(client))
    assert again["outcome"] == "NO_LINES" and "이미 작성 중" in again["message"]
    assert len(orders(session, world)) == 1


def test_master_changed_after_proposal_rolls_back(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(1, 2)))
    login_as(client)
    token = ok(propose(client))["token"]
    shop["box"].units_per_box = 50  # 제안 뒤 박스 입수가 바뀌었다
    session.commit()
    assert confirm(client, token)["outcome"] == "CHANGED"
    assert not orders(session, world)
    assert session.scalar(select(func.count()).select_from(IdempotencyKey)) == 0  # 실패는 nonce 도 취소


# ----- 회사 분리·LLM 으로 나가는 칸 -----

def test_company_isolation(client, session, world, shop, on, monkeypatch):
    own_b = stock_50_sold_300(session, world, "B-ONE", key="b")
    session.commit()
    llm_fake = fake(monkeypatch, says(L(1), L(2)))
    login_as(client, "staff@b.test")
    got = ok(propose(client))
    assert [i["sku"] for i in llm_fake.data()["items"]] == ["B-ONE"]  # 회사 A 품목은 LLM 에도 안 간다
    assert [line["n"] for line in got["lines"]] == [1] and "2번" in got["message"]  # 2번은 B 목록에 없다
    confirm(client, got["token"])
    [po] = orders(session, world, "b")
    assert [i.product_id for i in items_of(session, po)] == [own_b.id]
    assert not orders(session, world, "a")


def test_llm_request_has_no_price_or_supplier(client, session, world, shop, on, monkeypatch):
    llm_fake = fake(monkeypatch, says(L(1)))
    login_as(client)
    ok(propose(client, "BOX 3박스"))
    system, user = llm_fake.calls[0]
    data = llm_fake.data()
    assert set(data) == {"message", "items"}
    assert all(set(i) == {"n", "name", "sku", "order_unit", "unit", "recommended_units"} for i in data["items"])
    for secret in ("A업체", "김담당", "010-1234-5678", "sales@supplier.example", "90000", "90,000", "1000",
                   "staff@a.test", "회사A", "unit_cost", "box_unit_cost", "supplier"):
        assert secret not in user and secret not in system


# ----- 스위치·개인정보·한도·통계 -----

@pytest.mark.parametrize("switch", ["chat_order_enabled", "chat_guide_enabled"])
def test_switch_off_refuses_all(client, session, world, shop, on, monkeypatch, switch):
    llm_fake = fake(monkeypatch, says(L(2)))
    login_as(client)
    token = ok(propose(client))["token"]
    monkeypatch.setattr(settings, switch, False)
    error(propose(client), 503, "CHAT_DISABLED")
    error(client.post(f"{URL}/confirm", json={"token": token}), 503, "CHAT_DISABLED")
    error(client.post(f"{URL}/cancel", json={"token": token}), 503, "CHAT_DISABLED")
    assert len(llm_fake.calls) == 1 and not orders(session, world)


def test_order_switch_is_off_by_default():
    assert type(settings).model_fields["chat_order_enabled"].default is False


def test_pii_question_is_blocked(client, session, world, shop, on, monkeypatch):
    llm_fake = fake(monkeypatch, says(L(2)))
    login_as(client)
    error(propose(client, "2번 발주하고 010-1234-5678 로 알려줘"), 422, "CHAT_PII_BLOCKED")
    assert llm_fake.calls == [] and stats(session, world)["blocked_pii"] == 1


def test_per_minute_and_daily_limits(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)))
    login_as(client)
    monkeypatch.setattr(settings, "chat_guide_per_minute", 1)
    ok(propose(client))
    error(propose(client), 429, "CHAT_RATE_LIMITED")
    chat_guide.reset()
    monkeypatch.setattr(settings, "chat_guide_per_minute", 100)
    monkeypatch.setattr(settings, "chat_guide_daily_per_company", 1)  # 오늘 이미 1번 썼다
    error(propose(client), 429, "CHAT_DAILY_LIMIT")
    assert stats(session, world)["limited"] == 2


def test_llm_off_is_counted_failed_and_stats(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)), says())
    login_as(client)
    ok(propose(client))  # OK → answered
    ok(propose(client))  # 고른 줄 없음 → not_found
    monkeypatch.setattr(settings, "llm_enabled", False)
    got = ok(propose(client))
    assert got["outcome"] == "LLM_DISABLED" and got["token"] is None
    assert stats(session, world) == {"requests": 3, "answered": 1, "not_found": 1, "failed": 1, "blocked_pii": 0, "limited": 0}
