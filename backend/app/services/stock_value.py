"""재고 금액 (MVP 이후). 금액 규칙은 이 파일 한 곳에서만 계산한다. 읽기만 하며 저장하지 않는다.

품목 재고 금액 = 현재고(재고 단위) × 재고 단위 단가(products.unit_cost, 원 정수). 현재 단가 기준이며 단가 이력은 없다.
박스(발주단위) 단가 box_unit_cost 는 쓰지 않는다: unit_cost 가 이미 재고 단위(낱개) 단가라 환산이 필요 없다.
예) 현재고 30개 × 단가 1,200원 = 36,000원. 정수끼리 곱해 원 단위로 딱 떨어져 반올림이 없다.
단가가 0(미입력)이면 금액은 null 이고 합계에서 빼며 '단가 없음' 개수로 따로 센다. 0원으로 처리하지 않는다.
원가라서 내부 화면·내보내기에만 쓴다: 공급업체 문서·메일·공개 경로·슬랙·LLM·챗봇 도구 결과에는 넣지 않는다.
"""

from sqlalchemy import func, select  # 합계 SELECT
from sqlalchemy.orm import Session  # DB 세션

from app.models import InventoryMovement, Product  # 입출고 이력, 품목
from app.services.stock import movement_delta  # 입고 +, 출고 − (현재고 계산과 같은 식)


def stock_value(current_stock: int, unit_cost: int) -> int | None:
    """품목 하나의 재고 금액(원). 단가가 없으면(0) null. 재고 0 이하는 0원 (음수 재고는 없지만 방어)."""
    if unit_cost <= 0:
        return None
    return max(current_stock, 0) * unit_cost


def value_totals(pairs: list[tuple[int, int]]) -> dict:
    """[(현재고, 단가)] → {total, missing_cost_count}. 현재고가 있는데 단가가 없는 품목만 '단가 없음'으로 센다."""
    total = missing = 0
    for stock, unit_cost in pairs:
        value = stock_value(stock, unit_cost)
        if value is None:
            missing += stock > 0  # 재고가 0이면 금액에 영향이 없어 세지 않는다
        else:
            total += value
    return {"total": total, "missing_cost_count": missing}


def company_total(company_id: int, db: Session) -> dict:
    """활성 품목 전체의 재고 금액 합계 (한 번의 GROUP BY). 비활성 품목은 목록·대시보드와 같이 뺀다."""
    pairs = db.execute(
        select(func.coalesce(func.sum(movement_delta()), 0), Product.unit_cost)
        .select_from(Product)
        .outerjoin(InventoryMovement, (InventoryMovement.product_id == Product.id) & (InventoryMovement.company_id == company_id))
        .where(Product.company_id == company_id, Product.is_active.is_(True))  # 우리 회사 활성 품목 (R1)
        .group_by(Product.id, Product.unit_cost)
    ).all()
    return value_totals([(int(s), c) for s, c in pairs])
