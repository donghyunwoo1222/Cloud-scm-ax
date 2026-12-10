"""발주 추천 계산 (F8, AX 1차). DB·현재 시각·네트워크를 쓰지 않는 순수 함수만 둔다.

조회(현재고, 정정을 뺀 30일 순판매, 진행 중 발주, 첫 입출고 날짜)는 #39 의 추천 service 가 해서 숫자로 넘긴다.
공식은 CLAUDE.md §5, 제외 순서·이유 문구는 docs/04-ax-design/ax-design.md 를 따른다.
"""

import math  # 추천 수량을 올림(ceil)할 때 쓴다
import statistics  # 안전재고 제안의 표준편차(pstdev)
from dataclasses import dataclass  # 결과 묶음 모양
from datetime import date, timedelta  # 오늘·첫 입출고 날짜 타입, 날짜 더하기
from fractions import (
    Fraction,  # 정확한 분수 계산 (float 오차로 31 이 31.000000000000004 → 올림 32 가 되는 것을 막는다)
)

SALES_WINDOW_DAYS = 30  # 일평균을 구하는 기간: 오늘 포함 30일 (오늘−29일 ~ 오늘)
MIN_HISTORY_DAYS = 14  # 데이터 부족 기준: (오늘 − 첫 입출고) < 14일이면 계산하지 않는다 (확정)
REPLENISH_CYCLE_DAYS = 14  # 보충 주기 14일 (임시값, 인터뷰·측정 후 조정. 바꿀 곳은 여기 한 곳)
OVERSTOCK_DAYS = 90  # 과잉재고 기준: 현재고가 일평균 판매량의 90일치 이상 (임시값, 인터뷰 후 재검토. 바꿀 곳은 여기 한 곳)

EXCLUDED_MESSAGES = {  # 제외 코드 → 화면에 보여 줄 문장 (api-design.md §5)
    "MISSING_INFO": "기본 공급업체가 비활성입니다. 품목 정보를 확인하세요",  # S7
    "INSUFFICIENT_DATA": "데이터 부족",  # S6, S14
    "NO_SALES_30D": "최근 30일 판매 없음",  # S5
}


def available_stock(stock: int, in_transit: int) -> int:
    """가용재고 = 현재고 + 발주 진행 중(ORDERED 미입고). 추천·판매 분석(#357)이 이 한 곳을 쓴다. 예) 50 + 160 = 210."""
    return stock + in_transit


@dataclass(frozen=True)  # frozen: 만든 뒤 값을 못 바꾼다
class Excluded:
    """계산하지 않은 품목: 제외 코드와 안내 문장."""

    code: str  # MISSING_INFO / INSUFFICIENT_DATA / NO_SALES_30D
    message: str  # 화면 안내 문장


