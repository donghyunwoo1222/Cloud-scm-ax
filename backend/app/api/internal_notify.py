"""외부 예약(GitHub Actions)이 부르는 내부 호출 경로 (#314). 로그인·쿠키 없이 공유 비밀 토큰이 유일한 열쇠다.

요청에서 회사·사용자 id 를 받지 않는다(본문 없음): 대상은 연결된 슬랙 연결 행에서만 정해진다.
토큰이 설정돼 있지 않거나 너무 짧으면 없는 경로처럼 404. 틀리면 401(어떤 이유로 틀렸는지 알리지 않는다).
상태를 바꾸는 호출이라 POST 만 둔다. 응답은 숫자(사유 코드별 건수)뿐이다.
속도 제한은 앱이 아니라 배포 플랫폼에서 건다.
"""

import hmac  # 상수 시간 비교 (맞춰 볼 때 걸리는 시간으로 토큰을 추측하지 못하게)
import logging  # 틀린 토큰 시도 한 줄 (토큰 값은 남기지 않는다)

from fastapi import APIRouter, Header, Response  # 라우터, 머리글 읽기, 응답 머리글

from app.clock import seoul_today  # 서울 기준 오늘
from app.config import settings  # INTERNAL_NOTIFY_TOKEN
from app.errors import AppError  # 공통 오류
from app.services import slack_notify  # 알림 묶음

router = APIRouter(prefix="/internal")
log = logging.getLogger(__name__)

MIN_TOKEN_LENGTH = 32  # 이보다 짧은 토큰은 추측당하기 쉬워 쓰지 않는다 (예: openssl rand -hex 32 → 64자)


@router.post("/slack/notify")
def notify(response: Response, authorization: str | None = Header(default=None)) -> dict:
    """Authorization: Bearer <토큰>. 동기 함수라 FastAPI 가 스레드에서 돌린다(슬랙 호출이 느려도 다른 요청을 막지 않는다)."""
    secret = settings.internal_notify_token.get_secret_value()
    if len(secret) < MIN_TOKEN_LENGTH:  # 미설정·너무 짧음 → 닫힘
        raise AppError(404, "NOT_FOUND", "요청한 경로를 찾을 수 없습니다.")
    given = authorization.removeprefix("Bearer ").strip() if authorization and authorization.startswith("Bearer ") else ""
    if not hmac.compare_digest(given.encode(), secret.encode()):  # 길이가 달라도 같은 방식으로 비교한다
        log.warning("internal_notify outcome=BAD_TOKEN")
        raise AppError(401, "UNAUTHORIZED", "인증에 실패했습니다.")
    response.headers["Cache-Control"] = "no-store"
    return {"data": slack_notify.send_all(seoul_today())}  # 예) {"SENT": 3, "ALREADY_SENT": 1}
