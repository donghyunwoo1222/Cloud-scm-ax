"""#251 승인됨 발주 표시, #255 품절 의심 표시 테스트. 추천 계산(S1~S14)은 바꾸지 않고 응답 칸만 더한다.

공통 조건은 test_recommendations.py 와 같다: 30일 판매 300(일평균 10), 리드타임 5, 안전재고 20 → 재주문점 70.
"""

from app.services.slack_digest import build_message  # 슬랙 글 (순수 함수)
from tests.helpers import login_as  # 공통 로그인
from tests.test_recommendations import (
    TODAY,
    add_move,
    add_po,
    add_product,
    excluded,
    get,
    item,
    stock_50_sold_300,
)


def test_approved_shown_but_quantity_unchanged(client, world, session):
    """승인됨 56개가 있어도 추천 수량은 그대로 160(S1)이고, 줄에 승인된 수량·발주서가 함께 온다. 가용재고에도 안 들어간다."""
    p = stock_50_sold_300(session, world, "APP")
    line = add_po(session, world, "PO-APP", "APPROVED", p, 56)
    row = item(get(client), "APP")
    assert (row["recommended_quantity"], row["in_transit"], row["available"]) == (160, 0, 50)
    assert row["approved"] == {"quantity": 56, "po_count": 1, "purchase_order_id": line.purchase_order_id, "po_number": "PO-APP"}


def test_no_approved_is_null(client, world, session):
    """승인됨 발주가 없으면 null (화면은 표시하지 않는다). DRAFT·CANCELLED·RECEIVED 는 승인됨으로 세지 않는다."""
    p = stock_50_sold_300(session, world, "NOAPP")
    for n, status in enumerate(["DRAFT", "CANCELLED", "RECEIVED"]):
        add_po(session, world, f"PO-N{n}", status, p, 10)
    assert item(get(client), "NOAPP")["approved"] is None


def test_approved_and_ordered_mixed(client, world, session):
    """승인됨 2장(30 + 26)과 ORDERED 20: ORDERED 만 가용재고에 들어가고(50 + 20 = 70 ≤ 70 → 추천 140), 승인됨은 합계 56·2장으로 표시."""
    p = stock_50_sold_300(session, world, "MIX")
    first = add_po(session, world, "PO-M1", "APPROVED", p, 30)
    add_po(session, world, "PO-M2", "APPROVED", p, 26)
    add_po(session, world, "PO-M3", "ORDERED", p, 20)
    row = item(get(client), "MIX")
    assert (row["in_transit"], row["available"], row["recommended_quantity"]) == (20, 70, 140)
    assert row["approved"] == {"quantity": 56, "po_count": 2, "purchase_order_id": first.purchase_order_id, "po_number": "PO-M1"}


def test_approved_other_company_hidden(client, world, session):
    """B 회사의 승인됨 발주는 A 회사 추천에 안 보인다."""
    stock_50_sold_300(session, world, "ISO")
    b = stock_50_sold_300(session, world, "ISO-B", key="b")
    add_po(session, world, "PO-B1", "APPROVED", b, 99, key="b")
    assert item(get(client), "ISO")["approved"] is None


def test_stockout_suspected_when_zero_stock_and_sold_before(client, world, session):
    """40일 전 입고 100 → 35일 전 100개 모두 판매: 재고 0, 30일 판매 0. 제외 코드는 NO_SALES_30D 그대로, 품절 의심 표시."""
    p = add_product(session, world, "OUT")
    add_move(session, world, p, "RECEIPT", "IN", 100, 40)
    add_move(session, world, p, "SALE", "OUT", 100, 35)
    data = get(client)
    row = excluded(data, "OUT")
    assert (row["code"], row["current_stock"], row["stockout_suspected"]) == ("NO_SALES_30D", 0, True)
    assert item(data, "OUT") is None  # 수량 추천 목록에는 들어가지 않는다


def test_not_stockout_when_stock_left_or_never_sold(client, world, session):
    """재고가 남은 판매 없음(S5 모양), 한 번도 안 팔리고 폐기로 0, 판매가 모두 정정된 품목은 품절 의심이 아니다."""
    left = add_product(session, world, "LEFT")
    add_move(session, world, left, "RECEIPT", "IN", 100, 40)
    add_move(session, world, left, "SALE", "OUT", 60, 35)
    never = add_product(session, world, "NEVER")
    add_move(session, world, never, "RECEIPT", "IN", 10, 40)
    add_move(session, world, never, "DISPOSAL", "OUT", 10, 35)
    fixed = add_product(session, world, "FIXED")
    add_move(session, world, fixed, "RECEIPT", "IN", 10, 40)
    sale = add_move(session, world, fixed, "SALE", "OUT", 10, 35)
    add_move(session, world, fixed, "CORRECTION", "IN", 10, 34, reverses=sale.id)  # 판매 취소 → 재고 10
    add_move(session, world, fixed, "DISPOSAL", "OUT", 10, 33)  # 그 뒤 폐기 → 재고 0, 순판매 0
    data = get(client)
    assert {s: excluded(data, s)["stockout_suspected"] for s in ("LEFT", "NEVER", "FIXED")} == {"LEFT": False, "NEVER": False, "FIXED": False}


