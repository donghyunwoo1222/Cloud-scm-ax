"""채팅으로 발주 초안 만들기 (#197 PR 5a). 채널 중립 서비스 계층: 슬랙을 모르고 글자·품목 목록·확인 토큰 문자열만 주고받는다.

흐름: propose(말 → 요약 + 확인 토큰) → confirm(토큰 → 초안 생성) 또는 cancel(토큰 → 취소).
  propose  : 오늘의 추천 목록(웹 추천 화면과 같은 계산)에 번호를 붙여 LLM 에게 "어느 번호를 몇 개" 로만 해석시킨다.
             LLM 의 제안은 서버가 모두 다시 검사한다(없는 번호·중복·0·음수·환산 나머지·상한·이미 초안). LLM 자유 글은 사용자에게 보이지 않는다.
  confirm  : 서명(HMAC)·사람·날짜·만료 확인 → 멱등 키(nonce) 잡기 → create_drafts(잠금·서버 재계산)를 같은 트랜잭션에서.
  cancel   : 같은 nonce 를 잡아 취소 뒤에는 확인이 안 되게 한다.
이 파일은 초안(DRAFT)만 만든다. 승인·발주는 웹에서 한다(승인은 관리자만).
권한: 웹 POST /recommendations/drafts 와 같다 — 활성 사용자, ADMIN·STAFF 모두, 임시 비밀번호를 바꾸기 전에는 불가. 더 넓게 열지 않는다.
LLM 에는 번호·품목명·색상·사이즈·규격·SKU·발주단위·환산계수·추천 수량과 사용자가 쓴 글만 보낸다(단가·공급업체·재고·사용자 이름·이메일 없음).
로그: 사유 코드·건수·번호만. 토큰·원문·슬랙 id 는 남기지 않는다.
돌려주는 글은 일반 글자다. 슬랙에 보낼 때 & < > 바꾸기는 어댑터가 한다.
"""

import base64  # 토큰을 글자로
import hashlib  # SHA-256
import hmac  # 서명
import json  # 토큰 내용
import logging  # 사유 코드 한 줄
import re  # 웹 기본 주소 모양 검사
import secrets  # 요청마다 다른 nonce
from collections import Counter  # 같은 번호가 두 번 나왔는지 세기
from collections.abc import Callable  # 채널별 사용 가능 검사 함수
from dataclasses import dataclass, field  # 돌려주는 값 묶음
from datetime import UTC, date, datetime, timedelta  # 날짜·시각
from typing import Literal  # 정해진 글자만

from pydantic import Field, StrictInt  # LLM 출력 칸 검사
from sqlalchemy import select  # 조회
from sqlalchemy.orm import Session  # DB 세션

from app.config import settings  # SECRET_KEY
from app.errors import AppError  # create_drafts 가 내는 오류
from app.models import Product, PurchaseOrder, PurchaseOrderItem, SlackLink, User  # 표
from app.schemas.common import MAX_QUANTITY  # 환산 후 수량 상한
from app.schemas.recommendations import DraftCreate, DraftItemIn  # create_drafts 입력
from app.services import idempotency, llm  # 중복 막기, LLM 공통 래퍼
from app.services.products import product_label  # 품목 표시(옵션 포함, 아침 DM 과 같은 함수)
from app.services.purchase_orders import FOREIGN_SUPPLIER  # 외화 공급업체 거절 코드 (#267)
from app.services.recommendations import create_drafts, list_recommendations  # 웹과 같은 추천·초안

log = logging.getLogger(__name__)

ENDPOINT = "slack:confirm"  # idempotency_keys endpoint (웹 경로·slack:event·slack:digest 와 겹치지 않는 이름)
MAX_LINES = 20  # 한 번에 다루는 품목 수 (후보도, 초안 줄도 최대 20)
MULTIPLE = 3  # 수량 상한 = 추천 발주단위 수 × 3 (예: 추천 2박스 → 최대 6박스)
CONFIRM_MINUTES = 30  # 확인 만료
MAX_TEXT = 500  # LLM 에 보내는 사용자 글 최대 글자 수

