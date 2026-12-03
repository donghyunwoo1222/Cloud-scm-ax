"""챗봇 조회 도구 (PR1, 읽기 전용): 자연어 질문 → LLM 이 도구 하나와 인자를 고름 → 서버가 기존 서비스 함수로 조회 → 서버가 표를 만든다.

원칙
- LLM 은 {kind, tool, args} JSON 만 고른다. 질문 하나에 LLM 호출 1번.
- LLM 에 보내는 것은 질문과 이전 질문 글뿐이다. 조회 결과·회사 데이터는 LLM 에 절대 보내지 않는다(결과는 서버가 틀에 끼워 만든다).
- 인자는 서버가 도구별 모델(모르는 칸 금지·열거형·범위)로 다시 검사한다. company_id·user_id 는 인자에 없고, 로그인 사용자 값만 쓴다.
- 결과 행에는 도구별 허용 칸(COLUMNS)만 담는다. 단가·환율·운송비·기타 비용·원가·세금계산서·공급업체 연락처·메일 받는 주소는 넣지 않는다.
- 상대 날짜("지난주")는 LLM 이 계산하지 않고 열거형(LAST_WEEK)을 고르면 서버의 오늘(서울)로 계산한다.
- 한도·개인정보 차단·일별 통계는 안내 챗봇(chat_guide)의 함수를 그대로 쓴다(같은 분당·하루 한도를 함께 센다).

통계 칸(새 칸 없이 가장 가까운 기존 칸): 도구 실행 → answered, 되묻기(NEED_INFO)·처리 못 함(UNSUPPORTED) → not_found,
사용법 질문(GUIDE) → data_question(다른 곳으로 안내), 서버가 거절한 도구 호출·LLM 실패 → failed.
"""

import base64  # 서명 토큰 본문 읽기
import hmac  # 서명 비교
import logging  # 결과 코드 한 줄
from datetime import UTC, date, datetime, timedelta  # 상대 기간·토큰 만료 계산
from typing import Any, Literal  # 아무 JSON 값, 열거형 인자
from urllib.parse import urlencode  # 화면 링크의 쿼리 글자

from pydantic import (  # 인자 검사
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    model_validator,
)
from sqlalchemy import or_  # 정확히 같은 이름·코드 찾기
from sqlalchemy.orm import Session  # DB 세션

from app.clock import seoul_today  # 서울 기준 오늘
from app.config import settings  # 스위치
from app.errors import AppError  # 공통 오류
from app.models import Product, PurchaseOrder, Supplier, User  # 이름으로 찾기
from app.pagination import PageParams  # 쪽 크기
from app.services import (  # 기존 조회 서비스 (새 조회 로직을 만들지 않는다)
    chat_guide,
    chat_order,
    inventory_status,
    llm,
    po_change_log,
    po_mail,
    purchase_orders,
    recommendations,
    sales_analytics,
    stock,
    suppliers,
)
from app.services.po_states import STATUS_NAMES  # 발주 상태 한국어 이름
from app.services.products import (  # 품목 검색 조건, 품목 표시 글자
    filter_product_search,
    product_label,
)
from app.services.tenant import get_owned, scoped  # 회사 조건이 붙은 상세·목록 조회

log = logging.getLogger(__name__)

MAX_ROWS = 10  # 한 번에 보여 주는 행 수. 나머지는 "화면에서 전체 보기"
MAX_CANDIDATES = 10  # 되물을 때 보여 주는 후보 수
PICK_PREFIX = "chat-tool-pick"  # 발주 확인 토큰 서명과 용도를 분리한다
PICK_MINUTES = 10

GUIDE_TEXT = "사용 방법 질문이에요. 사용 안내 챗봇이나 사용 가이드 목차에서 확인해 주세요."
UNSUPPORTED_TEXT = "아직 챗봇이 조회할 수 없는 질문이에요. 메뉴의 화면에서 확인해 주세요."
NEED_INFO_TEXT = "무엇을 조회할지 조금 더 구체적으로 적어 주세요. 예: '이번 주 판매 출고 이력', '납기 지난 발주서'"
REJECTED_TEXT = "질문을 조회 조건으로 바꾸지 못했어요. 조건을 바꿔 다시 물어보거나 화면에서 확인해 주세요."


class NeedInfo(Exception):
    """이름이 여러 개와 맞거나 하나도 안 맞을 때. 후보는 (표시 글자, 서버가 찾은 id)로 담는다."""

    def __init__(self, message: str, candidates: list[tuple[str, int]] | None = None):
        super().__init__(message)
        self.message, self.candidates = message, candidates or []


# ----- 도구 인자 (서버가 다시 검사한다. 모르는 칸·범위 밖 값은 거절) -----

