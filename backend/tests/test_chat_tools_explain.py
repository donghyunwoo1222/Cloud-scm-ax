# ruff: noqa: F811  (가져온 fixture on 을 테스트 인자로 받는 pytest 방식)
"""챗봇 추천 설명(explain_recommendation)·가정 계산(what_if) 도구 테스트 (#432). LLM 은 가짜만 쓴다.

확인하는 것: 추천 화면과 같은 숫자(CLAUDE.md §5 예시 160, S12 → 7), 추천 안 함·제외 사유 설명, 회사 분리,
가정 계산이 DB 를 바꾸지 않음, 범위 밖 가정값 거절, 계산 결과가 LLM 으로 나가지 않음, 후보 선택(pick).
"""

import json  # 응답 전체를 글자로

import pytest  # 테스트 도구
from sqlalchemy import func, select  # 행 수 세기

from app.models import InventoryMovement, Product, PurchaseOrder, PurchaseOrderItem, Supplier  # 표
from app.services import chat_tools, llm  # 도구 서비스, 프롬프트
from tests.helpers import login_as  # 로그인
from tests.test_chat_tools import ask, choice, data, fake, on  # noqa: F401  (fixture 포함)
from tests.test_recommendations import (  # 추천 테스트와 같은 준비 도구 (같은 숫자를 쓰려고)
    OLD,
    add_move,
    add_po,
    add_product,
    get,
    item,
    stock_50_sold_300,
)


def explain(client, monkeypatch, product, question="왜 추천했어?"):
    fake(monkeypatch, choice("explain_recommendation", product=product))
    body = data(ask(client, question))
    assert body["kind"] == "TOOL", body
    return body["result"]


def what_if(client, monkeypatch, **args):
    fake(monkeypatch, choice("what_if", **args))
    body = data(ask(client, "리드타임 바꾸면?"))
    assert body["kind"] == "TOOL", body
    return body["result"]


# ----- 추천 설명 -----

def test_explain_recommended_matches_screen(client, world, session, on, monkeypatch):
    """CLAUDE.md §5 예시(S1): 일평균 10, 리드타임 5, 안전재고 20, 현재고 50 → 재주문점 70, 추천 160."""
    stock_50_sold_300(session, world, "EX-1")
    session.commit()
    login_as(client)
    result = explain(client, monkeypatch, "EX-1")
    assert result["summary"].startswith(
        "최근 30일 판매 300개 → 일평균 10.0개. 재주문점 = 10.0 × 리드타임 5일 + 안전재고 20 = 70. "
        "가용재고 50(현재고 50 + 발주 진행 중 0) ≤ 70 이라 추천했고, 추천 수량은 160개입니다.")
    assert result["link"] == "/recommendations"
    [row] = result["rows"]
    screen = item(get(client), "EX-1")  # 추천 화면이 받는 숫자와 같아야 한다
    assert row["reorder_point"] == "70" and screen["reorder_point"] == 70.0
    assert row["recommended_quantity"] == screen["recommended_quantity"] == 160
    assert row["available"] == screen["available"] == 50
    assert row["avg_daily_sales"] == "10.0" and row["sales_30d"] == 300


def test_explain_s12_decimal_rounds_up_to_7(client, world, session, on, monkeypatch):
    """S12: 30일 판매 7, 리드타임 5, 안전재고 2, 가용재고 0 → 일평균 0.233…, 재주문점 3.17, 추천 6.43 → 7."""
    p = add_product(session, world, "S12", safety_stock=2)
    add_move(session, world, p, "RECEIPT", "IN", 7, OLD)
    add_move(session, world, p, "SALE", "OUT", 7, 1)
    session.commit()
    login_as(client)
    result = explain(client, monkeypatch, "S12")
    [row] = result["rows"]
    assert row["recommended_quantity"] == item(get(client), "S12")["recommended_quantity"] == 7
    assert "일평균 0.2개" in result["summary"] and "= 3.2." in result["summary"]
    assert "가용재고 0(현재고 0 + 발주 진행 중 0) ≤ 3.2 이라 추천했고, 추천 수량은 7개입니다." in result["summary"]


