"""개선 제안(점검, #435): 판매·입출고·발주 기록을 규칙으로 진단해 "무엇을 고치면 좋은가"를 모은다.

원칙
- 계산은 이미 있는 함수(추천 calculate_for, 안전재고 제안, 실측 리드타임, 과잉 판정)를 그대로 쓴다. 공식을 새로 만들지 않는다.
- 같은 입력이면 같은 결과. 저장하지 않고, 설정을 자동으로 바꾸지 않는다(사람이 링크를 눌러 고친다).
- 관찰(측정값)만 말하고 원인을 단정하지 않는다. 자료가 부족하면 진단하지 않는다.
- 응답 칸은 KEYS 로 고정한다. 단가·금액·연락처는 넣지 않는다(챗봇 표에도 그대로 쓰인다).
"""

from collections import defaultdict  # 품목별 일별 판매
from datetime import date, timedelta  # 날짜 계산

from sqlalchemy.orm import Session  # DB 세션 타입

from app.models import InventoryMovement, Supplier  # 표
from app.services.products import product_label  # 품목 표시 글자 (옵션 포함)
from app.services.recommend import (  # 추천 계산 결과와 판정
    OVERSTOCK_DAYS,
    SAFETY_WINDOW_DAYS,
    Excluded,
    is_overstock,
    suggest_safety_stock,
)
from app.services.recommendations import calculate_for, stock_and_first_day  # 추천 화면과 같은 계산
from app.services.stock import net_sales_by  # 기간 순판매 (판매 − 판매 정정)
from app.services.supplier_performance import (  # 실측 리드타임·납기 준수율
    MIN_SAMPLES,
    supplier_performance,
)
from app.services.tenant import scoped  # 회사 조건이 붙은 SELECT

DEMAND_SHORT_DAYS = 7  # 최근 판매 흐름을 보는 기간 (오늘 포함 7일)
DEMAND_CHANGE_RATIO = 2  # 7일 일평균이 30일 일평균의 2배 이상이면 급증, 절반 이하면 급감 (임시값)
DEMAND_MIN_SALES_30D = 30  # 30일 판매가 이보다 적으면 비율이 크게 흔들려 진단하지 않는다 (임시값, 일평균 1개)
DEMAND_MIN_HISTORY_DAYS = 30  # 첫 기록 후 30일이 안 되면 30일 평균이 아직 없다
MIN_SALE_DAYS = 3  # 판매한 날이 이보다 적으면(큰 주문 한두 번) 흐름·변동으로 보지 않는다. 급증은 최근 7일, 안전재고는 최근 60일 기준 (임시값)
LATE_RATE = 0.8  # 납기 준수율이 이보다 낮으면 진단 (임시값)
MOQ_EXCESS_RATIO = 2  # 최소 주문량 때문에 필요량의 2배 이상을 사게 되면 진단 (임시값)

SEVERITY_RANK = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
CODES = ["STOCKOUT", "SAFETY_LOW", "DEMAND_UP", "LEADTIME_GAP", "LATE_SUPPLIER", "OVERSTOCK", "MOQ_EXCESS", "DEMAND_DOWN"]  # 같은 중요도 안의 순서
KEYS = ("code", "severity", "target", "observed", "basis", "action", "link", "product_id", "supplier_id")  # 응답 칸 허용 목록


def _one(x) -> str:
    return f"{float(x):.1f}"  # 화면과 같이 소수 첫째 자리 (계산은 반올림 전 값으로 한다)


def _item(code, severity, target, observed, basis, action, link, product_id=None, supplier_id=None) -> dict:
    return dict(zip(KEYS, (code, severity, target, observed, basis, action, link, product_id, supplier_id)))


