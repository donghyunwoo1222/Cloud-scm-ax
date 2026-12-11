"""자주 주문하는 품목 자동 초안 테스트 (#314 3단계). 슬랙에는 보내지 않는다: 가짜 클라이언트가 기록만 한다.

정기 품목 = 오늘 추천 대상 + 최근 90일 안에 입고 완료(RECEIVED)된 발주가 3장 이상인 품목(임시값, 사용자 결정 2026-12-11).
"""

from contextlib import nullcontext  # 테스트 세션을 닫지 않고 빌려주기
from datetime import datetime, time, timedelta  # 입고 완료 시각

import pytest  # 테스트 도구
from sqlalchemy import select  # 행 조회

from app.clock import SEOUL  # 서울 시간대
from app.models import (  # 발주서, 변경 이력, 공급업체
    PoChangeLog,
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
)
from app.services import auto_draft, slack_approve  # 검사 대상, [승인] 버튼 id
from tests.test_recommendations import TODAY, stock_50_sold_300  # 고정 날짜, 추천 대상 품목
from tests.test_slack_digest import link  # 슬랙 연결 만들기
from tests.test_slack_notify import call, fake, on  # noqa: F401  내부 호출, 가짜 슬랙·켜짐 fixture


@pytest.fixture
def auto_on(on, monkeypatch, session):  # noqa: F811
    monkeypatch.setattr(auto_draft, "SessionLocal", lambda: nullcontext(session))  # 개발 DB 대신 테스트 세션


def received(session, world, product, days_ago: int, key="a", number=None) -> PurchaseOrder:
    """입고 완료된 발주서 한 장(줄 하나). days_ago: 오늘로부터 며칠 전에 RECEIVED 가 됐는지."""
    order = PurchaseOrder(company_id=world[f"{key}_company"].id, supplier_id=product.default_supplier_id,
                          po_number=number or f"PO-R-{product.sku}-{days_ago}", status="RECEIVED",
                          created_by=world[f"{key}_staff"].id,
                          received_at=datetime.combine(TODAY - timedelta(days=days_ago), time(12), SEOUL))
    session.add(order)
    session.flush()
    session.add(PurchaseOrderItem(company_id=order.company_id, purchase_order_id=order.id, product_id=product.id,
                                  quantity=100, unit_price=1000))
    session.commit()
    return order


def regular(session, world, sku, key="a", days=(10, 40, 80), **fields):
    """추천 대상 품목 + 입고 완료 발주 len(days) 장."""
    p = stock_50_sold_300(session, world, sku, key=key, **fields)
    for d in days:
        received(session, world, p, d, key=key)
    return p


def drafts(session, world, key="a"):
    return list(session.scalars(select(PurchaseOrder).where(
        PurchaseOrder.company_id == world[f"{key}_company"].id, PurchaseOrder.status == "DRAFT").order_by(PurchaseOrder.id)))


def product_ids(session, order) -> set[int]:
    return set(session.scalars(select(PurchaseOrderItem.product_id).where(PurchaseOrderItem.purchase_order_id == order.id)))


# ----- 정기 품목 판정 (90일·3장 경계) -----

@pytest.mark.parametrize("days, expect", [
    ((10, 40, 80), True),  # 3장 → 정기
    ((10, 40), False),  # 2장 → 아님
    ((10, 40, 91), False),  # 1장이 90일 밖
    ((10, 40, 90), True),  # 경계: 딱 90일 전은 안
])
def test_regular_needs_three_received_orders_in_90_days(session, world, days, expect):
    p = regular(session, world, "REG", days=days)
    assert (p.id in auto_draft.regular_ids(session, world["a_company"].id, TODAY)) is expect


def test_not_received_and_other_company_orders_do_not_count(session, world):
    p = regular(session, world, "REG", days=(10, 40))
    for status in ("ORDERED", "CANCELLED"):  # 입고 완료가 아닌 발주는 세지 않는다
        o = received(session, world, p, 5, number=f"PO-{status}")
        o.status = status
    session.commit()
    regular(session, world, "REG", key="b")  # 다른 회사의 같은 SKU 는 따로 센다
    assert p.id not in auto_draft.regular_ids(session, world["a_company"].id, TODAY)


# ----- 아침 알림 때 자동 초안 + 관리자 [승인] 버튼 -----

