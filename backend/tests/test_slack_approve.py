"""슬랙 승인 대기 알림의 [승인] 버튼 테스트 (#314 슬랙 4단계). 가짜 슬랙, 외부 호출 0번.

발주서는 실제 API(make_po)로 만든다. 누른 사람은 slack_links 행으로만 정해지고, 버튼 value 는 발주번호뿐이다.
"""

import json  # 버튼 본문
import logging  # 로그에 발주번호·슬랙 id 가 없는지
from contextlib import nullcontext  # 테스트 세션을 닫지 않고 빌려주기
from datetime import UTC, datetime, timedelta  # 오래된 DRAFT 만들기
from urllib.parse import quote  # payload= 폼 글자

import pytest  # 테스트 도구
from pydantic import SecretStr  # 설정의 비밀 값 모양
from sqlalchemy import select  # 행 조회

from app.config import settings  # SLACK_*
from app.models import PoChangeLog, PurchaseOrder, SlackLink, Supplier  # 표들
from app.services import (  # 검사 대상
    slack_approve,
    slack_client,
    slack_digest,
    slack_events,
    slack_link,
    slack_notify,
)
from tests.helpers import FakeSlackClient, login_as  # 가짜 슬랙, 웹 로그인
from tests.test_po_transitions import make_po, product  # noqa: F401  실제 API 로 발주서 만들기, 품목 fixture
from tests.test_recommendations import TODAY  # 고정 날짜
from tests.test_slack_events import SECRET, TEAM, signed  # 서명

INTERACTIONS = "/api/v1/slack/interactions"
ADMIN, STAFF, OTHER_ADMIN = "U0ADMIN1", "U0STAFF2", "U0OTHER3"  # 슬랙 사용자 id (로그에 나오면 안 되는 값)
SUPPLIER_EMAIL = "sales@a-supplier.test"  # product fixture 가 공급업체에 넣는 메일 (슬랙에 나오면 안 된다)


@pytest.fixture
def fake(monkeypatch):
    client = FakeSlackClient()
    monkeypatch.setattr(slack_client, "get_client", lambda: client)  # 외부 호출 0번
    return client


@pytest.fixture
def slack_on(monkeypatch, session, world, fake, caplog):
    monkeypatch.setattr(settings, "slack_enabled", True)
    monkeypatch.setattr(settings, "slack_team_id", TEAM)
    monkeypatch.setattr(settings, "slack_signing_secret", SecretStr(SECRET))
    monkeypatch.setattr(settings, "app_base_url", "https://scm.example.com")
    for mod in (slack_events, slack_digest, slack_notify):  # 개발 DB 대신 테스트 세션
        monkeypatch.setattr(mod, "SessionLocal", lambda: nullcontext(session))
    for mod in (slack_digest, slack_notify):
        monkeypatch.setattr(mod, "ReadSessionLocal", lambda: nullcontext(session))
    for mod in (slack_events, slack_notify, slack_digest):
        monkeypatch.setattr(mod.log, "disabled", False)  # alembic fileConfig 가 꺼 둔 로거를 다시 켠다
    caplog.set_level(logging.DEBUG)
    slack_link.reset()
    slack_events.reset()
    for key, slack in (("a_admin", ADMIN), ("a_staff", STAFF), ("b_admin", OTHER_ADMIN)):
        user = world[key]
        session.add(SlackLink(company_id=user.company_id, user_id=user.id, slack_team_id=TEAM, slack_user_id=slack,
                              linked_at=datetime.now(UTC)))
    session.commit()


@pytest.fixture
def draft(client, session, world, product, slack_on):  # noqa: F811
    """회사 A 의 승인 대기 DRAFT (만든 지 3일, 단가 800). 알림 대상이 되게 만든 시각을 옮긴다."""
    data = make_po(client, world, product, "DRAFT")
    order = session.get(PurchaseOrder, data["id"])
    order.created_at = datetime.now(UTC) - timedelta(days=3)
    session.commit()
    return order


