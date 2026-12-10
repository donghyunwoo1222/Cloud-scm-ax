"""대시보드 (F7). 읽기만 하는 요약 조회: 진행 중 발주, 이번 달 입출고, 장기재고, 부족·과잉재고. 저장·commit 은 하지 않는다.

부족·과잉은 추천 계산(calculate_for → calculate_recommendation)의 결과로만 판정한다(공식이 두 곳에 생기지 않게, #76).
모든 함수는 company_id 를 첫 번째 인자로 받고(R1), 오늘 날짜(today)는 인자로 받는다(테스트가 날짜를 고정할 수 있게).
"""

from collections import defaultdict  # 단위별 합계
from datetime import date, timedelta  # 날짜, 날짜 빼기

from sqlalchemy import case, func, select  # 조건 합계, 합계, SELECT 문
from sqlalchemy.orm import Session, aliased  # DB 세션 타입, 같은 표를 두 번 쓰기(정정 ↔ 원래 이력)

from app.models import InventoryMovement, Product, PurchaseOrder, PurchaseOrderItem  # 표
from app.services.purchase_orders import (
    receipt_due_condition,  # 발주 목록과 같은 납기 경계
    received_quantities,  # 발주 줄별 누적 입고량 (한 번의 GROUP BY)
)
from app.services.recommend import (  # 과잉 기준(일), 과잉 판정, 부족 판정
    OVERSTOCK_DAYS,
    Excluded,
    is_overstock,
    stock_status,
)
from app.services.recommendations import calculate_for  # 추천 계산 (쿼리 5번)
from app.services.stock_value import (  # 재고 금액 규칙 (한 곳)
    company_total,
    stock_value,
    value_totals,
)

# 장기재고 기준: 현재고가 있는데 마지막 판매(정정 반영)가 오늘 − N일보다 이전. 임시값, 인터뷰 후 재검토 (CLAUDE.md §10)
DEAD_STOCK_DAYS = 60
LIST_LIMIT = 20  # 장기재고·부족·과잉 목록에서 화면에 보여줄 최대 줄 수 (전체 건수는 따로 센다)


def open_orders(company_id: int, db: Session, today: date) -> dict:
    """진행 중 발주: 상태별 건수(DRAFT·APPROVED·ORDERED)와 입고 예정 수량(ORDERED 발주의 미입고 합계). 조회 3번."""
    ordered_status = PurchaseOrder.status == "ORDERED"  # 부분 입고를 포함해 아직 들어올 발주
    draft, approved, ordered, due_today, overdue = db.execute(
        select(
            func.count().filter(PurchaseOrder.status == "DRAFT"),
            func.count().filter(PurchaseOrder.status == "APPROVED"),
            func.count().filter(ordered_status),
            func.count().filter(ordered_status, receipt_due_condition("TODAY", today)),
            func.count().filter(ordered_status, receipt_due_condition("OVERDUE", today)),
        ).where(
            PurchaseOrder.company_id == company_id,  # 우리 회사만 (R1)
            PurchaseOrder.status.in_(["DRAFT", "APPROVED", "ORDERED"]),  # RECEIVED·CANCELLED 는 끝난 발주
        )
    ).one()  # 발주서 건수만 집계하므로 품목 줄 수의 영향을 받지 않는다
    items = db.execute(
        select(PurchaseOrderItem.id, PurchaseOrderItem.quantity, Product.unit).join(
            PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id
        ).join(Product, Product.id == PurchaseOrderItem.product_id).where(
            PurchaseOrder.company_id == company_id, Product.company_id == company_id, PurchaseOrder.status == "ORDERED",
        )
    ).all()  # (줄 id, 발주 수량)
    received = received_quantities(company_id, db, [i.id for i in items])  # 줄별 누적 입고량 (입고 − 정정)
    incoming = defaultdict(int)
    for item in items:
        remaining = item.quantity - received.get(item.id, 0)
        if remaining > 0:
            incoming[item.unit] += remaining  # 발주 수량은 재고 단위로 환산돼 있다.
    return {
        "draft": draft, "approved": approved, "ordered": ordered,
        "incoming_quantity": sum(incoming.values()),  # 기존 호출자용 합계
        "incoming_by_unit": dict(sorted(incoming.items())),
        "due_today": due_today, "overdue": overdue,
    }