def test_explain_not_recommended_shows_available_over_reorder_point(client, world, session, on, monkeypatch):
    """S3: 진행 중 160 → 가용재고 210 > 70 이라 추천 안 함."""
    p = stock_50_sold_300(session, world, "EX-2")
    add_po(session, world, "PO-EX2", "ORDERED", p, 160)
    session.commit()
    login_as(client)
    result = explain(client, monkeypatch, "EX-2")
    assert "가용재고 210(현재고 50 + 발주 진행 중 160) > 70 이라 지금은 추천하지 않아요." in result["summary"]
    assert result["rows"][0]["recommended_quantity"] is None


@pytest.mark.parametrize(("setup", "words"), [
    ("no_sales", "최근 30일 판매가 없어"),
    ("new", "14일"),
    ("inactive_supplier", "기본 공급업체(꺼진업체)가 비활성"),
])
def test_explain_excluded_reasons(client, world, session, on, monkeypatch, setup, words):
    if setup == "inactive_supplier":
        off = Supplier(company_id=world["a_company"].id, name="꺼진업체", lead_time_days=5, is_active=False)
        session.add(off)
        session.flush()
        p = add_product(session, world, "EX-3", supplier=off)
        add_move(session, world, p, "RECEIPT", "IN", 10, OLD)
    else:
        p = add_product(session, world, "EX-3")
        add_move(session, world, p, "RECEIPT", "IN", 10, OLD if setup == "no_sales" else 3)
    session.commit()
    login_as(client)
    result = explain(client, monkeypatch, "EX-3")
    assert words in result["summary"] and "추천을 계산하지 않아요" in result["summary"]


def test_explain_inactive_product(client, world, session, on, monkeypatch):
    stock_50_sold_300(session, world, "EX-4", is_active=False)
    session.commit()
    login_as(client)
    assert "비활성" in explain(client, monkeypatch, "EX-4")["summary"]


def test_explain_other_company_product_not_found(client, world, session, on, monkeypatch):
    stock_50_sold_300(session, world, "B-ONLY", key="b")
    session.commit()
    login_as(client)
    for reply in (choice("explain_recommendation", product="B-ONLY"), choice("what_if", product="B-ONLY", safety_stock=1)):
        fake(monkeypatch, reply)
        body = data(ask(client))
        assert body["kind"] == "NEED_INFO" and body["candidates"] == [] and body["result"] is None


def test_ambiguous_product_pick_runs_explain(client, world, session, on, monkeypatch):
    """품목 후보가 여러 개면 되묻고, 후보를 누르면 그 품목으로 설명한다."""
    stock_50_sold_300(session, world, "DUP-1")
    stock_50_sold_300(session, world, "DUP-2")
    session.commit()
    login_as(client)
    fake(monkeypatch, choice("explain_recommendation", product="DUP"))
    body = data(ask(client))
    assert body["kind"] == "NEED_INFO" and len(body["picks"]) == 2
    picked = client.post("/api/v1/chat/tools/pick", json={"pick": body["picks"][0]["pick"]})
    assert picked.status_code == 200, picked.text
    assert picked.json()["data"]["result"]["rows"][0]["recommended_quantity"] == 160


# ----- 가정 계산 -----

def _counts(session):
    session.expire_all()
    return [session.scalar(select(func.count()).select_from(t)) for t in (PurchaseOrder, PurchaseOrderItem, InventoryMovement)]


def test_what_if_recomputes_and_leaves_db_unchanged(client, world, session, on, monkeypatch):
    p = stock_50_sold_300(session, world, "WI-1")
    session.commit()
    before = _counts(session)
    login_as(client)
    result = what_if(client, monkeypatch, product="WI-1", lead_time_days=10, safety_stock=30)
    assert result["summary"].startswith("가정값 (저장된 값은 바뀌지 않음)")
    now, hypo = result["rows"]
    assert (now["lead_time_days"], now["safety_stock"], now["reorder_point"], now["recommended_quantity"]) == (5, 20, "70", 160)
    # 가정: 10 × 10 + 30 = 130, 추천 = 10 × (10 + 14) + 30 − 50 = 220
    assert (hypo["lead_time_days"], hypo["safety_stock"], hypo["reorder_point"], hypo["recommended_quantity"]) == (10, 30, "130", 220)
    assert "재주문점 70 → 130" in result["summary"] and "추천 수량 160개 → 220개" in result["summary"]
    assert result["link"] == "/products"  # 안전재고는 품목 화면에서 바꾼다 (초안 만들기 링크 없음)
    assert _counts(session) == before  # 발주서·줄·이력이 생기지 않았다
    session.expire_all()
    assert session.get(Product, p.id).safety_stock == 20 and world["a_supplier"].lead_time_days == 5  # 저장된 값 그대로