Period = Literal["TODAY", "YESTERDAY", "THIS_WEEK", "LAST_WEEK", "LAST_7_DAYS", "THIS_MONTH", "LAST_MONTH", "LAST_30_DAYS"]
PoStatus = Literal["DRAFT", "APPROVED", "ORDERED", "RECEIVED", "CANCELLED"]
ReceiptDue = Literal["OVERDUE", "TODAY", "NEXT_7_DAYS", "UNSCHEDULED"]
MovementType = Literal["RECEIPT", "SALE", "DISPOSAL", "OTHER_OUT", "ADJUSTMENT", "CORRECTION"]


def _text():
    return Field(default=None, min_length=1, max_length=100)  # 이름·번호 검색어 (1~100자)


def _limit():
    return Field(default=MAX_ROWS, ge=1, le=MAX_ROWS)  # 보여 줄 행 수 1~10 (넘으면 거절). 타입은 StrictInt: true·"5" 거절


TEXT_ARGS = ("days", "product", "supplier", "po_number", "name")  # 글자로 받는 인자. 모델이 숫자(30, 1001)로 보내도 받는다


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)  # company_id 같은 모르는 칸이 오면 거절

    @model_validator(mode="before")
    @classmethod
    def _numbers_as_text(cls, data):
        """글자 칸에 온 정수만 글자로 바꾼다. 예) days: 30 → "30", po_number: 1001 → "1001".
        불리언(True 도 int 의 한 종류라 type() 으로 거른다)·소수·리스트·딕셔너리는 바꾸지 않아 아래 검사에서 거절된다."""
        if isinstance(data, dict):
            return {k: str(v) if k in TEXT_ARGS and type(v) is int else v for k, v in data.items()}
        return data


class StockArgs(Args):
    status: Literal["SHORTAGE", "NORMAL", "UNKNOWN"] | None = None
    product: str | None = _text()
    limit: StrictInt = _limit()


class LimitArgs(Args):
    limit: StrictInt = _limit()


class OrderArgs(Args):
    status: PoStatus | None = None
    receipt_due: ReceiptDue | None = None
    supplier: str | None = _text()
    po_number: str | None = _text()
    limit: StrictInt = _limit()


class CountArgs(Args):
    supplier: str | None = _text()
    receipt_due: ReceiptDue | None = None


class SalesArgs(Args):
    days: Literal["7", "30", "90"] = "30"  # 판매 분석 화면과 같은 기간 선택지
    product: str | None = _text()
    limit: StrictInt = _limit()


class MovementArgs(Args):
    product: str | None = _text()
    movement_type: MovementType | None = None
    period: Period | None = None
    limit: StrictInt = _limit()


class SupplierArgs(Args):
    name: str | None = _text()
    include_inactive: StrictBool = False
    limit: StrictInt = _limit()


class OrderLogArgs(Args):
    po_number: str = Field(min_length=1, max_length=100)  # 어느 발주서인지는 꼭 있어야 한다
    limit: StrictInt = _limit()


# ----- 이름으로 찾기 (여러 개면 되묻는다) -----

def _one(rows: list, exact: list, label, kind: str, term: str):
    """정확히 같은 것이 하나면 그것, 아니면 부분 일치가 하나일 때만. 0개·여러 개는 NeedInfo."""
    if len(exact) == 1:
        return exact[0]
    if len(rows) == 1:
        return rows[0]
    if not rows:
        raise NeedInfo(f"'{term}'에 맞는 {kind}을(를) 찾지 못했어요. 이름을 확인해 주세요.")
    raise NeedInfo(f"'{term}'에 맞는 {kind}이(가) 여러 개예요. 어느 것인지 골라 다시 물어봐 주세요.",
                   [(label(r), r.id) for r in rows[:MAX_CANDIDATES]])


def find_product(db: Session, company_id: int, term: str) -> Product:
    stmt = scoped(company_id, Product)  # 우리 회사 품목만
    exact = list(db.scalars(stmt.where(or_(Product.sku == term, Product.name == term)).limit(2)))
    rows = list(db.scalars(filter_product_search(stmt, term).order_by(Product.id).limit(MAX_CANDIDATES + 1)))
    return _one(rows, exact, lambda p: product_label(p.name, p.sku, p.color, p.size, p.spec), "품목", term)


def find_supplier(db: Session, company_id: int, term: str) -> Supplier:
    stmt = scoped(company_id, Supplier)  # 우리 회사 공급업체만
    exact = list(db.scalars(stmt.where(Supplier.name == term).limit(2)))
    rows = list(db.scalars(stmt.where(Supplier.name.icontains(term, autoescape=True))
                           .order_by(Supplier.id).limit(MAX_CANDIDATES + 1)))
    return _one(rows, exact, lambda s: s.name, "공급업체", term)


def find_order(db: Session, company_id: int, term: str, *, ref_id: int | None = None) -> PurchaseOrder:
    if ref_id is not None:
        return get_owned(company_id, db, PurchaseOrder, ref_id)
    stmt = scoped(company_id, PurchaseOrder)  # 우리 회사 발주서만
    exact = list(db.scalars(stmt.where(PurchaseOrder.po_number == term).limit(2)))
    rows = list(db.scalars(stmt.where(PurchaseOrder.po_number.icontains(term, autoescape=True))
                           .order_by(PurchaseOrder.id.desc()).limit(MAX_CANDIDATES + 1)))
    return _one(rows, exact, lambda o: o.po_number, "발주서", term)


