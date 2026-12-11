"""슬랙 알림 묶음 (#314). 외부 예약(GitHub Actions)이 내부 호출 경로로 하루 한 번 부르면 종류별로 연결된 사용자에게 DM 을 보낸다.

종류 4개: 아침 추천 요약(slack_digest 그대로) / 납기 지난 발주 / 승인 대기 발주(오래된 DRAFT, 관리자만) / 공급업체 회신 도착.
회사 분리: company_id 는 slack_links 행에서만 가져온다(요청에서 받지 않는다). 읽기·알림만 하고 발주 상태는 바꾸지 않는다.
중복 막기: 종류마다 idempotency_keys endpoint 를 따로 둔다(키 "날짜:user_id"). 같은 날 두 번 불러도 한 통이다.
  예) 월요일 9시 실행 → 키 "2026-12-07:5" 확정. 9시 10분에 다시 실행 → ALREADY_SENT.
로그: 종류·사유 코드·회사/사용자 번호만. 토큰·슬랙 id·메시지 원문·발주번호는 남기지 않는다.
단가·연락처·메일 주소는 글에 넣지 않는다(발주번호·공급업체 이름·납기일만).
shortcut: 한 사람이 받는 글은 종류마다 상위 MAX_LINES 개까지. 더 필요하면 웹 링크로 안내한다.
"""

import logging  # 사유 코드 한 줄
from collections.abc import Collection  # 자동 초안 발주번호 묶음
from datetime import (  # 오늘(인자로 받아 테스트가 고정), 회신 조회 시작 시각
    UTC,
    date,
    datetime,
    time,
    timedelta,
)

from sqlalchemy import func, select  # 조회

from app.clock import SEOUL  # 서울 시간대 (회신 기간의 날짜 경계)
from app.config import settings  # APP_BASE_URL
from app.db import (  # 한 시점 읽기 세션, 사용자 목록 세션 (테스트는 바꿔 끼운다)
    ReadSessionLocal,
    SessionLocal,
)
from app.models import (  # 발주서, 변경 이력(회신), 공급업체, 사용자
    PoChangeLog,
    PurchaseOrder,
    Supplier,
    User,
)
from app.services import (  # 자동 초안, 사용자 목록·보내기·글 도구, 켜짐 여부, [승인] 버튼
    auto_draft,
    slack_approve,
    slack_digest,
    slack_link,
    slack_table,
)

log = logging.getLogger(__name__)

MAX_LINES = 10  # 한 통에 넣는 최대 줄 수
AUTO_LABEL = "자동 초안"  # 오늘 아침 자동으로 만든 초안의 표시 (#314 3단계)
DRAFT_OLD_DAYS = 2  # 만든 지 이만큼(일) 지난 DRAFT 를 "승인 대기"로 본다 (임시값, 사용해 보고 조정)
REPLY_FIELDS = ("supplier_confirmed_at", "supplier_due_date")  # 공급업체 회신이 남기는 변경 이력 칸 (po_change_log)

# 종류 → (idempotency endpoint, 제목, 웹 경로). 아침 추천은 slack_digest 가 따로 보낸다
KINDS = {
    "overdue": ("slack:notify:overdue", "⏰ 납기가 지난 발주", "/purchase-orders"),
    "approval": ("slack:notify:approval", "📝 승인을 기다리는 발주", "/purchase-orders"),
    "reply": ("slack:notify:reply", "📬 공급업체 회신이 도착했어요", "/purchase-orders"),
}


def reply_window(today: date) -> tuple[datetime, datetime]:
    """회신을 찾는 기간 [시작, 끝): 서울 기준 '지난 평일 이후 ~ 오늘 0시'. 실행 시각과 무관하게 날짜로만 정한다.

    예) 화요일 실행 → 월요일 0시~화요일 0시(어제 하루), 월요일 실행 → 금요일 0시~월요일 0시(금·토·일).
    예약이 30분 늦게 돌아도 기간이 날짜로 고정이라 빠지거나 겹치는 회신이 없다. 오늘 받은 회신은 내일 아침에 간다.
    """
    end = datetime.combine(today, time(0), SEOUL)  # 오늘 서울 0시
    days = 3 if today.weekday() == 0 else 1  # weekday(): 월요일 0
    return end - timedelta(days=days), end


def _name(row) -> str:  # 한 줄의 앞부분: 발주번호 · 공급업체
    return f"{slack_digest._escape(row.po_number)} · {slack_digest._escape(row.supplier_name)}"


def _due_text(day: date) -> str:  # 납기일 표시 (예: 12/3)
    return f"{day.month}/{day.day}"