@dataclass(frozen=True)
class Recommendation:
    """계산한 품목: 추천 여부와 상관없이 계산 숫자를 모두 담는다(#39 재고 상태·대시보드 부족 표시가 같은 값을 쓰게)."""

    avg_daily_sales: Fraction  # 일평균 판매량, 분수 그대로 (예: 7/30 = 0.233…)
    available: int  # 가용재고 = 현재고 + 진행 중 발주
    reorder_point: Fraction  # 재주문점, 분수 그대로 (예: 19/6 = 3.17)
    recommended_quantity: int | None  # 추천 수량(올림한 정수). 추천하지 않으면 None (= 부족 아님)
    reason: str | None  # 이유 문구. 추천하지 않으면 None
    unit_factor: int = 1  # 발주단위 1개 = 기본단위 몇 개 (#187, 박스 설정 없으면 1)
    min_order_units: int | None = None  # 최소 주문량(발주단위 수, #194). 없으면 제한 없음

    @property
    def packed_units(self) -> int | None:
        """MOQ 적용 전 발주단위 수 = ceil(추천 수량 ÷ 환산계수). 추천 수량이 이미 정수라 정수 올림이 분수 올림과 같다 (예: 230 ÷ 100 → 3)."""
        if self.recommended_quantity is None:
            return None
        return -(-self.recommended_quantity // self.unit_factor)  # 정수 올림 (부동소수점 없이)

    @property
    def order_units(self) -> int | None:
        """발주단위 수 = max(발주단위 올림, 최소 주문량) (#194). 예) 부족 1BOX·MOQ 5 → 5, 부족 8BOX·MOQ 5 → 8."""
        if self.packed_units is None:
            return None
        return max(self.packed_units, self.min_order_units or 0)

    @property
    def moq_applied(self) -> bool:
        """최소 주문량 때문에 발주단위 수가 늘어났는지 (같으면 늘어난 게 아니다)."""
        return self.packed_units is not None and self.order_units > self.packed_units

    @property
    def arrival_quantity(self) -> int | None:
        """도착 수량(기본단위) = 발주단위 수 × 환산계수 (예: 3박스 × 100 = 300). 항상 환산계수의 정수배."""
        return None if self.order_units is None else self.order_units * self.unit_factor


def calculate_recommendation(
    today: date,  # 오늘 날짜 (인자로 받아 테스트가 날짜를 고정한다)
    first_movement_date: date | None,  # 이 품목의 첫 입출고 날짜. 이력이 없으면 None
    supplier_active: bool,  # 기본 공급업체가 활성인지
    sales_30d: int,  # 최근 30일 SALE 순판매 합계 (SALE − 그 SALE 을 가리키는 정정, 기간은 원래 판매 날짜)
    stock: int,  # 현재고 (이력 합계)
    in_transit: int,  # ORDERED 발주의 미입고 수량 합계 (CANCELLED 는 넣지 않는다)
    lead_time: int,  # 기본 공급업체의 리드타임(일)
    safety_stock: int,  # 품목의 안전재고
    unit: str = "개",  # 이유 문구에는 품목의 실제 재고 단위를 붙인다.
    cycle: int = REPLENISH_CYCLE_DAYS,  # 보충 주기(일)
    unit_factor: int = 1,  # 환산계수 (발주단위 1개 = 기본단위 몇 개, #187)
    order_unit: str | None = None,  # 발주단위 이름 (예: 박스). 환산계수가 1보다 클 때 이유 문구에 쓴다
    min_order_units: int | None = None,  # 최소 주문량(발주단위 수, #194). None 이면 제한 없음
) -> Recommendation | Excluded:
    """품목 하나의 추천을 계산한다. 같은 입력이면 항상 같은 결과를 돌려준다."""
    # 제외 검사: 위에서부터 먼저 걸린 하나만 돌려준다 (MISSING_INFO → INSUFFICIENT_DATA → NO_SALES_30D, 확정)
    if not supplier_active:  # 1순위: 기본 공급업체가 비활성이면
        return _excluded("MISSING_INFO")  # S7
    if first_movement_date is None or (today - first_movement_date).days < MIN_HISTORY_DAYS:  # 2순위: 이력 없음 또는 14일 미만
        return _excluded("INSUFFICIENT_DATA")  # S6 (13일 전 → 제외, 14일 전 → 계산), S14
    if sales_30d <= 0:  # 3순위: 최근 30일 순판매가 없으면
        return _excluded("NO_SALES_30D")  # S5

    avg = Fraction(sales_30d, SALES_WINDOW_DAYS)  # 일평균, 분수 그대로 (예: 300 ÷ 30 = 10, 7 ÷ 30 = 0.233…)
    available = available_stock(stock, in_transit)  # 가용재고 (예: 현재고 50 + 오는 중 0 = 50, 오는 중 160 이면 210)
    lead_demand = avg * lead_time  # 리드타임 동안 팔릴 양 (예: 10 × 5 = 50)
    reorder_point = lead_demand + safety_stock  # 재주문점 (예: 50 + 20 = 70)
    if available > reorder_point:  # 가용재고가 재주문점보다 크면 (같으면 추천한다)
        return Recommendation(avg, available, reorder_point, None, None, unit_factor)  # 계산 숫자만 돌려주고 추천은 없음 (S2, S3)

    raw = avg * (lead_time + cycle) + safety_stock - available  # 올림 전 추천 수량 (예: 10 × (5 + 14) + 20 − 50 = 160)
    quantity = math.ceil(raw)  # 마지막에만 올림 (예: 7/30 × 19 + 2 − 0 = 6.43 → 7)
    # 여기까지 오면 raw = avg × cycle + (재주문점 − 가용재고) 이고 avg > 0, 재주문점 ≥ 가용재고라 항상 1 이상이다.
    # 이슈 본문의 "0 이하면 추천 없음"은 cycle 을 0 이하로 바꿀 때를 대비한 방어 줄로 남긴다.
    if quantity <= 0:
        return Recommendation(avg, available, reorder_point, None, None, unit_factor)

    reason = (  # 정해진 문장 틀에 계산 숫자만 끼워 넣는다 (LLM 아님, 확정)
        f"최근 30일 하루 평균 {_num(avg)}{unit}가 팔렸고 리드타임은 {lead_time}일입니다. "
        f"리드타임 동안 {_num(lead_demand)}{unit}가 필요하고 안전재고 {safety_stock}{unit}를 더하면 {_num(reorder_point)}{unit}입니다. "
        f"지금 가용재고는 {available}{unit}라서 발주를 추천합니다. 추천 수량은 {quantity}{unit}입니다."
    )  # 예) 하루 평균 10개 … 50개가 필요 … 70개입니다. 가용재고는 50개 … 추천 수량은 160개입니다.
    result = Recommendation(avg, available, reorder_point, quantity, reason, unit_factor, min_order_units)
    label = (order_unit or "박스") if unit_factor > 1 else unit  # 발주단위 이름 (환산계수 1이면 재고 단위)
    if unit_factor > 1:  # 발주단위 배수로 올림 (환산계수 1이면 문구도 그대로)
        reason += f" 발주단위로 올림하면 {result.packed_units}{label}({result.packed_units * unit_factor}{unit})입니다."  # 예) 부족 230개 → 3박스(300개)
    if result.moq_applied:  # 마지막 단계: 최소 주문량까지 올림. 늘어난 양을 숫자로 알린다 (#194)
        arrival = f"({result.arrival_quantity}{unit})" if unit_factor > 1 else ""  # 환산계수 1이면 괄호 환산은 같은 숫자라 뺀다
        reason += (f" 최소 주문량 {min_order_units}{label}를 적용해 {result.order_units}{label}{arrival}를 추천합니다."
                   f" 부족분보다 {result.arrival_quantity - quantity}{unit} 많습니다.")  # 예) 부족 120개 → 5박스(500개), 380개 많음
    return Recommendation(avg, available, reorder_point, quantity, reason, unit_factor, min_order_units)


SAFETY_WINDOW_DAYS = 60  # 안전재고 제안: 오늘 포함 최근 60일 일별 순판매의 변동을 본다
SAFETY_MIN_HISTORY_DAYS = 28  # 첫 입출고 후 28일 미만이면 변동을 믿기 어려워 제안하지 않는다
SERVICE_LEVEL_Z = 1.65  # 서비스 수준 95%(정규분포에서 95% 지점이 평균 + 1.65 × 표준편차). 바꿀 곳은 여기 한 곳


def suggest_safety_stock(today: date, first_movement_date: date | None, daily_sales: dict[date, int], lead_time: int) -> int | Excluded:
    """안전재고 제안값 = ceil(1.65 × 일별 순판매 표준편차 × √리드타임). 제안만 하고 저장하지 않는다.

    일별 순판매는 오늘 포함 60일(첫 입출고가 그보다 늦으면 그날부터)이고 판매 없는 날은 0. 표준편차는 모집단 기준(pstdev).
    예) 매일 10개 → 편차 0 → 0. [0, 20] 반복 → 편차 10, 리드타임 4 → 1.65 × 10 × 2 = 33.
    """
    if first_movement_date is None or (today - first_movement_date).days < SAFETY_MIN_HISTORY_DAYS:
        return Excluded("INSUFFICIENT_DATA", f"기록이 {SAFETY_MIN_HISTORY_DAYS}일이 안 돼 제안하지 않습니다")
    start = max(today - timedelta(days=SAFETY_WINDOW_DAYS - 1), first_movement_date)  # 품목이 없던 날을 판매 0으로 세지 않는다
    values = [daily_sales.get(start + timedelta(days=n), 0) for n in range((today - start).days + 1)]
    if sum(values) <= 0:
        return Excluded("NO_SALES_60D", f"최근 {SAFETY_WINDOW_DAYS}일 판매가 없어 제안하지 않습니다")
    raw = SERVICE_LEVEL_Z * statistics.pstdev(values) * math.sqrt(lead_time)
    return math.ceil(round(raw, 9))  # 소수 오차(33.000000001 → 34)를 막으려고 9자리에서 반올림한 뒤 올림


def stock_status(result: Recommendation | Excluded) -> str:
    """재고 상태(#76): 계산 못 한 품목은 UNKNOWN(판단 불가), 추천 대상이면 SHORTAGE(부족), 그 밖은 NORMAL(정상).

    부족 = 추천 대상(가용재고 ≤ 재주문점)이라 추천 목록과 항상 같은 답이 나온다. 공식을 새로 만들지 않는다.
    """
    if isinstance(result, Excluded):  # 데이터 부족·판매 없음·공급업체 비활성
        return "UNKNOWN"
    return "SHORTAGE" if result.recommended_quantity is not None else "NORMAL"  # 예) 가용재고 50 ≤ 재주문점 70 → 부족


def is_overstock(stock: int, result: Recommendation | Excluded) -> bool:
    """과잉재고(#76): 현재고 ≥ 일평균 × 90일. 제외 품목·일평균 0 은 과잉으로 치지 않는다(판매 없는 품목은 장기재고 쪽).

    예) 일평균 10 → 기준 900개. 현재고 900 → 과잉(정확히 90일치 포함), 899 → 아님. 분수라 경계에서 오차가 없다.
    """
    if isinstance(result, Excluded) or result.avg_daily_sales <= 0:  # 계산 못 했거나 판매가 없으면
        return False
    return stock >= result.avg_daily_sales * OVERSTOCK_DAYS


def _excluded(code: str) -> Excluded:
    """제외 코드로 결과를 만든다."""
    return Excluded(code, EXCLUDED_MESSAGES[code])


def _num(x: Fraction) -> str:
    """문구용 숫자: 정수면 그대로(70), 소수면 첫째 자리까지(3.1666… → 3.2)."""
    return str(x.numerator) if x.denominator == 1 else f"{float(x):.1f}"
