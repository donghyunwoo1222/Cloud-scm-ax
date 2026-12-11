"""재고 목록·한 건에 부족/정상/판단 불가 상태와 발주 진행 중 수량을 붙인다 (#76, F5).

판정은 추천과 같은 계산(calculate_for → calculate_recommendation → stock_status) 하나만 쓴다. 공식을 여기서 새로 만들지 않는다.
stock.py 에 두지 않은 이유: stock → recommendations → purchase_orders → stock 으로 서로를 불러오는 순환이 생긴다.
읽기만 하고 commit 하지 않는다. 쿼리 횟수는 품목 수와 무관하다.
"""

from datetime import date  # 날짜

from sqlalchemy.orm import Session  # DB 세션 타입

from app.models import Product  # 품목 표
from app.pagination import PageParams  # 쪽 번호·쪽 크기
from app.services.products import list_products  # 품목 목록 (활성 거르기·최신순·쪽 나누기)
from app.services.recommend import (  # 제외 결과 모양, 상태 판정 (추천과 같은 기준)
    Excluded,
    stock_status,
)
from app.services.recommendations import (  # 추천 계산 입력 조회(쿼리 5번), 진행 중 수량
    calculate_for,
    in_transit,
)
from app.services.stock import stock_rows  # 품목들의 현재고 응답 칸
from app.services.stock_value import stock_value  # 재고 금액 규칙 (한 곳)
from app.services.tenant import get_owned  # 경로 id 로 우리 회사 품목 찾기 (다른 회사 404)


def status_of(result) -> tuple:
    """계산 결과 하나 → (상태, 판단 불가 이유, 재주문점). 이유는 추천 화면과 같은 코드·문장이다."""
    reason = {"code": result.code, "message": result.message} if isinstance(result, Excluded) else None  # 판단 불가면 이유
    return stock_status(result), reason, None if isinstance(result, Excluded) else float(result.reorder_point)


def status_map(company_id: int, db: Session, today: date, product_ids: list[int] | None = None) -> dict[int, tuple]:
    """품목 id → (상태, 판단 불가 이유, 재주문점). 활성 품목만 계산한다."""
    return {product.id: status_of(result) for product, *_, result in calculate_for(company_id, db, today, product_ids)}


def with_status(company_id: int, db: Session, today: date, products: list[Product], statuses: dict | None = None, with_value: bool = False) -> list[dict]:
    """현재고 응답 칸에 in_transit·status·status_reason 을 더한다. 비활성 품목은 상태 없음(null)."""
    rows = stock_rows(company_id, db, products)  # 현재고 (한 번의 GROUP BY)
    if statuses is None:  # 미리 계산한 상태가 없으면 이 품목들만 계산
        statuses = status_map(company_id, db, today, [p.id for p in products if p.is_active])
    transit = in_transit(company_id, db)  # 비활성 품목도 진행 중 발주는 있을 수 있어 따로 구한다 (쿼리 2번)
    cost = {p.id: p.unit_cost for p in products}
    for row in rows:
        if with_value:  # 원가 계열 값이라 화면·내보내기가 요청할 때만 붙인다 (챗봇·슬랙 경로는 기본값 False)
            row["stock_value"] = stock_value(row["current_stock"], cost[row["product_id"]])  # 현재 단가 기준. 단가 없으면 null
        status, reason, reorder_point = statuses.get(row["product_id"], (None, None, None))  # 비활성이면 (None, None)
        row.update(in_transit=transit.get(row["product_id"], 0), status=status, status_reason=reason, reorder_point=reorder_point)
    return rows


