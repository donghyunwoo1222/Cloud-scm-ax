"""서명된 후보만 로그인 회사에서 읽고, 기존 도구와 같은 표를 돌려준다."""

import base64
import json
from datetime import UTC, datetime

import pytest

from app.config import settings
from app.models import Supplier
from app.services import chat_guide, chat_order, chat_tools
from tests.helpers import login_as
from tests.test_chat_guide_api import error
from tests.test_chat_order_web import tamper
from tests.test_chat_tools import URL, _sensitive_world, ask, choice, data, fake, on, stats
from tests.test_dashboard import add_po, add_product

pytestmark = pytest.mark.usefixtures(on.__name__)  # 기존 챗봇 스위치·한도 fixture


def pick(client, token):
    return client.post(f"{URL}/pick", json={"pick": token})


def payload(token):
    body, _ = token.split(".")
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


@pytest.fixture
def records(session, world):
    _sensitive_world(session, world)
    product_a = add_product(session, world, "a", "TS-2")
    session.add(Supplier(company_id=world["a_company"].id, name="다른 업체", lead_time_days=5))
    product_b = add_product(session, world, "b", "TS-3")
    add_po(session, world, "a", "PO-002", "DRAFT", product_a, 1)
    line_b = add_po(session, world, "b", "PO-003", "DRAFT", product_b, 1)
    session.commit()
    return {"product": product_b.id, "supplier": world["b_supplier"].id, "po_number": line_b.purchase_order_id}


@pytest.mark.parametrize(("tool", "arg", "search", "exact", "label", "filters"), [
    ("movements", "product", "TS-", "TS-1", "TS-1 (TS-1)", {"movement_type": "SALE", "limit": 1}),
    ("purchase_orders", "supplier", "업체", "A업체", "A업체", {"status": "ORDERED"}),
    ("po_status_counts", "supplier", "업체", "A업체", "A업체", {"receipt_due": "OVERDUE"}),
    ("po_change_log", "po_number", "PO-", "PO-001", "PO-001", {"limit": 2}),
    ("po_email_log", "po_number", "PO-", "PO-001", "PO-001", {"limit": 1}),
])
def test_pick_matches_direct_query(client, world, session, records, monkeypatch, tool, arg, search, exact, label, filters):
    llm_client = fake(monkeypatch, choice(tool, **{arg: search}, **filters), choice(tool, **{arg: exact}, **filters))
    login_as(client)
    at = int(datetime.now(UTC).timestamp())
    ambiguous = data(ask(client, "조회해 줘"))
    assert ambiguous["kind"] == "NEED_INFO"
    assert [p["label"] for p in ambiguous["picks"]] == ambiguous["candidates"]
    assert len(ambiguous["picks"]) == 2  # 다른 회사 후보는 빠진다
    token = next(p["pick"] for p in ambiguous["picks"] if p["label"] == label)
    claims = payload(token)
    assert set(claims) == {"u", "c", "exp", "tool", "args", "ref_id"}
    assert claims["tool"] == tool and claims["args"] == {arg: search, **filters}
    assert at + 600 <= claims["exp"] <= int(datetime.now(UTC).timestamp()) + 600

    direct = data(ask(client, "하나만 조회해 줘"))
    before = stats(session, world["a_company"])
    monkeypatch.setattr(settings, "chat_guide_daily_per_company", before["requests"])
    got = data(pick(client, token))
    assert got == direct == data(pick(client, token))  # 읽기 전용 토큰은 다시 쓸 수 있다
    allowed = {key for key, _ in chat_tools.COLUMNS[tool]}
    assert got["result"]["rows"] and all(set(row) == allowed for row in got["result"]["rows"])
    assert [llm_client.data(i) for i in range(len(llm_client.calls))] == [
        {"question": "조회해 줘", "history": []}, {"question": "하나만 조회해 줘", "history": []},
    ]
    assert stats(session, world["a_company"]) == before
    assert len(chat_guide._recent[world["a_staff"].id]) == 4

    foreign_ref = chat_order._seal({**claims, "ref_id": records[arg]}, "chat-tool-pick")
    assert error(pick(client, foreign_ref), 404, "NOT_FOUND")["message"] == "대상을 찾을 수 없습니다."


def test_pick_rejects_bad_tokens_with_same_message(client, world, records, monkeypatch):
    llm_client = fake(monkeypatch, choice("movements", product="TS-"))
    login_as(client)
    token = data(ask(client))["picks"][0]["pick"]
    claims = payload(token)
    valid_order_token = chat_order._seal({"u": claims["u"], "c": claims["c"], "exp": claims["exp"],
                                          "nonce": "one-use", "day": "2026-12-03", "items": [[1, 1, 1]]})
    assert chat_order._open(valid_order_token)
    bad_tokens = [
        tamper(token),  # 본문과 맞지 않는 서명
        token.split(".")[0] + ".한글",  # 깨진 서명도 서버 오류 대신 같은 400
        valid_order_token,
        chat_order._seal(claims),  # 본문이 같아도 용도가 다르면 거절
        chat_order._seal({**claims, "c": world["b_company"].id}, "chat-tool-pick"),
        chat_order._seal({**claims, "u": world["a_admin"].id}, "chat-tool-pick"),
        chat_order._seal({**claims, "exp": int(datetime.now(UTC).timestamp())}, "chat-tool-pick"),
        chat_order._seal({**claims, "tool": "stock"}, "chat-tool-pick"),
        chat_order._seal({**claims, "args": {"ref_id": 1}}, "chat-tool-pick"),
    ]
    for bad in bad_tokens:
        assert error(pick(client, bad), 400, "CHAT_PICK_INVALID") == {
            "code": "CHAT_PICK_INVALID", "message": "선택 정보가 올바르지 않거나 시간이 지났어요. 다시 질문해 주세요.",
            "details": None,
        }
    assert len(llm_client.calls) == 1


def test_pick_gates_and_llm_cannot_pass_ref_id(client, world, session, records, monkeypatch):
    llm_client = fake(monkeypatch, choice("movements", ref_id=records["product"]), choice("movements", product="TS-"))
    login_as(client)
    assert data(ask(client))["kind"] == "UNSUPPORTED"  # LLM 인자에 참조 번호는 없다
    token = data(ask(client))["picks"][0]["pick"]
    with monkeypatch.context() as switches:
        switches.setattr(settings, "chat_tools_enabled", False)
        error(pick(client, token), 503, "CHAT_DISABLED")
        switches.setattr(settings, "chat_tools_enabled", True)
        switches.setattr(settings, "chat_guide_enabled", False)
        error(pick(client, token), 503, "CHAT_DISABLED")
    with monkeypatch.context() as switches:
        switches.setattr(settings, "llm_enabled", False)
        error(pick(client, token), 503, "LLM_UNAVAILABLE")
    before = stats(session, world["a_company"])
    monkeypatch.setattr(settings, "chat_guide_per_minute", 1)
    error(pick(client, token), 429, "CHAT_RATE_LIMITED")
    assert stats(session, world["a_company"]) == before
    assert len(llm_client.calls) == 2
