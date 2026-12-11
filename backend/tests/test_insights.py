# ruff: noqa: F811  (가져온 fixture on 을 테스트 인자로 받는 pytest 방식)
"""개선 제안(점검, #435) 테스트: 판매·입출고·발주 기록으로 규칙 진단. 진단마다 숫자 예시를 정답으로 고정한다.

진단은 저장하지 않고 자동으로 바꾸지 않는다. 관찰(측정값)만 말하고 원인을 단정하지 않는다. 단가·금액·연락처는 내보내지 않는다.
"""

from datetime import timedelta  # 날짜 계산

import pytest  # 테스트 도구

from tests.helpers import login_as  # 공통 로그인
from tests.test_chat_tools import ask, choice, data, fake, on  # noqa: F401  (챗봇 도구 준비, on 은 fixture)
from tests.test_recommendations import (  # 추천 테스트와 같은 준비 도구
    OLD,
    TODAY,
    add_move,
    add_po,
    add_product,
)
from tests.test_supplier_performance import (
    add_po as add_received_po,  # 발주 + 입고 이력 (실측 리드타임용)
)

URL = "/api/v1/insights"
KEYS = {"code", "severity", "target", "observed", "basis", "action", "link", "product_id", "supplier_id"}  # 응답 칸 허용 목록


def get(client, email="staff@a.test"):
    login_as(client, email)
    response = client.get(URL)
    assert response.status_code == 200, response.json()
    return response.json()["data"]


def find(data, code, target_part):
    found = [i for i in data["items"] if i["code"] == code and target_part in i["target"]]
    assert len(found) <= 1, found
    return found[0] if found else None


# ----- 품목 진단 -----

def test_stockout_now_is_high(client, world, session):
    """40일 전 입고 300, 어제 판매 300 → 현재고 0, 일평균 10 → 품절(높음)."""
    p = add_product(session, world, "SO-1")
    add_move(session, world, p, "RECEIPT", "IN", 300, OLD)
    add_move(session, world, p, "SALE", "OUT", 300, 1)
    session.commit()
    i = find(get(client), "STOCKOUT", "SO-1")
    assert i["severity"] == "HIGH" and i["link"] == "/recommendations" and i["product_id"] == p.id
    assert i["observed"] == "현재고 0개, 발주 진행 중 0개, 최근 30일 일평균 10.0개"


def test_stockout_suspected_when_no_sales_because_empty(client, world, session):
    """80일 전 입고 10, 50일 전 판매 10 → 30일 판매 0 + 재고 0 + 예전 판매 → 품절 의심(높음)."""
    p = add_product(session, world, "SO-2")
    add_move(session, world, p, "RECEIPT", "IN", 10, 80)
    add_move(session, world, p, "SALE", "OUT", 10, 50)
    session.commit()
    i = find(get(client), "STOCKOUT", "SO-2")
    assert i["severity"] == "HIGH" and "최근 30일 판매 0개" in i["observed"] and "현재고 0개" in i["observed"]


def alternating_sales(session, world, sku, safety_stock):
    """70일 전 입고 800, 0·2·4…58일 전에 20개씩 판매(30번, 600개) → 60일 일별 판매 [20, 0] 반복, 표준편차 10.

    리드타임 5일 → 제안 ceil(1.65 × 10 × √5) = ceil(36.89) = 37. 현재고 200, 30일 판매 300(일평균 10).
    """
    p = add_product(session, world, sku, safety_stock=safety_stock)
    add_move(session, world, p, "RECEIPT", "IN", 800, 70)
    for day in range(0, 60, 2):
        add_move(session, world, p, "SALE", "OUT", 20, day)
    return p


def test_safety_low_uses_same_suggestion_as_recommendations(client, world, session):
    alternating_sales(session, world, "SF-1", 20)
    alternating_sales(session, world, "SF-2", 40)  # 이미 제안보다 크면 진단하지 않는다
    session.commit()
    data = get(client)
    i = find(data, "SAFETY_LOW", "SF-1")
    assert i["severity"] == "MEDIUM" and i["link"] == "/products"
    assert i["observed"] == "안전재고 20개, 판매 변동 기준 제안 37개"
    assert find(data, "SAFETY_LOW", "SF-2") is None


