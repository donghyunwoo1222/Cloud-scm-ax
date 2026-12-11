"""챗봇 조회 도구 (POST /chat/tools) 테스트. LLM 은 가짜 클라이언트만 쓴다(실제 외부 호출 없음).

확인하는 것: 서버의 인자 재검사(모르는 도구·인자·범위 밖 거절), 회사 분리, 민감 칸 누출 없음, LLM 으로 조회 결과가 나가지 않음,
안내 챗봇과 같은 한도·개인정보 차단·통계, 권한(비활성·임시 비밀번호), 되묻기(NEED_INFO), 서버 날짜 계산, 행 10개 상한.
"""

import json  # 가짜 답 만들기, 응답 전체를 글자로
from datetime import date  # 상대 기간 계산 고정 날짜

import pytest  # 테스트 도구
from sqlalchemy import select  # 통계 행 읽기

from app.config import settings  # 스위치·한도
from app.models import ChatDailyStat, PoChangeLog, PoEmailLog, PurchaseOrder  # 준비 데이터
from app.services import chat_guide, chat_tools, llm  # 한도 기록 비우기, 도구 서비스, LLM 래퍼
from tests.helpers import login_as  # 로그인 도우미
from tests.test_chat_guide_api import FakeLLM, error  # 같은 가짜 LLM·오류 확인 도우미
from tests.test_dashboard import (  # 품목·이력·발주 준비 (같은 모양 재사용)
    add_move,
    add_po,
    add_product,
)

URL = "/api/v1/chat/tools"

# 결과 어디에도 나오면 안 되는 칸 이름 조각 (단가·환율·운송비·기타 비용·원가·세금계산서·연락처·메일 주소 계열)
FORBIDDEN_KEYS = ("price", "cost", "rate", "exchange", "freight", "extra", "tax", "invoice", "contact", "phone",
                  "email", "address", "memo", "terms", "reason", "company_id", "user_id")
SECRET_PRICE = 987654  # 단가 칸에 넣는 눈에 띄는 숫자. 결과 글자 어디에도 나오면 안 된다
SECRET_MAIL = "secret-recipient@supplier.example"  # 메일 이력의 받는 주소


def choice(tool=None, kind="TOOL", **args):
    return json.dumps({"kind": kind, "tool": tool, "args": args}, ensure_ascii=False)


@pytest.fixture
def on(monkeypatch):
    """챗봇·도구·LLM 을 켠 상태(넉넉한 한도). 테스트마다 메모리 기록을 비운다."""
    llm.reset()
    chat_guide.reset()
    for name, value in (("llm_enabled", True), ("llm_daily_calls_per_company", 1000), ("llm_monthly_budget_usd", 10.0),
                        ("llm_max_retries", 0), ("chat_guide_enabled", True), ("chat_tools_enabled", True),
                        ("chat_guide_per_minute", 100), ("chat_guide_daily_per_company", 100)):
        monkeypatch.setattr(settings, name, value)
    yield
    llm.reset()
    chat_guide.reset()


def fake(monkeypatch, *steps):
    client = FakeLLM(steps)
    monkeypatch.setattr(llm, "client", client)
    return client


def ask(client, question="재고 보여줘"):
    return client.post(URL, json={"question": question})


def data(response):
    assert response.status_code == 200, response.text
    return response.json()["data"]


def stats(session, company):
    session.expire_all()
    row = session.scalar(select(ChatDailyStat).where(ChatDailyStat.company_id == company.id))
    return {n: getattr(row, n) for n in ("requests", "answered", "not_found", "data_question", "failed",
                                         "blocked_pii", "limited")} if row else None


def all_keys(value):
    """응답 안의 모든 dict 키를 모은다(중첩 포함)."""
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in all_keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in all_keys(v)}
    return set()


# ----- 스위치·권한 -----

def test_switch_off_is_503_without_llm(client, world, session, on, monkeypatch):
    llm_client = fake(monkeypatch, choice("stock"))
    monkeypatch.setattr(settings, "chat_tools_enabled", False)
    login_as(client)
    error(ask(client), 503, "CHAT_DISABLED")
    assert llm_client.calls == [] and stats(session, world["a_company"]) is None


