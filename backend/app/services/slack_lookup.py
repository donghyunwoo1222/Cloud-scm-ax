"""슬랙 DM 조회 (#248·#257 후속). 발주 문장이 아닌 질문을 웹 챗봇의 조회 도구(chat_tools.ask_tools)로 답한다.

의도 분류는 규칙(정규식·낱말)만 쓴다. 분류하려고 LLM 을 한 번 더 부르지 않는다:
  - 발주 모양(번호·수량·'전부'·'발주해')이 보이면 → 발주(기존 chat_order 그대로)
  - 아니고 조회 낱말(재고·판매·발주서·납기 등)이나 물음표가 있으면 → 조회
  - 둘 다 아니면 → 발주(기존 동작 그대로. 예: '안녕' 은 지금처럼 발주 해석으로 간다)
조회 안에서 어떤 도구를 쓸지는 ask_tools 의 LLM 이 도구 이름·인자만 고르고, 조회 결과는 LLM 에 다시 보내지 않는다.
권한·한도는 웹과 같다: 회사·사용자는 슬랙 연결 행에서만, 스위치·분당 한도·개인정보 차단·회사 하루 한도는 ask_tools 가 그대로 검사한다.
"""

import logging  # 사유 코드 한 줄
import re  # 발주 모양 찾기

from sqlalchemy import select  # 사용자 행 조회
from sqlalchemy.orm import Session  # DB 세션 타입

from app.config import settings  # APP_BASE_URL (사이트 링크)
from app.errors import AppError  # 한도·꺼짐·개인정보 차단 등 정해진 거절
from app.models import SlackLink, User  # 연결 행, 웹 사용자
from app.services import (  # 연결 조건 검사, 웹과 같은 조회 도구, 표 블록
    chat_order,
    chat_tools,
    slack_table,
)
from app.services.slack_digest import (
    _escape,  # 슬랙 글의 & < > 바꾸기 (표 칸은 raw_text 라 바꾸지 않는다)
)

log = logging.getLogger(__name__)

SHOW_ROWS = 5  # 슬랙에 보여 줄 최대 줄 수. 나머지는 사이트에서 (웹 표는 10줄)
# 발주 모양: '1번', '3개', '2박스', '5ea', '전부', '발주해/주문해', '초안'. 하나라도 있으면 발주로 본다
ORDER_LIKE = re.compile(r"\d+\s*(번|개|박스|ea)|전부|발주\s*해|주문\s*해|초안", re.IGNORECASE)
LOOKUP_WORDS = ("재고", "부족", "판매", "팔린", "입고", "출고", "이력", "발주서", "납기", "공급업체", "거래처", "리드타임",
                "추천", "현황", "조회", "목록", "건수", "몇 건", "알려", "보여")  # 조회 질문에 흔한 낱말
NOT_ALLOWED = "지금 계정으로는 조회할 수 없어요. 웹에 로그인해서 안내(예: 비밀번호 바꾸기)를 먼저 확인해 주세요."
LLM_DOWN = "지금은 자동 조회가 안 돼요. 웹에서 확인해 주세요."
TOOLS_OFF = "지금은 슬랙 조회를 쓸 수 없어요(회사에서 꺼 둠). 웹 화면에서 확인해 주세요."
SLACK_TEXT = {"LLM_UNAVAILABLE": LLM_DOWN, "CHAT_DISABLED": TOOLS_OFF}  # 오류 코드 → 슬랙용 문장 (없으면 웹 문장 그대로)
NO_PRICE = "단가·금액·연락처는 슬랙에 보여 주지 않아요. 웹에서 확인해 주세요."


def is_lookup(text: str) -> bool:
    """조회 질문이면 True. 예) '부족한 재고 알려줘' → True, '1번 3박스' → False, '부족한 재고 전부 발주해줘' → False."""
    t = text.strip()
    if ORDER_LIKE.search(t):  # 발주 모양이 먼저: 수량이 섞인 글은 지금처럼 발주로 (확인 버튼 전에는 아무것도 안 만든다)
        return False
    return "?" in t or "？" in t or any(word in t for word in LOOKUP_WORDS)


def _site(path: str) -> str | None:
    """https 웹 주소가 있을 때만 사이트 주소를 만든다(발주 결과 링크와 같은 규칙)."""
    base = settings.app_base_url
    return f"{base.rstrip('/')}{path}" if base.startswith("https://") else None