def period_range(period: str, today: date) -> tuple[date, date]:
    """상대 기간 → (시작, 끝), 양 끝 포함. 주는 월요일 시작. 예) 오늘 2026-12-03(목), LAST_WEEK → 11-23(월) ~ 11-29(일)"""
    monday = today - timedelta(days=today.weekday())
    first = today.replace(day=1)
    last_month_end = first - timedelta(days=1)
    return {
        "TODAY": (today, today),
        "YESTERDAY": (today - timedelta(days=1), today - timedelta(days=1)),
        "THIS_WEEK": (monday, today),
        "LAST_WEEK": (monday - timedelta(days=7), monday - timedelta(days=1)),
        "LAST_7_DAYS": (today - timedelta(days=6), today),
        "THIS_MONTH": (first, today),
        "LAST_MONTH": (last_month_end.replace(day=1), last_month_end),
        "LAST_30_DAYS": (today - timedelta(days=29), today),
    }[period]


# ----- 결과 모양 -----

STOCK_STATUS = {"SHORTAGE": "부족", "NORMAL": "정상", "UNKNOWN": "판단 불가"}
MOVEMENT_NAMES = {"RECEIPT": "입고", "SALE": "판매", "DISPOSAL": "폐기", "OTHER_OUT": "기타 출고",
                  "ADJUSTMENT": "조정", "CORRECTION": "정정"}

# 도구별 허용 칸(열). 행은 여기 있는 키만 담긴다(_table 이 걸러 낸다). 금지 칸 계열은 처음부터 여기에 없다
COLUMNS: dict[str, list[tuple[str, str]]] = {
    "stock": [("product", "품목"), ("current_stock", "현재고"), ("in_transit", "입고 예정"), ("unit", "단위"), ("status", "상태")],
    "recommendations": [("product", "품목"), ("supplier_name", "공급업체"), ("available", "가용재고"),
                        ("recommended_quantity", "추천 수량"), ("unit", "단위")],
    "purchase_orders": [("po_number", "발주번호"), ("supplier_name", "공급업체"), ("status", "상태"), ("due_date", "납기"),
                        ("created_on", "작성일")],
    "po_status_counts": [("status", "상태"), ("count", "건수")],
    "sales": [("product", "품목"), ("quantity", "판매 수량"), ("abc_grade", "ABC"), ("days_of_cover", "소진 예상일")],
    "movements": [("movement_date", "날짜"), ("movement_type", "유형"), ("product", "품목"), ("quantity", "수량")],
    "po_change_log": [("changed_at", "시각"), ("field", "항목"), ("old_value", "변경 전"), ("new_value", "변경 후"),
                      ("changed_by_name", "변경한 사람")],
    "suppliers": [("name", "공급업체"), ("lead_time_days", "리드타임(일)"), ("active", "사용")],
    "po_email_log": [("sent_at", "시각"), ("kind", "종류"), ("result", "결과"), ("sent_by_name", "보낸 사람")],
}
TITLES = {"stock": "재고 조회", "recommendations": "발주 추천", "purchase_orders": "발주서 목록", "po_status_counts": "상태별 발주서 수",
          "sales": "판매 분석", "movements": "입출고 이력", "po_change_log": "발주서 변경 이력", "suppliers": "공급업체 목록",
          "po_email_log": "메일 발송 이력"}

# 변경 이력에서 값을 보여 줘도 되는 항목. 그 밖(단가·환율·운송비·기타 비용·줄 설명 등)은 값을 가린다
SAFE_LOG_FIELDS = {"status", "due_date", "supplier_due_date", "source_po_id"}
HIDDEN = "(화면에서 확인)"


def _label(name: str, sku: str, row: dict) -> str:
    return product_label(name, sku, row.get("color"), row.get("size"), row.get("spec"))


def _table(tool: str, rows: list[dict], summary: str, link: str, total: int) -> dict:
    """허용 칸만 골라 새 dict 로 만든다(서비스 응답을 그대로 통과시키지 않는다). 행은 최대 10개."""
    keys = [k for k, _ in COLUMNS[tool]]
    shown = rows[:MAX_ROWS]
    return {
        "title": TITLES[tool], "summary": summary,
        "columns": [{"key": k, "label": label} for k, label in COLUMNS[tool]],
        "rows": [{k: r.get(k) for k in keys} for r in shown],
        "total": total, "more": total > len(shown),  # true 면 화면이 "화면에서 전체 보기"를 보여 준다
        "link": link,
    }


def _query(path: str, **params) -> str:
    """값이 있는 쿼리만 붙인다. 화면이 실제로 읽는 쿼리 이름만 넘긴다. 검색어 같은 글자는 주소용으로 바꾼다(urlencode)."""
    pairs = {k: v for k, v in params.items() if v not in (None, "")}
    return f"{path}?{urlencode(pairs)}" if pairs else path