def test_stockout_keeps_exclusion_priority(client, world, session):
    """재고 0·예전 판매가 있어도 MISSING_INFO(공급업체 비활성)·INSUFFICIENT_DATA(첫 기록 10일 전)가 먼저이고, 그때는 품절 의심을 붙이지 않는다."""
    young = add_product(session, world, "YOUNG")
    add_move(session, world, young, "RECEIPT", "IN", 5, 10)
    add_move(session, world, young, "SALE", "OUT", 5, 9)  # 판매가 있지만 기록 10일 → 데이터 부족이 먼저
    nosup = add_product(session, world, "NOSUP")
    add_move(session, world, nosup, "RECEIPT", "IN", 100, 40)
    add_move(session, world, nosup, "SALE", "OUT", 100, 35)
    off = add_product(session, world, "OFF", is_active=False)  # 비활성 품목은 추천 어디에도 안 나온다
    add_move(session, world, off, "RECEIPT", "IN", 100, 40)
    add_move(session, world, off, "SALE", "OUT", 100, 35)
    world["a_supplier"].is_active = False
    session.flush()
    data = get(client)
    assert (excluded(data, "NOSUP")["code"], excluded(data, "NOSUP")["stockout_suspected"]) == ("MISSING_INFO", False)
    assert (excluded(data, "YOUNG")["code"], excluded(data, "YOUNG")["stockout_suspected"]) == ("MISSING_INFO", False)
    world["a_supplier"].is_active = True
    session.flush()
    data = get(client)
    assert (excluded(data, "YOUNG")["code"], excluded(data, "YOUNG")["stockout_suspected"]) == ("INSUFFICIENT_DATA", False)
    assert excluded(data, "NOSUP")["stockout_suspected"] is True
    assert excluded(data, "OFF") is None and item(data, "OFF") is None


def test_stockout_cannot_become_draft(client, world, session):
    """품절 의심 품목으로 초안을 만들면 기존 규칙대로 409 NOT_RECOMMENDED(NO_SALES_30D). 초안은 생기지 않는다."""
    p = add_product(session, world, "OUTD")
    add_move(session, world, p, "RECEIPT", "IN", 100, 40)
    add_move(session, world, p, "SALE", "OUT", 100, 35)
    session.commit()
    login_as(client)
    response = client.post("/api/v1/recommendations/drafts", json={"items": [{"product_id": p.id, "quantity": 10}]})
    assert response.status_code == 409 and response.json()["error"]["code"] == "NOT_RECOMMENDED"
    assert response.json()["error"]["details"][0]["reason"] == "NO_SALES_30D"


def test_sales_analytics_unchanged_by_approved_and_stockout(client, world, session):
    """판매 분석의 곧 소진(SHORT) = 추천 대상은 승인됨이 있어도 그대로. 품절 의심 품목은 UNKNOWN(추천 제외와 같다)."""
    app = stock_50_sold_300(session, world, "SA-APP")
    add_po(session, world, "PO-SA", "APPROVED", app, 500)  # 승인됨 500 은 가용재고에 안 들어가 여전히 SHORT
    out = add_product(session, world, "SA-OUT")
    add_move(session, world, out, "RECEIPT", "IN", 100, 40)
    add_move(session, world, out, "SALE", "OUT", 100, 35)
    rec = get(client)
    rows = {r["product_sku"]: r for r in client.get("/api/v1/sales-analytics").json()["data"]["items"]}
    assert rows["SA-APP"]["cover_alert"] == "SHORT" and item(rec, "SA-APP") is not None
    assert rows["SA-OUT"]["cover_alert"] == "UNKNOWN" and excluded(rec, "SA-OUT")["stockout_suspected"] is True


def test_slack_line_mentions_approved():
    """슬랙 글: 승인된 수량이 있으면 줄에 붙이고, 없으면(null 또는 칸 없음) 붙이지 않는다."""
    base = {"product_name": "물티슈", "product_sku": "W1", "color": None, "size": None, "spec": None, "unit": "개",
            "order_unit": "개", "unit_factor": 1, "recommended_quantity": 160, "recommended_order_units": 160,
            "recommended_arrival_quantity": 160, "available": 50, "draft": None}
    with_app = build_message([{**base, "approved": {"quantity": 56, "po_count": 1, "purchase_order_id": 1, "po_number": "PO-1"}}], TODAY, "")
    assert "승인된 발주서에 56개 있어요" in with_app
    assert "승인된" not in build_message([{**base, "approved": None}], TODAY, "") and "승인된" not in build_message([base], TODAY, "")
