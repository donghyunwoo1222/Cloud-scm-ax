"""입고 예정 일정 경로 (#424). 관리자·담당자 모두 사용. 읽기만 한다."""

from fastapi import APIRouter  # 라우터

from app.auth.deps import CurrentUser  # 로그인 사용자 (회사는 토큰에서만)
from app.clock import seoul_today  # 서울 기준 오늘
from app.db import ReadDB  # 한 시점으로 읽는 조회 세션
from app.services import receipt_schedule as schedule_service  # 입고 예정 묶음

router = APIRouter(prefix="/receipt-schedule")


@router.get("")
def get_receipt_schedule(user: CurrentUser, db: ReadDB) -> dict:
    return {"data": schedule_service.receipt_schedule(user.company_id, db, seoul_today())}