MSG_UNAVAILABLE = "지금은 자동 처리가 안 돼요. 웹에서 처리해 주세요."
MSG_NOT_LINKED = "슬랙 연결이 필요해요. 웹의 슬랙 연결 화면에서 먼저 연결해 주세요."
MSG_NO_ITEMS = "지금 발주를 검토할 품목이 없어요."
MSG_NO_LINES = "어떤 품목을 몇 개 발주할지 알아듣지 못했어요. 예: '1번 3박스' 또는 '전부'. 자세한 입력법은 '도움말'을 보내 주세요."
MSG_INVALID = "확인 정보가 올바르지 않아요. 처음부터 다시 요청해 주세요."
MSG_WRONG_USER = "요청한 사람만 확인할 수 있어요."
MSG_EXPIRED = "확인 시간이 지났어요. 처음부터 다시 요청해 주세요."
MSG_DONE = "이미 처리된 요청이에요."
MSG_CHANGED = "품목 정보가 바뀌었어요. 처음부터 다시 요청해 주세요."
MSG_MADE_WEB = "발주 초안을 만들었어요. 승인된 발주가 아니라 초안이에요. 승인은 발주서 화면에서 관리자가 해요."
MSG_IN_ORDER = "이미 작성 중이거나 승인된 발주서에 있는 품목이 있어 초안을 만들지 않았어요. 발주서 화면에서 확인해 주세요."  # 웹 확정 차단 (BLOCKED_ALREADY_IN_ORDER·DUPLICATE_ITEM)
MSG_BLOCKED = "지금은 초안을 만들 수 없어요. 웹의 발주 추천 화면에서 확인해 주세요."
NOTE = {  # 건너뛴 줄의 사유 (LLM 글이 아니라 고정 문장)
    "UNKNOWN_NUMBER": "목록에 없는 번호예요",
    "DUPLICATE": "같은 번호가 여러 번 있어 건너뛰었어요",
    "BAD_QUANTITY": "수량이 올바르지 않아요",
    "NOT_DIVISIBLE": "박스 품목이에요. 3박스처럼 박스 수로 보내 주세요",  # 낱개 수가 박스 입수로 나누어떨어지지 않을 때(예: 250개, 1박스=100개)
    "TOO_MANY": "추천 수량의 3배를 넘어요",
    "ALREADY_DRAFT": "이미 작성 중 발주서에 있어요",
    "ALREADY_APPROVED": "이미 승인된 발주서에 있어 제외했어요",  # 웹만 (skip_approved)
}


@dataclass
class Reply:
    """어댑터에 내주는 값. text 는 보여 줄 글, token 이 있으면 [확인]·[취소] 버튼에 실을 값, po_ids 는 만든 발주서,
    outcome 은 사유 코드(OK·WRONG_USER·ALREADY_DONE 등). 어댑터는 문구가 아니라 이 코드로 분기한다(문구를 바꿔도 동작이 안 깨진다)."""

    text: str
    token: str | None = None
    po_ids: list[int] = field(default_factory=list)
    outcome: str = ""
    lines: list[dict] = field(default_factory=list)  # 제안한 줄 {n, product, quantity, warning?}. 웹 확인 카드용
    expires_at: datetime | None = None  # 토큰 만료 시각(웹 확인 카드용)
    po_numbers: list[str] = field(default_factory=list)  # 만든 발주서 번호(po_ids 와 같은 순서)
    excluded: list[dict] = field(default_factory=list)  # 제외한 줄 {n, label, reason_code}
    truncated: dict[str, int] | None = None  # 추천 후보 수가 상한을 넘으면 {total, shown}


class _Line(llm.LLMOutput):
    n: StrictInt  # 후보 번호 (1부터)
    amount: StrictInt | None = None  # 수량. 없으면 추천 수량
    unit: Literal["order", "base"] = "order"  # order = 발주단위(예: 박스), base = 기본단위(예: 개)