def month_movements(company_id: int, db: Session, today: date) -> dict:
    """이번 달 입출고 기록 건수와 단위별 순수량. 정정은 기록 건수에서 제외하고 해당 월의 수량에만 반영한다."""
    orig = aliased(InventoryMovement)  # 정정이 가리키는 원래 이력
    kind = func.coalesce(orig.movement_type, InventoryMovement.movement_type)  # 정정이면 원래 유형, 아니면 자기 유형
    signed = case((InventoryMovement.movement_type == "CORRECTION", -InventoryMovement.quantity), else_=InventoryMovement.quantity)  # 정정은 −
    records = func.count().filter(InventoryMovement.movement_type != "CORRECTION")  # 정정은 별도 입출고 건이 아니다
    sums = db.execute(
        select(kind, Product.unit, func.sum(signed), records)
        .select_from(InventoryMovement)
        .join(Product, Product.id == InventoryMovement.product_id)
        .outerjoin(orig, orig.id == InventoryMovement.reverses_movement_id)  # 정정만 원래 이력이 붙는다
        .where(
            InventoryMovement.company_id == company_id,  # 우리 회사만 (R1)
            Product.company_id == company_id,
            InventoryMovement.movement_date >= today.replace(day=1),  # 이번 달 1일부터
            InventoryMovement.movement_date <= today,  # 오늘까지
        ).group_by(kind, Product.unit)
    ).all()  # 유형과 단위별 정정 반영 수량
    inbound, outbound = defaultdict(int), defaultdict(int)
    in_count = out_count = 0
    for movement_type, unit, quantity, count in sums:
        if movement_type == "RECEIPT":
            inbound[unit] += int(quantity)
            in_count += count
        elif movement_type in ("SALE", "DISPOSAL", "OTHER_OUT"):
            outbound[unit] += int(quantity)
            out_count += count
    return {
        "month_start": today.replace(day=1),
        "month_end": today,
        "in_count": in_count,
        "out_count": out_count,
        "in_quantity": sum(inbound.values()),  # 기존 호출자용 합계
        "out_quantity": sum(outbound.values()),
        "in_by_unit": {unit: qty for unit, qty in sorted(inbound.items()) if qty},
        "out_by_unit": {unit: qty for unit, qty in sorted(outbound.items()) if qty},
    }


def dead_stock(company_id: int, db: Session, today: date) -> dict:
    """장기재고: 활성 품목 중 현재고 > 0, 첫 입출고가 N일 이상 전, 마지막 순판매일이 오늘 − N일보다 이전(또는 판매 없음). 한 번의 쿼리.

    예) N=60, 오늘 11-04: 마지막 판매 09-05(정확히 60일 전)는 장기재고 아님, 09-04(61일 전)는 장기재고.
    순판매 = SALE 수량 − 그 SALE 을 가리키는 정정 합계 (PROGRESS 규칙). 전량 정정된 판매는 판매가 아니었던 것으로 본다.
    """
    limit_day = today - timedelta(days=DEAD_STOCK_DAYS)  # 이 날짜보다 이전이면 N일 넘게 안 팔린 것
    signed = case((InventoryMovement.direction == "IN", InventoryMovement.quantity), else_=-InventoryMovement.quantity)  # IN +, OUT −
    stock = (
        select(  # 품목별 현재고와 첫 입출고일
            InventoryMovement.product_id, func.sum(signed).label("stock"), func.min(InventoryMovement.movement_date).label("first_day"),
        ).where(InventoryMovement.company_id == company_id).group_by(InventoryMovement.product_id).subquery()
    )
    corrected = (
        select(InventoryMovement.reverses_movement_id.label("original_id"), func.sum(InventoryMovement.quantity).label("qty"))  # 판매별 정정 합계
        .where(InventoryMovement.company_id == company_id, InventoryMovement.reverses_movement_id.is_not(None))
        .group_by(InventoryMovement.reverses_movement_id).subquery()
    )
    sale = aliased(InventoryMovement)  # 판매 이력
    last_sale = (
        select(sale.product_id, func.max(sale.movement_date).label("last_sale_date"))  # 품목별 마지막 순판매일
        .outerjoin(corrected, corrected.c.original_id == sale.id)
        .where(
            sale.company_id == company_id, sale.movement_type == "SALE",
            sale.quantity - func.coalesce(corrected.c.qty, 0) > 0,  # 정정 뒤에도 판매가 남은 것만
        ).group_by(sale.product_id).subquery()
    )
    rows = db.execute(
        select(Product, stock.c.stock, last_sale.c.last_sale_date, func.count().over().label("total"))  # total: 자르기 전 전체 건수
        .join(stock, stock.c.product_id == Product.id)  # 이력이 없는 품목은 현재고 0이라 빠진다
        .outerjoin(last_sale, last_sale.c.product_id == Product.id)  # 판매가 없으면 NULL
        .where(
            Product.company_id == company_id, Product.is_active.is_(True),  # 우리 회사, 비활성 제외
            stock.c.stock > 0,  # 재고가 있어야 장기재고
            stock.c.first_day <= limit_day,  # 첫 입출고가 N일 이내인 신규 품목은 제외
            (last_sale.c.last_sale_date.is_(None)) | (last_sale.c.last_sale_date < limit_day),  # 판매가 없거나 N일 넘게 전
        ).order_by(stock.c.stock.desc(), Product.id)  # 재고 많은 순
    ).all()  # shortcut: 금액 합계가 전체 대상이어야 해서 자르지 않고 파이썬에서 20줄로 자른다. 품목이 수천 개로 늘면 합계만 SQL 로 옮긴다
    return {
        "days": DEAD_STOCK_DAYS,
        "count": len(rows),  # 전체 건수 (화면에 보이는 줄 수와 다를 수 있다)
        "items": [
            {"product_id": r.Product.id, "sku": r.Product.sku, "name": r.Product.name, "unit": r.Product.unit,
             "current_stock": int(r.stock), "last_sale_date": r.last_sale_date,  # 판매가 없으면 None
             "stock_value": stock_value(int(r.stock), r.Product.unit_cost)}
            for r in rows[:LIST_LIMIT]
        ],
        "stock_value": value_totals([(int(r.stock), r.Product.unit_cost) for r in rows]),  # 전체 대상의 금액 합계
    }


