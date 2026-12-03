# ruff: noqa: F811  (가져온 fixture on·shop 을 테스트 인자로 받는 pytest 방식)
"""챗봇 발주(웹): 승인됨·작성 중 발주서에 이미 든 품목 거르기(skip_approved). 슬랙 채널은 그대로인지도 본다. LLM 은 가짜만 쓴다.

품목: 번호 1 = BOX(추천 2박스), 번호 2 = ONE(추천 160개). 기존 test_chat_order_web.py 의 도우미를 그대로 가져다 쓴다.
"""

from dataclasses import replace  # 슬랙 채널 복사본
from datetime import UTC, datetime  # 슬랙 채널 직접 호출용 시각

from sqlalchemy import select  # 조회

from app.services import chat_order  # 채널 중립 서비스(슬랙 채널 불변 확인)
from tests.helpers import login_as  # 로그인
from tests.test_chat_order_web import (  # noqa: F401  (fixture 포함)
    L,
    cancel,
    confirm,
    fake,
    items_of,
    ok,
    on,
    orders,
    propose,
    says,
    shop,
)
from tests.test_recommendations import TODAY

APPROVED_NOTE = "이미 승인된 발주서에 있어 제외했어요"


def approve_all(session, world):
    """만들어진 초안을 모두 APPROVED 로 바꾼다(승인 API 대신 상태만. 이 테스트의 관심사는 거르기)."""
    for po in orders(session, world):
        po.status = "APPROVED"
    session.commit()


def test_propose_skips_approved_item(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)), says(L(1, 1), L(2)))
    login_as(client)
    confirm(client, ok(propose(client))["token"])  # ONE 초안 → 승인됨
    approve_all(session, world)
    got = ok(propose(client, "1번 1박스, 2번"))
    assert got["outcome"] == "OK" and [x["n"] for x in got["lines"]] == [1]  # 승인된 ONE 은 줄에서 빠진다
    assert APPROVED_NOTE in got["message"] and "ONE 이름" in got["message"]


def test_propose_only_approved_gives_no_lines(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)), says(L(2)))
    login_as(client)
    confirm(client, ok(propose(client))["token"])
    approve_all(session, world)
    got = ok(propose(client))
    assert got["outcome"] == "NO_LINES" and got["token"] is None and APPROVED_NOTE in got["message"]


def test_confirm_blocked_when_approved_after_propose(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)), says(L(2)))
    login_as(client)
    first = ok(propose(client))["token"]
    second = ok(propose(client))["token"]  # 두 제안 모두 아직 아무것도 없을 때
    confirm(client, first)
    approve_all(session, world)  # 첫 확정이 승인됨으로 바뀐 뒤
    n_orders = len(orders(session, world))
    got = confirm(client, second)
    assert got["outcome"] == "BLOCKED_ALREADY_IN_ORDER" and got["purchase_orders"] == []
    assert "이미 작성 중이거나 승인된" in got["message"]
    assert len(orders(session, world)) == n_orders  # 새 초안 없음
    assert confirm(client, second)["outcome"] == "BLOCKED_ALREADY_IN_ORDER"  # 키가 되돌려졌으니 다시 눌러도 같은 이유(ALREADY_DONE 아님)


def test_confirm_blocked_when_draft_appears_after_propose(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)), says(L(2)))
    login_as(client)
    first = ok(propose(client))["token"]
    second = ok(propose(client))["token"]
    confirm(client, first)  # 초안 생김 (같은 공급업체라 두 번째는 DUPLICATE_ITEM)
    got = confirm(client, second)
    assert got["outcome"] == "BLOCKED_DUPLICATE_ITEM" and "이미 작성 중이거나 승인된" in got["message"]
    [po] = orders(session, world)
    assert len(items_of(session, po)) == 1


def test_slack_channel_unchanged(client, session, world, shop, on, monkeypatch):
    """슬랙 채널은 승인됨 품목을 거르지 않는다(연결 검사만 건너뛴 복사본으로 제안을 직접 호출)."""
    assert chat_order.SLACK.skip_approved is False and chat_order.WEB.skip_approved is True
    fake(monkeypatch, says(L(2)), says(L(2)))
    login_as(client)
    confirm(client, ok(propose(client))["token"])
    approve_all(session, world)
    slack = replace(chat_order.SLACK, allowed=lambda *_: True)
    got = chat_order.propose(session, world["a_company"].id, world["a_staff"].id, "2번", TODAY, datetime.now(UTC), slack)
    assert got.outcome == "OK" and APPROVED_NOTE not in got.text and [x["n"] for x in got.lines] == [2]
