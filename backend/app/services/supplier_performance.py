"""공급업체 실측 리드타임·납기 준수율 (#419). 계산만 하고 저장하지 않으며, 설정 리드타임을 자동으로 바꾸지 않는다(내부 전용)."""

from datetime import date, timedelta  # 날짜 계산
from statistics import median  # 중앙값 (튀는 값에 강하다)

from sqlalchemy import func, select  # 조회
from sqlalchemy.orm import Session  # DB 세션 타입

from app.clock import SEOUL  # 서울 시간대
from app.models import InventoryMovement, PurchaseOrder, PurchaseOrderItem, Supplier  # 표
from app.services.tenant import get_owned  # 회사 분리 (다른 회사 404)

WINDOW_DAYS = 180  # 첫 입고가 이 기간 안인 발주만 본다
MIN_SAMPLES = 3  # 이보다 적으면 "자료 부족"
SUGGEST_GAP_DAYS = 2  # 설정값과 중앙값이 이만큼 다르면 수정 제안


def summarize(orders: list[dict], setting_days: int) -> dict:
    """발주별 {ordered_date, first_receipt, due} 목록 → 요약. 순수 함수.

    예) 설정 5일, 실측 8·9·10일 → 중앙값 9 → 차이 4 ≥ 2 라 제안. due 가 없는 발주는 준수율 분모에서 뺀다.
    """
    lead = [(o["first_receipt"] - o["ordered_date"]).days for o in orders]  # 발주일 → 첫 입고일 일수
    enough = len(lead) >= MIN_SAMPLES  # 표본이 충분한가
    measured = median(lead) if enough else None  # 중앙값 (소수 .5 가능)
    with_due = [o for o in orders if o["due"] is not None]  # 약속 납기가 있던 발주
    on_time = sum(1 for o in with_due if o["first_receipt"] <= o["due"])  # 납기 이하에 첫 입고
    suggestion = None
    if measured is not None and abs(measured - setting_days) >= SUGGEST_GAP_DAYS:  # 차이가 크면 제안만 한다
        suggestion = f"설정 {setting_days}일 → 실측 {measured:g}일, 리드타임을 고치면 추천이 더 맞습니다."
    return {
        "setting_lead_time_days": setting_days,  # 가정(사람이 넣은 값)
        "window_days": WINDOW_DAYS,
        "sample_count": len(lead),  # 측정값 쪽
        "measured_lead_time_median": measured,  # 3건 미만이면 None (자료 부족)
        "insufficient_data": not enough,
        "on_time_rate": on_time / len(with_due) if with_due else None,  # 납기 있는 발주가 없으면 None
        "on_time_count": on_time,
        "due_count": len(with_due),
        "no_due_count": len(orders) - len(with_due),  # 납기 없어 분모에서 뺀 개수
        "suggestion": suggestion,
    }


def supplier_performance(company_id: int, db: Session, supplier_id: int, today: date) -> dict:
    """공급업체 한 곳의 실측 요약. 다른 회사·없는 id 는 404. 정정으로 0이 된 입고·취소 발주·발주 시각 없는 발주는 뺀다."""
    supplier = get_owned(company_id, db, Supplier, supplier_id)  # 회사 분리
    since = today - timedelta(days=WINDOW_DAYS)  # 예) 오늘 12-10 → 6-13
    rows = db.execute(
        select(InventoryMovement.id, InventoryMovement.quantity, InventoryMovement.movement_date,
               PurchaseOrder.id, PurchaseOrder.ordered_at, PurchaseOrder.due_date, PurchaseOrder.supplier_due_date)
        .join(PurchaseOrderItem, PurchaseOrderItem.id == InventoryMovement.purchase_order_item_id)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(PurchaseOrder.company_id == company_id, InventoryMovement.company_id == company_id,
               PurchaseOrder.supplier_id == supplier.id, PurchaseOrder.status != "CANCELLED",
               PurchaseOrder.ordered_at.is_not(None), InventoryMovement.movement_type == "RECEIPT")
    ).all()
    corrected = dict(db.execute(  # 입고 이력별 정정 합계
        select(InventoryMovement.reverses_movement_id, func.sum(InventoryMovement.quantity))
        .where(InventoryMovement.company_id == company_id, InventoryMovement.movement_type == "CORRECTION",
               InventoryMovement.reverses_movement_id.in_([r[0] for r in rows]))
        .group_by(InventoryMovement.reverses_movement_id)
    ).all()) if rows else {}
    first: dict[int, dict] = {}  # 발주 id → 첫 입고
    for mid, qty, day, po_id, ordered_at, due, supplier_due in rows:
        if qty - corrected.get(mid, 0) <= 0:  # 정정으로 0이 된 입고는 없던 것으로
            continue
        order = first.setdefault(po_id, {"ordered_date": ordered_at.astimezone(SEOUL).date(), "first_receipt": day,
                                         "due": supplier_due or due})
        order["first_receipt"] = min(order["first_receipt"], day)  # 가장 이른 입고일
    orders = [o for o in first.values() if since <= o["first_receipt"] <= today]  # 최근 180일 안의 첫 입고
    return summarize(orders, supplier.lead_time_days)