def shortage_and_overstock(company_id: int, db: Session, today: date, rows: list[tuple] | None = None) -> dict:
    """부족(추천 대상)과 과잉(현재고 ≥ 일평균 × 90일) 품목. 활성 품목만, 목록은 20줄까지.

    장기재고와는 겹치지 않는다: 과잉은 최근 30일 판매가 있어야 하고, 장기재고는 60일 넘게 판매가 없어야 한다.
    rows 를 넘기면 그 계산 결과를 다시 쓴다(오늘 할 일과 같은 계산을 두 번 하지 않으려고).
    """
    shortage, overstock, overstock_pairs = [], [], []  # 부족 품목, 과잉 품목, 과잉 품목의 (현재고, 단가)
    for product, _, stock, _, result in rows if rows is not None else calculate_for(company_id, db, today):  # 추천 목록과 같은 계산 하나
        base = {"product_id": product.id, "sku": product.sku, "name": product.name, "unit": product.unit, "current_stock": stock}
        if stock_status(result) == "SHORTAGE":  # 예) 가용재고 50 ≤ 재주문점 70
            shortage.append({**base, "available": result.available, "reorder_point": float(result.reorder_point),
                             "recommended_quantity": result.recommended_quantity})
        if is_overstock(stock, result):  # 예) 현재고 900 ≥ 10 × 90
            overstock.append({**base, "avg_daily_sales": float(result.avg_daily_sales), "stock_value": stock_value(stock, product.unit_cost)})
            overstock_pairs.append((stock, product.unit_cost))
    # 대시보드에 가장 오래 남을 품목을 보여 주도록 자르기 전에 전체 후보를 정렬한다.
    overstock.sort(key=lambda item: item["current_stock"] / item["avg_daily_sales"], reverse=True)
    return {
        "shortage": {"count": len(shortage), "items": shortage[:LIST_LIMIT]},  # 전체 건수와 앞 20줄
        "overstock": {"days": OVERSTOCK_DAYS, "count": len(overstock), "items": overstock[:LIST_LIMIT]},
        "overstock_value": value_totals(overstock_pairs),  # 전체 과잉 품목의 금액 합계 (기존 overstock 칸 모양은 그대로)
    }


def todo_items(role: str, orders: dict, rows: list[tuple]) -> list[dict]:
    """오늘 할 일 (#196). 새 계산 없이 이미 구한 발주 건수와 추천 계산 결과만 센다. 건수 0인 줄은 뺀다.

    순서(고정): 납기 지연 → 부족·추천 검토 → 승인 대기(관리자) / 보낼 발주(직원) → 오늘 입고 예정 → 판단 불가(맨 끝).
    예) 추천 대상 3품목이면 review 3건 → /recommendations 목록도 3건이다(같은 계산).
    """
    review = sum(1 for *_, result in rows if not isinstance(result, Excluded) and result.recommended_quantity is not None)  # /recommendations items 와 같은 조건
    unknown = sum(1 for *_, result in rows if stock_status(result) == "UNKNOWN")  # /stock?status=UNKNOWN 과 같은 판정
    po_link = "/purchase-orders?status="
    lines = [
        ("overdue_receipts", orders["overdue"], po_link + "ORDERED&receipt_due=OVERDUE"),
        ("review_recommendations", review, "/recommendations"),
        # 승인은 관리자만, 보내는 일은 직원 몫이라 역할마다 한 줄만 둔다
        *([("approve_orders", orders["draft"], po_link + "DRAFT")] if role == "ADMIN" else [("send_orders", orders["approved"], po_link + "APPROVED")]),
        ("due_today_receipts", orders["due_today"], po_link + "ORDERED&receipt_due=TODAY"),
        ("unknown_stock", unknown, "/inventory?status=UNKNOWN"),
    ]
    return [{"type": t, "count": n, "href": h} for t, n, h in lines if n > 0]


def get_dashboard(company_id: int, db: Session, today: date, role: str = "STAFF") -> dict:
    """GET /dashboard 응답 본문. 쿼리는 품목 수와 무관하다(장기재고 1번 + 추천 계산 5번 + 그 밖)."""
    rows = calculate_for(company_id, db, today)  # 부족·과잉·오늘 할 일이 같은 계산 하나를 나눠 쓴다
    orders = open_orders(company_id, db, today)
    return {
        **shortage_and_overstock(company_id, db, today, rows),  # shortage, overstock (#76)
        "purchase_orders": orders,
        "month": month_movements(company_id, db, today),
        "dead_stock": dead_stock(company_id, db, today),
        "stock_value": company_total(company_id, db),  # 현재 단가 기준 재고 금액 합계 + 단가 없음 품목 수
        "todo": todo_items(role, orders, rows),
    }