def test_login_and_permission_guards(client, world, session, on, monkeypatch):
    """로그인 없음 401, 임시 비밀번호 사용자 403, 비활성 사용자 401 (기존 CurrentUser 그대로)."""
    llm_client = fake(monkeypatch, choice("stock"))
    assert ask(client).status_code == 401
    login_as(client)
    world["a_staff"].must_change_password = True
    session.commit()
    error(ask(client), 403, "PASSWORD_CHANGE_REQUIRED")
    world["a_staff"].must_change_password, world["a_staff"].is_active = False, False
    session.commit()
    assert ask(client).status_code == 401
    assert llm_client.calls == []


def test_admin_and_staff_both_allowed(client, world, on, monkeypatch):
    fake(monkeypatch, choice("suppliers"))
    for email in ("staff@a.test", "admin@a.test"):
        login_as(client, email)
        assert data(ask(client))["kind"] == "TOOL"


# ----- 서버의 인자 재검사 -----

@pytest.mark.parametrize("reply", [
    choice("delete_everything"),  # 모르는 도구
    choice(None),  # TOOL 인데 도구 없음
    choice("stock", company_id=2),  # 회사 번호를 인자로 넣음 → 모르는 칸이라 거절
    choice("stock", user_id=1),
    choice("stock", page_size=50),  # 모르는 인자
    choice("stock", status="LOW"),  # 열거형 밖
    choice("stock", limit=11),  # 범위 밖 행 수
    choice("stock", limit=0),
    choice("movements", period="NEXT_YEAR"),  # 열거형 밖 기간
    choice("movements", date_from="2020-01-01"),  # 날짜는 직접 받지 않는다
    choice("sales", days="14"),  # 화면에 없는 기간
    choice("suppliers", include_inactive="yes"),  # 참·거짓만
    choice("po_change_log"),  # 필수 인자 없음
])
def test_rejected_tool_calls(client, world, session, on, monkeypatch, reply):
    fake(monkeypatch, reply)
    login_as(client)
    body = data(ask(client))
    assert body["kind"] == "UNSUPPORTED" and body["result"] is None and body["message"] == chat_tools.REJECTED_TEXT
    s = stats(session, world["a_company"])
    assert s["failed"] == 1 and s["requests"] == 1


def test_bad_llm_shape_is_503_and_failed(client, world, session, on, monkeypatch):
    fake(monkeypatch, '{"kind": "TOOL", "tool": "stock", "args": {}, "extra": 1}')  # 스키마에 없는 칸
    login_as(client)
    error(ask(client), 503, "LLM_UNAVAILABLE")
    assert stats(session, world["a_company"])["failed"] == 1


@pytest.mark.parametrize(("kind", "column"), [("GUIDE", "data_question"), ("UNSUPPORTED", "not_found"),
                                              ("NEED_INFO", "not_found")])
def test_non_tool_kinds_use_fixed_text(client, world, session, on, monkeypatch, kind, column):
    fake(monkeypatch, choice(kind=kind))
    login_as(client)
    body = data(ask(client))
    assert body["kind"] == kind and body["result"] is None
    assert stats(session, world["a_company"])[column] == 1


# ----- 회사 분리 -----

def test_other_company_data_never_shown(client, world, session, on, monkeypatch):
    mine = add_product(session, world, "a", "A-TS")
    theirs = add_product(session, world, "b", "B-SECRET")
    add_move(session, world, "a", mine, "RECEIPT", "IN", 5, 1)
    add_move(session, world, "b", theirs, "RECEIPT", "IN", 9, 1)
    add_po(session, world, "b", "PO-B-SECRET", "ORDERED", theirs, 3)
    session.commit()
    login_as(client)
    for reply in (choice("stock"), choice("movements"), choice("purchase_orders"), choice("suppliers"),
                  choice("sales"), choice("recommendations"), choice("po_status_counts")):
        fake(monkeypatch, reply)
        text = json.dumps(data(ask(client)), ensure_ascii=False)
        assert "B-SECRET" not in text and "B업체" not in text
    for reply in (choice("movements", product="B-SECRET"), choice("po_change_log", po_number="PO-B-SECRET"),
                  choice("purchase_orders", supplier="B업체")):
        fake(monkeypatch, reply)
        body = data(ask(client))  # 다른 회사 이름은 "찾지 못했어요" (후보 없음)
        assert body["kind"] == "NEED_INFO" and body["candidates"] == [] and body["result"] is None