def test_what_if_can_turn_off_recommendation(client, world, session, on, monkeypatch):
    stock_50_sold_300(session, world, "WI-2", safety_stock=0)
    session.commit()
    login_as(client)
    result = what_if(client, monkeypatch, product="WI-2", lead_time_days=1)  # 재주문점 10 < 가용재고 50
    assert result["rows"][1]["recommended_quantity"] is None and result["rows"][1]["recommended"] == "아니요"
    assert result["link"] == f"/suppliers?edit={world['a_supplier'].id}"  # 리드타임만 바꾸면 공급업체 수정 화면


def test_what_if_excluded_product_says_why(client, world, session, on, monkeypatch):
    p = add_product(session, world, "WI-3")
    add_move(session, world, p, "RECEIPT", "IN", 10, OLD)
    session.commit()
    login_as(client)
    assert "최근 30일 판매가 없어" in what_if(client, monkeypatch, product="WI-3", safety_stock=5)["summary"]


@pytest.mark.parametrize("args", [
    {"product": "WI-1"},  # 가정값이 하나도 없음
    {"product": "WI-1", "lead_time_days": 366},  # 리드타임 0~365
    {"product": "WI-1", "safety_stock": -1},  # 안전재고 0~100만
    {"product": "WI-1", "lead_time_days": "7"},  # 숫자 글자는 거절 (엄격)
    {"product": "WI-1", "lead_time_days": 7, "company_id": 2},  # 모르는 칸
])
def test_what_if_rejects_bad_args(client, world, session, on, monkeypatch, args):
    stock_50_sold_300(session, world, "WI-1")
    session.commit()
    login_as(client)
    fake(monkeypatch, choice("what_if", **args))
    assert data(ask(client))["kind"] == "UNSUPPORTED"


# ----- LLM 으로 나가는 것 / 누출 -----

def test_calculation_results_never_sent_to_llm(client, world, session, on, monkeypatch):
    stock_50_sold_300(session, world, "LL-1")
    session.commit()
    login_as(client)
    llm_client = fake(monkeypatch, choice("explain_recommendation", product="LL-1"),
                      choice("what_if", product="LL-1", safety_stock=99))
    assert data(ask(client, "LL-1 왜 추천?"))["result"]["rows"]
    assert data(client.post("/api/v1/chat/tools", json={"question": "안전재고 99면?",
                                                        "history": [{"question": "LL-1 왜 추천?", "sources": []}]}))["result"]
    assert llm_client.data(1) == {"question": "안전재고 99면?", "history": ["LL-1 왜 추천?"]}
    for system, user in llm_client.calls:
        for leaked in ("160", "재주문점 =", "가용재고 50", "A업체"):
            assert leaked not in user, leaked


def test_no_cost_in_output(client, world, session, on, monkeypatch):
    stock_50_sold_300(session, world, "CO-1", box_unit_cost=987654, units_per_box=10, order_unit="박스")
    session.commit()
    login_as(client)
    for args in ({"product": "CO-1"}, {"product": "CO-1", "lead_time_days": 7}):
        tool = "what_if" if "lead_time_days" in args else "explain_recommendation"
        fake(monkeypatch, choice(tool, **args))
        assert "987654" not in json.dumps(data(ask(client)), ensure_ascii=False)


def test_prompt_lists_new_tools():
    text = llm.PROMPTS["chat_tools"]
    assert "- explain_recommendation:" in text and "- what_if:" in text
    assert {"explain_recommendation", "what_if"} <= set(chat_tools.TOOLS)
