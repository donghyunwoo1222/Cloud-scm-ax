"""자주 주문하는 품목 자동 초안 (#314 3단계). 아침 슬랙 알림(slack_notify.send_all) 때 회사마다 한 번 돈다.

정기 품목(임시값, 사용자 결정 2026-12-11): 오늘 추천 대상 + 최근 REGULAR_DAYS 일 안에 입고 완료(RECEIVED)된 발주가 REGULAR_MIN_ORDERS 장 이상.
  예) 생수: 90일 동안 4번 주문해 다 받음 + 오늘 추천에 뜸 → 자동 초안. 물티슈: 한 번만 주문 → 지금처럼 아침 DM 의 추천으로만.
초안은 웹 "추천으로 초안 만들기"와 같은 create_drafts 로 만든다(수량은 서버가 다시 계산한 추천 수량). 만들기만 하고 승인하지 않는다.
  승인은 관리자가 승인 대기 알림의 [승인] 버튼(웹과 같은 change_status)이나 웹에서 한다. 상태 전이 규칙은 그대로다.
건너뛰는 것: 이미 작성 중·승인된 발주서에 있는 품목, 작성 중 초안이 이미 있는 공급업체(사람 초안에 섞지 않는다), 외화 공급업체(원화 초안만),
  활성 관리자가 없는 회사(작성자·승인자가 없다). 같은 날 두 번 돌아도 두 번째는 품목이 이미 초안에 있어 아무것도 만들지 않는다.
기록: 새 발주서마다 변경 이력에 status 없음 → DRAFT, 사유 AUTO_REASON 한 행(챗봇 권한 원칙 5: 자동으로 준비한 일은 표시).
로그: 사유 코드와 회사 번호·건수만.
"""

import logging  # 사유 코드 한 줄
from datetime import date, datetime, time, timedelta  # 90일 경계

from sqlalchemy import distinct, func, select  # 집계·조회
from sqlalchemy.orm import Session  # DB 세션 타입

from app.clock import SEOUL  # 서울 날짜 경계
from app.db import SessionLocal  # 회사마다 세션 하나 (테스트는 바꿔 끼운다)
from app.errors import AppError  # create_drafts 가 막을 때(동시 실행 등)
from app.models import (  # 발주 이력·품목·공급업체·관리자
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
    User,
)
from app.schemas.recommendations import DraftCreate, DraftItemIn  # 웹과 같은 초안 요청 모양
from app.services.po_change_log import log_change  # 변경 이력 한 행
from app.services.recommendations import (  # 웹과 같은 추천·초안 만들기
    create_drafts,
    list_recommendations,
)

log = logging.getLogger(__name__)

REGULAR_DAYS = 90  # 이 기간(일) 안의 입고 완료 발주만 센다 (임시값, 사용해 보고 조정)
REGULAR_MIN_ORDERS = 3  # 이만큼(장) 이상이면 정기 품목 (임시값)
AUTO_REASON = "자동 초안: 자주 주문하는 품목"  # 변경 이력 사유 + 승인 대기 알림의 표시


def regular_ids(db: Session, company_id: int, today: date) -> set[int]:
    """최근 REGULAR_DAYS 일(서울 날짜, 오늘−90일 0시부터) 안에 RECEIVED 된 발주가 REGULAR_MIN_ORDERS 장 이상인 품목 id.
    기본 공급업체가 원화인 품목만 (외화는 추천 초안에 넣을 수 없다)."""
    since = datetime.combine(today - timedelta(days=REGULAR_DAYS), time(), SEOUL)  # 예) 오늘 12-11 → 9-12 0시부터
    return set(db.scalars(
        select(PurchaseOrderItem.product_id)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .join(Product, Product.id == PurchaseOrderItem.product_id)
        .join(Supplier, Supplier.id == Product.default_supplier_id)
        .where(PurchaseOrder.company_id == company_id, PurchaseOrder.status == "RECEIVED", PurchaseOrder.received_at >= since,
               Product.company_id == company_id, Supplier.default_currency == "KRW")
        .group_by(PurchaseOrderItem.product_id)
        .having(func.count(distinct(PurchaseOrder.id)) >= REGULAR_MIN_ORDERS)
    ))


def _outcome(code: str, company_id: int, count: int | None = None, error: str | None = None) -> None:
    log.info("auto_draft outcome=%s company_id=%s count=%s error=%s", code, company_id, count, error)


def create_for(company_id: int, today: date) -> list[str]:
    """한 회사의 자동 초안을 만들고 새 발주번호들을 돌려준다(없으면 []). 실패는 이 회사만 되돌리고 건너뛴다(밖으로 내지 않는다)."""
    try:
        with SessionLocal() as db:
            try:
                numbers = _create(db, company_id, today)
                db.commit()
            except Exception:
                db.rollback()  # 만들다 만 초안·이력은 남기지 않는다
                raise
    except AppError as exc:  # 동시 실행(DUPLICATE_ITEM)·목록을 본 뒤 바뀐 추천(NOT_RECOMMENDED) 등: 이 회사는 오늘 건너뛴다
        _outcome("BLOCKED", company_id, error=exc.code)
        return []
    except Exception as exc:  # noqa: BLE001  DB 오류 등. 알림 발송은 계속한다
        _outcome("ERROR", company_id, error=type(exc).__name__)
        return []
    _outcome("CREATED" if numbers else "NONE", company_id, len(numbers))
    return numbers


def _create(db: Session, company_id: int, today: date) -> list[str]:
    admin = db.scalar(select(User.id).where(User.company_id == company_id, User.role == "ADMIN",
                                            User.is_active.is_(True)).order_by(User.id))  # 가장 먼저 만든 활성 관리자
    if admin is None:  # 작성자·승인자가 없다
        return []
    regular = regular_ids(db, company_id, today)
    busy = set(db.scalars(select(PurchaseOrder.supplier_id).where(
        PurchaseOrder.company_id == company_id, PurchaseOrder.status == "DRAFT")))  # 작성 중 초안이 있는 공급업체
    items = [i for i in list_recommendations(company_id, db, today)["items"]
             if i["product_id"] in regular and not i["draft"] and not i["approved"] and i["supplier_id"] not in busy]
    if not items:
        return []
    lines = [DraftItemIn(product_id=i["product_id"]) if i["units_per_box"]  # 박스 품목: 서버가 박스 수를 다시 계산
             else DraftItemIn(product_id=i["product_id"], quantity=i["recommended_quantity"]) for i in items]
    numbers = []
    for order, created in create_drafts(company_id, db, admin, today, DraftCreate(items=lines)):  # 잠금·검사·재계산은 웹과 같다
        if created:  # 바쁜 공급업체를 뺐으니 모두 새 발주서다
            log_change(db, company_id, order.id, admin, [("status", None, "DRAFT")], AUTO_REASON)
            numbers.append(order.po_number)
    return numbers