# ----- 민감 칸 누출 -----

def _sensitive_world(session, world):
    """단가·운송비·연락처·메일 주소·메모·사유에 눈에 띄는 값을 채운 데이터."""
    supplier = world["a_supplier"]
    supplier.contact_name, supplier.phone, supplier.email = "담당자비밀", "02-555-0101", "contact@supplier.example"
    p = add_product(session, world, "a", "TS-1", box_unit_cost=SECRET_PRICE, units_per_box=10, order_unit="박스",
                    safety_stock=50)
    add_move(session, world, "a", p, "RECEIPT", "IN", 20, 20)
    add_move(session, world, "a", p, "SALE", "OUT", 15, 2)
    line = add_po(session, world, "a", "PO-001", "ORDERED", p, 10, due_date=date(2020, 1, 1),
                  freight_amount=SECRET_PRICE, memo="메모비밀")
    line.unit_price = SECRET_PRICE
    order = session.get(PurchaseOrder, line.purchase_order_id)
    user_id = world["a_staff"].id
    session.add_all([
        PoChangeLog(company_id=order.company_id, purchase_order_id=order.id, field="items[TS-1].unit_price",
                    old_value="1000", new_value=str(SECRET_PRICE), changed_by=user_id),
        PoChangeLog(company_id=order.company_id, purchase_order_id=order.id, field="items[TS-1]",
                    old_value=None, new_value=f"10개 × {SECRET_PRICE}원", changed_by=user_id),
        PoChangeLog(company_id=order.company_id, purchase_order_id=order.id, field="status",
                    old_value="APPROVED", new_value="ORDERED", changed_by=user_id, reason="사유비밀"),
        PoEmailLog(company_id=order.company_id, purchase_order_id=order.id, kind="ORDER", sent_by=user_id,
                   to_address=SECRET_MAIL, result="SENT", with_link=False),
    ])
    session.commit()


ALL_TOOLS = [choice("stock"), choice("recommendations"), choice("purchase_orders"), choice("po_status_counts"),
             choice("sales"), choice("movements"), choice("po_change_log", po_number="PO-001"), choice("suppliers"),
             choice("po_email_log", po_number="PO-001"), choice("explain_recommendation", product="TS-1"),
             choice("what_if", product="TS-1", lead_time_days=10), choice("insights")]


def test_every_tool_result_has_only_allowed_keys(client, world, session, on, monkeypatch):
    _sensitive_world(session, world)
    sold_out = add_product(session, world, "a", "TS-0", box_unit_cost=SECRET_PRICE, units_per_box=10, order_unit="박스")
    add_move(session, world, "a", sold_out, "RECEIPT", "IN", 30, 40)  # 개선 제안(#435)에 품절 줄이 나오게 (단가 비밀값 포함)
    add_move(session, world, "a", sold_out, "SALE", "OUT", 30, 1)
    session.commit()
    login_as(client)
    seen = set()
    for reply in ALL_TOOLS:
        fake(monkeypatch, reply)
        body = data(ask(client))
        assert body["kind"] == "TOOL", body
        result = body["result"]
        seen.add(result["title"])
        assert result["rows"], result  # 데이터가 있어 행이 나와야 검사가 의미 있다
        bad = {k for k in all_keys(body) for word in FORBIDDEN_KEYS if word in k.lower()}
        assert not bad, (result["title"], bad)
        allowed = {k for k, _ in chat_tools.COLUMNS[json.loads(reply)["tool"]]}
        assert all(set(row) == allowed for row in result["rows"])  # 행 키 = 허용 칸 그대로
        text = json.dumps(body, ensure_ascii=False)
        for secret in (str(SECRET_PRICE), SECRET_MAIL, "contact@supplier.example", "02-555-0101", "담당자비밀",
                       "메모비밀", "사유비밀"):
            assert secret not in text, (result["title"], secret)
    assert len(seen) == len(chat_tools.TOOLS)


