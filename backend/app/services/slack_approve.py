"""슬랙 승인 대기 알림의 [승인] 버튼 (#314 슬랙 4단계). 승인 자체는 웹과 같은 purchase_orders.change_status 가 한다.

버튼 value 에는 발주번호만 넣는다. 회사·사용자·권한은 누를 때 서버가 slack_links → users 로 다시 찾는다(버튼 값은 믿지 않는다).
권한 검사 순서: 연결된 사용자(slack_events) → 사용자 활성·같은 회사·비밀번호 변경 완료·관리자(_admin) → 그 회사의 발주번호
            → change_status(발주서 잠금 → DRAFT 인지 → 비활성 업체·품목 → 외화 환율 → 승인 기록).
두 번 누름·재전송: 발주서 행을 잠근 뒤 상태를 보므로 두 번째는 409 INVALID_STATUS → '이미 처리됨' 안내. 승인은 한 번만 된다.
변경 이력: status 행의 reason 칸에 VIA_SLACK 을 적어 웹 승인(reason 비움)과 구분한다(표·열 추가 없음).
슬랙 글에는 발주번호·안내 문장만 넣는다(단가·금액·연락처·메일 주소 없음).
"""

from sqlalchemy import select  # 발주번호로 발주서 찾기
from sqlalchemy.orm import Session  # DB 세션 타입

from app.errors import AppError  # change_status 가 내는 업무 오류
from app.models import PurchaseOrder, SlackLink, User  # 발주서, 슬랙 연결, 사용자
from app.services import purchase_orders as po_service  # 웹 승인과 같은 함수
from app.services.po_states import STATUS_NAMES  # 한국어 상태 이름

APPROVE_ID = "po_approve"  # 버튼 action_id
VIA_SLACK = "슬랙에서 승인"  # 변경 이력 status 행의 reason (웹 승인은 비어 있다)
BLOCK_TEXT_MAX = 2900  # section 글 한도(슬랙 3,000자)에서 여유
NOT_ADMIN = "승인은 관리자만 할 수 있어요. 관리자에게 요청해 주세요."
NOT_FOUND = "발주서를 찾을 수 없어요. 웹의 '발주서' 화면에서 확인해 주세요."
ALREADY = "{n} 발주서는 이미 처리됐어요(지금 상태: {s}). 웹에서 확인해 주세요."
APPROVED = "✅ {n} 발주서를 승인했어요. 발주(공급업체에 보내기)는 웹의 '발주서' 화면에서 해 주세요."
BLOCKED = "{n} 발주서를 승인하지 못했어요. {m} 웹에서 고친 뒤 승인해 주세요."


def approval_blocks(text: str, numbers: list[str]) -> list[dict] | None:
    """알림 글(이미 이스케이프됨) + 발주번호마다 [승인] 버튼 한 줄. 글이 한 블록에 안 들어가면 None(버튼 없이 글만 보낸다)."""
    if len(text) > BLOCK_TEXT_MAX:
        return None
    blocks: list[dict] = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
    for number in numbers:  # 버튼마다 actions 블록 하나: 결과가 나오면 그 줄만 바꾼다
        blocks.append({"type": "actions", "elements": [{
            "type": "button", "action_id": APPROVE_ID, "style": "primary", "value": number,  # value = 발주번호만
            "text": {"type": "plain_text", "text": f"승인 {number}"[:75]},  # 버튼 글 한도 75자
            "confirm": {  # 누르면 슬랙이 먼저 확인 대화상자를 띄운다(실수로 누름 방지)
                "title": {"type": "plain_text", "text": "발주서 승인"},
                "text": {"type": "plain_text", "text": f"{number} 정말 승인할까요? 승인 뒤에는 웹에서 발주합니다."[:300]},
                "confirm": {"type": "plain_text", "text": "승인"},
                "deny": {"type": "plain_text", "text": "그만두기"},
            },
        }]})
    return blocks


def replace_button(blocks, number: str, escaped: str) -> list[dict] | None:
    """원래 메시지 블록에서 이 발주번호의 [승인] 줄만 결과 문구로 바꾼다(다른 발주서 버튼은 그대로). 해당 줄이 없으면 None."""
    out, found = [], False
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict):
            continue  # 모양이 다른 값은 버린다
        elements = block.get("elements") if block.get("type") == "actions" else None
        if isinstance(elements, list) and any(isinstance(e, dict) and e.get("value") == number for e in elements):
            out.append({"type": "section", "text": {"type": "mrkdwn", "text": escaped}})  # 버튼 자리에 결과
            found = True
        else:
            out.append(block)
    return out if found else None


def _admin(db: Session, link: SlackLink) -> User | None:
    """웹의 AdminUser 와 같은 조건: 활성·연결 행과 같은 회사·임시 비밀번호 변경 완료·관리자. 아니면 None."""
    user = db.get(User, link.user_id)
    ok = (user is not None and user.is_active and user.company_id == link.company_id
          and not user.must_change_password and user.role == "ADMIN")
    return user if ok else None


def approve(db: Session, link: SlackLink, number: str) -> tuple[str, str]:
    """[승인] 한 번. (사유 코드, 안내 글)을 돌려준다. 성공이면 확정(commit), 실패면 되돌린다(rollback).
    사유 코드: APPROVED / ALREADY_DONE(이미 처리됨) / NOT_FOUND / FORBIDDEN / BLOCKED(비활성·환율 등 웹에서 고쳐야 함)."""
    user = _admin(db, link)
    if user is None:
        db.rollback()
        return "FORBIDDEN", NOT_ADMIN
    order_id = db.scalar(select(PurchaseOrder.id).where(
        PurchaseOrder.company_id == link.company_id, PurchaseOrder.po_number == number))  # 회사는 연결 행의 값. 다른 회사 번호는 없는 것과 같다
    if order_id is None:
        db.rollback()
        return "NOT_FOUND", NOT_FOUND
    try:
        po_service.change_status(link.company_id, db, user.id, order_id, "approve", VIA_SLACK)  # 웹과 같은 잠금·검사·기록
        db.commit()
    except AppError as exc:
        db.rollback()
        if exc.code == "INVALID_STATUS":  # DRAFT 가 아니다: 이미 승인·취소됨, 또는 방금 두 번 누름
            status = STATUS_NAMES.get((exc.details or {}).get("status"), "확인 필요")
            return "ALREADY_DONE", ALREADY.format(n=number, s=status)
        return "BLOCKED", BLOCKED.format(n=number, m=exc.message)  # 비활성 업체·품목(SKU 만), 외화 환율 없음 등. 금액은 들어가지 않는다
    except Exception:
        db.rollback()
        raise
    return "APPROVED", APPROVED.format(n=number)
