# ruff: noqa: F811  (가져온 fixture on·shop 을 테스트 인자로 받는 pytest 방식)
"""챗봇 발주 제안: 추천 후보가 전부 이미 발주서에 있으면 새 안내 문구, 일부만 그런 경우와 슬랙은 기존 문구. LLM 은 가짜만 쓴다."""

from dataclasses import replace  # 슬랙 채널 복사본
from datetime import UTC, datetime  # 슬랙 채널 직접 호출용 시각

from app.services import chat_order  # 채널 중립 서비스
from tests.helpers import login_as  # 로그인
from tests.test_chat_order_web import (  # noqa: F401  (fixture 포함)
    L,
    confirm,
    fake,
    ok,
    on,
    propose,
    says,
    shop,
)
from tests.test_recommendations import TODAY

NEW_TEXT = "추천 품목이 모두 이미 발주서에 있어서 새로 만들 게 없어요"
OLD_TEXT = "어떤 품목을 몇 개 발주할지 알아듣지 못했어요"
DRAFT_NOTE = "이미 작성 중 발주서에 있어요"


def test_all_candidates_in_order_uses_new_text_and_keeps_notes(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(1), L(2)), says(L(1), L(2)))
    login_as(client)
    confirm(client, ok(propose(client, "전부"))["token"])  # 두 후보 모두 초안이 된다
    got = ok(propose(client, "전부"))
    assert got["outcome"] == "NO_LINES" and got["token"] is None
    assert got["message"].startswith(NEW_TEXT) and OLD_TEXT not in got["message"]
    assert DRAFT_NOTE in got["message"]  # 제외 이유 줄은 그대로


def test_some_candidates_left_keeps_old_text(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says(L(2)), says(L(2)))
    login_as(client)
    confirm(client, ok(propose(client, "2번"))["token"])  # 2번만 초안, 1번은 남아 있다
    got = ok(propose(client, "2번"))
    assert got["outcome"] == "NO_LINES" and got["message"].startswith(OLD_TEXT) and NEW_TEXT not in got["message"]


def test_unparsed_input_keeps_old_text(client, session, world, shop, on, monkeypatch):
    fake(monkeypatch, says())  # 아무것도 못 알아들음
    login_as(client)
    got = ok(propose(client, "음"))
    assert got["outcome"] == "NO_LINES" and got["message"].startswith(OLD_TEXT)


def test_slack_text_unchanged_even_when_all_in_order(client, session, world, shop, on, monkeypatch):
    assert chat_order.SLACK.msg_all_in_order == "" and chat_order.SLACK.msg_no_lines == chat_order.MSG_NO_LINES
    fake(monkeypatch, says(L(1), L(2)), says(L(1), L(2)))
    login_as(client)
    confirm(client, ok(propose(client, "전부"))["token"])
    slack = replace(chat_order.SLACK, allowed=lambda *_: True)
    got = chat_order.propose(session, world["a_company"].id, world["a_staff"].id, "전부", TODAY, datetime.now(UTC), slack)
    assert got.outcome == "NO_LINES" and got.text.startswith(chat_order.MSG_NO_LINES) and NEW_TEXT not in got.text
    assert DRAFT_NOTE in got.text
