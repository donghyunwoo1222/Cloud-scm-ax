"""개선 제안(점검) 경로 (#435). 관리자·담당자 모두 사용. 읽기만 하므로 commit 하지 않는다."""

from fastapi import APIRouter  # 라우터

from app.auth.deps import CurrentUser  # 로그인 사용자
from app.clock import seoul_today  # 서울 기준 오늘
from app.db import ReadDB  # 한 시점으로 읽는 조회 세션
from app.services import insights as insights_service  # 규칙 진단

router = APIRouter(prefix="/insights")


@router.get("")  # 진단 목록 (저장하지 않는다)
def get_insights(user: CurrentUser, db: ReadDB) -> dict:
    return {"data": insights_service.get_insights(user.company_id, db, seoul_today())}  # 회사는 토큰 사용자에게서