def notify() -> dict:
    """승인 대기 알림 한 번 (예약 실행과 같은 함수)."""
    counts: dict[str, int] = {}
    slack_notify.send_kind("approval", slack_digest._targets(), TODAY, counts)
    return counts


def click(number: str, user: str = ADMIN, team: str = TEAM, blocks: list | None = None) -> dict:
    """block_actions payload (docs.slack.dev 의 키 이름 그대로). message.blocks 는 슬랙이 원래 메시지를 함께 보내는 칸."""
    return {"type": "block_actions", "user": {"id": user, "team_id": team}, "team": {"id": team}, "channel": {"id": "D1"},
            "container": {"type": "message", "message_ts": "1700.01", "channel_id": "D1"},
            "message": {"ts": "1700.01", "blocks": blocks if blocks is not None else slack_approve.approval_blocks("알림", [number])},
            "actions": [{"type": "button", "action_id": slack_approve.APPROVE_ID, "value": number}]}


def press(payload: dict) -> None:
    slack_events.handle_action(payload, datetime.now(UTC))


def status_rows(session, order) -> list[PoChangeLog]:
    return list(session.scalars(select(PoChangeLog).where(
        PoChangeLog.purchase_order_id == order.id, PoChangeLog.field == "status").order_by(PoChangeLog.id)))


def all_text(fake) -> str:
    """슬랙에 나간 모든 글·블록 (누출 검사용)."""
    return json.dumps([fake.sent, fake.blocks, fake.updated, fake.ephemeral], ensure_ascii=False)


# ----- 알림에 붙는 버튼 -----

def test_admin_gets_approve_button_with_confirm(draft, fake):
    notify()
    assert [ch for ch, _, _ in fake.sent] == [ADMIN]  # 담당자에게는 승인 대기 알림(버튼)이 가지 않는다
    section, table, footer, actions = fake.blocks[0]  # 표 메시지: 머리 글 · 표 · 맺음 글 · 버튼 (글 목록 대체본은 section · actions)
    assert section["type"] == "section" and table["type"] == "table" and footer["type"] == "section"
    assert draft.po_number in [c["text"] for row in table["rows"] for c in row]  # 발주번호는 표 칸에
    (button,) = actions["elements"]
    assert button["action_id"] == slack_approve.APPROVE_ID and button["value"] == draft.po_number  # value 는 발주번호뿐
    assert "정말 승인할까요? 승인 뒤에는 웹에서 발주합니다." in button["confirm"]["text"]["text"]
    text = all_text(fake)
    assert "800" not in text and SUPPLIER_EMAIL not in text  # 단가·메일 주소 없음


# ----- 누르기 -----

def test_admin_approves_and_change_log_says_slack(session, world, draft, fake, caplog):
    other = "PO-OTHER-1"  # 같은 알림의 다른 발주서 버튼 (그대로 남아야 한다)
    blocks = slack_approve.approval_blocks("알림", [draft.po_number, other])
    press(click(draft.po_number, blocks=blocks))
    session.refresh(draft)
    assert draft.status == "APPROVED" and draft.approved_by == world["a_admin"].id
    (row,) = status_rows(session, draft)
    assert (row.old_value, row.new_value, row.changed_by, row.reason) == ("DRAFT", "APPROVED", world["a_admin"].id, slack_approve.VIA_SLACK)
    (_, ts, text, new_blocks) = fake.updated[0]
    assert ts == "1700.01" and "승인했어요" in text
    assert new_blocks[1]["type"] == "section" and "승인했어요" in new_blocks[1]["text"]["text"]  # 누른 줄은 결과 문구로
    assert new_blocks[2]["elements"][0]["value"] == other  # 다른 발주서 버튼은 그대로
    assert draft.po_number not in caplog.text and ADMIN not in caplog.text  # 로그에 발주번호·슬랙 id 없음
    assert "outcome=APPROVE_APPROVED" in caplog.text


def test_double_click_approves_once(session, draft, fake):
    press(click(draft.po_number))
    press(click(draft.po_number))  # 두 번째 (또는 슬랙 재전송)
    assert len(status_rows(session, draft)) == 1  # 승인은 한 번
    assert "이미 처리됐어요" in fake.updated[1][2] and "승인됨" in fake.updated[1][2]


