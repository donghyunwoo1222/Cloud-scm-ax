"""입고 예정 일정 (#424). 읽기만 한다. ORDERED 발주 줄의 남은 수량(발주 − 누적 입고, 정정 반영)을 예정일별로 묶는다.

예정일 = 회신 납기(supplier_due_date)가 있으면 그것, 없으면 약속 납기(due_date) — receipt_due_condition 과 같은 기준.
남은 수량은 대시보드·발주 상세와 같은 received_quantities 로 구한다(복제하지 않는다). 오늘(today)은 인자로 받는다.
"""

from collections import defaultdict  # 단위별 합계
from datetime import date, timedelta  # 날짜 계산

from sqlalchemy import select  # SELECT 문
from sqlalchemy.orm import Session  # DB 세션 타입

from app.models import Product, PurchaseOrder, PurchaseOrderItem, Supplier  # 표
from app.services.purchase_orders import received_quantities  # 발주 줄별 누적 입고량

DATED_DAYS = 14  # 오늘 + 14일째까지는 날짜별, 그 뒤는 한 묶음
MAX_LINES = 500  # 화면에 보낼 최대 줄 수 (넘으면 truncated)


def receipt_schedule(company_id: int, db: Session, today: date) -> dict:
    """묶음 순서: OVERDUE → TODAY → DATE(날짜별) → LATER → UNSCHEDULED. 줄이 없는 묶음은 만들지 않는다."""
    rows = db.execute(
        select(PurchaseOrderItem, PurchaseOrder, Supplier, Product)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(Product, Product.id == PurchaseOrderItem.product_id)
        .where(PurchaseOrder.company_id == company_id, PurchaseOrder.status == "ORDERED")  # 우리 회사의 발주함만
    ).all()
    received = received_quantities(company_id, db, [r[0].id for r in rows])  # 줄 id → 누적 입고량
    buckets: dict[tuple, list] = defaultdict(list)  # (순서, 종류, 날짜) → (정렬키, 줄)
    total_lines = 0
    for item, order, supplier, product in rows:
        remaining = item.quantity - received.get(item.id, 0)
        if remaining <= 0:
            continue  # 다 들어온 줄은 일정에 없다
        total_lines += 1
        due = order.supplier_due_date or order.due_date
        boxes = remaining // item.units_per_box if item.units_per_box and remaining % item.units_per_box == 0 else None  # 박스로 딱 떨어질 때만 환산
        line = {
            "purchase_order_id": order.id, "po_number": order.po_number, "supplier_name": supplier.name,
            "product_sku": product.sku, "product_name": product.name,
            "color": product.color, "size": product.size, "spec": product.spec,
            "unit": product.unit, "remaining_quantity": remaining,
            "order_unit": item.order_unit, "units_per_box": item.units_per_box, "remaining_box_quantity": boxes,
            "due_date": due.isoformat() if due else None,
        }
        if due is None:
            key = (4, "UNSCHEDULED", None)
        elif due < today:
            key = (0, "OVERDUE", None)
        elif due == today:
            key = (1, "TODAY", due)
        elif due <= today + timedelta(days=DATED_DAYS):
            key = (2, "DATE", due)
        else:
            key = (3, "LATER", None)
        buckets[key].append(((due or date.max, order.po_number, item.id), line))
    groups, shown = [], 0
    for key in sorted(buckets, key=lambda k: (k[0], k[2] or date.min)):
        members = [line for _, line in sorted(buckets[key], key=lambda m: m[0])]
        totals: dict[str, int] = defaultdict(int)
        for m in members:
            totals[m["unit"]] += m["remaining_quantity"]
        keep = members[: max(MAX_LINES - shown, 0)]
        shown += len(keep)
        groups.append({
            "key": key[1], "date": key[2].isoformat() if key[2] else None, "line_count": len(members),
            "quantity_by_unit": dict(sorted(totals.items())),  # 합계는 잘리기 전 전체 기준
            "lines": keep,
        })
    return {"today": today.isoformat(), "groups": groups, "truncated": shown < total_lines}