class _Parsed(llm.LLMOutput):
    lines: list[_Line] = Field(max_length=100)  # 서버가 다시 걸러서 최대 MAX_LINES 가 된다


llm.PROMPTS["slack_order"] = (
    "사용자가 쓴 발주 요청을 해석해라. 데이터의 items 는 번호(n)가 붙은 발주 추천 목록이고 message 는 사용자가 쓴 글이다. "
    "사용자는 번호나 품목 이름(name·color·size·spec·sku)으로 품목을 말한다. "
    "사용자가 고른 품목마다 lines 에 {n, amount, unit} 을 넣어라. n 은 items 의 번호만 쓴다. "
    "수량을 말하지 않았으면 amount 는 null. 수량을 발주단위(예: 박스)로 말했으면 unit 은 order, 낱개 등 기본단위로 말했으면 base. "
    "'전부'면 모든 번호를 넣는다. 알아듣지 못하면 lines 를 비워라. 목록에 없는 품목을 만들거나 다른 일을 하지 마라."
)


def _linked(db: Session, company_id: int, user_id: int) -> bool:
    """슬랙 연결이 끝났고, 활성 사용자이며, 임시 비밀번호를 이미 바꿨는지(웹 초안 만들기와 같은 조건). 회사는 두 표 모두에서 맞아야 한다."""
    return db.scalar(
        select(SlackLink.id)
        .join(User, (User.id == SlackLink.user_id) & (User.company_id == SlackLink.company_id))
        .where(SlackLink.company_id == company_id, SlackLink.user_id == user_id, SlackLink.linked_at.is_not(None),
               User.is_active.is_(True), User.must_change_password.is_(False))
    ) is not None


def _active_user(db: Session, company_id: int, user_id: int) -> bool:
    """웹 채널: 같은 회사의 활성 사용자이고 임시 비밀번호를 이미 바꿨는지. CurrentUser 가 이미 막지만 확정 때 DB 로 다시 본다."""
    return db.scalar(select(User.id).where(User.id == user_id, User.company_id == company_id,
                                           User.is_active.is_(True), User.must_change_password.is_(False))) is not None


@dataclass(frozen=True)
class Channel:
    """채널마다 다른 부분만 모은다. 제안·확정·취소의 검사 규칙(번호·수량·토큰·nonce)은 모든 채널이 같다."""

    name: str  # 로그 머리말이자 LLM 목적(purpose) 이름
    endpoint: str  # idempotency_keys endpoint. 채널마다 달라 nonce 가 서로 섞이지 않는다
    sign_prefix: str  # 토큰 서명 용도 접두어. 다르면 한 채널의 토큰을 다른 채널에서 못 쓴다
    allowed: Callable[[Session, int, int], bool]  # 이 채널에서 쓸 수 있는 사용자인지
    msg_not_allowed: str  # allowed 가 거절했을 때 문장
    msg_no_lines: str  # 고른 줄이 하나도 없을 때 문장
    llm_fields: tuple[str, ...]  # 후보마다 LLM 에 보내는 칸
    msg_all_in_order: str = ""  # 추천 후보가 전부 이미 발주서에 있어 고를 게 없을 때 문장. 빈 글이면 쓰지 않는다(슬랙은 기존 문장 그대로)
    skip_approved: bool = False  # True 면 승인됨(APPROVED) 발주서에 든 품목을 제안에서 빼고 확정에서 다시 막는다. 슬랙은 False(동작 그대로)


SLACK = Channel("slack_order", ENDPOINT, "chat-order", _linked, MSG_NOT_LINKED, MSG_NO_LINES,
                ("n", "name", "color", "size", "spec", "sku", "order_unit", "unit_factor", "recommended_units"))
