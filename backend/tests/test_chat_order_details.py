"""웹 발주 제안의 구조화된 상세와 기존 슬랙 문구를 함께 확인한다."""

import pytest

from app.services import chat_order, chat_order_web
from tests.helpers import login_as
from tests.test_chat_order import link
from tests.test_chat_order_web import NOW, L, fake, ok, on, propose, says
from tests.test_recommendations import TODAY, stock_50_sold_300

pytestmark = pytest.mark.usefixtures(on.__name__)  # 기존 웹 발주 스위치 fixture


def test_order_details_preserve_slack_text(client, session, world, monkeypatch):
    stock_50_sold_300(session, world, "ONE")
    stock_50_sold_300(session, world, "BOX", units_per_box=100, box_unit_cost=90_000, order_unit="박스", min_order_units=5)
    link(session, world, "a_staff")
    monkeypatch.setattr(chat_order, "MAX_LINES", 1)  # 추천 2개 중 첫 후보만 다루도록 상한을 낮춘다
    monkeypatch.setattr(chat_order_web, "seoul_today", lambda: TODAY)
    fake(monkeypatch, says(L(1, 3), L(33), L(33), L(2)))
    login_as(client)

    got = ok(propose(client, "1번은 3박스, 2번과 33번도 추가해 줘"))
    assert got["outcome"] == "OK"
    assert got["lines"] == [{"n": 1, "product": "BOX 이름 (BOX)", "quantity": "3 박스(300개)",
                             "warning": "⚠ 최소 주문량 5박스보다 적어요"}]
    assert got["excluded"] == [{"n": 33, "label": None, "reason_code": "DUPLICATE"},
                               {"n": 2, "label": None, "reason_code": "UNKNOWN_NUMBER"}]
    assert got["truncated"] == {"total": 2, "shown": 1}

    user = world["a_staff"]
    slack = chat_order.propose(session, user.company_id, user.id, "1번은 3박스, 2번과 33번도 추가해 줘", TODAY, NOW)
    assert slack.text == got["message"] == (
        "이대로 발주 초안을 만들까요? (아직 만들지 않았어요)\n"
        "• BOX 이름 (BOX) — 3 박스(300개) ⚠ 최소 주문량 5박스보다 적어요\n"
        "33번: 같은 번호가 여러 번 있어 건너뛰었어요\n"
        "2번: 목록에 없는 번호예요\n"
        "추천 2개 중 앞 1개만 다뤄요. 나머지는 웹에서 확인해 주세요."
    )


def test_order_exclusion_labels_even_when_no_lines_remain(client, session, world, monkeypatch):
    stock_50_sold_300(session, world, "ONE")
    session.commit()
    monkeypatch.setattr(chat_order_web, "seoul_today", lambda: TODAY)
    fake(monkeypatch, says(L(1, 0)))
    login_as(client)

    got = ok(propose(client, "1번 0개"))
    assert got["outcome"] == "NO_LINES" and got["lines"] == []
    assert got["excluded"] == [{"n": 1, "label": "ONE 이름 (ONE)", "reason_code": "BAD_QUANTITY"}]
    assert got["truncated"] is None
    assert got["message"].endswith("\n1번 ONE 이름 (ONE): 수량이 올바르지 않아요")