def test_morning_run_drafts_regular_items_only_and_asks_admin(client, session, world, auto_on, fake):  # noqa: F811
    reg = regular(session, world, "REG")
    once = regular(session, world, "ONCE", days=(10,))  # 추천 대상이지만 한 번만 주문 → 초안 안 만듦
    link(session, world, "a_admin", "UA1")
    link(session, world, "a_staff", "UA2")
    assert call(client).status_code == 200
    [order] = drafts(session, world)
    assert product_ids(session, order) == {reg.id} and once.id not in product_ids(session, order)
    assert order.created_by == world["a_admin"].id  # 작성자 = 회사 관리자(승인할 사람)
    row = session.scalar(select(PoChangeLog).where(PoChangeLog.purchase_order_id == order.id))
    assert (row.field, row.old_value, row.new_value, row.reason) == ("status", None, "DRAFT", auto_draft.AUTO_REASON)  # "자동 초안"으로 남긴다
    admin = [t for ch, t, _ in fake.sent if ch == "UA1" and "승인을 기다리는" in t]
    assert len(admin) == 1 and order.po_number in admin[0] and "자동 초안" in admin[0]  # 오늘 만든 초안도 승인 대기에 바로 나온다
    buttons = [e["value"] for blocks in fake.blocks for b in blocks if b.get("type") == "actions"
               for e in b["elements"] if e.get("action_id") == slack_approve.APPROVE_ID]
    assert buttons == [order.po_number]  # 기존 [승인] 버튼, 관리자 메시지 하나에만
    assert not any("승인을 기다리는" in t for ch, t, _ in fake.sent if ch == "UA2")  # 담당자는 승인 대기를 받지 않는다


def test_running_twice_makes_one_draft(client, session, world, auto_on, fake):  # noqa: F811
    regular(session, world, "REG")
    link(session, world, "a_admin", "UA1")
    call(client)
    call(client)
    assert len(drafts(session, world)) == 1


def test_manual_draft_supplier_is_skipped(client, session, world, auto_on, fake):  # noqa: F811
    """사람이 만든 초안에는 섞지 않는다: 같은 공급업체에 작성 중 초안이 있으면 그 업체 품목은 건너뛴다."""
    other = Supplier(company_id=world["a_company"].id, name="A2업체", lead_time_days=5)
    session.add(other)
    session.commit()
    regular(session, world, "REG")  # A업체
    reg2 = regular(session, world, "REG2", supplier=other)  # A2업체
    manual = PurchaseOrder(company_id=world["a_company"].id, supplier_id=world["a_supplier"].id, po_number="PO-MANUAL",
                           status="DRAFT", created_by=world["a_staff"].id)
    session.add(manual)
    session.commit()
    link(session, world, "a_admin", "UA1")
    call(client)
    auto = [o for o in drafts(session, world) if o.po_number != "PO-MANUAL"]
    assert [product_ids(session, o) for o in auto] == [{reg2.id}]
    assert product_ids(session, manual) == set()  # 사람 초안은 그대로


def test_foreign_supplier_and_company_without_admin_skipped(client, session, world, auto_on, fake):  # noqa: F811
    usd = Supplier(company_id=world["a_company"].id, name="해외업체", lead_time_days=5, default_currency="USD")
    session.add(usd)
    session.commit()
    regular(session, world, "FX", supplier=usd)  # 외화 공급업체 품목은 원화 초안에 넣지 않는다
    regular(session, world, "REG", key="b")
    world["b_admin"].is_active = False  # 관리자가 없는 회사는 만들지 않는다(승인할 사람이 없다)
    session.commit()
    link(session, world, "a_admin", "UA1")
    link(session, world, "b_staff", "UB1")
    call(client)
    assert drafts(session, world, "a") == [] and drafts(session, world, "b") == []


def test_auto_draft_listed_first_so_button_is_not_cut(session, world, auto_on):
    """승인 대기 알림은 10줄까지만 버튼을 붙인다. 오래된 초안이 많아도 오늘 자동 초안이 맨 위에 온다."""
    from app.services import slack_notify  # 검사 대상

    old = PurchaseOrder(company_id=world["a_company"].id, supplier_id=world["a_supplier"].id, po_number="PO-OLD",
                        status="DRAFT", created_by=world["a_staff"].id, created_at=datetime.now(SEOUL) - timedelta(days=5))
    other = Supplier(company_id=world["a_company"].id, name="A2업체", lead_time_days=5)
    session.add_all([old, other])
    session.flush()
    session.add(PurchaseOrder(company_id=world["a_company"].id, supplier_id=other.id, po_number="PO-AUTO",
                              status="DRAFT", created_by=world["a_admin"].id))
    session.commit()
    rows = slack_notify.approval_rows(world["a_company"].id, ["PO-AUTO"])
    assert [n for n, _, _ in rows] == ["PO-AUTO", "PO-OLD"]
    assert rows[0][1].endswith("자동 초안") and rows[1][1].endswith("일 지남")