def list_stock(
    company_id: int, db: Session, today: date, page: PageParams, include_inactive: bool, status: str | None,
    *, q: str | None = None,  # 품목명·SKU·옵션 검색어는 생략할 수 있다
    group_code: str | None = None,  # 그룹 코드 정확 일치 필터도 생략할 수 있다
    with_value: bool = False,  # true 면 줄마다 재고 금액(stock_value)을 붙인다
    cache: dict | None = None,  # 내보내기가 여러 쪽을 읽을 때 상태 계산을 한 번만 하려고 넘기는 빈 딕셔너리 (#191)
    sort: str | None = None,  # 숫자 열 정렬 (#456). 예) "-current_stock" 현재고 큰 순. 허용 목록은 API 가 검사한다
) -> tuple[list[dict], dict]:
    """GET /stock. 상태 필터가 없으면 지금처럼 DB 가 쪽을 자르고 그 쪽만 계산한다.

    상태 필터가 있으면 검색에 맞는 활성 품목의 상태를 계산해 거른 뒤 최신순으로 쪽을 자른다.
    예) 품목 300개 중 부족 7개 → 1쪽에 7개, total 7. 쪽을 먼저 자르고 거르면 1쪽에 부족이 0개일 수 있다.
    """
    if sort is not None:
        return sorted_stock(company_id, db, today, page, include_inactive, status, q, group_code, with_value, sort)
    if status is None:
        products, meta = list_products(company_id, db, page, include_inactive, q, group_code=group_code)  # 검색과 활성 조건으로 거른 뒤 DB가 쪽을 나눈다
        return with_status(company_id, db, today, products, None, with_value), meta
    # shortcut: 검색에 맞는 활성 품목의 상태를 파이썬에서 계산하고 쪽을 나눈다. 수천 개에서 느려지면 계산 결과 저장을 검토한다
    if cache is not None and "rows" in cache:
        rows = cache["rows"]  # 같은 요청의 앞선 쪽에서 계산한 결과를 다시 쓴다
    else:
        rows = calculate_for(company_id, db, today, q=q, group_code=group_code)  # 검색이 맞는 활성 품목만 계산한다 (비활성은 상태가 없다)
        if cache is not None:
            cache["rows"] = rows
    statuses = {p.id: status_of(r) for p, *_, r in rows}  # 품목 id → (상태, 이유, 재주문점)
    products = [p for p, *_ in rows if statuses[p.id][0] == status]  # 고른 상태만
    start = (page.page - 1) * page.page_size  # 예) 2쪽, 20개씩 → 20번째부터
    page_products = products[start:start + page.page_size]
    meta = {"page": page.page, "page_size": page.page_size, "total": len(products)}  # 목록 공통 meta 모양
    return with_status(company_id, db, today, page_products, statuses, with_value), meta


def sorted_stock(company_id, db, today, page, include_inactive, status, q, group_code, with_value, sort) -> tuple[list[dict], dict]:
    """정렬이 있으면 현재고·재고 금액이 계산 값이라 DB 가 정렬할 수 없다: 조건에 맞는 품목을 모두 계산 → 정렬 → 쪽 자르기.

    예) 품목 45개를 현재고 큰 순으로 10개씩 → 2쪽은 전체 11~20번째. 같은 값끼리는 최신순, 값이 없는(null) 재고 금액은 늘 맨 뒤.
    shortcut: 요청마다 전체를 계산한다(상태 필터와 같은 방식). 수천 개에서 느려지면 계산 결과 저장을 검토한다
    """
    products, _ = list_products(company_id, db, None, include_inactive, q, group_code=group_code)  # 최신순 전체
    key = sort.lstrip("-")
    rows = with_status(company_id, db, today, products, None, with_value or key == "stock_value")
    if status is not None:
        rows = [r for r in rows if r["status"] == status]  # 비활성은 상태가 null 이라 자연히 빠진다
    sign = -1 if sort.startswith("-") else 1
    rows.sort(key=lambda r: (r[key] is None, sign * (r[key] or 0)))  # 파이썬 정렬은 같은 값의 순서(최신순)를 지킨다
    start = (page.page - 1) * page.page_size
    return rows[start:start + page.page_size], {"page": page.page, "page_size": page.page_size, "total": len(rows)}


def get_stock(company_id: int, db: Session, today: date, product_id: int) -> dict:
    """GET /stock/{product_id}: 한 품목 (비활성도 조회 가능, 상태는 null). 다른 회사·없는 id 는 404."""
    product = get_owned(company_id, db, Product, product_id)
    return with_status(company_id, db, today, [product])[0]
