"""발주서 작성·수정·조회(#33), 상태 변경 approve·order·cancel(#34), 발주 입고(#35), 잔량 마감(#252) (F6). 모든 함수는 company_id 를 첫 번째 인자로 받는다(R1).

저장 확정(commit)은 하지 않는다. API 경로 함수가 요청 끝에 한 번만 한다.
"""

from collections import defaultdict  # 없는 키는 빈 목록으로 시작하는 딕셔너리
from collections.abc import Sequence  # 발주 줄과 추천 초안 줄을 공통으로 검사한다
from datetime import date, datetime, time, timedelta  # 납기 비교와 입고 시각
from decimal import Decimal  # 외화 단가·환율 (#267)

from sqlalchemy import case, delete, func, select  # 삭제, 조건 합계, 합계, SELECT 문
from sqlalchemy.orm import Session  # DB 세션 타입

from app.clock import SEOUL, seoul_today  # 서울 시간대, 서울 기준 오늘
from app.config import settings  # 독촉 스위치 (#269)
from app.errors import AppError  # 공통 오류
from app.models import (  # 표들
    Company,
    InventoryMovement,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseTaxInvoice,
    Supplier,
)
from app.pagination import PageParams, paginate  # 목록 쪽 나누기
from app.schemas.common import MAX_QUANTITY  # 환산 후에도 기존 재고 단위 상한 적용
from app.schemas.purchase_orders import (  # 요청·응답 모양
    CostOut,
    ItemIn,
    ItemOut,
    PurchaseOrderCreate,
    PurchaseOrderOut,
    PurchaseOrderUpdate,
    ReceiptCreate,
    ReceiptDue,
    TaxInvoiceFilter,
)
from app.schemas.recommendations import DraftItemIn  # 추천 초안의 요청 줄
from app.services import po_money  # 금액 규칙 순수 함수 (#267 PR 0)
from app.services.po_change_log import (  # 변경 이력 (#181)
    Change,
    describe_extras,
    describe_line,
    log_change,
    text_of,
)
from app.services.po_states import (  # 상태 표 (#260). TRANSITIONS 는 여기서도 다시 내보낸다
    ACTION_STATES,
    STATUS_NAMES,
    TRANSITIONS,
    allowed_actions,
)
from app.services.stock import (  # 이력을 쓰는 유일한 함수 (품목 잠금·flush)와 입력 검사 (#190)
    check_movement_date,
    movement_warnings,
    register_movement,
    require_confirmed,
)
from app.services.tenant import (  # 회사 분리 도우미 (#23), 404 문장
    NOT_FOUND_MESSAGE,
    check_ref,
    get_owned,
    scoped,
)


def inactive(field: str, message: str) -> AppError:
    return AppError(409, "INACTIVE_REFERENCE", message, [{"field": field, "reason": "inactive"}])  # 비활성은 새 발주에 못 쓴다


def check_items(
    company_id: int, db: Session, items: Sequence[ItemIn | DraftItemIn],
    keep: set[int], lock: bool = False,
) -> dict[int, Product]:
    """품목 줄 검사: 같은 품목 두 줄이면 409 DUPLICATE_ITEM, 다른 회사 품목이면 404, 새로 넣는 비활성 품목이면 409.

    keep 은 이미 발주서에 있던 품목 id. 나중에 비활성이 된 품목은 줄을 유지할 수 있다(승인 때 막는다, #34).
    품목은 한 번에 조회한다(품목 수와 무관하게 1번, #84). lock=True 면 품목 번호 순으로 잠근 뒤 최신 값으로 검사한다(추천 초안).
    """
    ids = [i.product_id for i in items]  # 요청의 품목 번호들
    if len(set(ids)) != len(ids):  # 같은 품목이 두 번 들어 있으면
        raise AppError(409, "DUPLICATE_ITEM", "같은 품목을 두 번 넣을 수 없습니다. 수량을 한 줄로 합쳐 주세요.",
                       [{"field": "items", "reason": "duplicate"}])
    stmt = scoped(company_id, Product).where(Product.id.in_(ids)).order_by(Product.id)  # 우리 회사 품목만, 번호 순 (잠금 순서)
    products = {p.id: p for p in db.scalars(stmt.with_for_update() if lock else stmt)}  # 품목 id → 품목 (잠금이면 FOR UPDATE)
    for product_id in ids:  # 요청 순서대로 검사 (첫 번째로 걸린 줄의 오류를 낸다)
        product = products.get(product_id)
        if product is None:  # 없는 id 와 다른 회사 id 는 같은 404 (check_ref 와 같은 모양)
            raise AppError(404, "NOT_FOUND", NOT_FOUND_MESSAGE, [{"field": "items", "reason": "not_found"}])
        if not product.is_active and product_id not in keep:  # 새로 넣는 줄이 비활성이면
            raise inactive("items", f"비활성 품목({product.sku})은 발주에 넣을 수 없습니다.")
    return products


def stock_quantity(box_quantity: int, units_per_box: int | None) -> int:
    if units_per_box is None:
        raise AppError(422, "VALIDATION_ERROR", "박스 입수가 설정된 품목 또는 발주 줄만 박스 수를 보낼 수 있습니다.")
    quantity = box_quantity * units_per_box  # 예: 3박스 × 10개 = 30개
    if quantity > MAX_QUANTITY:
        raise AppError(422, "VALIDATION_ERROR", "박스 수를 환산한 재고 단위 수량은 100만 이하여야 합니다.")
    return quantity


def order_item_values(
    product: Product, quantity: int | None, unit_price: int | None, box_quantity: int | None,
    existing: PurchaseOrderItem | None = None,
) -> dict:
    """수동·추천 발주에 같은 환산을 적용하고 기존 박스 줄은 당시 조건으로 수정한다.

    최소 주문량은 스냅샷만 남기고 막지 않는다(공급업체와 협의한 예외가 있을 수 있어 화면이 확인만 받는다, #194).
    """
    moq = existing.min_order_units if existing is not None else product.min_order_units  # 기존 줄은 당시 값 유지
    if existing is not None and existing.units_per_box is not None:
        units_per_box, box_unit_price = existing.units_per_box, existing.box_unit_price  # 당시 값 유지
        order_unit = existing.order_unit  # 당시 발주단위 이름도 유지 (#185)
        if box_quantity is None:  # 기존 화면의 재고 단위 요청도 기존 박스 줄을 보존한다
            if quantity % units_per_box or unit_price != existing.unit_price:
                raise AppError(422, "VALIDATION_ERROR", "박스 발주 줄은 box_quantity로 박스 수를 변경하세요.")
            box_quantity = quantity // units_per_box
        unit_price = existing.unit_price
    elif box_quantity is not None:
        units_per_box, box_unit_price = product.units_per_box, product.box_unit_cost  # 새 박스 줄의 조건
        order_unit = product.order_unit  # 지금 마스터의 발주단위 이름을 스냅샷으로 남긴다 (#185)
        unit_price = product.unit_cost  # 기존 단가 응답 칸의 의미 유지
    else:
        return {"quantity": quantity, "unit_price": unit_price, "min_order_units": moq}
    return {
        "quantity": stock_quantity(box_quantity, units_per_box),
        "unit_price": unit_price,
        "units_per_box": units_per_box,
        "box_unit_price": box_unit_price,
        "order_unit": order_unit,
        "min_order_units": moq,
    }