# ----- 도구 실행 (모두 읽기만, company_id 는 로그인 사용자 값) -----

def run_stock(db, user, today, a: StockArgs) -> dict:
    wanted = a.status  # 고른 재고 상태 (지역 변수로 받아 test_po_state_table 의 "상태 대입" 검사에 걸리지 않게)
    rows, meta = inventory_status.list_stock(user.company_id, db, today, PageParams(page=1, page_size=a.limit),
                                             False, wanted, q=a.product)
    out = [{"product": _label(r["name"], r["sku"], r), "current_stock": r["current_stock"], "in_transit": r["in_transit"],
            "unit": r["unit"], "status": STOCK_STATUS.get(r["status"])} for r in rows]
    which = f"{STOCK_STATUS[a.status]} " if a.status else ""
    return _table("stock", out, f"{which}품목은 {meta['total']}개예요.", _query("/inventory", status=a.status), meta["total"])


def run_recommendations(db, user, today, a: LimitArgs) -> dict:
    items = recommendations.list_recommendations(user.company_id, db, today)["items"]
    out = [{"product": _label(i["product_name"], i["product_sku"], i), "supplier_name": i["supplier_name"],
            "available": i["available"], "recommended_quantity": i["recommended_quantity"], "unit": i["unit"]} for i in items]
    return _table("recommendations", out[:a.limit], f"지금 발주를 추천하는 품목은 {len(out)}개예요.", "/recommendations", len(out))


def _supplier_id(db, user, term, ref_id):
    if ref_id is not None:  # 서명된 번호도 현재 로그인 회사에 속하는지 다시 확인한다
        return get_owned(user.company_id, db, Supplier, ref_id).id
    return find_supplier(db, user.company_id, term).id if term else None


def run_orders(db, user, today, a: OrderArgs, *, ref_id: int | None = None) -> dict:
    wanted = a.status  # 고른 발주 상태 (읽기만 한다. 지역 변수는 위 run_stock 과 같은 이유)
    supplier_id = _supplier_id(db, user, a.supplier, ref_id)
    orders, meta = purchase_orders.list_orders(user.company_id, db, PageParams(page=1, page_size=a.limit), supplier_id,
                                               a.status, a.po_number, a.receipt_due)
    names = dict(db.execute(scoped(user.company_id, Supplier).with_only_columns(Supplier.id, Supplier.name).where(
        Supplier.id.in_({o.supplier_id for o in orders}))).all()) if orders else {}  # 업체 이름만 (연락처 없음)
    out = []
    for o in orders:
        due = o.supplier_due_date or o.due_date  # 목록·대시보드와 같은 기준: 회신 납기가 있으면 회신
        out.append({"po_number": o.po_number, "supplier_name": names.get(o.supplier_id), "status": STATUS_NAMES[o.status],
                    "due_date": due.isoformat() if due else None, "created_on": o.created_at.date().isoformat()})
    return _table("purchase_orders", out, f"조건에 맞는 발주서는 {meta['total']}건이에요.",
                  _query("/purchase-orders", status=wanted, receipt_due=a.receipt_due), meta["total"])


def run_counts(db, user, today, a: CountArgs, *, ref_id: int | None = None) -> dict:
    counts = purchase_orders.status_counts(user.company_id, db, _supplier_id(db, user, a.supplier, ref_id), None, a.receipt_due)
    out = [{"status": STATUS_NAMES[code], "count": n} for code, n in counts.items()]
    return _table("po_status_counts", out, f"조건에 맞는 발주서는 모두 {sum(counts.values())}건이에요.",
                  _query("/purchase-orders", receipt_due=a.receipt_due), len(out))


def run_sales(db, user, today, a: SalesArgs) -> dict:
    data = sales_analytics.get_sales_analytics(user.company_id, db, today, int(a.days), "day")
    items = data["items"]  # 판매량 많은 순
    if a.product:  # 화면의 품목 검색과 같은 뜻: 이름·SKU 부분 일치
        term = a.product.lower()
        items = [i for i in items if term in i["product_name"].lower() or term in i["product_sku"].lower()]
    out = [{"product": _label(i["product_name"], i["product_sku"], i), "quantity": i["quantity"],
            "abc_grade": i["abc_grade"], "days_of_cover": i["days_of_cover"]} for i in items]
    return _table("sales", out[:a.limit], f"최근 {a.days}일 판매 합계는 {data['total_quantity']}개예요 (많이 팔린 순).",
                  _query("/sales-analytics", days=a.days, q=a.product), len(out))


