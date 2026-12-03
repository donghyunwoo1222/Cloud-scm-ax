"""안내 챗봇 경로 (#199). 관리자·담당자 모두 쓴다. 회사·사용자는 로그인 토큰에서만 가져온다."""

from fastapi import APIRouter  # 라우터

from app.auth.deps import CurrentUser  # 로그인 사용자
from app.db import DB  # 요청마다 DB 세션
from app.schemas.chat import (  # 피드백 모양, 질문 모양 (길이·개수 한도)
    ChatFeedbackRequest,
    ChatGuideRequest,
    ChatOrderRequest,
    ChatOrderToken,
    ChatToolsPick,
    ChatToolsRequest,
)
from app.services import (  # 안내서·한도·LLM 호출, 발주 초안, 조회 도구
    chat_guide,
    chat_order_web,
    chat_tools,
)

router = APIRouter(prefix="/chat/guide")  # 이 파일의 경로는 모두 /chat/guide 로 시작


@router.post("")  # 질문 하나에 답 하나 (LLM 을 부르므로 POST). 질문·답 글은 저장하지 않는다
def ask(body: ChatGuideRequest, user: CurrentUser, db: DB) -> dict:
    history = [turn.model_dump() for turn in body.history]
    return {"data": chat_guide.ask_guide(db, user.company_id, user.id, body.question, history)}


@router.post("/feedback")  # 답 하나에 "도움이 됐어요 / 아니에요" (숫자만 저장, LLM 안 부름)
def feedback(body: ChatFeedbackRequest, user: CurrentUser, db: DB) -> dict:
    return {"data": {"recorded": chat_guide.record_feedback(db, user.company_id, body.helpful)}}


@router.get("/toc")  # 안내서 목차 (읽기만, LLM 안 부름, 스위치가 꺼져도 응답)
def toc(user: CurrentUser) -> dict:
    return {"data": chat_guide.toc()}


tools_router = APIRouter(prefix="/chat/tools")  # 조회 도구 챗봇 (읽기 전용, 관리자·담당자 모두, 기본 꺼짐)


@tools_router.post("")  # 질문 하나 → 도구 하나 조회 (LLM 을 부르므로 POST). 안내 챗봇과 같은 요청 모양·같은 한도
def ask_tools(body: ChatToolsRequest, user: CurrentUser, db: DB) -> dict:
    history = [turn.model_dump() for turn in body.history]
    return {"data": chat_tools.ask_tools(db, user, body.question, history, with_guide=body.with_guide)}


@tools_router.post("/pick")  # 되묻기 후보 하나를 다시 조회한다(LLM 호출 없음)
def pick_tool(body: ChatToolsPick, user: CurrentUser, db: DB) -> dict:
    return {"data": chat_tools.pick_tool(db, user, body.pick)}


orders_router = APIRouter(prefix="/chat/orders")  # 챗봇 발주 초안 (초안만, 관리자·담당자 모두, 기본 꺼짐)


@orders_router.post("")  # 글 → 제안(요약·줄·만료·토큰). 아무것도 저장하지 않는다
def propose_order(body: ChatOrderRequest, user: CurrentUser, db: DB) -> dict:
    return {"data": chat_order_web.propose(db, user, body.question)}


@orders_router.post("/confirm")  # 토큰 → 발주 초안(DRAFT). 같은 토큰 두 번째는 ALREADY_DONE
def confirm_order(body: ChatOrderToken, user: CurrentUser, db: DB) -> dict:
    return {"data": chat_order_web.confirm(db, user, body.token)}


@orders_router.post("/cancel")  # 토큰 → 취소(이후 확정 불가)
def cancel_order(body: ChatOrderToken, user: CurrentUser, db: DB) -> dict:
    return {"data": chat_order_web.cancel(db, user, body.token)}