def _product_items(company_id: int, db: Session, today: date) -> list[dict]:
    """품목 진단: 품절, 안전재고 부족, 판매 급증·급감, 과잉재고, 최소 주문량 과다. 쿼리 수는 품목 수와 무관하다."""
    rows = calculate_for(company_id, db, today)  # (품목, 공급업체, 현재고, 진행 중, 추천 결과)
    first_days = {pid: first for pid, (_, first) in stock_and_first_day(company_id, db).items()}
    ever_sold = net_sales_by(company_id, db, date.min, today, InventoryMovement.product_id)  # 지금까지 순판매 (품절 의심)
    week = net_sales_by(company_id, db, today - timedelta(days=DEMAND_SHORT_DAYS - 1), today, InventoryMovement.product_id)
    daily: dict[int, dict] = defaultdict(dict)  # 품목 id → {날짜: 순판매} (안전재고 제안, 추천 화면과 같은 60일)
    for (pid, day), qty in net_sales_by(company_id, db, today - timedelta(days=SAFETY_WINDOW_DAYS - 1), today,
                                         (InventoryMovement.product_id, InventoryMovement.movement_date)).items():
        daily[pid][day] = qty
    out = []
    for product, supplier, stock, transit, result in rows:
        label = product_label(product.name, product.sku, product.color, product.size, product.spec)
        unit = product.unit

        def add(code, severity, observed, basis, action, link, _pid=product.id, _label=label):
            out.append(_item(code, severity, _label, observed, basis, action, link, product_id=_pid))

        if isinstance(result, Excluded):
            # 추천 화면의 품절 의심과 같은 조건. 이미 다시 주문해 오는 중(발주함 미입고)이면 할 일이 없어 내지 않는다
            if result.code == "NO_SALES_30D" and stock <= 0 and transit <= 0 and ever_sold.get(product.id, 0) > 0:
                add("STOCKOUT", "HIGH", f"최근 30일 판매 0{unit}, 현재고 0{unit}",
                    "예전에는 팔렸는데 재고가 없어 판매가 멈췄을 수 있습니다",
                    "계속 팔 품목이면 발주하세요. 추천은 판매가 없어 수량을 계산하지 않습니다", "/recommendations")
            continue
        avg = result.avg_daily_sales  # 분수 (예: 7/30)
        observed_out = f"현재고 0{unit}, 발주 진행 중 {transit}{unit}, 최근 30일 일평균 {_one(avg)}{unit}"
        if stock <= 0 and result.recommended_quantity is not None:  # 품절이고 오는 수량으로도 모자라 추천 대상
            add("STOCKOUT", "HIGH", observed_out, "판매가 있는데 재고가 0이고 오는 수량으로도 재주문점에 못 미칩니다",
                "발주 추천에서 초안을 만드세요", "/recommendations")
        elif stock <= 0:  # 품절이지만 발주함 수량이 재주문점을 넘어 추가 발주는 추천하지 않는다
            add("STOCKOUT", "MEDIUM", observed_out, "재고는 0이지만 오는 수량이 재주문점 이상이라 추가 발주는 필요 없습니다",
                "입고 전까지는 팔 재고가 없습니다. 진행 중 발주의 납기를 확인하고 늦으면 독촉하세요", "/purchase-orders")
        overstock = is_overstock(stock, result)
        suggestion = suggest_safety_stock(today, first_days.get(product.id), daily[product.id], supplier.lead_time_days)
        spread_days = sum(1 for qty in daily[product.id].values() if qty > 0)  # 최근 60일 중 판매한 날 수
        # 몰린 판매 한두 번은 표준편차를 부풀리고, 과잉재고 품목에 "안전재고를 올려라"는 "발주를 줄여라"와 부딪힌다
        if not isinstance(suggestion, Excluded) and suggestion > product.safety_stock and spread_days >= MIN_SALE_DAYS and not overstock:
            add("SAFETY_LOW", "MEDIUM", f"안전재고 {product.safety_stock}{unit}, 판매 변동 기준 제안 {suggestion}{unit}",
                "제안 = 올림(1.65 × 최근 60일 일별 판매 표준편차 × √리드타임), 서비스 수준 95%",
                f"최근 60일 판매 변동에 비해 안전재고가 작아 리드타임 중 품절 위험이 있습니다. 품목에서 안전재고를 {suggestion}{unit} 안팎으로 올리는 것을 검토하세요",
                "/products")
        first = first_days.get(product.id)
        if first is not None and (today - first).days >= DEMAND_MIN_HISTORY_DAYS and avg * 30 >= DEMAND_MIN_SALES_30D:
            avg7 = week.get(product.id, 0) / DEMAND_SHORT_DAYS
            ratio = avg7 / avg
            observed = f"최근 7일 일평균 {_one(avg7)}{unit}, 최근 30일 일평균 {_one(avg)}{unit} ({_one(ratio)}배)"
            sale_days = sum(1 for day, qty in daily[product.id].items()
                            if qty > 0 and (today - day).days < DEMAND_SHORT_DAYS)  # 최근 7일 중 판매가 있던 날 수
            if ratio >= DEMAND_CHANGE_RATIO and sale_days >= MIN_SALE_DAYS:
                add("DEMAND_UP", "MEDIUM", observed, f"7일 일평균이 30일 일평균의 {DEMAND_CHANGE_RATIO}배 이상, 최근 7일 중 판매한 날 {MIN_SALE_DAYS}일 이상",
                    "추천은 30일 평균이라 늘어난 판매를 늦게 따라갑니다. 일시적인지 확인하고, 계속되면 추천보다 넉넉히 발주하거나 안전재고를 늘리세요",
                    "/sales-analytics")
            elif ratio <= 1 / DEMAND_CHANGE_RATIO and stock > 0:  # 재고가 0이라 못 판 것은 수요 감소가 아니다
                add("DEMAND_DOWN", "LOW", observed, f"7일 일평균이 30일 일평균의 1/{DEMAND_CHANGE_RATIO} 이하",
                    "추천은 30일 평균이라 실제보다 많이 나올 수 있습니다. 발주 전에 판매 흐름을 확인하세요", "/sales-analytics")
        if overstock:
            add("OVERSTOCK", "LOW", f"현재고 {stock}{unit} = 최근 30일 일평균 {_one(avg)}{unit}의 {int(stock / avg)}일치",
                f"{OVERSTOCK_DAYS}일치 이상이면 과잉재고", "다음 발주를 미루거나 줄이세요. 재고에 돈이 묶여 있습니다", "/inventory")
        needed = result.recommended_quantity
        if needed and result.moq_applied and result.arrival_quantity >= needed * MOQ_EXCESS_RATIO:
            add("MOQ_EXCESS", "LOW",
                f"필요 {needed}{unit}인데 최소 주문량 때문에 {result.arrival_quantity}{unit}를 발주하게 됩니다 ({_one(result.arrival_quantity / needed)}배)",
                f"최소 주문량 때문에 필요량의 {MOQ_EXCESS_RATIO}배 이상",
                "공급업체와 최소 주문량을 협의하거나, 발주를 미뤄 필요량이 쌓였을 때 한 번에 사는 것을 검토하세요", "/products")
    return out