WEB = Channel("web_order", "web:chat-order", "chat-order-web", _active_user,
              "지금 계정으로는 발주 초안을 만들 수 없어요.",
              "어떤 품목을 몇 개 발주할지 알아듣지 못했어요. 예: '1번 3박스, 2번 빼고' 또는 '전부'.",
              ("n", "name", "sku", "order_unit", "unit", "recommended_units"),
          msg_all_in_order="추천 품목이 모두 이미 발주서에 있어서 새로 만들 게 없어요.",
          skip_approved=True)  # 웹: 번호·품목명·SKU·추천 수량·단위만, 이미 발주서에 든 품목은 거른다
llm.PROMPTS[WEB.name] = llm.PROMPTS["slack_order"]  # 같은 지시문. 로그의 purpose 만 다르다


def _out(action: str, outcome: str, company_id: int, user_id: int, items: int = 0, po_ids: list[int] | None = None,
         channel: Channel | None = None) -> None:
    log.info("%s action=%s outcome=%s company_id=%s user_id=%s items=%s po_ids=%s", (channel or SLACK).name,
             action, outcome, company_id, user_id, items, po_ids or [])


# ----- 확인 토큰: base64(내용).HMAC 서명. 새 환경변수 없이 SECRET_KEY 를 쓰고, 용도 접두어로 다른 해시·다른 채널과 섞이지 않게 한다 -----

def _sign(body: str, prefix: str = "chat-order") -> str:
    return hmac.new(settings.secret_key.encode(), f"{prefix}:{body}".encode(), hashlib.sha256).hexdigest()


def _seal(content: dict, prefix: str = "chat-order") -> str:
    body = base64.urlsafe_b64encode(json.dumps(content, separators=(",", ":")).encode()).decode().rstrip("=")
    return f"{body}.{_sign(body, prefix)}"


def _open(token: str, prefix: str = "chat-order") -> dict | None:
    """서명이 맞고 모양이 올바르면 내용, 아니면 None. 비교는 compare_digest(시간 차로 추측 못 하게)."""
    try:
        body, sig = token.split(".")
        if not hmac.compare_digest(_sign(body, prefix), sig):
            return None
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        ok = (isinstance(data, dict) and all(type(data.get(k)) is int for k in ("u", "c", "exp")) and isinstance(data.get("day"), str)
              and isinstance(data.get("nonce"), str) and isinstance(data.get("items"), list) and 0 < len(data["items"]) <= MAX_LINES
              and all(isinstance(i, list) and len(i) == 3 and all(type(x) is int for x in i) for i in data["items"]))
        return data if ok else None
    except Exception:  # noqa: BLE001  깨진 글자는 모두 위조로 본다
        return None


def _aware(at: datetime) -> None:
    """시간대 없는 시각은 서버 지역 시각으로 잘못 읽혀 만료가 어긋난다. 호출한 쪽 실수이므로 바로 알린다."""
    if at.tzinfo is None:
        raise ValueError("at 은 시간대가 있는 시각이어야 합니다 (예: datetime.now(UTC))")


def _label(item: dict) -> str:
    """추천 항목(dict)의 품목 표시: '기본 티셔츠 · 검정 / M (TS-BK-M)'."""
    return product_label(item["product_name"], item["product_sku"], item["color"], item["size"], item["spec"])


def _shown(item: dict, units: int) -> str:
    """'3 박스(300개)' 또는 '160개'."""
    base = units * item["unit_factor"]
    return f"{units:,} {item['order_unit']}({base:,}{item['unit']})" if item["unit_factor"] > 1 else f"{base:,}{item['unit']}"


def _moq_warning(item: dict, units: int) -> str:
    """최소 주문량보다 적으면 안내만 붙인다(막지 않는다). 웹(#194)과 같은 기준: 발주단위 수 < 최소 주문량, 단위는 발주단위(박스 없으면 재고 단위)."""
    moq = item["min_order_units"]
    return f" ⚠ 최소 주문량 {moq:,}{item['order_unit']}보다 적어요" if moq is not None and units < moq else ""


