"""안전재고 제안과 중복 발주 경고 테스트. 추천 공식(S1~S23)은 그대로이고, GET /recommendations?hints=true 일 때만 칸이 붙는다.

공통 조건은 test_recommendations.py 와 같다: 30일 판매 300(일평균 10), 리드타임 5, 안전재고 20 → 재주문점 70, 가용재고 50.
"""

from datetime import date, timedelta  # 날짜 고정

from app.services.recommend import Excluded, suggest_safety_stock  # 순수 함수
from tests.helpers import login_as  # 공통 로그인
from tests.test_recommendations import (
    OLD,
    add_move,
    add_po,
    add_product,
    item,
    stock_50_sold_300,
)

DAY = date(2026, 12, 10)  # 순수 함수 테스트의 오늘 (고정)
OLD_FIRST = DAY - timedelta(days=100)  # 기록이 충분히 오래된 품목


def days(values):
    """오늘부터 거꾸로 values 를 넣은 {날짜: 판매}. values[0] 이 오늘."""
    return {DAY - timedelta(days=n): v for n, v in enumerate(values)}


# ----- 순수 함수 -----

def test_flat_sales_suggest_zero():
    """매일 10개 → 표준편차 0 → 제안 0."""
    assert suggest_safety_stock(DAY, OLD_FIRST, days([10] * 60), 5) == 0


def test_pstdev_times_sqrt_lead_time():
    """[0, 20] 반복 60일 → 모집단 표준편차 10. 리드타임 4 → 1.65 × 10 × 2 = 33 (소수 오차로 34 가 되지 않는다)."""
    assert suggest_safety_stock(DAY, OLD_FIRST, days([0, 20] * 30), 4) == 33
    assert suggest_safety_stock(DAY, OLD_FIRST, days([0, 20] * 30), 5) == 37  # 1.65 × 10 × √5 = 36.89 → 37


def test_missing_days_count_as_zero():
    """60일 중 하루만 60개: 평균 1, pstdev = √(59) ≈ 7.68. 리드타임 1 → 1.65 × 7.68 = 12.67 → 13."""
    assert suggest_safety_stock(DAY, OLD_FIRST, {DAY: 60}, 1) == 13
    assert suggest_safety_stock(DAY, OLD_FIRST, {DAY - timedelta(days=60): 999, DAY: 60}, 1) == 13  # 61일 전은 기간 밖


def test_window_starts_at_first_movement():
    """첫 입출고 30일 전: 그 전 날을 0 으로 세지 않는다. 30일 매일 10 → 편차 0 → 0 (60일로 0 을 채웠다면 5)."""
    assert suggest_safety_stock(DAY, DAY - timedelta(days=29), days([10] * 30), 5) == 0


def test_insufficient_history_and_no_sales():
    """첫 입출고 27일 전 → 자료 부족(28일 경계), 28일 전 → 계산. 60일 판매 0 → 제안 없음."""
    short = suggest_safety_stock(DAY, DAY - timedelta(days=27), days([10] * 28), 5)
    assert isinstance(short, Excluded) and short.code == "INSUFFICIENT_DATA"
    assert suggest_safety_stock(DAY, DAY - timedelta(days=28), days([10] * 29), 5) == 0
    assert suggest_safety_stock(DAY, None, {}, 5).code == "INSUFFICIENT_DATA"
    assert suggest_safety_stock(DAY, OLD_FIRST, {}, 5).code == "NO_SALES_60D"


# ----- API (hints=true) -----

def get_hints(client, email="staff@a.test"):
    login_as(client, email)
    response = client.get("/api/v1/recommendations?hints=true")
    assert response.status_code == 200, response.json()
    return response.json()["data"]


def test_hints_suggestion_uses_net_sales(client, world, session):
    """판매 정정 반영: 어제 SALE 300 에 더해 2일 전 SALE 40 을 넣고 전부 정정하면 그날은 0 으로 센다.

    첫 입출고가 40일 전이라 기간은 41일. 일별 = 어제 300, 나머지 40일 0 → pstdev = 300 × √40 / 41 ≈ 46.28,
    리드타임 5 → 1.65 × 46.28 × √5 = 170.7 → 171.
    """
    p = stock_50_sold_300(session, world, "SF1")
    sale = add_move(session, world, p, "SALE", "OUT", 40, 2)
    add_move(session, world, p, "CORRECTION", "IN", 40, 2, reverses=sale.id)  # 판매 취소 → 순판매 0, 현재고 50 그대로
    session.commit()
    row = item(get_hints(client), "SF1")
    assert (row["safety_stock"], row["safety_stock_suggestion"], row["safety_stock_note"]) == (20, 171, None)
    assert row["recommended_quantity"] == 160  # 추천 공식은 그대로