def test_already_approved_on_web(client, session, draft, fake):
    login_as(client, "admin@a.test")
    assert client.post(f"/api/v1/purchase-orders/{draft.id}/approve").status_code == 200  # 웹에서 먼저 승인 (reason 없음)
    press(click(draft.po_number))
    assert "이미 처리됐어요" in fake.updated[0][2]
    (row,) = status_rows(session, draft)
    assert row.reason is None  # 웹 승인은 그대로 사유 없음


@pytest.mark.parametrize("change", ["staff", "inactive_admin", "temp_password"])
def test_not_allowed_user_is_refused(session, world, draft, fake, change):
    user = STAFF
    if change == "inactive_admin":
        world["a_admin"].is_active, user = False, ADMIN
    if change == "temp_password":
        world["a_admin"].must_change_password, user = True, ADMIN
    session.commit()
    press(click(draft.po_number, user=user))
    session.refresh(draft)
    assert draft.status == "DRAFT" and status_rows(session, draft) == []
    assert fake.updated == [] and fake.ephemeral[0][2] == slack_approve.NOT_ADMIN  # 누른 사람에게만 안내


def test_other_company_admin_cannot_approve(session, draft, fake):
    press(click(draft.po_number, user=OTHER_ADMIN))  # 회사 B 관리자가 회사 A 발주번호를 보낸다
    session.refresh(draft)
    assert draft.status == "DRAFT" and fake.ephemeral[0][2] == slack_approve.NOT_FOUND


def test_inactive_supplier_draft_is_blocked(session, draft, fake):
    session.get(Supplier, draft.supplier_id).is_active = False
    session.commit()
    press(click(draft.po_number))
    session.refresh(draft)
    assert draft.status == "DRAFT" and fake.updated == []  # 버튼은 남긴다 (웹에서 고친 뒤 다시 누를 수 있다)
    assert "비활성 공급업체" in fake.ephemeral[0][2] and SUPPLIER_EMAIL not in all_text(fake)


def test_unlinked_or_wrong_team(session, draft, fake):
    press(click(draft.po_number, user="U0NOBODY"))
    assert "연결" in fake.ephemeral[0][2]
    press(click(draft.po_number, team="T0OTHER"))  # 다른 워크스페이스는 아무 답도 하지 않는다
    session.refresh(draft)
    assert draft.status == "DRAFT" and len(fake.ephemeral) == 1


def test_payload_cannot_carry_company_or_role(session, world, draft, fake):
    payload = click(draft.po_number, user=STAFF)
    payload["user"]["company_id"] = world["a_company"].id  # 슬랙 본문에 끼워 넣은 값은 쓰지 않는다
    payload["user"]["role"] = "ADMIN"
    press(payload)
    session.refresh(draft)
    assert draft.status == "DRAFT"


# ----- HTTP 문 (서명) -----

def post_click(client, payload, secret=SECRET):
    body = ("payload=" + quote(json.dumps(payload))).encode()
    headers = signed(body, secret=secret) | {"Content-Type": "application/x-www-form-urlencoded"}
    return client.post(INTERACTIONS, content=body, headers=headers)


def test_http_signed_click_approves(client, session, draft, fake):
    assert post_click(client, click(draft.po_number)).status_code == 200
    session.refresh(draft)
    assert draft.status == "APPROVED"


def test_http_bad_signature_does_nothing(client, session, draft, fake):
    assert post_click(client, click(draft.po_number), secret="wrong").status_code == 401
    session.refresh(draft)
    assert draft.status == "DRAFT" and fake.updated == [] and fake.ephemeral == []


# ----- 순수 함수 -----

def test_blocks_skip_buttons_when_text_too_long():
    assert slack_approve.approval_blocks("x" * 3000, ["PO-1"]) is None
    assert slack_approve.replace_button([{"type": "section"}], "PO-1", "done") is None  # 버튼 줄이 없으면 바꾸지 않는다