def find_overdue(company_id: int, today: date) -> list[str]:
    """ORDERED 이면서 납기(공급업체 회신이 있으면 그 날짜, 없으면 희망 납기)가 오늘 이전인 발주. 오래 지난 것부터."""
    due = func.coalesce(PurchaseOrder.supplier_due_date, PurchaseOrder.due_date)  # 계산에 쓰는 납기
    with ReadSessionLocal() as db:
        rows = db.execute(
            select(PurchaseOrder.po_number, Supplier.name.label("supplier_name"), due.label("due"))
            .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
            .where(PurchaseOrder.company_id == company_id, PurchaseOrder.status == "ORDERED", due < today)
            .order_by(due, PurchaseOrder.id)
        ).all()
        db.rollback()  # 읽기만 했다
    return [(f"{_name(r)} · 납기 {_due_text(r.due)} ({(today - r.due).days}일 지남)",  # (글 한 줄, 표 칸들)
             [r.po_number, r.supplier_name, _due_text(r.due), f"{(today - r.due).days}일"]) for r in rows]


def find_approval(company_id: int, today: date) -> list[tuple[str, list[str]]]:
    """만든 지 DRAFT_OLD_DAYS 일 지난 DRAFT. 오래된 것부터."""
    return [(line, cells) for _, line, cells in approval_rows(company_id)]


def approval_rows(company_id: int, fresh: Collection[str] = ()) -> list[tuple[str, str, list[str]]]:
    """승인 대기 DRAFT 의 (발주번호, 글 한 줄, 표 칸들). 발주번호는 [승인] 버튼 value 로도 쓴다(#314).
    fresh: 오늘 아침 만든 자동 초안 발주번호. 만든 지 하루도 안 됐어도 바로 넣고 '자동 초안'으로 표시한다(#314 3단계)."""
    now = datetime.now(UTC)
    with ReadSessionLocal() as db:
        rows = db.execute(
            select(PurchaseOrder.po_number, Supplier.name.label("supplier_name"), PurchaseOrder.created_at)
            .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
            .where(PurchaseOrder.company_id == company_id, PurchaseOrder.status == "DRAFT",
                   (PurchaseOrder.created_at <= now - timedelta(days=DRAFT_OLD_DAYS)) | PurchaseOrder.po_number.in_(list(fresh)))
            .order_by(PurchaseOrder.po_number.in_(list(fresh)).desc(), PurchaseOrder.created_at, PurchaseOrder.id)  # 오늘 자동 초안 먼저(10줄에 잘려 버튼이 빠지지 않게), 그다음 오래된 것부터
        ).all()
        db.rollback()
    return [(r.po_number, f"{_name(r)} · " + (AUTO_LABEL if r.po_number in fresh else f"작성 후 {(now - r.created_at).days}일 지남"),
             [r.po_number, r.supplier_name, AUTO_LABEL if r.po_number in fresh else f"{(now - r.created_at).days}일"]) for r in rows]


def find_reply(company_id: int, today: date) -> list[tuple[str, list[str]]]:
    """공급업체가 메일 링크로 회신(확인·납기)한 발주. 변경 이력의 행위자가 비어 있으면 공급업체다(#265)."""
    start, end = reply_window(today)
    with ReadSessionLocal() as db:
        rows = db.execute(
            select(PurchaseOrder.po_number, Supplier.name.label("supplier_name"))
            .join(PoChangeLog, (PoChangeLog.purchase_order_id == PurchaseOrder.id) & (PoChangeLog.company_id == PurchaseOrder.company_id))
            .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
            .where(PurchaseOrder.company_id == company_id, PoChangeLog.changed_by.is_(None),
                   PoChangeLog.field.in_(REPLY_FIELDS), PoChangeLog.created_at >= start, PoChangeLog.created_at < end)
            .group_by(PurchaseOrder.id, PurchaseOrder.po_number, Supplier.name)
            .order_by(func.max(PoChangeLog.created_at).desc(), PurchaseOrder.id)
        ).all()
        db.rollback()
    return [(_name(r), [r.po_number, r.supplier_name]) for r in rows]


FINDERS = {"overdue": find_overdue, "approval": find_approval, "reply": find_reply}  # 종류 → [(글 한 줄, 표 칸들)]
HEADERS = {  # 종류 → 표 머리글 (칸 순서는 위 finder 의 칸들과 같다)
    "overdue": ["발주번호", "공급업체", "납기", "지연"],
    "approval": ["발주번호", "공급업체", "작성 후"],
    "reply": ["발주번호", "공급업체"],
}


def _footer(total: int, shown: int, base_url: str, path: str) -> str:
    """맺음 글: 못 보인 건수('외 N건')와 웹 링크. https 가 아니면 링크 대신 화면 이름만."""
    url = base_url.rstrip("/") + path if base_url.startswith("https://") else None
    rest = total - shown
    where = f"웹에서 확인해 주세요: {url}" if url else "웹의 '발주서' 화면에서 확인해 주세요."
    return f"외 {rest:,}건은 {where}" if rest > 0 else f"자세한 내용은 {where}"


def build_list_message(title: str, lines: list[str], base_url: str, path: str) -> str:
    """제목 + 상위 MAX_LINES 줄 + 웹 링크 문구. DB·슬랙을 쓰지 않는 순수 함수. 알림 문구이자 표가 거절될 때의 대체 글."""
    out = [title, f"{len(lines):,}건 있어요.", ""] + [f"· {line}" for line in lines[:MAX_LINES]]
    out.append(_footer(len(lines), MAX_LINES, base_url, path))
    return "\n".join(out)