def test_demand_up_and_down(client, world, session):
    """30일 판매 60(일평균 2.0). 위: 7일 안 3일에 걸쳐 42 → 일평균 6.0, 3.0배. 아래: 7일 판매 0 → 0.0배."""
    up = add_product(session, world, "DU-1")
    add_move(session, world, up, "RECEIPT", "IN", 1000, OLD)
    add_move(session, world, up, "SALE", "OUT", 18, 20)
    for day in (6, 3, 1):  # 6일 전 = 최근 7일(오늘 포함)의 첫날
        add_move(session, world, up, "SALE", "OUT", 14, day)
    down = add_product(session, world, "DD-1")
    add_move(session, world, down, "RECEIPT", "IN", 1000, OLD)
    add_move(session, world, down, "SALE", "OUT", 60, 7)  # 7일 전은 최근 7일 밖
    session.commit()
    data = get(client)
    i = find(data, "DEMAND_UP", "DU-1")
    assert i["severity"] == "MEDIUM" and i["observed"] == "최근 7일 일평균 6.0개, 최근 30일 일평균 2.0개 (3.0배)"
    j = find(data, "DEMAND_DOWN", "DD-1")
    assert j["severity"] == "LOW" and j["observed"] == "최근 7일 일평균 0.0개, 최근 30일 일평균 2.0개 (0.0배)"


def test_one_bulk_sale_is_not_a_trend(client, world, session):
    """하루에 몰린 큰 주문 한 번(어제 42)은 3.0배여도 급증으로 보지 않는다. 판매일이 최근 7일 중 3일 이상이어야 한다."""
    p = add_product(session, world, "DB-1")
    add_move(session, world, p, "RECEIPT", "IN", 1000, OLD)
    add_move(session, world, p, "SALE", "OUT", 18, 20)
    add_move(session, world, p, "SALE", "OUT", 42, 1)
    session.commit()
    assert find(get(client), "DEMAND_UP", "DB-1") is None


def test_demand_change_needs_enough_sales_and_history(client, world, session):
    """30일 판매 10개(기준 30개 미만), 기록 20일(기준 30일 미만)은 비율이 흔들려 진단하지 않는다."""
    few = add_product(session, world, "DF-1")
    add_move(session, world, few, "RECEIPT", "IN", 100, OLD)
    add_move(session, world, few, "SALE", "OUT", 10, 1)
    young = add_product(session, world, "DY-1")
    add_move(session, world, young, "RECEIPT", "IN", 1000, 20)
    add_move(session, world, young, "SALE", "OUT", 18, 15)
    add_move(session, world, young, "SALE", "OUT", 42, 1)
    session.commit()
    data = get(client)
    assert not [i for i in data["items"] if i["code"].startswith("DEMAND") and ("DF-1" in i["target"] or "DY-1" in i["target"])]


def test_overstock_days_of_cover(client, world, session):
    """40일 전 입고 1300, 어제 판매 300 → 현재고 1000 = 일평균 10 의 100일치 ≥ 90일 → 과잉(낮음)."""
    p = add_product(session, world, "OV-1")
    add_move(session, world, p, "RECEIPT", "IN", 1300, OLD)
    add_move(session, world, p, "SALE", "OUT", 300, 1)
    session.commit()
    i = find(get(client), "OVERSTOCK", "OV-1")
    assert i["severity"] == "LOW" and i["link"] == "/inventory"
    assert i["observed"] == "현재고 1000개 = 최근 30일 일평균 10.0개의 100일치"