CENT = Decimal("0.01")  # 외화 단가·환율은 소수 둘째 자리로 맞춰 저장한다("0.5"·"0.50"이 다른 값으로 이력에 남지 않게)
FOREIGN_SUPPLIER = "FOREIGN_CURRENCY_SUPPLIER"  # 추천·슬랙 초안이 외화 공급업체를 만났을 때의 오류 코드 (#267)
# 줄 칸 전체: 수정할 때 이 칸들을 모두 다시 쓴다(통화가 바뀌면 원화 칸과 외화 칸이 서로 바뀌므로 빠진 칸은 비운다)
LINE_FIELDS = ("quantity", "unit_price", "units_per_box", "box_unit_price", "order_unit",
               "fx_unit_price", "fx_box_unit_price", "min_order_units")


def money_invalid(field: str, message: str) -> AppError:
    return AppError(422, "VALIDATION_ERROR", message, [{"field": field, "reason": "invalid"}])  # 금액 규칙 위반은 422


def fx_disabled() -> AppError:
    return AppError(422, "FX_DISABLED", "해외 거래 기능은 아직 사용할 수 없습니다. 통화는 원화(KRW)만 선택할 수 있습니다.")  # 공급업체 API 도 같은 오류를 쓴다


def guard_fx_input(currency: str | None, rate: Decimal | None, items: Sequence[ItemIn] | None) -> None:
    """FX_ENABLED 가 꺼져 있으면 새로 들어오는 외화 값(KRW 아닌 통화·환율·fx 단가)을 422 FX_DISABLED 로 거절한다. 읽기·승인은 막지 않는다."""
    if settings.fx_enabled:
        return
    if (currency not in (None, "KRW")) or rate is not None or any(i.fx_price is not None for i in items or ()):
        raise fx_disabled()


def checked_rate(currency: str, rate: Decimal | None) -> Decimal | None:
    """환율 검사: 원화에 환율을 주면 422, 외화는 비워도 된다(승인 때 필수). 저장은 소수 둘째 자리로."""
    if rate is None:
        return None
    if currency == "KRW":
        raise money_invalid("exchange_rate", "원화(KRW) 발주서에는 환율을 적지 않습니다.")
    try:
        return po_money.parse_rate(rate, currency).quantize(CENT)
    except po_money.MoneyError as exc:
        raise money_invalid("exchange_rate", str(exc)) from None


def fx_item_values(product: Product, currency: str, quantity: int | None, box_quantity: int | None,
                   fx_price: Decimal | None, existing: PurchaseOrderItem | None = None) -> dict:
    """외화 발주 줄 (#267): 단가는 화면이 보낸 외화 값(품목 마스터의 원화 단가는 쓰지 않는다). 박스 입수·발주단위는 원화 줄과 같은 스냅샷."""
    if fx_price is None:
        raise money_invalid("items", "외화 발주서의 품목 줄에는 외화 단가(fx_price)를 보내세요.")
    try:
        price = po_money.check_fx_price(fx_price, currency).quantize(CENT)  # USD 0.035·JPY 0.5 는 422
    except po_money.MoneyError as exc:
        raise money_invalid("items", str(exc)) from None
    moq = existing.min_order_units if existing is not None else product.min_order_units  # 기존 줄은 당시 값 유지
    if existing is not None and existing.units_per_box is not None:  # 기존 박스 줄은 당시 입수·이름 유지
        units, order_unit = existing.units_per_box, existing.order_unit
        if box_quantity is None:
            if quantity % units:
                raise AppError(422, "VALIDATION_ERROR", "박스 발주 줄은 box_quantity로 박스 수를 변경하세요.")
            box_quantity = quantity // units
    elif box_quantity is not None:
        units, order_unit = product.units_per_box, product.order_unit  # 새 박스 줄의 조건
    else:
        return {"quantity": quantity, "fx_unit_price": price, "min_order_units": moq}
    return {"quantity": stock_quantity(box_quantity, units), "units_per_box": units, "order_unit": order_unit,
            "fx_box_unit_price": price, "min_order_units": moq}


def item_values(product: Product, currency: str, item: ItemIn, existing: PurchaseOrderItem | None = None) -> dict:
    """요청 줄 → 저장할 칸. 원화 발주는 unit_price(원), 외화 발주는 fx_price 만 받는다. 빠진 칸은 None 으로 채워 LINE_FIELDS 전체를 돌려준다."""
    if currency == "KRW":
        if item.fx_price is not None:
            raise money_invalid("items", "원화(KRW) 발주서의 품목 줄에는 fx_price를 보내지 않습니다. unit_price(원)를 보내세요.")
        values = order_item_values(product, item.quantity, item.unit_price, item.box_quantity, existing)
    else:
        if item.unit_price is not None:
            raise money_invalid("items", "외화 발주서의 품목 줄에는 unit_price(원) 대신 fx_price(외화 단가)를 보내세요.")
        values = fx_item_values(product, currency, item.quantity, item.box_quantity, item.fx_price, existing)
    return {field: values.get(field) for field in LINE_FIELDS}


