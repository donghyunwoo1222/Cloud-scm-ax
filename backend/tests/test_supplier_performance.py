"""공급업체 실측 리드타임·납기 준수율 테스트 (#419). 발주·입고 이력을 직접 넣어 계산을 고정한다."""

from datetime import datetime, timedelta

import pytest  # 테스트 도구

from app.clock import SEOUL, seoul_today  # 서울 오늘
from app.models import InventoryMovement, Product, PurchaseOrder, PurchaseOrderItem  # 표
from app.services.supplier_performance import summarize  # 순수 함수
from tests.helpers import login_as  # 공통 로그인

TODAY = seoul_today()


@pytest.fixture
def product(world, session):
    p = Product(company_id=world["a_company"].id, sku="PF1", name="품목", unit="개", unit_cost=1000,
                default_supplier_id=world["a_supplier"].id)
    session.add(p)
    session.commit()
    return p


def add_po(session, world, product, *, order_days_ago, receipt_days_ago=(), due=None, supplier_due=None,
           status="RECEIVED", qty=10, corrected=0, company="a"):
    """발주 1건 + 입고들. receipt_days_ago 는 여러 번 입고(앞이 첫 입고). corrected 는 첫 입고를 이만큼 정정."""
    ordered_at = datetime.combine(TODAY - timedelta(days=order_days_ago), datetime.min.time(), tzinfo=SEOUL) + timedelta(hours=10)
    po = PurchaseOrder(company_id=world[f"{company}_company"].id, supplier_id=world[f"{company}_supplier"].id,
                       po_number=f"PO-{order_days_ago}-{session.query(PurchaseOrder).count()}", status=status,
                       created_by=world[f"{company}_staff"].id, ordered_at=ordered_at, due_date=due,
                       supplier_due_date=supplier_due)
    session.add(po)
    session.flush()
    item = PurchaseOrderItem(company_id=po.company_id, purchase_order_id=po.id, product_id=product.id, quantity=100, unit_price=800)
    session.add(item)
    session.flush()
    for k, days in enumerate(receipt_days_ago):
        m = InventoryMovement(company_id=po.company_id, product_id=product.id, movement_type="RECEIPT", direction="IN",
                              quantity=qty, movement_date=TODAY - timedelta(days=days), purchase_order_item_id=item.id,
                              created_by=po.created_by)
        session.add(m)
        session.flush()
        if k == 0 and corrected:
            session.add(InventoryMovement(company_id=po.company_id, product_id=product.id, movement_type="CORRECTION",
                                          direction="OUT", quantity=corrected, movement_date=TODAY, reverses_movement_id=m.id,
                                          reason="오입력", created_by=po.created_by))
    session.commit()
    return po


def perf(client, supplier_id):
    login_as(client)
    return client.get(f"/api/v1/suppliers/{supplier_id}/performance")


def test_normal(client, world, product, session):
    """설정 5일, 실측 8·9·10일 → 중앙값 9, 제안. 납기: 이내 2건 / 늦음 1건 → 2/3."""
    d = TODAY - timedelta(days=1)
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[12], due=TODAY - timedelta(days=10))  # 8일, 늦음 아님(12일 전 입고 ≤ 10일 전)
    add_po(session, world, product, order_days_ago=30, receipt_days_ago=[21], supplier_due=TODAY - timedelta(days=22),  # 9일, 회신 납기가 우선: 늦음
           due=TODAY - timedelta(days=1))
    add_po(session, world, product, order_days_ago=40, receipt_days_ago=[30], due=d)  # 10일, 납기 이내
    r = perf(client, world["a_supplier"].id)
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["measured_lead_time_median"] == 9 and data["sample_count"] == 3 and not data["insufficient_data"]
    assert data["setting_lead_time_days"] == 5
    assert (data["on_time_count"], data["due_count"], data["no_due_count"]) == (2, 3, 0)
    assert data["on_time_rate"] == pytest.approx(2 / 3)
    assert data["suggestion"] == "설정 5일 → 실측 9일, 리드타임을 고치면 추천이 더 맞습니다."


def test_fewer_than_three_is_insufficient(client, world, product, session):
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[10])
    add_po(session, world, product, order_days_ago=30, receipt_days_ago=[10])
    data = perf(client, world["a_supplier"].id).json()["data"]
    assert data["sample_count"] == 2 and data["insufficient_data"]
    assert data["measured_lead_time_median"] is None and data["suggestion"] is None


def test_small_gap_no_suggestion(client, world, product, session):
    for _ in range(3):  # 실측 6일, 설정 5일 → 차이 1
        add_po(session, world, product, order_days_ago=20, receipt_days_ago=[14])
    data = perf(client, world["a_supplier"].id).json()["data"]
    assert data["measured_lead_time_median"] == 6 and data["suggestion"] is None


def test_excluded_cases(client, world, product, session):
    """정정으로 0이 된 입고·취소 발주·180일 밖은 뺀다. 일부만 정정(10 중 4)된 입고는 남는다."""
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[10])  # 포함 (10일)
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[10], corrected=10)  # 정정으로 0 → 제외
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[10], corrected=4)  # 포함 (10일)
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[10], status="CANCELLED")  # 취소 → 제외
    add_po(session, world, product, order_days_ago=300, receipt_days_ago=[290])  # 180일 밖 → 제외
    data = perf(client, world["a_supplier"].id).json()["data"]
    assert data["sample_count"] == 2


def test_partial_receipt_uses_first_receipt(client, world, product, session):
    """같은 발주를 12일 전·5일 전 두 번 입고 → 첫 입고(12일 전) 기준 8일, 1건으로 센다."""
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[5, 12])  # 이른 입고가 두 번째로 들어와도 가장 이른 날
    data = perf(client, world["a_supplier"].id).json()["data"]
    assert data["sample_count"] == 1


def test_no_due_excluded_from_rate(client, world, product, session):
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[10])  # 납기 없음
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[10], due=TODAY - timedelta(days=10))  # 정확히 납기일 = 준수
    data = perf(client, world["a_supplier"].id).json()["data"]
    assert (data["on_time_count"], data["due_count"], data["no_due_count"]) == (1, 1, 1)
    assert data["on_time_rate"] == 1


def test_no_due_at_all_rate_none(client, world, product, session):
    add_po(session, world, product, order_days_ago=20, receipt_days_ago=[10])
    assert perf(client, world["a_supplier"].id).json()["data"]["on_time_rate"] is None


def test_company_separation(client, world, product, session):
    """다른 회사 공급업체는 404, 다른 회사 발주는 내 숫자에 섞이지 않는다."""
    assert perf(client, world["b_supplier"].id).status_code == 404
    pb = Product(company_id=world["b_company"].id, sku="PB", name="B품목", unit="개", unit_cost=1,
                 default_supplier_id=world["b_supplier"].id)
    session.add(pb)
    session.commit()
    add_po(session, world, pb, order_days_ago=20, receipt_days_ago=[10], company="b")
    assert perf(client, world["a_supplier"].id).json()["data"]["sample_count"] == 0


def test_summarize_pure():
    day = TODAY
    orders = [{"ordered_date": day - timedelta(days=n), "first_receipt": day, "due": None} for n in (8, 9, 10)]
    assert summarize(orders, 9)["suggestion"] is None