def test_moq_excess(client, world, session):
    """추천 160개(§5 예시)인데 최소 주문량 400개 → 도착 400 ≥ 필요 160 × 2 → 진단. 200개면 2배 미만이라 진단하지 않는다."""
    for sku, moq in (("MQ-1", 400), ("MQ-2", 200)):
        p = add_product(session, world, sku, min_order_units=moq)
        add_move(session, world, p, "RECEIPT", "IN", 350, OLD)
        add_move(session, world, p, "SALE", "OUT", 300, 1)
    session.commit()
    data = get(client)
    i = find(data, "MOQ_EXCESS", "MQ-1")
    assert i["severity"] == "LOW" and i["observed"] == "필요 160개인데 최소 주문량 때문에 400개를 발주하게 됩니다 (2.5배)"
    assert find(data, "MOQ_EXCESS", "MQ-2") is None


# ----- 공급업체 진단 -----

@pytest.fixture
def received_product(world, session):
    p = add_product(session, world, "SP-1", safety_stock=0)
    session.commit()
    return p


def test_leadtime_gap_and_late_supplier(client, world, session, received_product):
    """설정 5일, 실측 8·9·10일 → 중앙값 9(차이 4 ≥ 2). 납기 3건 모두 늦음 → 0% < 80%."""
    for order, receipt, due in ((20, 12, 15), (30, 21, 25), (40, 30, 35)):
        add_received_po(session, world, received_product, order_days_ago=order, receipt_days_ago=[receipt],
                        due=TODAY - timedelta(days=due))
    data = get(client)
    gap = find(data, "LEADTIME_GAP", "A업체")
    assert gap["severity"] == "MEDIUM" and gap["supplier_id"] == world["a_supplier"].id
    assert gap["observed"] == "설정 리드타임 5일, 실측 중앙값 9일 (발주 3건)"
    assert gap["link"] == f"/suppliers?edit={world['a_supplier'].id}"
    late = find(data, "LATE_SUPPLIER", "A업체")
    assert late["observed"] == "납기 안에 들어온 발주 0/3건 (0%)"


def test_supplier_on_time_and_accurate_is_not_diagnosed(client, world, session, received_product):
    for order, receipt in ((20, 15), (30, 25), (40, 35)):  # 모두 5일, 납기 당일 입고
        add_received_po(session, world, received_product, order_days_ago=order, receipt_days_ago=[receipt],
                        due=TODAY - timedelta(days=receipt))
    data = get(client)
    assert find(data, "LEADTIME_GAP", "A업체") is None and find(data, "LATE_SUPPLIER", "A업체") is None


# ----- 공통 규칙 -----

def test_order_isolation_and_allowed_keys(client, world, session):
    """높음 → 중간 → 낮음 순서. 다른 회사 품목은 안 나온다. 응답 칸은 허용 목록만(단가·금액 없음)."""
    over = add_product(session, world, "OV-2")
    add_move(session, world, over, "RECEIPT", "IN", 1300, OLD)
    add_move(session, world, over, "SALE", "OUT", 300, 1)
    empty = add_product(session, world, "SO-3")
    add_move(session, world, empty, "RECEIPT", "IN", 300, OLD)
    add_move(session, world, empty, "SALE", "OUT", 300, 1)
    other = add_product(session, world, "SO-B", key="b")
    add_move(session, world, other, "RECEIPT", "IN", 300, OLD, key="b")
    add_move(session, world, other, "SALE", "OUT", 300, 1, key="b")
    session.commit()
    data = get(client)
    rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    assert [rank[i["severity"]] for i in data["items"]] == sorted(rank[i["severity"]] for i in data["items"])
    assert data["items"][0]["code"] == "STOCKOUT" and data["count"] == len(data["items"])
    assert not [i for i in data["items"] if "SO-B" in i["target"]]
    assert all(set(i) == KEYS for i in data["items"])
    assert "unit_cost" not in str(data) and "stock_value" not in str(data)


def test_empty_company_and_login_required(client, world):
    assert get(client) == {"items": [], "count": 0}
    client.cookies.clear()
    assert client.get(URL).status_code == 401


# ----- 챗봇 도구 "개선할 점 알려 줘" -----

