"""입고 예정 일정 (#424) 테스트: GET /receipt-schedule. 오늘은 2026-11-06 으로 고정한다."""

from datetime import date, timedelta  # 날짜 고정·이동

from tests.helpers import login_as  # 공통 로그인
from tests.test_dashboard import TODAY as REAL_TODAY
from tests.test_dashboard import (  # 준비 도우미 재사용 (add_move 의 day 는 실제 오늘 기준)
    add_move,
    add_po,
    add_product,
)

URL = "/api/v1/receipt-schedule"
TODAY = date(2026, 11, 6)


def get(client, monkeypatch=None):
    login_as(client)
    response = client.get(URL)
    assert response.status_code == 200, response.json()
    return response.json()["data"]


def setup_today(monkeypatch):
    monkeypatch.setattr("app.api.receipt_schedule.seoul_today", lambda: TODAY)


def days_ago(d: date) -> int:
    """add_move 는 '실제 오늘에서 며칠 전'을 받으므로 고정 날짜를 그 값으로 바꾼다."""
    return (REAL_TODAY - d).days


def keys(data):
    return [(g["key"], g["date"], [ln["po_number"] for ln in g["lines"]]) for g in data["groups"]]


def test_empty(client, world, monkeypatch):
    setup_today(monkeypatch)
    assert get(client)["groups"] == []


def test_group_boundaries_and_supplier_due_priority(client, world, session, monkeypatch):
    """어제=지연, 오늘, 14일째=날짜별, 15일째=그 뒤, 날짜 없음. 회신 납기가 있으면 약속 납기보다 우선."""
    setup_today(monkeypatch)
    p = add_product(session, world, "a", "P1")
    add_po(session, world, "a", "Y", "ORDERED", p, 1, due_date=TODAY - timedelta(days=1))
    add_po(session, world, "a", "T", "ORDERED", p, 2, due_date=TODAY)
    add_po(session, world, "a", "D14", "ORDERED", p, 3, due_date=TODAY + timedelta(days=14))
    add_po(session, world, "a", "D15", "ORDERED", p, 4, due_date=TODAY + timedelta(days=15))
    add_po(session, world, "a", "NONE", "ORDERED", p, 5)
    add_po(session, world, "a", "REPLY", "ORDERED", p, 6, due_date=TODAY - timedelta(days=3),
           supplier_due_date=TODAY + timedelta(days=2))  # 약속은 지났지만 회신은 모레 → 날짜별
    session.commit()
    data = get(client)
    assert keys(data) == [
        ("OVERDUE", None, ["Y"]), ("TODAY", "2026-11-06", ["T"]), ("DATE", "2026-11-08", ["REPLY"]),
        ("DATE", "2026-11-20", ["D14"]), ("LATER", None, ["D15"]), ("UNSCHEDULED", None, ["NONE"]),
    ]
    assert data["groups"][0]["line_count"] == 1 and data["groups"][0]["quantity_by_unit"] == {"개": 1}


def test_partial_receipt_correction_and_closed_excluded(client, world, session, monkeypatch):
    """100 중 입고 70 − 정정 10 = 60 입고 → 남은 40. 전량 입고·RECEIVED·CANCELLED·APPROVED 는 없다. 단위별 합계."""
    setup_today(monkeypatch)
    p = add_product(session, world, "a", "P1")
    q = add_product(session, world, "a", "P2")
    q.unit = "박스"
    due = TODAY + timedelta(days=1)
    line = add_po(session, world, "a", "PART", "ORDERED", p, 100, due_date=due)
    r = add_move(session, world, "a", p, "RECEIPT", "IN", 70, days_ago(TODAY), po_item=line.id)
    add_move(session, world, "a", p, "CORRECTION", "OUT", 10, days_ago(TODAY), reverses=r.id, po_item=line.id)
    full = add_po(session, world, "a", "FULL", "ORDERED", p, 10, due_date=due)
    add_move(session, world, "a", p, "RECEIPT", "IN", 10, days_ago(TODAY), po_item=full.id)
    add_po(session, world, "a", "BOX", "ORDERED", q, 30, due_date=due)
    add_po(session, world, "a", "DONE", "RECEIVED", p, 5, due_date=due)
    add_po(session, world, "a", "CANC", "CANCELLED", p, 5, due_date=due)
    add_po(session, world, "a", "APPR", "APPROVED", p, 5, due_date=due)
    session.commit()
    group = get(client)["groups"][0]
    assert [ln["po_number"] for ln in group["lines"]] == ["BOX", "PART"]
    assert group["line_count"] == 2 and group["quantity_by_unit"] == {"개": 40, "박스": 30}
    assert {ln["po_number"]: ln["remaining_quantity"] for ln in group["lines"]} == {"PART": 40, "BOX": 30}


def test_company_isolation(client, world, session, monkeypatch):
    setup_today(monkeypatch)
    b = add_product(session, world, "b", "B1")
    add_po(session, world, "b", "OTHER", "ORDERED", b, 9, due_date=TODAY)
    session.commit()
    assert get(client)["groups"] == []


def test_requires_login(client, world):
    assert client.get(URL).status_code == 401