def propose(db: Session, company_id: int, user_id: int, text: str, today: date, at: datetime,
            channel: Channel = SLACK) -> Reply:
    """사용자가 쓴 글 → 요약 글 + 확인 토큰. 아무것도 저장하지 않는다. company_id·user_id 는 슬랙 연결 행(웹은 로그인 토큰)에서 온 값만 넘긴다."""
    _aware(at)
    if not channel.allowed(db, company_id, user_id):
        _out("PROPOSE", "NOT_LINKED", company_id, user_id, channel=channel)
        return Reply(channel.msg_not_allowed, outcome="NOT_LINKED")  # LLM 을 부르지 않는다
    items = list_recommendations(company_id, db, today)["items"]
    if not items:
        _out("PROPOSE", "NO_ITEMS", company_id, user_id, channel=channel)
        return Reply(MSG_NO_ITEMS, outcome="NO_ITEMS")  # LLM 을 부르지 않는다
    cands = items[:MAX_LINES]  # 번호 n = 위치 + 1 (웹 목록 순서)
    data = {"message": text[:MAX_TEXT], "items": [
        {k: v for k, v in {"n": n, "name": c["product_name"], "color": c["color"], "size": c["size"], "spec": c["spec"],
                           "sku": c["product_sku"], "order_unit": c["order_unit"], "unit": c["unit"],
                           "unit_factor": c["unit_factor"], "recommended_units": c["recommended_order_units"]}.items()
         if k in channel.llm_fields}  # 채널이 허용한 칸만 (순서는 그대로)
        for n, c in enumerate(cands, 1)]}
    db.rollback()  # 후보를 다 읽었다(읽기만 했다). LLM 을 기다리는 최대 20초 동안 DB 연결을 붙잡지 않게 돌려준다. 이 뒤로 db 를 쓰지 않는다
    try:
        parsed = llm.ask(company_id, channel.name, data, _Parsed)
    except llm.LLMUnavailable as exc:  # 한도·꺼짐·시간 초과·응답 오류 모두 같은 한 문장
        _out("PROPOSE", f"LLM_{exc.reason}", company_id, user_id, channel=channel)
        return Reply(MSG_UNAVAILABLE, outcome=f"LLM_{exc.reason}")

    repeated = {n for n, count in Counter(line.n for line in parsed.lines).items() if count > 1}  # 같은 번호가 둘이면 어느 쪽인지 알 수 없다
    picked: list[tuple[dict, int, int]] = []  # (후보, 발주단위 수, 번호)
    skipped = [(n, "DUPLICATE") for n in sorted(repeated)]  # 번호마다 한 번만 알린다
    for line in parsed.lines:
        reason = None
        if line.n in repeated:
            continue
        if not 1 <= line.n <= len(cands):
            reason = "UNKNOWN_NUMBER"
        else:
            item = cands[line.n - 1]
            factor, rec = item["unit_factor"], item["recommended_order_units"]
            if item["draft"]:
                reason = "ALREADY_DRAFT"
            elif channel.skip_approved and item["approved"]:  # 추천 화면이 쓰는 approved_by_product 결과 (list_recommendations 가 붙여 준다)
                reason = "ALREADY_APPROVED"
            elif line.amount is None:
                units = rec
            elif line.amount <= 0:
                reason = "BAD_QUANTITY"
            elif line.unit == "base" and line.amount % factor:
                reason = "NOT_DIVISIBLE"  # 예: 250개, 1박스=100 → 나머지 50
            else:
                units = line.amount // factor if line.unit == "base" else line.amount
            if reason is None and (units > rec * MULTIPLE or units * factor > MAX_QUANTITY):
                reason = "TOO_MANY"
            if reason is None:
                picked.append((item, units, line.n))
        if reason:
            skipped.append((line.n, reason))
    excluded, notes = [], []
    for n, reason in skipped:
        label = _label(cands[n - 1]) if 1 <= n <= len(cands) else None
        excluded.append({"n": n, "label": label, "reason_code": reason})
        size = ""  # #248: 박스 입수를 같이 보여 줘 박스 수로 바로 고쳐 보낼 수 있게 (예: 1박스=100개)
        if reason == "NOT_DIVISIBLE":
            c = cands[n - 1]
            size = f" (1{c['order_unit']}={c['unit_factor']:,}{c['unit']})"
        notes.append(f"{n}번{' ' + label if label is not None else ''}: {NOTE[reason]}{size}")
    truncated = {"total": len(items), "shown": len(cands)} if len(items) > len(cands) else None
    if not picked:
        _out("PROPOSE", "NO_LINES", company_id, user_id, channel=channel)
        all_in_order = bool(channel.msg_all_in_order) and all(c["draft"] or (channel.skip_approved and c["approved"]) for c in items)  # 추천 전체가 전부 이미 발주서에 있음
        return Reply("\n".join([channel.msg_all_in_order if all_in_order else channel.msg_no_lines, *notes]),
                     outcome="NO_LINES", excluded=excluded, truncated=truncated)

    exp = int((at + timedelta(minutes=CONFIRM_MINUTES)).timestamp())
    token = _seal({"u": user_id, "c": company_id, "day": today.isoformat(), "exp": exp,
                   "nonce": secrets.token_urlsafe(12), "items": [[c["product_id"], units, c["unit_factor"]] for c, units, _ in picked]},
                  channel.sign_prefix)
    text_lines = ["이대로 발주 초안을 만들까요? (아직 만들지 않았어요)"]
    lines = []
    for c, units, n in picked:
        product, quantity, warning = _label(c), _shown(c, units), _moq_warning(c, units)
        line = {"n": n, "product": product, "quantity": quantity}
        if warning:
            line["warning"] = warning.lstrip()  # 기존 글의 구분 공백 없이 경고 문장만 준다
        lines.append(line)
        text_lines.append(f"• {product} — {quantity}{warning}")
    text_lines.extend(notes)
    if truncated:
        text_lines.append(f"추천 {len(items):,}개 중 앞 {len(cands)}개만 다뤄요. 나머지는 웹에서 확인해 주세요.")
    _out("PROPOSE", "OK", company_id, user_id, len(picked), channel=channel)
    return Reply("\n".join(text_lines), token, outcome="OK", expires_at=datetime.fromtimestamp(exp, UTC),
                 lines=lines, excluded=excluded, truncated=truncated)


