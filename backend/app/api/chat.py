"""안내 챗봇 경로 (#199). 관리자·담당자 모두 쓴다. 회사·사용자는 로그인 토큰에서만 가져온다."""

from fastapi import APIRouter  # 라우터

from app.auth.deps import CurrentUser  # 로그인 사용자
from app.db import DB  # 요청마다 DB 세션
from app.schemas.chat import (  # 피드백 모양, 질문 모양 (길이·개수 한도)
    ChatFeedbackRequest,
    ChatGuideRequest,
)
from app.services import chat_guide, chat_tools  # 안내서·한도·LLM 호출, 조회 도구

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
def ask_tools(body: ChatGuideRequest, user: CurrentUser, db: DB) -> dict:
    history = [turn.model_dump() for turn in body.history]
    return {"data": chat_tools.ask_tools(db, user, body.question, history)}
