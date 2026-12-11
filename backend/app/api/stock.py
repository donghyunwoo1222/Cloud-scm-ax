"""재고 조회 경로 (F5). 관리자·담당자 모두 사용. 읽기만 한다."""

from typing import Annotated, Literal  # 정해진 값 중 하나

from fastapi import APIRouter, Query, Response  # 라우터, 쿼리 문자열 칸, 파일 응답

from app.auth.deps import CurrentUser  # 로그인 사용자 (#22)
from app.clock import seoul_today  # 서울 기준 오늘 (추천 계산 기준일)
from app.db import ReadDB  # 한 시점으로 읽는 조회 세션 (상태 계산이 여러 번 나눠 읽는다, #84)
from app.pagination import Page  # page·page_size
from app.schemas.common import PathId  # 번호 칸 (DB 범위를 넘으면 422, #71)
from app.schemas.stock import Status, StockOut, StockValueOut  # 상태 값, 응답 모양
from app.services import (  # 현재고 상태와 이력 기반 재고 추이, 목록 내보내기 (#191)
    export,
    inventory_status,
    stock,
)

router = APIRouter(prefix="/stock")  # 이 파일의 경로는 모두 /stock 으로 시작


StockSort = Literal[  # 재고 표 정렬 허용 목록 (#456): 현재고, 발주 진행 중, 안전재고, 재고 금액
    "current_stock", "-current_stock", "in_transit", "-in_transit", "safety_stock", "-safety_stock", "stock_value", "-stock_value",
]


@router.get("")  # 품목별 현재고 목록
def list_stock(
    user: CurrentUser,
    db: ReadDB,  # 한 시점으로 읽기
    page: Page,
    include_inactive: Annotated[bool, Query()] = False,  # true 면 비활성 품목 포함 (기본은 숨김)
    status: Annotated[Status | None, Query()] = None,  # 상태로 거르기 (SHORTAGE·NORMAL·UNKNOWN, 그 밖은 422)
    q: Annotated[str | None, Query(max_length=100)] = None,  # 품목 목록과 같은 검색어 상한을 적용한다
    group_code: Annotated[str | None, Query(max_length=50)] = None,  # 그룹 코드 정확 일치
    include_value: Annotated[bool, Query()] = False,  # true 면 줄마다 재고 금액(stock_value, 현재 단가 기준)을 붙인다. 화면이 보낸다
    sort: Annotated[StockSort | None, Query()] = None,  # 숫자 열 정렬 (#456). 앞에 - 면 큰 순, 그 밖의 값은 422
) -> dict:
    rows, meta = inventory_status.list_stock(  # 회사는 토큰에서 읽고 검색어와 상태를 함께 전달한다
        user.company_id, db, seoul_today(), page, include_inactive, status, q=q, group_code=group_code, with_value=include_value, sort=sort,  # 기존 조회 세션을 그대로 쓴다
    )
    return {"data": [(StockValueOut if include_value else StockOut)(**r).model_dump(mode="json") for r in rows], "meta": meta}


@router.get("/export")  # 내보내기 (#191). /{product_id} 보다 먼저 선언해야 "export" 를 번호로 읽지 않는다
def export_stock(
    user: CurrentUser,  # 관리자·담당자 둘 다 (화면에서 이미 보는 값만 내보낸다)
    db: ReadDB,  # 여러 쪽을 나눠 읽는 동안 한 시점으로 읽는다
    fmt: Annotated[Literal["csv", "xlsx"], Query(alias="format")],  # 파일 형식 (그 밖은 422)
    include_inactive: Annotated[bool, Query()] = False,  # 아래 네 칸은 목록 경로와 같은 이름·검사
    status: Annotated[Status | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    group_code: Annotated[str | None, Query(max_length=50)] = None,
) -> Response:
    return export.stock(user, db, fmt, include_inactive, status, q, group_code)  # 회사는 토큰에서


@router.get("/{product_id}")  # 품목 하나의 현재고
def get_stock(product_id: PathId, user: CurrentUser, db: ReadDB) -> dict:  # 한 시점으로 읽기
    return {"data": StockOut(**inventory_status.get_stock(user.company_id, db, seoul_today(), product_id)).model_dump(mode="json")}  # 다른 회사 404


@router.get("/{product_id}/trend")  # 품목 하나의 최근 30일 마감 재고
def get_stock_trend(product_id: PathId, user: CurrentUser, db: ReadDB) -> dict:
    trend = stock.get_stock_trend(user.company_id, db, product_id, seoul_today())
    return {"data": trend.model_dump(mode="json")}