def test_change_log_hides_values_of_unsafe_fields(client, world, session, on, monkeypatch):
    _sensitive_world(session, world)
    fake(monkeypatch, choice("po_change_log", po_number="PO-001"))
    login_as(client)
    rows = {r["field"]: r for r in data(ask(client))["result"]["rows"]}
    assert rows["items[TS-1].unit_price"]["new_value"] == chat_tools.HIDDEN
    assert rows["items[TS-1]"]["new_value"] == chat_tools.HIDDEN
    assert rows["status"]["old_value"] == "승인됨" and rows["status"]["new_value"] == "발주함"  # 상태는 보여 준다


def test_llm_request_contains_only_question_and_history(client, world, session, on, monkeypatch):
    """LLM 으로 나가는 요청에는 질문·이전 질문만 있다. 조회 결과(품목·발주번호·숫자)는 들어가지 않는다."""
    _sensitive_world(session, world)
    llm_client = fake(monkeypatch, choice("stock"), choice("purchase_orders"))
    login_as(client)
    assert data(ask(client, "재고 보여줘"))["result"]["rows"]
    second = client.post(URL, json={"question": "발주서는?", "history": [{"question": "재고 보여줘", "sources": ["G-X"]}]})
    assert data(second)["result"]["rows"]
    assert llm_client.data(0) == {"question": "재고 보여줘", "history": []}
    assert llm_client.data(1) == {"question": "발주서는?", "history": ["재고 보여줘"]}
    for system, user in llm_client.calls:
        for leaked in ("TS-1", "PO-001", "A업체", str(SECRET_PRICE), SECRET_MAIL):
            assert leaked not in system and leaked not in user


# ----- 한도·개인정보 (안내 챗봇과 같은 한도를 함께 센다) -----

def test_tool_questions_share_per_minute_limit(client, world, session, on, monkeypatch):
    monkeypatch.setattr(settings, "chat_guide_per_minute", 2)
    llm_client = fake(monkeypatch, choice("suppliers"))
    login_as(client)
    assert data(ask(client))["kind"] == "TOOL"
    assert data(ask(client))["kind"] == "TOOL"
    error(ask(client), 429, "CHAT_RATE_LIMITED")
    assert len(llm_client.calls) == 2
    s = stats(session, world["a_company"])
    assert s["limited"] == 1 and s["requests"] == 2 and s["answered"] == 2


def test_tool_and_guide_share_daily_limit(client, world, session, on, monkeypatch):
    """안내 챗봇 1번 + 도구 질문 1번 = 하루 상한 2 소진 → 세 번째(도구)는 429."""
    monkeypatch.setattr(settings, "chat_guide_daily_per_company", 2)
    fake(monkeypatch, json.dumps({"kind": "NOT_FOUND", "answer": "", "sources": []}))
    login_as(client)
    assert client.post("/api/v1/chat/guide", json={"question": "승인은?"}).status_code == 200
    fake(monkeypatch, choice("suppliers"))
    assert data(ask(client))["kind"] == "TOOL"
    error(ask(client), 429, "CHAT_DAILY_LIMIT")
    s = stats(session, world["a_company"])
    assert s["requests"] == 2 and s["limited"] == 1


def test_pii_question_is_422_without_llm(client, world, session, on, monkeypatch):
    llm_client = fake(monkeypatch, choice("suppliers"))
    login_as(client)
    error(ask(client, "010-1234-5678 업체 찾아줘"), 422, "CHAT_PII_BLOCKED")
    assert llm_client.calls == [] and stats(session, world["a_company"])["blocked_pii"] == 1


# ----- 되묻기·날짜·행 상한·링크 -----