def _row(columns: list[dict], row: dict) -> str:
    """한 줄: 첫 칸은 그대로, 나머지는 '라벨 값'. 빈 값은 숨긴다. 예) '• 티셔츠 (TS-1) · 현재고 50 · 상태 부족'"""
    parts = []
    for i, col in enumerate(columns):
        value = row.get(col["key"])  # 허용 칸만 담긴 행(chat_tools._table 이 이미 걸렀다)
        if value in (None, ""):
            continue  # 빈 값 숨기기
        parts.append(str(value) if i == 0 else f"{col['label']} {value}")
    return "• " + " · ".join(parts)


def format_reply(reply: dict) -> str:
    """ask_tools 의 응답(dict) → 슬랙 글. 표는 SHOW_ROWS 줄만, 더 있으면 사이트 안내. 이스케이프는 보내는 쪽(_text_blocks)이 한다."""
    result = reply.get("result")
    if reply.get("kind") != "TOOL" or not result:  # 되묻기·안내·조회 불가: 서버의 고정 문장
        lines = [reply["message"]]
        if reply.get("candidates"):  # 후보 이름만. 슬랙에는 고르는 버튼이 없어 이름을 넣어 다시 물어 달라고 한다
            lines += [f"• {c}" for c in reply["candidates"][:SHOW_ROWS]]
            lines.append("위 이름 중 하나를 그대로 넣어 다시 물어봐 주세요.")
        return "\n".join(lines)
    rows = result["rows"][:SHOW_ROWS]
    lines = [f"*{result['title']}*", result["summary"], *(_row(result["columns"], r) for r in rows)]
    return "\n".join(lines + _tail(result, len(rows)))


def _tail(result: dict, shown: int) -> list[str]:
    """맺음 줄들: 못 보인 건수 또는 웹 링크, 그리고 단가 안내. 글 목록과 표 메시지가 함께 쓴다."""
    url = _site(result["link"])
    out = []
    if result["total"] > shown:  # 더 있으면 '더 보기는 사이트에서'
        out.append(f"나머지 {result['total'] - shown:,}건은 사이트에서 볼 수 있어요." + (f" {url}" if url else ""))
    elif url:
        out.append(f"웹에서 보기: {url}")
    out.append(NO_PRICE)
    return out


def table_blocks(reply: dict) -> list[dict] | None:
    """조회 답을 표 블록으로: 제목·요약 + 표(상위 SHOW_ROWS 행) + 맺음 글. 표로 보일 행이 없으면 None(글만 보낸다). 순수 함수."""
    result = reply.get("result")
    if reply.get("kind") != "TOOL" or not result or not result["rows"]:
        return None
    columns = result["columns"]
    rows = [[r.get(c["key"]) for c in columns] for r in result["rows"][:SHOW_ROWS]]  # 허용 칸만 담긴 행(chat_tools._table 이 이미 걸렀다)
    shown = min(len(rows), slack_table.TABLE_ROWS)  # 표가 실제로 그리는 행 수
    intro = _escape(f"*{result['title']}*\n{result['summary']}")
    return slack_table.table_message(intro, [c["label"] for c in columns], rows, _escape("\n".join(_tail(result, shown))))


def answer(db: Session, link: SlackLink, text: str) -> tuple[str, list[dict] | None]:
    """연결된 사람의 조회 질문에 답한다. (글, 표 블록 또는 None)을 돌려준다. 회사·사용자는 연결 행의 값만 쓴다(슬랙 본문의 값은 쓰지 않는다)."""
    if not chat_order._linked(db, link.company_id, link.user_id):  # 비활성·임시 비밀번호 사용자는 웹처럼 막는다(LLM 안 부름)
        log.info("slack_lookup outcome=NOT_ALLOWED company_id=%s user_id=%s", link.company_id, link.user_id)
        return NOT_ALLOWED, None
    user = db.scalar(select(User).where(User.id == link.user_id, User.company_id == link.company_id))  # 두 표의 회사가 같아야 한다
    try:
        reply = chat_tools.ask_tools(db, user, text, [])  # 웹 '데이터 조회'와 같은 함수·같은 한도·같은 통계
    except AppError as exc:  # 꺼짐·분당 한도·하루 한도·개인정보 차단·LLM 실패: 정해진 안내 문장(입력 글은 담기지 않는다)
        log.info("slack_lookup outcome=%s company_id=%s user_id=%s", exc.code, link.company_id, link.user_id)
        return SLACK_TEXT.get(exc.code, exc.message), None  # 웹 화면을 가리키는 문장은 슬랙에 맞게 바꾼다
    log.info("slack_lookup outcome=%s company_id=%s user_id=%s", reply["kind"], link.company_id, link.user_id)
    return format_reply(reply), table_blocks(reply)