def _supplier_items(company_id: int, db: Session, today: date) -> list[dict]:
    """공급업체 진단: 설정 리드타임과 실측 차이, 납기 준수율. 업체마다 기존 실측 요약(쿼리 2번)을 그대로 쓴다.

    shortcut: 활성 업체 수만큼 쿼리가 늘어난다(업체 20곳 → 40번). 업체가 수백 곳이 되면 한 번에 묶는 조회로 바꾼다.
    """
    out = []
    for supplier in db.scalars(scoped(company_id, Supplier).where(Supplier.is_active.is_(True)).order_by(Supplier.id)):
        s = supplier_performance(company_id, db, supplier.id, today)
        link = f"/suppliers?edit={supplier.id}"
        if s["suggestion"]:
            out.append(_item("LEADTIME_GAP", "MEDIUM", supplier.name,
                             f"설정 리드타임 {s['setting_lead_time_days']}일, 실측 중앙값 {s['measured_lead_time_median']:g}일 (발주 {s['sample_count']}건)",
                             f"최근 {s['window_days']}일 실측과 설정이 2일 이상 다름",
                             "리드타임이 맞아야 재주문점이 맞습니다. 공급업체 수정에서 리드타임을 실측에 가깝게 고치는 것을 검토하세요",
                             link, supplier_id=supplier.id))
        rate, due_count = s["on_time_rate"], s["due_count"]
        if rate is not None and due_count >= MIN_SAMPLES and rate < LATE_RATE:
            out.append(_item("LATE_SUPPLIER", "MEDIUM", supplier.name,
                             f"납기 안에 들어온 발주 {s['on_time_count']}/{due_count}건 ({round(rate * 100)}%)",
                             f"납기 준수율 {round(LATE_RATE * 100)}% 미만",
                             "이 업체 품목은 안전재고를 늘리거나, 발주 때 납기 회신을 받아 두세요",
                             link, supplier_id=supplier.id))
    return out


def get_insights(company_id: int, db: Session, today: date) -> dict:
    """GET /insights 응답 본문. 높음 → 중간 → 낮음, 같은 중요도는 CODES 순서와 대상 이름 순. 저장하지 않는다."""
    items = _product_items(company_id, db, today) + _supplier_items(company_id, db, today)
    items.sort(key=lambda i: (SEVERITY_RANK[i["severity"]], CODES.index(i["code"]), i["target"]))
    return {"items": items, "count": len(items)}