def build_table_blocks(kind: str, title: str, cells: list[list[str]], base_url: str, path: str, numbers: list[str] | None = None) -> list[dict]:
    """같은 목록을 표 블록으로: 제목·건수 + 표(상위 TABLE_ROWS 행) + 맺음 글 + (승인 대기면) 보이는 행의 [승인] 버튼. 순수 함수."""
    shown = slack_table.TABLE_ROWS
    buttons = slack_approve.approval_blocks("", numbers[:shown])[1:] if numbers else []  # 앞 section 은 버리고 버튼 줄만 (빈 글은 한도 안)
    return slack_table.table_message(f"{title}\n{len(cells):,}건 있어요.", HEADERS[kind], cells,
                                     _footer(len(cells), shown, base_url, path), buttons)


def _admin_ids() -> set[int]:
    """승인 대기 알림을 받을 관리자 사용자 id (승인은 관리자만 할 수 있다)."""
    with SessionLocal() as db:
        ids = set(db.scalars(select(User.id).where(User.role == "ADMIN", User.is_active.is_(True))))
        db.rollback()
    return ids


def send_kind(kind: str, targets: dict[int, list[tuple[int, str]]], today: date, counts: dict[str, int],
              fresh: dict[int, list[str]] | None = None) -> None:
    """한 종류를 회사별로 찾아 사람마다 한 통 보낸다. 한 회사·한 사람의 실패는 다른 쪽을 막지 않는다.
    fresh: 회사 id → 오늘 만든 자동 초안 발주번호 (승인 대기 종류만 쓴다)."""
    endpoint, title, path = KINDS[kind]
    admins = _admin_ids() if kind == "approval" else None  # 승인 대기는 관리자에게만
    for company_id, people in targets.items():
        if admins is not None:
            people = [p for p in people if p[0] in admins]
        if not people:
            continue
        numbers: list[str] = []  # [승인] 버튼을 붙일 발주번호 (승인 대기 종류만)
        try:
            if kind == "approval":
                rows = approval_rows(company_id, (fresh or {}).get(company_id, ()))
                found, numbers = [(line, cells) for _, line, cells in rows], [n for n, _, _ in rows[:MAX_LINES]]  # 글에 보이는 줄에만 버튼
            else:
                found = FINDERS[kind](company_id, today)
        except Exception as exc:  # noqa: BLE001  이 회사 조회 실패는 이 회사만 건너뛴다 (원인은 로그에)
            log.warning("slack_notify kind=%s outcome=ERROR company_id=%s error=%s", kind, company_id, type(exc).__name__)
            counts["ERROR"] = counts.get("ERROR", 0) + len(people)
            continue
        if not found:  # 알릴 것이 없으면 보내지 않는다
            continue
        lines, cells = [line for line, _ in found], [c for _, c in found]
        text = build_list_message(title, lines, settings.app_base_url, path)  # 알림 문구이자 표 실패 때의 대체 글
        blocks = slack_approve.approval_blocks(text, numbers) if numbers else None  # 받는 사람은 위에서 관리자만 남겼다
        table = build_table_blocks(kind, title, cells, settings.app_base_url, path, numbers)
        for user_id, slack_user_id in people:
            try:
                code = slack_digest._send_one(company_id, user_id, slack_user_id, text, today, len(lines), endpoint, blocks, table)
            except Exception as exc:  # noqa: BLE001  키 잡기 중 DB 오류 등
                log.warning("slack_notify kind=%s outcome=ERROR company_id=%s user_id=%s error=%s", kind, company_id, user_id, type(exc).__name__)
                code = "ERROR"
            counts[code] = counts.get(code, 0) + 1


def send_all(today: date) -> dict[str, int]:
    """4종류를 모두 보내고 사유 코드별 건수를 돌려준다(숫자만). 꺼져 있으면 아무것도 보내지 않고 빈 결과."""
    if not slack_link.enabled():  # SLACK_ENABLED 꺼짐 또는 SLACK_TEAM_ID 비어 있음
        log.info("slack_notify disabled")
        return {}
    targets = slack_digest._targets()  # 연결 완료 + 허용 워크스페이스 + 활성 사용자
    fresh = {cid: auto_draft.create_for(cid, today) for cid in targets}  # 자동 초안 먼저: 아침 추천 줄에 '작성 중 발주서'로 보이고 승인 대기에 바로 오른다
    counts = dict(slack_digest.send_digests(today))  # 아침 추천 요약 (자체 키로 중복 방지)
    for kind in KINDS:
        try:
            send_kind(kind, targets, today, counts, fresh)
        except Exception as exc:  # noqa: BLE001  한 종류 전체 실패도 다음 종류를 막지 않는다
            log.warning("slack_notify kind=%s outcome=ERROR error=%s", kind, type(exc).__name__)
            counts["ERROR"] = counts.get("ERROR", 0) + 1
    return counts