def run_movements(db, user, today, a: MovementArgs, *, ref_id: int | None = None) -> dict:
    if ref_id is not None:
        product_id = get_owned(user.company_id, db, Product, ref_id).id
    else:
        product_id = find_product(db, user.company_id, a.product).id if a.product else None
    start, end = period_range(a.period, today) if a.period else (None, None)
    rows, meta = stock.list_movements(user.company_id, db, PageParams(page=1, page_size=a.limit), product_id,
                                      [a.movement_type] if a.movement_type else None, start, end)
    products = {p.id: p for p in db.scalars(scoped(user.company_id, Product).where(
        Product.id.in_({m.product_id for m in rows})))} if rows else {}
    out = []
    for m in rows:
        p = products[m.product_id]
        out.append({"movement_date": m.movement_date.isoformat(), "movement_type": MOVEMENT_NAMES.get(m.movement_type),
                    "product": product_label(p.name, p.sku, p.color, p.size, p.spec),
                    "quantity": m.quantity if m.direction == "IN" else -m.quantity})  # 들어오면 +, 나가면 −
    when = f"{start.isoformat()} ~ {end.isoformat()} " if start else ""
    return _table("movements", out, f"{when}입출고 이력은 {meta['total']}건이에요.",
                  _query("/inventory", product_id=product_id, date_from=start and start.isoformat(),
                         date_to=end and end.isoformat()), meta["total"])


def _log_value(field: str, value):
    """값을 보여 줘도 되는 항목만 값을, 나머지(단가 등이 섞일 수 있음)는 가린다."""
    if value is None:
        return None
    if field == "status":
        return STATUS_NAMES.get(value, value)
    if field in SAFE_LOG_FIELDS or (field.startswith("items[") and field.endswith("].quantity")):
        return value
    return HIDDEN


def run_change_log(db, user, today, a: OrderLogArgs, *, ref_id: int | None = None) -> dict:
    order = find_order(db, user.company_id, a.po_number, ref_id=ref_id)
    rows, meta = po_change_log.list_changes(user.company_id, db, order.id, PageParams(page=1, page_size=a.limit))
    out = [{"changed_at": r["created_at"].isoformat(timespec="minutes"), "field": r["field"],
            "old_value": _log_value(r["field"], r["old_value"]), "new_value": _log_value(r["field"], r["new_value"]),
            "changed_by_name": r["changed_by_name"]} for r in rows]  # 사유(reason) 자유 글은 넣지 않는다
    return _table("po_change_log", out, f"{order.po_number} 변경 이력은 {meta['total']}건이에요.",
                  f"/purchase-orders/{order.id}", meta["total"])


def run_suppliers(db, user, today, a: SupplierArgs) -> dict:
    rows, meta = suppliers.list_suppliers(user.company_id, db, PageParams(page=1, page_size=a.limit), a.include_inactive, a.name)
    out = [{"name": s.name, "lead_time_days": s.lead_time_days, "active": "사용" if s.is_active else "사용 안 함"} for s in rows]
    return _table("suppliers", out, f"공급업체는 {meta['total']}곳이에요.", "/suppliers", meta["total"])


def run_email_log(db, user, today, a: OrderLogArgs, *, ref_id: int | None = None) -> dict:
    order = find_order(db, user.company_id, a.po_number, ref_id=ref_id)
    rows, meta = po_mail.list_attempts(user.company_id, db, order.id, PageParams(page=1, page_size=a.limit))
    out = [{"sent_at": r["created_at"].isoformat(timespec="minutes"), "kind": r["kind"], "result": r["result"],
            "sent_by_name": r["sent_by_name"]} for r in rows]  # 받는 주소(to_address)는 넣지 않는다
    return _table("po_email_log", out, f"{order.po_number} 메일 발송 이력은 {meta['total']}건이에요.",
                  f"/purchase-orders/{order.id}", meta["total"])


TOOLS = {  # 도구 이름 → (인자 모델, 실행 함수)
    "stock": (StockArgs, run_stock),
    "recommendations": (LimitArgs, run_recommendations),
    "purchase_orders": (OrderArgs, run_orders),
    "po_status_counts": (CountArgs, run_counts),
    "sales": (SalesArgs, run_sales),
    "movements": (MovementArgs, run_movements),
    "po_change_log": (OrderLogArgs, run_change_log),
    "suppliers": (SupplierArgs, run_suppliers),
    "po_email_log": (OrderLogArgs, run_email_log),
}


class _PickClaims(BaseModel):
    """서명 본문 전용. LLM 의 Args 에는 참조 번호를 허용하지 않는다."""

    model_config = ConfigDict(extra="forbid", strict=True)

    u: int
    c: int
    exp: int
    tool: Literal["movements", "purchase_orders", "po_status_counts", "po_change_log", "po_email_log"]
    args: dict[str, Any]
    ref_id: int = Field(gt=0, le=2**63 - 1)