def test_hints_insufficient_data_note(client, world, session):
    """첫 입출고 20일 전(추천은 14일 기준이라 계산됨, 제안은 28일 기준이라 안 함) → 제안 null, 이유 문장."""
    p = add_product(session, world, "SF2")
    add_move(session, world, p, "RECEIPT", "IN", 350, 20)
    add_move(session, world, p, "SALE", "OUT", 300, 1)
    session.commit()
    row = item(get_hints(client), "SF2")
    assert row["recommended_quantity"] == 160
    assert row["safety_stock_suggestion"] is None and "28일" in row["safety_stock_note"]


def test_hints_other_company_sales_ignored(client, world, session):
    """B 회사의 판매는 A 회사 제안에 섞이지 않는다 (같은 SKU 이름이어도)."""
    stock_50_sold_300(session, world, "SF3")
    b = stock_50_sold_300(session, world, "SF3", key="b")
    add_move(session, world, b, "RECEIPT", "IN", 5000, OLD, key="b")
    add_move(session, world, b, "SALE", "OUT", 5000, 3, key="b")
    session.commit()
    a_row = item(get_hints(client), "SF3")
    b_row = item(get_hints(client, "staff@b.test"), "SF3")
    assert a_row["safety_stock_suggestion"] == 171  # 위 정정 테스트와 같은 모양(41일 중 어제 300 하루)
    assert b_row["safety_stock_suggestion"] != a_row["safety_stock_suggestion"]


def test_pending_covers_true_and_false(client, world, session):
    """승인 56 → 50 + 56 = 106 > 70 이라 참. 승인 10 + 초안 10 → 70 은 넘지 않아 거짓. 둘 다 없으면 거짓·0."""
    big = stock_50_sold_300(session, world, "PC1")
    add_po(session, world, "PO-PC1", "APPROVED", big, 56)
    small = stock_50_sold_300(session, world, "PC2")
    add_po(session, world, "PO-PC2", "APPROVED", small, 10)
    add_po(session, world, "PO-PC3", "DRAFT", small, 10)
    stock_50_sold_300(session, world, "PC3")
    session.commit()
    data = get_hints(client)
    assert (item(data, "PC1")["pending_quantity"], item(data, "PC1")["pending_covers"]) == (56, True)
    assert (item(data, "PC2")["pending_quantity"], item(data, "PC2")["pending_covers"]) == (20, False)
    assert (item(data, "PC3")["pending_quantity"], item(data, "PC3")["pending_covers"]) == (0, False)
    assert all(item(data, s) is not None for s in ("PC1", "PC2", "PC3"))  # 목록에서 빼지 않는다


def test_without_hints_shape_unchanged(client, world, session):
    """hints 없이 부르면 새 칸이 없다 (슬랙·챗봇이 쓰는 기존 모양)."""
    stock_50_sold_300(session, world, "PC4")
    session.commit()
    login_as(client)
    row = item(client.get("/api/v1/recommendations").json()["data"], "PC4")
    assert not {"safety_stock_suggestion", "safety_stock_note", "pending_quantity", "pending_covers"} & set(row)


# ----- 초안 만들기 확인 경고 -----

def test_draft_with_approved_needs_confirm(client, world, session):
    """승인된 발주에 있는 품목은 409 CONFIRM_REQUIRED(아무것도 안 만든다), confirm_warnings=true 로 다시 보내면 201."""
    p = stock_50_sold_300(session, world, "CF1")
    line = add_po(session, world, "PO-CF1", "APPROVED", p, 56)
    session.commit()
    login_as(client)
    body = {"items": [{"product_id": p.id, "quantity": 160}]}
    first = client.post("/api/v1/recommendations/drafts", json=body)
    assert first.status_code == 409 and first.json()["error"]["code"] == "CONFIRM_REQUIRED"
    [w] = first.json()["error"]["details"]["warnings"]
    assert w == {"code": "APPROVED_PO_EXISTS", "product_id": p.id, "sku": "CF1", "quantity": 56,
                 "purchase_order_id": line.purchase_order_id, "po_number": "PO-CF1"}
    second = client.post("/api/v1/recommendations/drafts", json={**body, "confirm_warnings": True})
    assert second.status_code == 201, second.json()


def test_draft_without_approved_needs_no_confirm(client, world, session):
    """승인된 발주가 없으면(다른 회사의 승인됨은 세지 않는다) 확인 없이 바로 201."""
    p = stock_50_sold_300(session, world, "CF2")
    b = stock_50_sold_300(session, world, "CF2", key="b")
    add_po(session, world, "PO-CF2B", "APPROVED", b, 56, key="b")
    session.commit()
    login_as(client)
    assert client.post("/api/v1/recommendations/drafts", json={"items": [{"product_id": p.id, "quantity": 160}]}).status_code == 201