def test_ambiguous_product_asks_back_with_names_only(client, world, session, on, monkeypatch):
    for sku, color in (("TS-BK", "검정"), ("TS-WH", "흰색")):
        add_product(session, world, "a", sku, color=color).name = "티셔츠"  # 도우미는 이름을 SKU 로 정해 뒤에서 바꾼다
    session.commit()
    fake(monkeypatch, choice("movements", product="티셔츠"))
    login_as(client)
    body = data(ask(client))
    assert body["kind"] == "NEED_INFO" and body["result"] is None
    assert body["candidates"] == ["티셔츠 · 검정 (TS-BK)", "티셔츠 · 흰색 (TS-WH)"]
    assert stats(session, world["a_company"])["not_found"] == 1


def test_exact_sku_wins_over_partial_match(client, world, session, on, monkeypatch):
    p = add_product(session, world, "a", "TS")
    add_product(session, world, "a", "TS-2")
    add_move(session, world, "a", p, "RECEIPT", "IN", 3, 0)
    session.commit()
    fake(monkeypatch, choice("movements", product="TS"))
    login_as(client)
    result = data(ask(client))["result"]
    assert result["total"] == 1 and result["link"] == f"/inventory?product_id={p.id}"


def test_relative_period_is_computed_by_server():
    today = date(2026, 12, 3)  # 목요일
    assert chat_tools.period_range("LAST_WEEK", today) == (date(2026, 11, 23), date(2026, 11, 29))
    assert chat_tools.period_range("THIS_WEEK", today) == (date(2026, 11, 30), today)
    assert chat_tools.period_range("YESTERDAY", today) == (date(2026, 12, 2), date(2026, 12, 2))
    assert chat_tools.period_range("LAST_MONTH", today) == (date(2026, 11, 1), date(2026, 11, 30))
    assert chat_tools.period_range("LAST_7_DAYS", today) == (date(2026, 11, 27), today)
    assert chat_tools.period_range("LAST_MONTH", date(2026, 1, 15)) == (date(2025, 12, 1), date(2025, 12, 31))


def test_movement_period_filters_and_links(client, world, session, on, monkeypatch):
    p = add_product(session, world, "a", "P1")
    add_move(session, world, "a", p, "RECEIPT", "IN", 50, 40)  # 오래전
    add_move(session, world, "a", p, "SALE", "OUT", 4, 0)  # 오늘
    session.commit()
    fake(monkeypatch, choice("movements", period="TODAY", movement_type="SALE"))
    login_as(client)
    result = data(ask(client))["result"]
    today = chat_tools.seoul_today().isoformat()
    assert [r["quantity"] for r in result["rows"]] == [-4] and result["rows"][0]["movement_type"] == "판매"
    assert result["link"] == f"/inventory?date_from={today}&date_to={today}"


def test_rows_capped_at_ten_with_more_flag(client, world, session, on, monkeypatch):
    for i in range(12):
        add_product(session, world, "a", f"P{i:02d}")
    session.commit()
    fake(monkeypatch, choice("stock"))
    login_as(client)
    result = data(ask(client))["result"]
    assert len(result["rows"]) == 10 and result["total"] == 12 and result["more"] is True
    assert result["link"] == "/inventory"


def test_overdue_orders_filter_and_link(client, world, session, on, monkeypatch):
    p = add_product(session, world, "a", "P1")
    add_po(session, world, "a", "PO-LATE", "ORDERED", p, 5, due_date=date(2020, 1, 1))
    add_po(session, world, "a", "PO-DRAFT", "DRAFT", p, 5, due_date=date(2020, 1, 1))  # 발주함이 아니면 납기 지연 아님
    session.commit()
    fake(monkeypatch, choice("purchase_orders", receipt_due="OVERDUE"))
    login_as(client)
    result = data(ask(client))["result"]
    assert [r["po_number"] for r in result["rows"]] == ["PO-LATE"] and result["rows"][0]["status"] == "발주함"
    assert result["link"] == "/purchase-orders?receipt_due=OVERDUE"


def test_status_counts_counted_for_token_company_only(client, world, session, on, monkeypatch):
    """결과는 로그인 사용자의 회사로만 센다 (B 회사 통계는 생기지 않는다)."""
    fake(monkeypatch, choice("po_status_counts"))
    login_as(client)
    rows = data(ask(client))["result"]["rows"]
    assert [r["status"] for r in rows] == ["작성 중", "승인됨", "발주함", "입고 완료", "취소됨"]
    assert stats(session, world["a_company"])["answered"] == 1 and stats(session, world["b_company"]) is None