def _check(db: Session, company_id: int, user_id: int, token: str, today: date | None, at: datetime | None, action: str,
           channel: Channel = SLACK) -> tuple[dict | None, Reply | None]:
    """confirm·cancel 공통 앞검사: 서명 → 같은 사람 → (확인만) 날짜·만료 → 아직 연결·활성. 통과하면 (내용, None), 아니면 (None, 안내)."""
    data = _open(token, channel.sign_prefix)
    if data is None:
        _out(action, "INVALID_TOKEN", company_id, user_id, channel=channel)
        return None, Reply(MSG_INVALID, outcome="INVALID_TOKEN")
    if (data["c"], data["u"]) != (company_id, user_id):  # 다른 사람이 눌렀다. nonce 는 건드리지 않는다
        _out(action, "WRONG_USER", company_id, user_id, channel=channel)
        return None, Reply(MSG_WRONG_USER, outcome="WRONG_USER")
    if today is not None and (data["day"] != today.isoformat() or at.timestamp() >= data["exp"]):  # 서울 날짜가 바뀌었거나 30분 지남
        _out(action, "EXPIRED", company_id, user_id, channel=channel)
        return None, Reply(MSG_EXPIRED, outcome="EXPIRED")
    if not channel.allowed(db, company_id, user_id):  # 그사이 연결 해제·비활성
        _out(action, "NOT_LINKED", company_id, user_id, channel=channel)
        return None, Reply(channel.msg_not_allowed, outcome="NOT_LINKED")
    return data, None


