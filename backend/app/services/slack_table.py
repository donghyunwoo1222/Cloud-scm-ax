"""슬랙 표(table) 블록 만들기와 '표가 거절되면 글 목록으로 다시 보내기' (#314 후속).

근거: https://docs.slack.dev/reference/block-kit/blocks/table-block/ — 칸은 {"type":"raw_text","text":...}, 한 메시지에 표 블록은 하나,
공식 한도는 100행·한 행 20칸. 전체 글자 1만 자 제한은 비공식이라 칸 글자를 잘라 훨씬 아래로 둔다(6행 × 칸 100자 × 20칸 이하).
이 모듈은 DB·슬랙을 쓰지 않는 순수 함수와, 보내는 함수를 받아 부르는 대체(fallback) 도우미뿐이다.
표 칸에는 호출하는 쪽이 넘긴 값만 들어간다(발주번호·공급업체 이름·납기 같은 기존 알림에 보이던 값). 단가·연락처는 넘기지 않는다.
"""

import logging  # 대체 보내기 한 줄 (오류 코드만)
from collections.abc import Callable  # 보내는 함수 타입

from slack_sdk.errors import SlackApiError  # 슬랙이 거절한 응답 (invalid_blocks 등)

log = logging.getLogger(__name__)

TABLE_ROWS = 5  # 표에 보이는 데이터 행 수(머리글 제외). 나머지는 '외 N건'으로 웹에 안내
MAX_COLS = 20  # 슬랙 공식 한 행 최대 칸 수
MAX_CELL = 100  # 칸 하나 글자 수 (전체 1만 자 제한에서 아주 멀리 떨어지게)
TEXT_MAX = 2900  # section 글 한도(3,000자)에서 여유


def _cell(value) -> dict:
    """칸 하나. 빈 값은 '-' (슬랙이 빈 칸을 거절할 수 있다). raw_text 라 & < > 를 바꾸지 않는다."""
    return {"type": "raw_text", "text": (str(value) if value not in (None, "") else "-")[:MAX_CELL]}


def table_block(headers: list[str], rows: list[list]) -> dict:
    """첫 행이 머리글인 표 블록. 데이터는 TABLE_ROWS 행까지만 넣는다. 예) 행 8개를 넘기면 머리글 1 + 데이터 5 = 6행."""
    width = min(len(headers), MAX_COLS)
    body = [[_cell(c) for c in row[:width]] for row in rows[:TABLE_ROWS]]
    return {"type": "table", "rows": [[_cell(h) for h in headers[:width]], *body]}


def section(text: str) -> dict:
    """글 블록 하나. text 는 호출하는 쪽에서 이미 & < > 를 바꿔 둔다."""
    return {"type": "section", "text": {"type": "mrkdwn", "text": text[:TEXT_MAX]}}


def table_message(intro: str, headers: list[str], rows: list[list], footer: str, buttons: list[dict] | None = None) -> list[dict]:
    """머리 글 → 표 → 맺음 글 → (있으면) 버튼 블록들. 표는 하나뿐이다."""
    return [section(intro), table_block(headers, rows), section(footer), *(buttons or [])]


def send_with_fallback(send: Callable[[list[dict] | None], None], primary: list[dict] | None, fallback: list[dict] | None) -> None:
    """send(blocks) 를 부른다. 표 블록(primary)이 슬랙에서 거절되면(SlackApiError) 글 목록(fallback)으로 한 번 더 보낸다.
    시간 초과 같은 다른 오류는 다시 보내지 않는다(이미 갔을 수 있어 두 통이 될 수 있다). 둘 다 실패하면 예외가 그대로 나간다.
    primary 가 없으면 fallback 만 보낸다."""
    if primary is None:
        return send(fallback)
    if primary == fallback:  # 다시 보내도 같은 내용이면 한 번만
        return send(primary)
    try:
        send(primary)
    except SlackApiError as exc:
        log.warning("slack_table outcome=TABLE_FALLBACK error=%s", exc.response.get("error"))  # 오류 코드만 남긴다
        send(fallback)