def fx_line_total(i: PurchaseOrderItem) -> Decimal | None:
    """외화 줄 금액 (정확한 값): 박스 줄은 박스 수 × 외화 박스 단가, 아니면 수량 × 외화 단가. 원화 줄은 None."""
    if i.fx_box_unit_price is not None:
        return po_money.fx_line_amount(i.quantity // i.units_per_box, i.fx_box_unit_price)
    if i.fx_unit_price is not None:
        return po_money.fx_line_amount(i.quantity, i.fx_unit_price)
    return None


def goods_krw_of(currency: str, rate: Decimal | None, items: Sequence[PurchaseOrderItem]) -> int | None:
    """품목 원화 합계 (#282 규칙: 총액에서 한 번 버림). 외화인데 환율이 없으면 None. 승인 때 이 값을 krw_goods_total 로 고정한다."""
    if currency == "KRW":
        return po_money.goods_krw_total([line_total(i) for i in items], "KRW")
    if rate is None:
        return None
    return po_money.goods_krw_total([fx_line_total(i) for i in items], currency, rate)


def price_of(i: PurchaseOrderItem):
    """줄에 저장된 가격 하나 (원화 단가·박스 단가·외화 단가·외화 박스 단가 중). 박스 줄이면 박스 하나 값."""
    if i.units_per_box is not None:
        return i.box_unit_price if i.box_unit_price is not None else i.fx_box_unit_price
    return i.unit_price if i.unit_price is not None else i.fx_unit_price


def cost_of(o: PurchaseOrder, items: Sequence[PurchaseOrderItem], received: dict[int, int]) -> CostOut:
    """원가 합산 (#267, 저장하지 않는다). 승인 뒤에는 고정된 스냅샷을 쓴다. 입고 기준은 발주함·입고 완료에서 누적 입고 수량으로(마감 수량 제외).

    예) 품목 1,380,000 + 운송비 120,000 + 부대비용 30,000 = 원가 1,530,000 (부가세 미포함)
    """
    goods = o.krw_goods_total if o.krw_goods_total is not None else goods_krw_of(o.currency, o.exchange_rate, items)
    extras = [c["amount"] for c in o.extra_costs]
    missing = [] if goods is not None else ["exchange_rate"]  # 외화인데 환율이 없다
    total, received_goods, received_total = None, None, None
    if goods is not None:
        total, more = po_money.cost_total(goods, o.freight_amount, extras)
        missing += more  # 운송비 미입력이면 "freight"
    elif o.freight_amount is None:
        missing.append("freight")
    if o.status in ("ORDERED", "RECEIVED") and goods is not None:  # 승인 뒤라 외화도 환율이 있다
        rate = None if o.currency == "KRW" else o.exchange_rate
        received_goods = po_money.received_goods_krw([  # (입고 재고 단위 수, 가격, 그 가격이 몇 재고 단위당인지)
            (received.get(i.id, 0), price_of(i), i.units_per_box or 1) for i in items], o.currency, rate)
        received_total = po_money.cost_total(received_goods, o.freight_amount, extras)[0]  # 운송비·부대비용은 전액
    fx_total = None
    if o.currency != "KRW":  # 표시용 합계. 상한 안에서는 28자리로 정확하다(원화 환산은 goods_krw_total 이 한다)
        fx_total = sum((fx_line_total(i) for i in items), Decimal(0))
    return CostOut(goods_fx_total=fx_total, goods_krw=goods, freight=o.freight_amount, extras_total=sum(extras),
                   total=total, missing=missing, received_goods_krw=received_goods, received_total=received_total)


def next_po_number(company_id: int, db: Session) -> str:
    """발주번호 = PO-서울 오늘 날짜-그날 회사의 발주 순번 (예: PO-20261104-003). 호출한 쪽이 회사 행을 잠근 상태여야 순번이 안 겹친다."""
    prefix = f"PO-{seoul_today():%Y%m%d}-"  # 예) PO-20261104-
    count = db.scalar(select(func.count()).select_from(PurchaseOrder).where(
        PurchaseOrder.company_id == company_id, PurchaseOrder.po_number.startswith(prefix)))  # 오늘 이미 만든 수
    return f"{prefix}{count + 1:03d}"  # 예) 2장 있으면 003


def create_order(company_id: int, db: Session, user_id: int, data: PurchaseOrderCreate) -> PurchaseOrder:
    """POST /purchase-orders: DRAFT 한 장 만들기. 공급업체당 DRAFT 는 하나(409 DUPLICATE_DRAFT)."""
    guard_fx_input(data.currency, data.exchange_rate, data.items)  # 외화 입력은 스위치가 켜질 때만
    supplier = check_ref(company_id, db, Supplier, data.supplier_id, "supplier_id")  # 다른 회사·없는 id 는 404
    if not supplier.is_active:  # 비활성 업체는 새 발주에 못 쓴다
        raise inactive("supplier_id", "비활성 공급업체에는 새 발주서를 만들 수 없습니다.")
    products = check_items(company_id, db, data.items, keep=set())  # 같은 회사의 품목으로 환산한다
    sent = data.model_fields_set  # 보낸 칸 (안 보낸 원가 조건은 공급업체 기본값을 복사한다, #267)
    currency = data.currency or supplier.default_currency
    rate = checked_rate(currency, data.exchange_rate)
    lines = {i.product_id: item_values(products[i.product_id], currency, i) for i in data.items}
    db.execute(select(Company.id).where(Company.id == company_id).with_for_update())  # 회사 행 잠금: 같은 회사의 동시 작성이 한 줄로 서서 발주번호·DRAFT 검사가 안 겹친다
    draft = db.scalar(scoped(company_id, PurchaseOrder).where(
        PurchaseOrder.supplier_id == supplier.id, PurchaseOrder.status == "DRAFT"))  # 이 업체의 기존 DRAFT
    if draft is not None:
        raise AppError(
            409, "DUPLICATE_DRAFT",
            f"이 공급업체에 작성 중인 발주서({draft.po_number})가 이미 있습니다. 그 발주서에 품목을 추가하세요.",
            {"purchase_order_id": draft.id, "po_number": draft.po_number},  # 화면이 기존 초안으로 안내할 수 있게
        )
    order = PurchaseOrder(
        company_id=company_id, supplier_id=supplier.id, po_number=next_po_number(company_id, db),
        due_date=data.due_date, memo=data.memo, created_by=user_id,  # 상태는 DB 기본값 DRAFT
        delivery_address=data.delivery_address or None,  # 빈 글자는 비움
        payment_terms=data.payment_terms or supplier.payment_terms,  # 안 보내면 공급업체 기본값을 복사 (#157)
        currency=currency, rate_unit=po_money.CURRENCIES[currency][0], exchange_rate=rate,  # 원가 칸 (#267)
        freight_terms=data.freight_terms if "freight_terms" in sent else supplier.default_freight_terms,
        special_terms=(data.special_terms if "special_terms" in sent else supplier.default_special_terms) or None,
        freight_amount=data.freight_amount, extra_costs=[c.model_dump() for c in data.extra_costs or []],
    )
    db.add(order)
    db.flush()  # 발주서 id 받기 (확정은 아직)
    db.add_all(PurchaseOrderItem(company_id=company_id, purchase_order_id=order.id, product_id=pid, **values)
               for pid, values in lines.items())
    db.flush()
    return order


def reorder_plan(company_id: int, db: Session, source: PurchaseOrder) -> tuple[list[ItemIn], list[dict], list[dict], PurchaseOrder | None]:
    """원본 줄을 지금 마스터 기준으로 다시 읽는다 (#188). 반환: (새 줄, 복사될 줄 요약, 제외된 줄 요약, 이 업체의 기존 DRAFT).

    복사하는 것은 품목과 수량뿐이다. 단가·환산계수·최소 주문량은 create_order 가 지금 품목에서 새로 스냅샷한다.
    예) 원본 박스 줄 3박스(10개입) → 품목이 지금 20개입이면 3박스 = 60개, 단가도 지금 박스 단가.
    """
    lines = list(db.scalars(scoped(company_id, PurchaseOrderItem).where(
        PurchaseOrderItem.purchase_order_id == source.id).order_by(PurchaseOrderItem.id)))
    products = {p.id: p for p in db.scalars(scoped(company_id, Product).where(
        Product.id.in_([i.product_id for i in lines])))}
    items, kept, excluded = [], [], []
    for line in lines:
        product = products[line.product_id]
        brief = {"product_id": product.id, "sku": product.sku, "name": product.name, "unit": product.unit, "quantity": line.quantity}
        if not product.is_active:  # 비활성 품목은 새 발주에 못 쓴다 (원칙 8)
            excluded.append(brief)
            continue
        if line.units_per_box is not None and product.units_per_box is not None:  # 박스 줄: 같은 박스 수, 지금 입수·박스 단가
            items.append(ItemIn(product_id=product.id, box_quantity=line.quantity // line.units_per_box))
        else:  # 재고 단위 줄 (품목의 박스 설정이 없어졌어도 같은 낱개 수량), 지금 단가
            items.append(ItemIn(product_id=product.id, quantity=line.quantity, unit_price=product.unit_cost))
        kept.append(brief)
    draft = db.scalar(scoped(company_id, PurchaseOrder).where(
        PurchaseOrder.supplier_id == source.supplier_id, PurchaseOrder.status == "DRAFT"))
    return items, kept, excluded, draft


def reorder_preview(company_id: int, db: Session, order_id: int) -> dict:
    """GET /purchase-orders/{id}/reorder: 복사하면 어떻게 되는지 미리 본다 (읽기만, 확인 창용)."""
    source = get_order(company_id, db, order_id)  # 다른 회사 404
    _, kept, excluded, draft = reorder_plan(company_id, db, source)
    supplier = db.get(Supplier, source.supplier_id)
    return {"supplier_active": supplier.is_active, "items": kept, "excluded": excluded,
            "existing_draft": {"id": draft.id, "po_number": draft.po_number} if draft else None}


def reorder(company_id: int, db: Session, user_id: int, order_id: int) -> tuple[PurchaseOrder, list[dict]]:
    """POST /purchase-orders/{id}/reorder: 원본 상태와 상관없이 새 DRAFT 를 만든다 (#188). 원본은 바뀌지 않는다.

    복사: 공급업체·품목·수량, 공급업체 문서에 나가는 조건(지불조건·운송 조건·특약·납품장소).
    복사하지 않음: 납기·메모, 환율·외화 값(항상 KRW), 운송비·부대비용 금액(내부 전용), 추천 근거, 승인·입고·메일 기록.
    """
    source = get_order(company_id, db, order_id)
    items, _, excluded, _ = reorder_plan(company_id, db, source)
    if not items:
        raise AppError(409, "NO_COPYABLE_ITEMS", "복사할 수 있는 활성 품목이 없습니다.", {"excluded": excluded})
    terms = {k: v for k, v in {"delivery_address": source.delivery_address, "payment_terms": source.payment_terms,
                               "freight_terms": source.freight_terms, "special_terms": source.special_terms}.items() if v}  # 비어 있으면 공급업체 기본값에 맡긴다
    order = create_order(company_id, db, user_id, PurchaseOrderCreate(
        supplier_id=source.supplier_id, currency="KRW", items=items, **terms))  # 비활성 업체 409, 기존 DRAFT 409 DUPLICATE_DRAFT
    order.source_po_id = source.id
    log_change(db, company_id, order.id, user_id, [("source_po_id", None, source.po_number)])  # 어디서 복사했는지 이력에도
    db.flush()
    return order, excluded


def update_order(company_id: int, db: Session, user_id: int, order_id: int, data: PurchaseOrderUpdate) -> PurchaseOrder:
    """PATCH /purchase-orders/{id}: DRAFT 일 때만(409 INVALID_STATUS). items 를 보내면 최종 목록으로 맞춘다.

    바뀐 칸은 변경 이력(po_change_log)에 같은 트랜잭션으로 남긴다(#181). 변경 전 값은 값을 바꾸기 전에 읽어 둔다.
    """
    guard_fx_input(data.currency, data.exchange_rate, data.items)  # 외화 칸을 그대로 다시 보내도 거절 (잠금 전에)
    order = get_owned(company_id, db, PurchaseOrder, order_id, lock=True)  # 발주서 잠금(잠금 순서: 발주서 → 품목). 다른 회사 404
    if order.status not in ACTION_STATES["edit"]:  # DRAFT 만. 승인 이후에는 수정 불가 (R5)
        raise AppError(409, "INVALID_STATUS", f"작성 중인 발주서만 수정할 수 있습니다. 지금은 {STATUS_NAMES[order.status]}입니다.",
                       {"status": order.status})
    changes: list[Change] = []  # 이력에 남길 (항목, 전, 후)
    fields = data.model_dump(exclude_unset=True, exclude={"items"})  # 납기·메모·납품장소·지불조건·원가 칸 중 보낸 칸
    currency = fields.get("currency", order.currency)
    currency_changed = currency != order.currency
    if currency_changed:
        if data.items is None:  # 원화 단가와 외화 단가는 서로 바꿔 쓸 수 없다 (자동 환산 없음, 결정 12)
            raise money_invalid("items", "통화를 바꾸면 품목 줄(items)을 새 통화의 단가로 함께 보내 주세요.")
        fields.setdefault("exchange_rate", None)  # 다른 통화의 환율은 버린다 (보낸 값이 있으면 그 값)
        fields["rate_unit"] = po_money.CURRENCIES[currency][0]
    if "exchange_rate" in fields:
        fields["exchange_rate"] = checked_rate(currency, fields["exchange_rate"])
    if data.items is not None:  # 품목 줄을 보냈으면
        existing = {i.product_id: i for i in db.scalars(scoped(company_id, PurchaseOrderItem).where(
            PurchaseOrderItem.purchase_order_id == order.id))}  # 지금 줄들 (품목 id → 줄)
        products = check_items(company_id, db, data.items, keep=set(existing))  # 새로 넣는 줄만 활성 필요
        lines = {i.product_id: item_values(  # 통화가 바뀌면 기존 줄의 당시 박스 조건 대신 지금 품목 설정으로 다시 만든다
            products[i.product_id], currency, i, None if currency_changed else existing.get(i.product_id),
        ) for i in data.items}
        gone = [pid for pid in existing if pid not in lines]  # 목록에서 빠진 줄의 품목 id
        skus = {pid: p.sku for pid, p in products.items()}  # 품목 id → SKU (이력에서 줄을 SKU 로 가리킨다)
        skus.update(db.execute(select(Product.id, Product.sku).where(Product.id.in_(gone))).all() if gone else {})  # 빠진 줄 품목의 SKU 는 한 번에
        for pid in gone:  # 삭제 직전 값을 한 줄 문장으로 남긴다 (삭제 뒤에는 읽을 수 없다)
            item = existing[pid]
            changes.append((f"items[{skus[pid]}]", describe_line({field: getattr(item, field) for field in LINE_FIELDS}), None))
        if gone:
            db.execute(delete(PurchaseOrderItem).where(PurchaseOrderItem.id.in_([existing[pid].id for pid in gone])))  # 삭제 (DRAFT 줄은 입고 이력이 없다)
        for pid, values in lines.items():
            if pid in existing:  # 있던 줄의 추천 근거는 유지한다
                for field, value in values.items():
                    old = getattr(existing[pid], field)  # setattr 전에 변경 전 값을 읽는다
                    changes.append((f"items[{skus[pid]}].{field}", text_of(old), text_of(value)))
                    setattr(existing[pid], field, value)
            else:  # 새 줄
                db.add(PurchaseOrderItem(company_id=company_id, purchase_order_id=order.id, product_id=pid, **values))
                changes.append((f"items[{skus[pid]}]", None, describe_line(values)))
    for field, value in fields.items():  # 보낸 칸 (줄 검사를 모두 통과한 뒤에 바꾼다)
        if field in ("delivery_address", "payment_terms", "special_terms"):
            value = value or None  # 빈 글자는 비움
        if field == "extra_costs":
            value = value or []  # null 은 빈 목록
            changes.append((field, describe_extras(order.extra_costs), describe_extras(value)))
        elif field != "rate_unit":  # 기준 단위는 통화에서 정해지는 값이라 이력은 currency 한 줄로 충분하다
            changes.append((field, text_of(getattr(order, field)), text_of(value)))  # 바꾸기 전 값
        setattr(order, field, value)
    log_change(db, company_id, order.id, user_id, changes)  # 같은 트랜잭션, 한 번의 INSERT. 같은 값인 칸은 행이 안 생긴다
    db.flush()
    return order


def set_status(db: Session, company_id: int, order: PurchaseOrder, user_id: int, action: str,
               reason: str | None = None) -> None:
    """발주서 상태를 바꾸는 유일한 함수 (#260): TRANSITIONS 표 확인 → 변경 이력(log_change) → status 대입.

    잠금을 잡지 않는다: 호출한 쪽이 이미 발주서 행을 FOR UPDATE 로 잠갔다는 전제다(잠금 순서: 회사 → 발주서 → 품목).
    사전 조건(입고 기록·사유·비활성 등)은 호출한 쪽이 먼저 검사한다. 표에 없는 이동이면 409 INVALID_STATUS (안전망).
    """
    sources, target = TRANSITIONS[action]  # 이 동작이 출발할 수 있는 상태, 도착 상태
    if order.status not in sources:
        raise AppError(409, "INVALID_STATUS", f"{STATUS_NAMES[order.status]} 상태의 발주서는 이 작업을 할 수 없습니다.", {"status": order.status})
    log_change(db, company_id, order.id, user_id, [("status", order.status, target)], reason)  # 바꾸기 전 상태 → 새 상태 (#181)
    order.status = target  # 한 단계만 바꾼다


def change_status(company_id: int, db: Session, user_id: int, order_id: int, action: str,
                  reason: str | None = None) -> PurchaseOrder:
    """POST /purchase-orders/{id}/approve·order·cancel. 발주서 행을 잠근 뒤 현재 상태를 읽고 한 단계만 바꾼다.

    잠금 덕분에 같은 발주서에 승인·취소가 동시에 와도 두 번째 요청은 첫 요청의 결과(바뀐 상태)를 보고 409 가 된다.
    입고(#35)도 발주서를 먼저 잠그므로 취소와 입고가 겹치지 않는다(잠금 순서: 회사 → 발주서 → 품목).
    상태 변경은 변경 이력에 status 한 행으로 남긴다(#181). reason 은 취소 사유: 발주함(ORDERED) 취소는 필수, 그 전 취소는 선택.
    승인의 reason 은 경로 표시다: 슬랙 [승인] 버튼은 "슬랙에서 승인"을 넘기고, 웹 승인 API 는 넘기지 않는다(#314, slack_approve).
    """
    reason = (reason or "").strip() or None  # 공백뿐인 사유는 없는 것으로
    order = get_owned(company_id, db, PurchaseOrder, order_id, lock=True)  # 발주서 잠금. 다른 회사·없는 id 는 404
    sources, _ = TRANSITIONS[action]  # 이 동작이 출발할 수 있는 상태 (사전 조건보다 먼저 본다)
    if order.status not in sources:  # 예) DRAFT 에서 바로 order, RECEIVED·CANCELLED 에서 cancel
        raise AppError(409, "INVALID_STATUS", f"{STATUS_NAMES[order.status]} 상태의 발주서는 이 작업을 할 수 없습니다.", {"status": order.status})
    if action == "approve":
        check_active_for_approval(company_id, db, order)  # 비활성 업체·품목이 들어 있으면 409
        items = list(db.scalars(scoped(company_id, PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id == order.id)))
        goods = goods_krw_of(order.currency, order.exchange_rate, items)  # 승인 때 원화 금액을 고정한다 (#267, #282)
        if goods is None:
            raise money_invalid("exchange_rate", "외화 발주서는 환율을 입력해야 승인할 수 있습니다. 작성 화면에서 환율을 적어 주세요.")
        order.krw_goods_total = goods
        if order.currency != "KRW":  # 외화는 고정된 원화 금액을 이력에 남긴다 (원화는 줄 금액 합계와 같아 남기지 않는다)
            log_change(db, company_id, order.id, user_id, [("krw_goods_total", None, str(goods))])
        order.approved_by, order.approved_at = user_id, func.now()  # 승인자·승인 시각 (상태 이력 표 대신 칸에 남긴다)
        order.approved_company_name = db.get_one(Company, company_id).name  # 도장에 쓸 승인 시점 회사명 (#263)
    elif action == "order":
        order.ordered_at = func.now()  # 발주함 표시 시각
    else:
        if orders_with_receipts(company_id, db, [order.id]):  # 전량 정정한 입고도 취소를 막는다.
            raise AppError(409, "CANNOT_CANCEL_RECEIVED", "입고 기록이 있는 발주서는 취소할 수 없습니다.")
        if order.status == "ORDERED" and not reason:  # 공급업체에 이미 발주한 뒤의 취소는 사유를 남긴다
            raise AppError(422, "VALIDATION_ERROR", "발주함 상태의 발주서를 취소하려면 사유를 입력해 주세요.",
                           [{"field": "reason", "reason": "required"}])
        order.cancelled_at = func.now()  # 취소 시각
    set_status(db, company_id, order, user_id, action, reason if action in ("cancel", "approve") else None)  # 이력 → 상태 대입 (승인 reason 은 슬랙 승인 표시뿐, 웹 승인은 비움)
    db.flush()  # DB 에 보낸다 (확정은 API 가 요청 끝에)
    db.refresh(order)  # func.now() 로 넣은 시각을 실제 값으로 다시 읽는다
    return order


def check_active_for_approval(company_id: int, db: Session, order: PurchaseOrder) -> None:
    """승인 전 검사: 공급업체나 줄의 품목 중 비활성이 있으면 409 INACTIVE_REFERENCE (DRAFT 동안 비활성이 된 경우)."""
    if not db.get(Supplier, order.supplier_id).is_active:  # 발주서와 같은 회사 업체 (작성 때 검사)
        raise inactive("supplier_id", "비활성 공급업체의 발주서는 승인할 수 없습니다. 공급업체를 다시 활성으로 바꾸거나 발주서를 취소하세요.")
    skus = list(db.scalars(select(Product.sku).join(PurchaseOrderItem, PurchaseOrderItem.product_id == Product.id).where(
        PurchaseOrderItem.purchase_order_id == order.id, Product.is_active.is_(False)).order_by(Product.sku)))  # 비활성 품목 SKU 들
    if skus:
        raise inactive("items", f"비활성 품목({', '.join(skus)})이 들어 있어 승인할 수 없습니다. 그 줄을 빼고 다시 승인하세요.")


def get_order(company_id: int, db: Session, order_id: int) -> PurchaseOrder:
    return get_owned(company_id, db, PurchaseOrder, order_id)  # 다른 회사·없는 id 는 404


def receipt_due_condition(receipt_due: ReceiptDue, today: date):
    """대시보드와 목록에 같은 납기 경계를 적용한다."""
    due = func.coalesce(PurchaseOrder.supplier_due_date, PurchaseOrder.due_date)  # 회신 납기가 있으면 회신, 없으면 약속 납기
    match receipt_due:
        case "OVERDUE":
            return due < today
        case "TODAY":
            return due == today
        case "NEXT_7_DAYS":
            return due.between(today + timedelta(days=1), today + timedelta(days=7))
        case "UNSCHEDULED":
            return due.is_(None)


def overdue_order_ids(company_id: int, db: Session, order_ids: list[int]) -> set[int]:
    """납기가 지난 발주함(ORDERED) 발주서 id 들 (#269 독촉). 대시보드·목록과 같은 조건(receipt_due_condition) 한 곳을 쓴다."""
    if not order_ids:
        return set()
    return set(db.scalars(select(PurchaseOrder.id).where(
        PurchaseOrder.company_id == company_id, PurchaseOrder.id.in_(order_ids),
        PurchaseOrder.status == "ORDERED", receipt_due_condition("OVERDUE", seoul_today()))))


def orders_with_receipts(company_id: int, db: Session, order_ids: list[int]) -> set[int]:
    """입고 기록이 있는 발주서 ID를 한 번에 조회한다."""
    if not order_ids:
        return set()
    return set(db.scalars(select(PurchaseOrderItem.purchase_order_id).distinct().join(
        InventoryMovement, InventoryMovement.purchase_order_item_id == PurchaseOrderItem.id
    ).where(
        PurchaseOrderItem.company_id == company_id, InventoryMovement.company_id == company_id,
        PurchaseOrderItem.purchase_order_id.in_(order_ids), InventoryMovement.movement_type == "RECEIPT",
    )))


def missing_tax_invoice_condition(company_id: int):
    """세금계산서 미수취 (#268): 입고 기록(RECEIPT)이 있고, 취소하지 않은 세금계산서가 0장인 발주서."""
    has_receipt = select(PurchaseOrderItem.id).join(
        InventoryMovement, InventoryMovement.purchase_order_item_id == PurchaseOrderItem.id).where(
        PurchaseOrderItem.company_id == company_id, InventoryMovement.company_id == company_id,
        PurchaseOrderItem.purchase_order_id == PurchaseOrder.id, InventoryMovement.movement_type == "RECEIPT",
    ).exists()  # orders_with_receipts 와 같은 기준 (전량 정정한 입고도 기록이 있으면 포함)
    has_invoice = select(PurchaseTaxInvoice.id).where(
        PurchaseTaxInvoice.company_id == company_id, PurchaseTaxInvoice.purchase_order_id == PurchaseOrder.id,
        PurchaseTaxInvoice.cancelled_at.is_(None),
    ).exists()
    return has_receipt & ~has_invoice


def filtered_orders(
    company_id: int, supplier_id: int | None, status: str | None, q: str | None, receipt_due: ReceiptDue | None,
    tax_invoice: TaxInvoiceFilter | None = None,
):
    """목록과 상태별 건수가 함께 쓰는 조건 함수 (#359). 같은 함수라서 칩 숫자와 목록 총 개수가 어긋나지 않는다."""
    stmt = scoped(company_id, PurchaseOrder)  # 회사 조건이 붙은 시작점
    if supplier_id is not None:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)  # 이 업체 발주만 (남의 업체 id 면 빈 목록)
    if status is not None:
        stmt = stmt.where(PurchaseOrder.status == status)  # 이 상태의 발주만
    if receipt_due is not None:
        stmt = stmt.where(PurchaseOrder.status == "ORDERED", receipt_due_condition(receipt_due, seoul_today()))
    if q and (term := q.strip()):
        stmt = stmt.where(PurchaseOrder.po_number.icontains(term, autoescape=True))  # 쪽을 나누기 전에 검색한다.
    if tax_invoice == "missing":
        stmt = stmt.where(missing_tax_invoice_condition(company_id))  # 세금계산서 미수취 (#268)
    return stmt


def list_orders(
    company_id: int, db: Session, page: PageParams, supplier_id: int | None,
    status: str | None = None, q: str | None = None, receipt_due: ReceiptDue | None = None,
    tax_invoice: TaxInvoiceFilter | None = None,
) -> tuple[list[PurchaseOrder], dict]:
    """GET /purchase-orders: 모든 조건을 적용한 뒤 최신순으로 쪽을 나눈다."""
    stmt = filtered_orders(company_id, supplier_id, status, q, receipt_due, tax_invoice)
    return paginate(db, stmt.order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc()), page)


def status_counts(
    company_id: int, db: Session, supplier_id: int | None, q: str | None, receipt_due: ReceiptDue | None,
    tax_invoice: TaxInvoiceFilter | None = None,
) -> dict[str, int]:
    """GET /purchase-orders/status-counts: 상태 조건만 뺀 같은 필터로 상태별 건수. 건수가 0인 상태도 0으로 채운다.

    예) 작성 중 2건·발주함 1건 → {"DRAFT": 2, "APPROVED": 0, "ORDERED": 1, "RECEIVED": 0, "CANCELLED": 0}
    """
    sub = filtered_orders(company_id, supplier_id, None, q, receipt_due, tax_invoice).subquery()  # 상태 조건 없음
    found = dict(db.execute(select(sub.c.status, func.count()).group_by(sub.c.status)).all())
    return {code: int(found.get(code, 0)) for code in STATUS_NAMES}  # 상태 5개를 항상 모두 내려 준다


def received_quantities(company_id: int, db: Session, item_ids: list[int]) -> dict[int, int]:
    """발주 줄별 누적 입고량 = 연결된 RECEIPT 합계 − 연결된 CORRECTION 합계 (erd.md 조회 3). 한 번의 GROUP BY. 없으면 키 없음."""
    if not item_ids:
        return {}
    signed = case((InventoryMovement.movement_type == "RECEIPT", InventoryMovement.quantity), else_=-InventoryMovement.quantity)  # 입고 +, 정정 −
    return {k: int(v) for k, v in db.execute(
        select(InventoryMovement.purchase_order_item_id, func.sum(signed)).where(
            InventoryMovement.company_id == company_id,
            InventoryMovement.purchase_order_item_id.in_(item_ids),  # 발주에 연결된 이력만 (입고와 그 정정)
        ).group_by(InventoryMovement.purchase_order_item_id)
    ).all()}  # 줄 id → 누적 입고량


def receive_order(company_id: int, db: Session, user_id: int, order_id: int, data: ReceiptCreate) -> PurchaseOrder:
    """POST /purchase-orders/{id}/receipts: 여러 줄을 한 번에 입고하고, 모든 줄이 차면 RECEIVED 로 바꾼다.

    ① 발주서 잠금 → ② 모든 줄을 먼저 검사(초과면 아무것도 쓰지 않고 409) → ③ 품목 번호 순으로 register_movement(품목 잠금)
    → ④ 누적 입고량으로 상태 결정. commit 은 API 가 요청 끝에 한 번만 해서, 여러 줄이 모두 저장되거나 모두 취소된다.
    """
    order = get_owned(company_id, db, PurchaseOrder, order_id, lock=True)  # ① 발주서 잠금(잠금 순서: 회사 → 발주서 → 품목). 다른 회사 404
    if order.status not in ACTION_STATES["receive"]:  # ORDERED 만. DRAFT·APPROVED 는 아직 주문 전, RECEIVED·CANCELLED 는 끝
        raise AppError(409, "INVALID_STATUS", f"발주함 상태의 발주서만 입고할 수 있습니다. 지금은 {STATUS_NAMES[order.status]}입니다.",
                       {"status": order.status})
    today = seoul_today()  # 서울 기준 오늘
    movement_date = data.movement_date or today  # 비우면 오늘 (#29 와 같은 규칙)
    check_movement_date(movement_date, today, "입고일")  # 미래·5년보다 이른 날짜는 422 (직접 입출고·가져오기와 같은 규칙)
    ids = [line.purchase_order_item_id for line in data.items]  # 요청한 발주 줄 번호들
    if len(set(ids)) != len(ids):  # 같은 줄을 두 번 보내면 수량을 합칠지 애매하므로 받지 않는다
        raise AppError(422, "VALIDATION_ERROR", "같은 발주 품목을 두 번 넣을 수 없습니다. 수량을 한 줄로 합쳐 주세요.",
                       [{"field": "items", "reason": "duplicate"}])
    items = {i.id: i for i in db.scalars(scoped(company_id, PurchaseOrderItem).where(
        PurchaseOrderItem.purchase_order_id == order.id))}  # 이 발주서의 줄들 (줄 id → 줄)
    missing = [i for i in ids if i not in items]  # 이 발주서에 없는 줄 (다른 발주서·다른 회사 줄 포함)
    if missing:
        raise AppError(404, "NOT_FOUND", "이 발주서에 없는 품목 줄입니다.", [{"field": "items", "reason": "not_found", "ids": missing}])
    received = received_quantities(company_id, db, list(items))  # ② 잠근 뒤에 읽어야 먼저 끝난 입고·정정이 반영된다
    quantities = {}  # 발주 줄 id → 재고 단위로 환산한 입고량
    for line in data.items:  # 모든 줄을 쓰기 전에 검사: 하나라도 넘치면 아무것도 쓰지 않는다
        item = items[line.purchase_order_item_id]
        quantity = (stock_quantity(line.box_quantity, item.units_per_box)
                    if line.box_quantity is not None else line.quantity)  # 품목의 현재 입수 대신 발주 당시 입수
        quantities[item.id] = quantity
        done = received.get(item.id, 0)  # 지금까지 누적 입고량
        if done + quantity > item.quantity:  # 예) 100 중 70 입고, 40 요청 → 110 > 100
            remaining = item.quantity - done  # 남은 수량 (예: 30)
            raise AppError(
                409, "OVER_RECEIPT",
                f"발주 수량 {item.quantity}개 중 {done}개가 이미 입고되어 {remaining}개까지만 입고할 수 있습니다.",
                {"purchase_order_item_id": item.id, "ordered": item.quantity, "received": done,
                 "remaining": remaining, "requested": quantity},
            )
    products = {p.id: p for p in db.scalars(scoped(company_id, Product).where(
        Product.id.in_({items[i].product_id for i in ids})))}  # 경고용 품목 (잠금은 아래 register_movement 에서)
    require_confirmed(movement_warnings(
        company_id, db, [(products[items[i].product_id], quantities[i]) for i in ids], today, check_inactive=False,
    ), data.confirm_warnings)  # 큰 수량이면 확인 전 409 (비활성은 ORDERED 발주라 경고하지 않는다). 아직 아무것도 쓰지 않았다
    for line in sorted(data.items, key=lambda line: items[line.purchase_order_item_id].product_id):  # ③ 품목 번호 오름차순으로 잠근다 (교착 방지)
        item = items[line.purchase_order_item_id]
        quantity = quantities[item.id]
        register_movement(  # 품목 잠금 + 저장(flush). 비활성 품목이어도 ORDERED 발주의 입고는 허용 (check_ref 는 활성을 보지 않는다)
            company_id, db, user_id, product_id=item.product_id, movement_type="RECEIPT", direction="IN",
            quantity=quantity, movement_date=movement_date, purchase_order_item_id=item.id,
        )
        received[item.id] = received.get(item.id, 0) + quantity  # 누적 갱신
    if all(received.get(i.id, 0) >= i.quantity for i in items.values()):  # ④ 모든 줄이 다 찼으면
        set_status(db, company_id, order, user_id, "complete_receipt")  # 이력 → RECEIVED (부분이면 ORDERED 그대로)
        order.received_at = last_receipt_at(company_id, db, order.id)
    db.flush()
    return order


def last_receipt_at(company_id: int, db: Session, order_id: int) -> datetime:
    """이 발주서의 모든 입고 중 가장 늦은 입고일 (서울 자정). 입고 완료와 잔량 마감이 같은 값을 쓴다.

    예) 11/12 에 입고일 11/10 으로 등록 → 11/10. 잔량 마감을 11/20 에 해도 마지막 입고가 11/10 이면 11/10.
    """
    last = db.scalar(select(func.max(InventoryMovement.movement_date)).join(
        PurchaseOrderItem, PurchaseOrderItem.id == InventoryMovement.purchase_order_item_id).where(
        PurchaseOrderItem.purchase_order_id == order_id, InventoryMovement.company_id == company_id,
        InventoryMovement.movement_type == "RECEIPT"))
    return datetime.combine(last, time(), SEOUL)


def close_remaining(company_id: int, db: Session, user_id: int, order_id: int, reason: str | None) -> PurchaseOrder:
    """POST /purchase-orders/{id}/close-remaining (#252): 부분 입고된 ORDERED 발주를 사유를 적어 닫는다(→ RECEIVED).

    못 온 수량(줄별 발주 − 누적 입고)은 저장하지 않는다: RECEIVED 뒤에는 입고·정정이 모두 막혀 그 값이 다시 바뀌지 않으므로
    응답(build_out 의 closed_quantity)이 계산해도 늘 같다. 변경 이력에는 줄별 마감 수량을 남긴다.
    잠금은 발주서 하나뿐이다(품목 행은 건드리지 않는다). 입고·정정도 발주서를 먼저 잠그므로 그 둘과 한 줄로 서고 교착이 없다.
    예) 100개 중 95개 입고 → 마감 → RECEIVED, 이력 items[P1].closed_quantity: 없음 → 5
    """
    reason = (reason or "").strip() or None  # 공백뿐인 사유는 없는 것으로
    order = get_owned(company_id, db, PurchaseOrder, order_id, lock=True)  # 발주서 잠금. 다른 회사·없는 id 는 404
    if order.status not in TRANSITIONS["close_remaining"][0]:  # 상태를 먼저 본다 (change_status 와 같은 순서·문장)
        raise AppError(409, "INVALID_STATUS", f"{STATUS_NAMES[order.status]} 상태의 발주서는 이 작업을 할 수 없습니다.", {"status": order.status})
    if not reason:
        raise AppError(422, "VALIDATION_ERROR", "잔량 마감 사유를 입력해 주세요.", [{"field": "reason", "reason": "required"}])
    if not orders_with_receipts(company_id, db, [order.id]):  # 취소와 정확히 반대 조건. 전량 정정한 입고도 기록이 있으면 마감 가능
        raise AppError(409, "NO_RECEIPTS", "입고 기록이 없는 발주서는 잔량 마감할 수 없습니다. 입고 전이면 취소해 주세요.")
    rows = db.execute(select(PurchaseOrderItem.id, PurchaseOrderItem.quantity, Product.sku).join(
        Product, Product.id == PurchaseOrderItem.product_id).where(
        PurchaseOrderItem.company_id == company_id, PurchaseOrderItem.purchase_order_id == order.id,
    ).order_by(Product.sku)).all()  # (줄 id, 발주 수량, SKU)
    received = received_quantities(company_id, db, [r.id for r in rows])  # 잠근 뒤에 읽어 먼저 끝난 입고·정정이 반영된다
    set_status(db, company_id, order, user_id, "close_remaining", reason)  # 이력(사유 포함) → RECEIVED
    log_change(db, company_id, order.id, user_id, [  # 줄별 마감 수량. 다 찬 줄(0)은 남기지 않는다
        (f"items[{r.sku}].closed_quantity", None, str(r.quantity - received.get(r.id, 0)))
        for r in rows if r.quantity > received.get(r.id, 0)], reason)
    order.received_at = last_receipt_at(company_id, db, order.id)  # 마감한 날이 아니라 마지막 입고일
    db.flush()
    db.refresh(order)
    return order


def line_total(i: PurchaseOrderItem) -> int | None:
    """발주 줄 금액(원): 발주단위 줄은 발주단위 수량 × 발주단위 단가, 아니면 수량 × 단가 (화면과 내보내기가 함께 쓴다). 외화 줄은 None."""
    if i.unit_price is None:  # 외화 줄: 줄에는 원화를 두지 않는다 (#282)
        return None
    if i.units_per_box is None:
        return i.quantity * i.unit_price
    return (i.quantity // i.units_per_box) * i.box_unit_price


def build_out(company_id: int, db: Session, orders: list[PurchaseOrder], role: str = "STAFF") -> list[dict]:
    """발주서들을 응답 모양으로. 줄·품목·업체·누적 입고량을 목록 전체에 대해 각각 한 번의 조회로 가져온다(N+1 없음).

    role 은 allowed_actions(승인 버튼) 계산용. 기본값은 권한이 적은 담당자: 역할을 모르는 호출은 승인을 보여 주지 않는다.
    """
    ids = [o.id for o in orders]
    has_receipts = orders_with_receipts(company_id, db, ids)  # 취소 검사와 같은 기준을 화면에 전달한다.
    overdue = overdue_order_ids(company_id, db, [o.id for o in orders if o.status == "ORDERED"]) \
        if settings.po_reminder_enabled else set()  # 독촉 버튼 (#269). 스위치가 꺼져 있으면 조회도 하지 않는다
    items = list(db.scalars(scoped(company_id, PurchaseOrderItem).where(
        PurchaseOrderItem.purchase_order_id.in_(ids)).order_by(PurchaseOrderItem.id))) if ids else []  # 모든 줄
    products = {p.id: p for p in db.scalars(scoped(company_id, Product).where(
        Product.id.in_({i.product_id for i in items})))} if items else {}  # 품목 id → 품목
    suppliers = {s.id: s for s in db.scalars(scoped(company_id, Supplier).where(
        Supplier.id.in_({o.supplier_id for o in orders})))} if orders else {}  # 업체 id → 업체
    received = received_quantities(company_id, db, [i.id for i in items])  # 줄 id → 누적 입고량
    statuses = {o.id: o.status for o in orders}  # 발주서 id → 상태 (마감 수량은 RECEIVED 에서만)
    by_order = defaultdict(list)  # 발주서 id → 줄 응답들
    rows_by_order = defaultdict(list)  # 발주서 id → 줄 행들 (원가 계산용)
    for i in items:
        rows_by_order[i.purchase_order_id].append(i)
        p = products[i.product_id]
        done = int(received.get(i.id, 0))
        box_quantity = i.quantity // i.units_per_box if i.units_per_box is not None else None
        by_order[i.purchase_order_id].append(ItemOut(
            id=i.id, product_id=i.product_id, product_sku=p.sku, product_name=p.name, color=p.color, size=p.size, spec=p.spec, group_code=p.group_code, unit=p.unit, quantity=i.quantity,
            unit_price=i.unit_price, recommended_quantity=i.recommended_quantity,
            fx_unit_price=i.fx_unit_price, fx_box_unit_price=i.fx_box_unit_price, fx_line_total=fx_line_total(i),
            units_per_box=i.units_per_box, box_unit_price=i.box_unit_price, box_quantity=box_quantity,
            order_unit=i.order_unit or p.unit, unit_factor=i.units_per_box or 1,  # 발주 당시 스냅샷. 박스 줄이 아니면 재고 단위·1
            min_order_units=i.min_order_units,  # 발주 당시 최소 주문량 (#194)
            line_total=line_total(i),
            recommendation_reason=i.recommendation_reason, received_quantity=done,
            closed_quantity=max(0, i.quantity - done) if statuses[i.purchase_order_id] == "RECEIVED" else None,  # 잔량 마감 수량 (#252, 저장 안 함)
        ))
    return [
        PurchaseOrderOut(
            **{c: getattr(o, c) for c in PurchaseOrderOut.model_fields
               if c not in ("supplier_name", "items", "has_receipts", "allowed_actions", "cost")},
            cost=cost_of(o, rows_by_order[o.id], received),
            supplier_name=suppliers[o.supplier_id].name, items=by_order[o.id], has_receipts=o.id in has_receipts,
            allowed_actions=allowed_actions(o.status, role, o.id in has_receipts, o.id in overdue),  # 이미 읽은 값만 쓴다 (추가 조회 없음)
        ).model_dump(mode="json")
        for o in orders
    ]