def confirm(db: Session, company_id: int, user_id: int, token: str, today: date, at: datetime,
            channel: Channel = SLACK) -> Reply:
    """[확인] 버튼: 토큰 속 품목으로 초안을 만든다. 성공은 commit, 막힌 경우(AppError·마스터 변경)는 rollback 후 안내 글을 돌려준다(멱등 키와 초안이 한 트랜잭션).
    그 밖의 예외도 rollback 한 뒤 그대로 다시 올려, 키와 반쪽 발주서가 세션에 남지 않는다."""
    _aware(at)
    data, early = _check(db, company_id, user_id, token, today, at, "CONFIRM", channel)
    if early:
        return early
    try:  # 키 잡기부터 commit 까지 어떤 예외가 나도 rollback 한다(키와 반쪽 발주서가 세션에 남지 않게)
        if not idempotency.claim(db, company_id, channel.endpoint, data["nonce"]):  # 같은 토큰 두 번째 클릭, 또는 취소한 뒤
            db.rollback()
            _out("CONFIRM", "ALREADY_DONE", company_id, user_id, channel=channel)
            return Reply(MSG_DONE, outcome="ALREADY_DONE")
        lines = {pid: (units, factor) for pid, units, factor in data["items"]}
        prods = {p.id: p for p in db.scalars(select(Product).where(
            Product.company_id == company_id, Product.id.in_(lines)))}  # 회사 조건: 다른 회사 품목은 안 보인다
        boxes = {pid: p.units_per_box for pid, p in prods.items()}
        if set(boxes) != set(lines) or any((boxes[pid] or 1) != factor for pid, (_, factor) in lines.items()):
            raise _Changed
        results = create_drafts(company_id, db, user_id, today, DraftCreate(items=[  # created_by = 누른 사람. 잠금·추천 재계산은 여기서
            DraftItemIn(product_id=pid, box_quantity=units) if boxes[pid] is not None else DraftItemIn(product_id=pid, quantity=units)
            for pid, (units, _) in lines.items()], confirm_warnings=True))  # [확인] 버튼이 이미 사람의 확인이다. 승인됨 겹침은 아래 skip_approved 가 따로 본다
        orders = [order for order, _ in results]
        made = db.execute(select(PurchaseOrderItem).where(
            PurchaseOrderItem.company_id == company_id, PurchaseOrderItem.purchase_order_id.in_([o.id for o in orders]),
            PurchaseOrderItem.product_id.in_(lines)).order_by(PurchaseOrderItem.id)).scalars().all()
        if len(made) != len(lines) or any(m.quantity != lines[m.product_id][0] * lines[m.product_id][1] for m in made):  # 잠근 뒤 값이 승인한 수량과 같은지
            raise _Changed
        if channel.skip_approved:  # 잠금을 잡은 채(commit 전, 사실상 승인됨 검사: 작성 중 중복은 create_drafts 가 이미 막는다 — 안전망) 같은 품목이 만든 줄 말고 다른 작성 중·승인됨 발주서에 있는지 다시 본다
            clash = db.scalar(select(PurchaseOrderItem.id).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id).where(
                PurchaseOrder.company_id == company_id, PurchaseOrderItem.company_id == company_id,
                PurchaseOrder.status.in_(("DRAFT", "APPROVED")), PurchaseOrderItem.product_id.in_(lines),
                PurchaseOrderItem.id.not_in([m.id for m in made])).limit(1))
            if clash is not None:
                raise AppError(409, "ALREADY_IN_ORDER", MSG_IN_ORDER)  # 아래 except 가 초안·멱등 키를 되돌린다
        text = _made_text(orders, made, prods) if channel is SLACK else MSG_MADE_WEB  # 웹은 번호·링크를 칸으로 따로 준다. 새로 만든 줄과 품목 마스터에서만 만든다(사용자 글·토큰 내용은 되풀이하지 않는다). commit 전에 만든다
        db.commit()
    except _Changed:
        db.rollback()  # 멱등 키도 취소
        _out("CONFIRM", "CHANGED", company_id, user_id, len(lines), channel=channel)
        return Reply(MSG_CHANGED, outcome="CHANGED")
    except AppError as exc:  # 더 이상 추천 대상이 아님·비활성·이미 초안 등
        db.rollback()
        _out("CONFIRM", f"BLOCKED_{exc.code}", company_id, user_id, len(lines), channel=channel)
        text = (exc.message if exc.code == FOREIGN_SUPPLIER
                else MSG_IN_ORDER if channel.skip_approved and exc.code in ("ALREADY_IN_ORDER", "DUPLICATE_ITEM") else MSG_BLOCKED)  # 외화 업체는 업체 이름과 직접 작성 안내를 그대로 (#267, 고정 문장이라 사용자 글이 아니다)
        return Reply(text, outcome=f"BLOCKED_{exc.code}")
    except Exception:
        db.rollback()  # 예상 못 한 오류: 되돌리고 부르는 쪽(어댑터)이 알 수 있게 그대로 올린다
        raise
    po_ids = [o.id for o in orders]
    _out("CONFIRM", "OK", company_id, user_id, len(lines), po_ids, channel=channel)
    return Reply(text, po_ids=po_ids, outcome="OK", po_numbers=[o.po_number for o in orders])


