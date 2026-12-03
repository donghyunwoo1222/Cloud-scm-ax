"""챗봇 발주 초안(웹). 슬랙 채팅 발주(chat_order)와 같은 제안 → 확인 → 확정 흐름을 웹 채널(chat_order.WEB)로 부른다.

- 초안(DRAFT)만 만든다. 승인·발송·입고·취소(발주서)는 만들지 않는다. ADMIN·STAFF 모두 쓴다(웹 초안 만들기와 같은 권한).
- 스위치: CHAT_GUIDE_ENABLED 와 CHAT_ORDER_ENABLED 가 모두 켜져야 한다(제안·확정·취소 모두). LLM_* 스위치·한도도 그대로 적용된다.
- 제안만 LLM 을 부르므로 분당 한도·개인정보 차단·회사 하루 상한은 제안에만 건다(안내 챗봇·조회 도구와 같은 함수, 같은 횟수를 함께 센다).
- 통계(chat_daily_stats, 새 칸 없음): 제안 OK → answered, 고른 줄 없음·추천 없음 → not_found, LLM 실패 → failed. 확정·취소는 세지 않는다.
"""

from datetime import UTC, datetime  # 지금 시각 (토큰 만료)

from sqlalchemy.orm import Session  # DB 세션

from app.clock import seoul_today  # 서울 기준 오늘 (토큰 날짜·추천 계산)
from app.config import settings  # 스위치·한도
from app.errors import AppError  # 공통 오류
from app.models import User  # 로그인 사용자
from app.services import chat_guide, chat_order  # 한도·개인정보·통계, 채널 중립 제안·확정·취소


def now() -> datetime:
    return datetime.now(UTC)  # 테스트가 바꿔 끼워 만료를 흉내 낸다


def _check_enabled(company_id: int) -> None:
    if not (settings.chat_guide_enabled and settings.chat_order_enabled):
        raise chat_guide._disabled(company_id)


def _column(outcome: str) -> str:
    """제안 결과 코드 → chat_daily_stats 의 기존 칸."""
    if outcome == "OK":
        return "answered"
    return "failed" if outcome.startswith("LLM_") else "not_found"


def propose(db: Session, user: User, question: str) -> dict:
    """POST /chat/orders. 검사 순서는 조회 도구와 같다: 스위치 → 분당 한도 → 개인정보 → 회사 하루 상한 → 제안(LLM 1번)."""
    company_id = user.company_id  # 로그인 토큰의 회사만
    _check_enabled(company_id)
    today = seoul_today()
    if (wait := chat_guide.take_slot(user.id)) is not None:
        chat_guide.add(db, company_id, today, limited=1)
        raise AppError(429, "CHAT_RATE_LIMITED", f"질문이 너무 빨라요. {wait}초 뒤에 다시 물어봐 주세요.",
                       {"retry_after_seconds": wait})
    if found := chat_guide.pii_findings(question, []):
        chat_guide.add(db, company_id, today, blocked_pii=1)
        raise AppError(422, "CHAT_PII_BLOCKED",
                       "이메일·전화번호·주민등록번호로 보이는 내용이 있어 보내지 않았습니다. 지우고 다시 질문해 주세요.", found)
    if not chat_guide.reserve(db, company_id, today):
        chat_guide.add(db, company_id, today, limited=1)
        raise AppError(429, "CHAT_DAILY_LIMIT", "오늘 회사의 챗봇 질문 수를 모두 썼습니다. 메뉴의 화면에서 확인해 주세요.",
                       {"limit": settings.chat_guide_daily_per_company})
    outcome = "LLM_ERROR"  # 예상 못 한 오류로 끝나도 failed 로 센다
    try:
        reply = chat_order.propose(db, company_id, user.id, question, today, now(), chat_order.WEB)
        outcome = reply.outcome
    finally:
        db.rollback()  # 제안은 읽기만 한다. 세션이 깨졌어도 통계를 쓸 수 있게
        chat_guide.add(db, company_id, today, **{_column(outcome): 1})
    return {"outcome": reply.outcome, "message": reply.text, "lines": reply.lines,
            "token": reply.token, "expires_at": reply.expires_at, "excluded": reply.excluded, "truncated": reply.truncated}


def confirm(db: Session, user: User, token: str) -> dict:
    """POST /chat/orders/confirm. 토큰 검사·nonce·초안 생성은 chat_order.confirm 이 한 트랜잭션으로 한다."""
    _check_enabled(user.company_id)
    reply = chat_order.confirm(db, user.company_id, user.id, token, seoul_today(), now(), chat_order.WEB)
    return {"outcome": reply.outcome, "message": reply.text,
            "purchase_orders": [{"id": i, "po_number": n, "path": f"/purchase-orders/{i}"}
                                for i, n in zip(reply.po_ids, reply.po_numbers, strict=True)]}


def cancel(db: Session, user: User, token: str) -> dict:
    """POST /chat/orders/cancel. 같은 nonce 를 잡아 이후 확정이 안 되게 한다."""
    _check_enabled(user.company_id)
    reply = chat_order.cancel(db, user.company_id, user.id, token, chat_order.WEB)
    return {"outcome": reply.outcome, "message": reply.text}