def test_chat_tool_shows_same_items_and_sends_nothing_back(client, world, session, on, monkeypatch):
    """챗봇 표는 /insights 와 같은 순서·글자. LLM 에는 질문만 가고 진단 결과는 돌아가지 않는다."""
    p = add_product(session, world, "CT-1")
    add_move(session, world, p, "RECEIPT", "IN", 300, OLD)
    add_move(session, world, p, "SALE", "OUT", 300, 1)
    session.commit()
    api = get(client)
    llm_client = fake(monkeypatch, choice("insights"))
    body = data(ask(client, "개선할 점 알려 줘"))
    assert body["kind"] == "TOOL", body
    result = body["result"]
    assert result["link"] == "/dashboard" and result["total"] == api["count"]
    assert [r["target"] for r in result["rows"]] == [i["target"] for i in api["items"]][:10]
    assert result["rows"][0] == {"severity": "높음", "target": api["items"][0]["target"],
                                 "observed": api["items"][0]["observed"], "action": api["items"][0]["action"]}
    for _system, user in llm_client.calls:
        assert "현재고 0개" not in user and "CT-1" not in user


# ----- 전문가가 오해할 수 있는 조합 (#435 리뷰) -----

def test_stockout_covered_by_incoming_order_is_medium_check_delivery(client, world, session):
    """현재고 0이지만 발주함 500개가 오는 중 → 가용 500 > 재주문점 70 이라 추천이 없다. 품절(높음)·"초안 만들기" 대신 납기 확인(중간)."""
    p = add_product(session, world, "SC-1")
    add_move(session, world, p, "RECEIPT", "IN", 300, OLD)
    add_move(session, world, p, "SALE", "OUT", 300, 1)
    add_po(session, world, "PO-SC-1", "ORDERED", p, 500)
    session.commit()
    i = find(get(client), "STOCKOUT", "SC-1")
    assert i["severity"] == "MEDIUM" and i["link"] == "/purchase-orders"
    assert "발주 진행 중 500개" in i["observed"] and "초안" not in i["action"] and "납기" in i["action"]


def test_stockout_suspected_skipped_when_reorder_is_coming(client, world, session):
    """품절 의심(30일 판매 0 + 재고 0)이어도 이미 발주함 수량이 오는 중이면 진단하지 않는다."""
    p = add_product(session, world, "SC-2")
    add_move(session, world, p, "RECEIPT", "IN", 10, 80)
    add_move(session, world, p, "SALE", "OUT", 10, 50)
    add_po(session, world, "PO-SC-2", "ORDERED", p, 200)
    session.commit()
    assert find(get(client), "STOCKOUT", "SC-2") is None


def test_safety_low_needs_spread_sales_and_not_with_overstock(client, world, session):
    """하루에 몰린 판매 한 번(제안이 크게 부풀음)과 과잉재고 품목에는 '안전재고를 올려라'를 내지 않는다."""
    bulk = add_product(session, world, "SB-1")
    add_move(session, world, bulk, "RECEIPT", "IN", 1000, OLD)
    add_move(session, world, bulk, "SALE", "OUT", 300, 1)  # 판매한 날 1일
    over = alternating_sales(session, world, "SB-2", 20)  # 제안 37 > 20 인 품목에
    add_move(session, world, over, "RECEIPT", "IN", 2000, 65)  # 재고를 크게 더해 과잉(200 + 2000 ≥ 일평균 10 × 90)
    session.commit()
    data = get(client)
    assert find(data, "SAFETY_LOW", "SB-1") is None
    assert find(data, "OVERSTOCK", "SB-2") is not None and find(data, "SAFETY_LOW", "SB-2") is None


def test_demand_down_not_reported_when_out_of_stock(client, world, session):
    """재고가 0이라 최근 7일 판매가 없는 것은 수요 감소로 보지 않는다(품절만 낸다)."""
    p = add_product(session, world, "SD-1")
    add_move(session, world, p, "RECEIPT", "IN", 60, OLD)
    add_move(session, world, p, "SALE", "OUT", 60, 8)  # 8일 전에 다 팔려 재고 0, 최근 7일 판매 0
    session.commit()
    data = get(client)
    assert find(data, "STOCKOUT", "SD-1") is not None and find(data, "DEMAND_DOWN", "SD-1") is None