LINK_BASE = re.compile(r"https://[^\s|<>&]+")  # 링크를 깨는 문자(공백 | < > &)가 없는 https 주소만(아침 요약과 같은 https 규칙)
MAX_PO_LINKS = 5  # 결과에 발주서 상세 주소를 적는 최대 장수. 넘치면 "외 N건"(목록 링크는 어댑터가 글 끝에 붙인다)


def _made_text(orders: list, made: list, prods: dict) -> str:
    """결과 문구: 발주서 번호별로 '• 품목 표시 — 수량'. 단가·공급업체·이메일은 넣지 않는다. 박스 품목은 요약과 같은 표기(3 박스(300개)).
    웹 주소가 https 면 번호 옆에 발주서 상세 주소(/purchase-orders/정수 id)를 적는다. 슬랙이 주소를 알아서 링크로 바꾼다. 토큰·회사·사용자 값은 넣지 않는다."""
    base = settings.app_base_url.rstrip("/")
    linked = LINK_BASE.fullmatch(base) is not None
    out = ["발주 초안을 만들었어요. 승인된 발주가 아니라 초안이에요."]
    for n, order in enumerate(orders):
        out.append(f"{order.po_number} {base}/purchase-orders/{int(order.id)}" if linked and n < MAX_PO_LINKS else order.po_number)
        for m in made:
            if m.purchase_order_id != order.id:
                continue
            p = prods[m.product_id]
            factor = m.units_per_box or 1  # 발주 당시 입수 스냅샷(없으면 낱개)
            shown = _shown({"unit_factor": factor, "order_unit": m.order_unit, "unit": p.unit}, m.quantity // factor)
            out.append(f"• {product_label(p.name, p.sku, p.color, p.size, p.spec)} — {shown}")
    if linked and len(orders) > MAX_PO_LINKS:
        out.append(f"외 {len(orders) - MAX_PO_LINKS:,}건은 아래 웹 목록에서 확인해 주세요.")
    out.append("승인과 발주는 웹에서 해 주세요.")
    return "\n".join(out)


class _Changed(Exception):
    """승인한 내용과 지금 마스터가 달라졌다."""


def cancel(db: Session, company_id: int, user_id: int, token: str, channel: Channel = SLACK) -> Reply:
    """[취소] 버튼: 같은 nonce 를 잡아 이후 [확인]이 안 되게 한다. 이미 처리됐으면 안내만."""
    data, early = _check(db, company_id, user_id, token, None, None, "CANCEL", channel)
    if early:
        return early
    try:
        if not idempotency.claim(db, company_id, channel.endpoint, data["nonce"]):
            db.rollback()
            _out("CANCEL", "ALREADY_DONE", company_id, user_id, channel=channel)
            return Reply(MSG_DONE, outcome="ALREADY_DONE")
        db.commit()
    except Exception:
        db.rollback()  # 예상 못 한 오류: 되돌리고 그대로 올린다
        raise
    _out("CANCEL", "OK", company_id, user_id, channel=channel)
    return Reply("취소했어요. 아무것도 만들지 않았어요.", outcome="OK")
