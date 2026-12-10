"""재고 실사 일괄 조정 경로 (#420). 관리자·담당자 모두 사용 (손으로 하는 실사 조정 권한과 같다).

실사표 내려받기는 읽기만 하는 GET, 미리보기·반영은 파일(multipart)을 매번 다시 받는 POST. 서버는 파일을 저장하지 않는다.
"""

from typing import Annotated, Literal  # 폼 칸 타입, 정해진 값 중 하나

from fastapi import (  # 라우터, 파일·폼·쿼리 칸, 파일 응답
    APIRouter,
    File,
    Form,
    Query,
    Response,
    UploadFile,
)
from pydantic import ValidationError  # options JSON 검사 실패

from app.api.sales_imports import read_upload  # 5MB 까지만 메모리로 읽기
from app.auth.deps import CurrentUser  # 로그인 사용자
from app.db import DB, ReadDB  # 요청마다 DB 세션, 한 시점으로 읽는 조회 세션
from app.errors import AppError  # 공통 오류
from app.schemas.stock_count import StockCountOptions  # 사유·지문·문제 행 제외
from app.services import stock_count as service  # 실사 업무 규칙

router = APIRouter(prefix="/stock-counts")


def parse_options(options: str) -> StockCountOptions:
    """폼의 options(JSON 글자)를 검사한다. 사유가 없거나 비었으면 422."""
    try:
        return StockCountOptions.model_validate_json(options)
    except ValidationError as e:
        details = [{"field": ".".join(str(p) for p in err["loc"]), "reason": err["msg"]} for err in e.errors()]
        raise AppError(422, "VALIDATION_ERROR", "실사 반영 설정이 올바르지 않습니다. 사유를 적어 주세요.", details) from None


@router.get("/sheet")  # 실사표 내려받기 (읽기만)
def sheet(user: CurrentUser, db: ReadDB, fmt: Annotated[Literal["csv", "xlsx"], Query(alias="format")]) -> Response:
    return service.sheet(user, db, fmt)  # 회사는 토큰에서


@router.post("/preview")  # 미리보기: 품목별 시스템 → 실제, 차이, 문제 행 (읽기만)
def preview(user: CurrentUser, db: DB, file: Annotated[UploadFile, File()]) -> dict:
    return {"data": service.preview(user.company_id, db, *read_upload(file))}


@router.post("", status_code=201)  # 반영: 차이 있는 품목만 조정 이력으로 한 트랜잭션에
def commit(user: CurrentUser, db: DB, file: Annotated[UploadFile, File()], options: Annotated[str, Form()]) -> dict:
    opts = parse_options(options)  # 파일을 읽기 전에 사유부터 검사 (422)
    data = service.commit(user.company_id, db, user.id, *read_upload(file), opts)  # 409·422 면 아무것도 쓰지 않는다
    db.commit()  # 요청 끝에 한 번만 확정 (잠금도 여기서 풀린다)
    return {"data": data}