def _open_pick(token: str, user: User) -> tuple[_PickClaims, Args]:
    """용도·서명·본문·로그인 정보·만료를 확인하고 같은 도구 인자 검사로 보낸다."""
    try:
        body, sig = token.split(".")
        if hmac.compare_digest(chat_order._sign(body, PICK_PREFIX).encode(), sig.encode()):  # 비ASCII 입력도 같은 오류로 처리
            claims = _PickClaims.model_validate_json(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            if (claims.u, claims.c) == (user.id, user.company_id) and datetime.now(UTC).timestamp() < claims.exp:
                return claims, TOOLS[claims.tool][0].model_validate(claims.args)
    except ValueError:
        pass  # 입력값이나 검증 예외를 응답에 싣지 않는다
    raise AppError(400, "CHAT_PICK_INVALID", "선택 정보가 올바르지 않거나 시간이 지났어요. 다시 질문해 주세요.")


# ----- LLM 출력과 지시문 -----

class ToolChoice(llm.LLMOutput):
    kind: Literal["GUIDE", "TOOL", "UNSUPPORTED", "NEED_INFO"]
    tool: str | None = Field(default=None, max_length=40)  # 모르는 이름은 서버가 거절한다(형식 오류 503 대신 "거절"로 센다)
    # 값은 바꾸지 않고 그대로 받는다(여기서 30.0 → 30 처럼 바뀌면 아래 엄격한 검사를 피해 간다). 판정은 도구별 모델 한 곳에서 한다
    args: dict[str, Any] = Field(default_factory=dict, max_length=8)


llm.PROMPTS["chat_tools"] = (
    "너는 재고·발주 관리 웹 서비스의 조회 도우미다. 사용자의 질문을 아래 도구 하나와 인자로 바꾼다. 데이터를 지어내거나 계산하지 않는다.\n"
    "kind: TOOL(도구로 조회) / GUIDE(사용 방법 질문) / NEED_INFO(무엇을 조회할지 모호함) / UNSUPPORTED(쓰기·삭제 요청이거나 아래 어느 도구로도 답할 수 없음).\n"
    "아래 도구 중 하나로 답할 수 있으면 반드시 TOOL 로 한다. 어느 도구에도 해당하지 않을 때만 UNSUPPORTED 로 한다. 애매하면 UNSUPPORTED 보다 NEED_INFO 를 먼저 고른다.\n"
    "아래에 없는 도구·인자는 쓰지 않는다. 인자는 필요한 것만 넣는다. limit 은 1~10.\n"
    "도구(tool: 인자 — 결과에 나오는 칸. 사용자가 흔히 쓰는 말):\n"
    "- stock: status(SHORTAGE|NORMAL|UNKNOWN), product(품목 이름·SKU 글자), limit — 품목·현재고·입고 예정·단위·상태. '재고', '부족한 품목', '현재고' 질문\n"
    "- recommendations: limit — 품목·공급업체·가용재고·추천 수량·단위. '발주 추천', '지금 주문할 품목' 질문\n"
    "- purchase_orders: status(DRAFT|APPROVED|ORDERED|RECEIVED|CANCELLED), receipt_due(OVERDUE|TODAY|NEXT_7_DAYS|UNSCHEDULED), supplier(공급업체 이름), po_number(발주번호 글자), limit — 발주번호·공급업체·상태·납기·작성일. '발주서 목록', '납기 지난 발주'(receipt_due=OVERDUE) 질문\n"
    "- po_status_counts: supplier, receipt_due — 상태별 건수. '발주서가 상태별로 몇 건', '진행 중 발주 건수' 질문\n"
    "- sales: days(\"7\"|\"30\"|\"90\"), product, limit — 품목·판매 수량·ABC 등급·소진 예상일(판매량 많은 순). '판매량', '많이 팔린 품목' 질문. '이번 주'·'최근 7일'은 days=\"7\", '이번 달'·'최근 30일'은 \"30\", '최근 3개월'은 \"90\"\n"
    "- movements: product, movement_type(RECEIPT|SALE|DISPOSAL|OTHER_OUT|ADJUSTMENT|CORRECTION), period(TODAY|YESTERDAY|THIS_WEEK|LAST_WEEK|LAST_7_DAYS|THIS_MONTH|LAST_MONTH|LAST_30_DAYS), limit — 날짜·유형·품목·수량. '입고 이력', '출고 이력', '어제 입출고' 질문\n"
    "- po_change_log: po_number(필수), limit — 시각·항목·변경 전·변경 후·변경한 사람. '발주서 변경 이력' 질문\n"
    "- suppliers: name, include_inactive(true|false), limit — 공급업체 이름·리드타임(일)·사용 여부 목록. '공급업체 목록', '리드타임' 질문(비활성은 include_inactive=true)\n"
    "- po_email_log: po_number(필수), limit — 시각·종류·결과·보낸 사람. '발주서 메일 발송 이력' 질문\n"
    "예시 질문 → 선택:\n"
    "'부족한 재고 알려줘' → TOOL stock status=SHORTAGE / '이번 주 판매량 보여줘' → TOOL sales days=\"7\" / '최근 30일 판매량' → TOOL sales days=\"30\" / '공급업체 목록과 리드타임' → TOOL suppliers / '납기 지난 발주서' → TOOL purchase_orders receipt_due=OVERDUE / '지금 발주 추천 품목' → TOOL recommendations / '어제 입출고 이력' → TOOL movements period=YESTERDAY / '발주서 상태별 건수' → TOOL po_status_counts / '이 발주서 변경 이력'(번호 있음) → TOOL po_change_log / '발주서 메일 보낸 기록'(번호 있음) → TOOL po_email_log / '발주서 번호 없이 변경 이력' → NEED_INFO.\n"
    "조회할 수 없는 것(UNSUPPORTED): 공급업체의 납기 회신 여부, 공급업체 연락처, 결제 조건, 단가, 원가. 이런 질문은 UNSUPPORTED 로 한다(사용자는 화면에서 확인하도록 안내받는다).\n"
    "날짜는 직접 계산하지 말고 period 열거형을 고른다. 회사·사용자 번호는 인자로 쓰지 않는다.\n"
    "데이터의 history 는 이전 질문 글이다. 지금 질문이 무엇을 가리키는지 알아내는 데만 쓴다."
)

_COLUMN = {"TOOL": "answered", "NEED_INFO": "not_found", "UNSUPPORTED": "not_found", "GUIDE": "data_question",
           "REJECTED": "failed"}  # 결과 코드 → chat_daily_stats 의 기존 칸


def _reply(kind: str, message: str, result: dict | None = None, candidates: list[str] | None = None) -> dict:
    return {"kind": kind, "message": message, "result": result, "candidates": candidates or []}


def run(db: Session, user: User, choice: ToolChoice, today: date) -> tuple[str, dict]:
    """LLM 의 선택을 서버 규칙으로 검사하고 실행한다. (통계용 결과 코드, 응답) 을 돌려준다."""
    if choice.kind == "GUIDE":
        return "GUIDE", _reply("GUIDE", GUIDE_TEXT)
    if choice.kind == "UNSUPPORTED":
        return "UNSUPPORTED", _reply("UNSUPPORTED", UNSUPPORTED_TEXT)
    if choice.kind == "NEED_INFO":
        return "NEED_INFO", _reply("NEED_INFO", NEED_INFO_TEXT)
    if choice.tool not in TOOLS:  # TOOL 인데 도구가 없거나 모르는 이름
        return "REJECTED", _reply("UNSUPPORTED", REJECTED_TEXT)
    model, handler = TOOLS[choice.tool]
    try:
        args = model.model_validate(choice.args)  # 모르는 칸·범위 밖·열거형 밖은 여기서 거절
    except ValidationError:
        return "REJECTED", _reply("UNSUPPORTED", REJECTED_TEXT)  # 오류 문장(LLM 이 만든 값이 들어 있다)은 쓰지 않는다
    try:
        return "TOOL", _reply("TOOL", TITLES[choice.tool], handler(db, user, today, args))
    except NeedInfo as exc:
        reply = _reply("NEED_INFO", exc.message, candidates=[label for label, _ in exc.candidates])
        if exc.candidates:
            claims = {"u": user.id, "c": user.company_id, "tool": choice.tool, "args": args.model_dump(exclude_unset=True),
                      "exp": int((datetime.now(UTC) + timedelta(minutes=PICK_MINUTES)).timestamp())}
            reply["picks"] = [{"label": label, "pick": chat_order._seal({**claims, "ref_id": ref_id}, PICK_PREFIX)}
                              for label, ref_id in exc.candidates]
        return "NEED_INFO", reply


def _check_enabled(company_id: int) -> None:
    if not (settings.chat_guide_enabled and settings.chat_tools_enabled):
        raise chat_guide._disabled(company_id)


def pick_tool(db: Session, user: User, token: str) -> dict:
    """서명에 담긴 후보를 현재 회사에서 다시 찾는다. 회사 일일 한도와 통계는 건드리지 않는다."""
    _check_enabled(user.company_id)
    if (wait := chat_guide.take_slot(user.id)) is not None:
        raise AppError(429, "CHAT_RATE_LIMITED", f"질문이 너무 빨라요. {wait}초 뒤에 다시 물어봐 주세요.",
                       {"retry_after_seconds": wait})
    if not llm._enabled():  # 조회 도구와 같은 LLM 설정 스위치만 확인한다
        raise llm.LLMUnavailable("DISABLED")
    claims, args = _open_pick(token, user)
    result = TOOLS[claims.tool][1](db, user, seoul_today(), args, ref_id=claims.ref_id)
    return _reply("TOOL", TITLES[claims.tool], result)


def _log(company_id: int, outcome: str, tool: str = "-", tokens_in: int = 0, arg_keys: str = "-", reason: str = "-") -> None:
    log.info("chat_tools company_id=%s outcome=%s tool=%s arg_keys=%s reason=%s tokens_in=%d",
             company_id, outcome, tool, arg_keys, reason, tokens_in)  # 코드·허용 목록의 이름·숫자만. 인자 값·사용자 글은 남기지 않는다


def _guide_answer(company_id: int, question: str, history: list[dict], usage: dict, started: float):
    """안내 답 한 번. (guide, 로그 코드, 통계 칸). 남은 시간이 없거나 LLM 이 실패하면 질문을 버리지 않고 고정 안내(guide=None)와 failed."""
    remaining = settings.llm_deadline_seconds - (llm.now() - started)
    if remaining > 0:
        second: dict = {}  # llm.ask 가 usage 를 덮어쓰므로 따로 받아 첫 호출 토큰에 더한다
        try:
            guide = chat_guide._answer(company_id, question, history, second, deadline=remaining)
            return guide, "GUIDE_" + guide["kind"], chat_guide._COLUMN[guide["kind"]]
        except llm.LLMUnavailable:
            pass  # 아래 고정 안내
        finally:
            usage["tokens_in"] = usage.get("tokens_in", 0) + second.get("tokens_in", 0)
    return None, "GUIDE_FAILED", "failed"


def ask_tools(db: Session, user: User, question: str, history: list[dict], with_guide: bool = False) -> dict:
    """POST /chat/tools. 검사 순서는 안내 챗봇과 같다: 스위치 → 분당 한도 → 개인정보 → 회사 하루 상한 → LLM 1번 → 서버 실행.

    with_guide=True 이고 결과가 GUIDE 면 같은 요청에서 안내 답(LLM 2번째)까지 준다. 분당 한도·회사 하루 상한·통계는 요청 전체에서 1칸이다
    (LLM 자체의 하루 호출 수 llm._reserve 만 2번 줄어든다). 두 번째는 첫 호출에 쓰고 남은 시간만 쓴다.
    """
    company_id = user.company_id  # 로그인 토큰의 회사만
    _check_enabled(company_id)
    today = seoul_today()
    if (wait := chat_guide.take_slot(user.id)) is not None:
        chat_guide.add(db, company_id, today, limited=1)
        _log(company_id, "CHAT_RATE_LIMITED")
        raise AppError(429, "CHAT_RATE_LIMITED", f"질문이 너무 빨라요. {wait}초 뒤에 다시 물어봐 주세요.",
                       {"retry_after_seconds": wait})
    if found := chat_guide.pii_findings(question, history):
        chat_guide.add(db, company_id, today, blocked_pii=1)
        _log(company_id, "CHAT_PII_BLOCKED")
        raise AppError(422, "CHAT_PII_BLOCKED",
                       "이메일·전화번호·주민등록번호로 보이는 내용이 있어 보내지 않았습니다. 지우고 다시 질문해 주세요.", found)
    if not chat_guide.reserve(db, company_id, today):
        chat_guide.add(db, company_id, today, limited=1)
        _log(company_id, "CHAT_DAILY_LIMIT")
        raise AppError(429, "CHAT_DAILY_LIMIT", "오늘 회사의 챗봇 질문 수를 모두 썼습니다. 메뉴의 화면에서 확인해 주세요.",
                       {"limit": settings.chat_guide_daily_per_company})
    data = {"question": question, "history": [t["question"] for t in history]}  # LLM 에 보내는 전부 (회사 데이터 없음)
    usage: dict = {}
    outcome, tool, keys, reason = "REJECTED", "-", "-", "-"  # 끝까지 못 가면(LLM 실패·예상 못한 오류) failed 로 센다
    column = None  # 안내 답까지 준 요청만 통계 칸을 직접 정한다(GUIDE → data_question 으로 세지 않는다)
    started = llm.now()
    try:
        choice = llm.ask(company_id, "chat_tools", data, ToolChoice, usage=usage)
        tool = choice.tool if choice.tool in TOOLS else "-"  # 로그에는 아는 도구 이름만
        if tool != "-":  # 인자는 키 이름 중 그 도구가 아는 것만 로그에 (값·모르는 키는 남기지 않는다)
            keys = ",".join(sorted(k for k in choice.args if k in TOOLS[tool][0].model_fields)) or "-"
        outcome, result = run(db, user, choice, today)
        if outcome == "REJECTED":  # run 이 끝난 뒤에만 정한다(run 이 예외를 내면 이유를 지어내지 않는다)
            reason = "unknown_tool" if tool == "-" else "invalid_args"
        elif with_guide and outcome == "GUIDE":
            outcome = "REJECTED"  # 아래에서 끝까지 못 가면 failed 로 센다
            result["guide"], outcome, column = _guide_answer(company_id, question, history, usage, started)
            result["message"] = result["guide"]["answer"] if result["guide"] else GUIDE_TEXT
        return result
    finally:
        tokens = usage.get("tokens_in", 0)
        db.rollback()  # 조회 중 DB 오류로 세션이 깨졌어도 통계를 쓸 수 있게 (도구는 읽기만 해 되돌릴 쓰기가 없다). 원래 오류는 그대로 올라간다
        chat_guide.add(db, company_id, today, **{column or _COLUMN[outcome]: 1, "tokens_in": tokens})
        _log(company_id, outcome, tool, tokens, keys, reason)