# ----- 리뷰 후속: 숫자→글자, 엄격한 limit, DB 오류 뒤 rollback, 빈 응답 -----

def test_numbers_for_text_args_are_accepted(client, world, session, on, monkeypatch):
    """모델이 days·숫자 모양 번호를 숫자로 보내도 글자로 바꿔 받는다."""
    p = add_product(session, world, "a", "1001")
    add_move(session, world, "a", p, "SALE", "OUT", 2, 0)
    add_move(session, world, "a", p, "RECEIPT", "IN", 9, 3)
    add_po(session, world, "a", "2002", "ORDERED", p, 5)
    session.commit()
    login_as(client)
    fake(monkeypatch, choice("sales", days=30))
    assert data(ask(client))["result"]["link"] == "/sales-analytics?days=30"
    fake(monkeypatch, choice("movements", product=1001))
    assert data(ask(client))["result"]["total"] == 2
    fake(monkeypatch, choice("po_change_log", po_number=2002))
    assert data(ask(client))["kind"] == "TOOL"
    fake(monkeypatch, choice("purchase_orders", po_number=2002))
    assert [r["po_number"] for r in data(ask(client))["result"]["rows"]] == ["2002"]
    assert stats(session, world["a_company"])["answered"] == 4


@pytest.mark.parametrize("reply", [
    choice("sales", days=True),  # 불리언은 글자로 바꾸지 않는다
    choice("sales", days=30.0),  # 소수도 바꾸지 않는다
    choice("movements", product=["TS"]),  # 리스트
    choice("movements", product={"sku": "TS"}),  # 딕셔너리
    choice("stock", limit=True),  # limit 은 엄격한 정수: 참·거짓 거절
    choice("stock", limit="5"),  # 글자 숫자도 거절
    choice("stock", limit=5.0),
])
def test_non_text_values_and_loose_limit_still_rejected(client, world, session, on, monkeypatch, reply):
    fake(monkeypatch, reply)
    login_as(client)
    body = data(ask(client))
    assert body["kind"] == "UNSUPPORTED" and body["message"] == chat_tools.REJECTED_TEXT


def test_strict_limit_accepts_plain_int(client, world, on, monkeypatch):
    fake(monkeypatch, choice("suppliers", limit=1))
    login_as(client)
    assert data(ask(client))["kind"] == "TOOL"


def test_db_error_during_lookup_keeps_original_error_and_counts_failed(client, world, session, on, monkeypatch):
    """조회 중 DB 오류: 통계 저장 전에 rollback 해 원래 오류가 그대로 올라가고, failed 로 센다(requests 와 합이 맞다)."""
    from sqlalchemy import text  # 일부러 틀린 SQL
    from sqlalchemy.exc import ProgrammingError  # 원래 오류 종류

    def broken(db, user, today, args):
        db.execute(text("SELECT * FROM no_such_table_for_test"))

    monkeypatch.setitem(chat_tools.TOOLS, "suppliers", (chat_tools.SupplierArgs, broken))
    fake(monkeypatch, choice("suppliers"))
    login_as(client)
    with pytest.raises(ProgrammingError):  # PendingRollbackError 로 바뀌지 않는다
        ask(client)
    s = stats(session, world["a_company"])
    assert s["requests"] == 1 and s["failed"] == 1


@pytest.mark.parametrize("text", ["", "   "])
def test_empty_llm_reply_is_existing_failure(client, world, session, on, monkeypatch, text):
    """추론 모델이 출력 상한을 다 써 빈 글자를 주면 기존 실패 처리: 503 LLM_UNAVAILABLE("지금은 …") + failed."""
    fake(monkeypatch, text)
    login_as(client)
    body = error(ask(client), 503, "LLM_UNAVAILABLE")
    assert body["message"].startswith("지금은") and body["details"] == {"reason": "BAD_OUTPUT"}
    assert stats(session, world["a_company"])["failed"] == 1
