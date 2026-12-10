"""재고 금액 테스트: 현재고 × 현재 단가. 금액 규칙(stock_value·value_totals), 목록·대시보드·내보내기, 회사 분리, 챗봇 도구 비노출."""

from app.clock import seoul_today
from app.models import Product
from app.services import chat_tools, export
from app.services.stock_value import stock_value, value_totals
from tests.helpers import login_as
from tests.test_recommendations import OLD, add_move, add_product
from tests.test_stock_status import DASH, STOCK, get, rows


def item(session, world, sku, stock, cost, key="a", sold=0, **fields):
    """품목 + 입고(stock + sold) + 판매 sold. cost 는 단가."""
    p = add_product(session, world, sku, key=key, **fields)
    p.unit_cost = cost
    add_move(session, world, p, "RECEIPT", "IN", stock + sold, OLD, key=key)
    if sold:
        add_move(session, world, p, "SALE", "OUT", sold, 1, key=key)
    session.commit()
    return p


def test_rule_pure():
    assert stock_value(30, 1200) == 36000  # 30 × 1,200
    assert stock_value(0, 1200) == 0  # 재고 0 → 0원 (null 아님)
    assert stock_value(30, 0) is None  # 단가 없음 → null, 0원 아님
    assert value_totals([(30, 1200), (5, 0), (0, 0), (2, 500)]) == {"total": 37000, "missing_cost_count": 1}  # 재고 0 인 단가 없음은 세지 않는다


def test_box_item_uses_stock_unit_price(client, world, session):
    # 박스 품목: 낱개 단가 100, 박스(12개) 1,200 → 재고 단위(낱개)로 곱한다. 박스 단가를 또 곱하지 않는다
    item(session, world, "BOX-1", 24, 100, units_per_box=12, box_unit_cost=1200, order_unit="박스")
    assert rows(client, STOCK + "?include_value=true")["BOX-1"]["stock_value"] == 2400
    assert "stock_value" not in rows(client)["BOX-1"]  # 요청하지 않으면 기존 응답 모양 그대로


def test_list_missing_cost_and_zero_stock(client, world, session):
    item(session, world, "OK", 10, 1500)
    item(session, world, "FREE", 10, 0)  # 단가 없음
    item(session, world, "EMPTY", 0, 700, sold=5)  # 입고 5, 판매 5 → 현재고 0
    r = rows(client, STOCK + "?include_value=true")
    assert r["OK"]["stock_value"] == 15000 and r["FREE"]["stock_value"] is None and r["EMPTY"]["stock_value"] == 0
    assert "unit_cost" not in r["OK"]  # 목록에는 금액만, 단가 자체는 이 경로로 새로 나가지 않는다


def test_dashboard_total_inactive_and_company_split(client, world, session):
    item(session, world, "A1", 10, 1000)
    item(session, world, "A2", 3, 0)  # 단가 없음 1개
    old = item(session, world, "A-OFF", 99, 1000)
    session.get(Product, old.id).is_active = False  # 비활성은 합계에서 뺀다
    item(session, world, "B1", 500, 9999, key="b")  # 다른 회사는 섞이지 않는다
    session.commit()
    assert get(client, DASH)["data"]["stock_value"] == {"total": 10000, "missing_cost_count": 1}
    assert get(client, DASH, "staff@b.test")["data"]["stock_value"] == {"total": 500 * 9999, "missing_cost_count": 0}


def test_dashboard_empty_company(client, world):
    assert get(client, DASH)["data"]["stock_value"] == {"total": 0, "missing_cost_count": 0}


def test_dead_stock_and_overstock_values(client, world, session):
    # 장기재고: 첫 입고 70일 전, 판매 없음, 재고 8 × 250 / 단가 없음 5개
    for sku, qty, cost in (("DEAD1", 8, 250), ("DEAD2", 5, 0)):
        p = add_product(session, world, sku)
        p.unit_cost = cost
        add_move(session, world, p, "RECEIPT", "IN", qty, 70)
    # 과잉재고: 30일 판매 300(일평균 10), 현재고 1000 ≥ 900, 단가 100
    item(session, world, "OVER", 1000, 100, sold=300)
    session.commit()
    d = get(client, DASH)["data"]
    assert d["dead_stock"]["count"] == 2 and d["dead_stock"]["stock_value"] == {"total": 2000, "missing_cost_count": 1}
    assert {i["sku"]: i["stock_value"] for i in d["dead_stock"]["items"]} == {"DEAD1": 2000, "DEAD2": None}
    assert d["overstock"]["items"][0]["stock_value"] == 100000 and d["overstock_value"] == {"total": 100000, "missing_cost_count": 0}


def test_export_has_value_column_and_chat_tool_hides_it(client, world, session):
    item(session, world, "EXP", 10, 1500)
    login_as(client)
    body = client.get("/api/v1/stock/export", params={"format": "csv"}).content.decode("utf-8-sig")
    header, *lines = [ln.split(",") for ln in body.strip().splitlines()]
    assert header[-1] == export.STOCK_HEADERS[-1] and lines[0][-1] == "15000"
    out = chat_tools.run_stock(session, world["a_staff"], seoul_today(), chat_tools.StockArgs())
    assert "15000" not in str(out) and "stock_value" not in str(out)  # 챗봇·슬랙 결과에는 금액이 나가지 않는다
