"""재고 실사 일괄 조정 (#420): 실사표 내려받기 → 실제 수량을 채운 파일 올리기 → 미리보기 → 사유 적고 반영.

- 새 표 없이 기존 규칙만 쓴다. 차이는 조정(ADJUSTMENT, 사유 필수) 이력으로만 남긴다 (재고 = 이력 합계).
- 파일은 저장하지 않는다(판매·입고 가져오기와 같은 read_table: 5MB·5,000행, 메모리에서만). 미리보기·반영마다 파일을 다시 받는다.
- 실사표는 우리가 만든 고정 양식이라 열 지정 단계가 없다. 머리글 "SKU" 와 "실제 수량" 으로 열을 찾는다.
- 반영 순간 파일의 품목을 번호순으로 잠그고 그때 재고로 차이를 다시 계산한다. 미리보기 때 재고와 다르면(지문 비교) 409.
"""

import hashlib  # 재고 지문 (미리보기와 반영 사이에 바뀌었는지 비교)
import json  # 지문 재료를 글자로
import re  # 파일의 시스템 재고 글자 모양
from collections import Counter  # SKU 중복 세기

from fastapi import Response  # 파일 응답
from sqlalchemy import select  # SELECT 문
from sqlalchemy.orm import Session  # DB 세션

from app.clock import seoul_today  # 조정일 = 서울 기준 오늘
from app.errors import AppError  # 공통 오류
from app.models import Product, User  # 품목, 로그인 사용자
from app.pagination import PageParams, paginate  # 실사표를 1,000개씩 나눠 읽기
from app.services import (
    export,  # 내려받기 틀(수식 주입 방어·행 상한·로그)을 그대로 쓴다. stock() 은 건드리지 않는다
)
from app.services import stock as stock_service  # 현재고 계산, 이력은 register_movements 로만 쓴다
from app.services.sales_import import (  # 파일 읽기·수량 모양 규칙을 그대로 쓴다
    _QUANTITY_RE,
    MAX_PROBLEMS_SHOWN,
    MAX_QUANTITY,
    _get,
    read_table,
    row_no,
)
from app.services.tenant import scoped  # 회사 조건이 붙은 조회

SHEET_HEADERS = ["SKU", "품목명", "옵션", "단위", "시스템 재고", "실제 수량"]

PROBLEM_MESSAGES = {
    "MISSING_SKU": "SKU 가 비어 있습니다.",
    "INVALID_QUANTITY": "실제 수량이 0 이상의 정수가 아닙니다.",
    "DUPLICATE_SKU": "같은 SKU 가 파일에 두 번 이상 있습니다. 한 줄로 합쳐 주세요.",
    "UNKNOWN_SKU": "등록되지 않은 SKU 입니다.",
}


def _option(p) -> str:
    """색·사이즈·규격을 한 칸으로. 예) 검정 / M / 2L (빈 값은 뺀다)."""
    return " / ".join(v for v in (p["color"], p["size"], p["spec"]) if v)


def sheet(user: User, db: Session, fmt: str) -> Response:
    """실사표: 우리 회사 모든 품목(비활성 포함, 조정은 비활성도 허용)을 SKU 순으로. '실제 수량' 칸은 비워 둔다."""
    company_id = user.company_id  # 회사는 토큰 사용자에게서만

    def fetch(page: PageParams):
        return paginate(db, scoped(company_id, Product).order_by(Product.sku, Product.id), page)

    def to_rows(batch: list) -> list[list]:
        return [[r["sku"], r["name"], _option(r), r["unit"], r["current_stock"], None]
                for r in stock_service.stock_rows(company_id, db, batch)]  # 쪽마다 재고를 한 번에

    return export.export(user, "stock-count", fmt, SHEET_HEADERS, fetch, to_rows)


def _columns(headers: list[str]) -> tuple[int, int, int | None]:
    """(SKU 열, 실제 수량 열, 시스템 재고 열 또는 None). 앞의 두 열이 없으면 422."""
    names = [h.replace(" ", "").lower() for h in headers]
    find = lambda name: names.index(name) if name in names else None
    sku_col, actual_col = find("sku"), find("실제수량")
    if sku_col is None or actual_col is None:
        raise AppError(422, "VALIDATION_ERROR", "머리글에 'SKU' 와 '실제 수량' 열이 있어야 합니다. 실사표를 내려받아 채워 올려 주세요.")
    return sku_col, actual_col, find("시스템재고")


def _parse_actual(text: str) -> int | None:
    """실제 수량 글자 → 0 이상 정수(천 단위 쉼표 허용). 음수·소수·글자는 None."""
    if not _QUANTITY_RE.match(text):
        return None
    n = int(text.replace(",", ""))
    return n if n <= MAX_QUANTITY else None


def analyze(company_id: int, db: Session, headers: list[str], rows: list[list[str]]) -> dict:
    """파일 행 → 품목별 (시스템, 실제, 차이)·건너뜀·문제 행. DB 는 읽기만 한다.

    판단 순서(행 하나당 첫 사유 하나): SKU 빈칸(문제) → 실제 수량 빈칸(세지 않음, 0 으로 보지 않는다) → 수량 모양(문제)
      → 같은 SKU 여러 행(그 SKU 의 모든 행이 문제: 어느 숫자가 맞는지 모른다) → 우리 회사에 없는 SKU(문제)
    """
    sku_col, actual_col, system_col = _columns(headers)
    problems: list[dict] = []
    not_counted = 0
    parsed: list[tuple[int, str, int, str]] = []  # (파일 줄, SKU, 실제 수량, 파일의 시스템 재고 글자)

    def problem(n: int, reason: str, sku: str | None = None) -> None:
        problems.append({"row": n, "reason": reason, "message": PROBLEM_MESSAGES[reason], "sku": sku})

    for offset, row in enumerate(rows):
        n, sku, text = row_no(row, offset), _get(row, sku_col).upper(), _get(row, actual_col)
        if not sku:
            problem(n, "MISSING_SKU")
        elif not text:
            not_counted += 1
        elif (actual := _parse_actual(text)) is None:
            problem(n, "INVALID_QUANTITY", sku)
        else:
            parsed.append((n, sku, actual, _get(row, system_col) if system_col is not None else ""))

    repeated = {sku for sku, k in Counter(p[1] for p in parsed).items() if k > 1}
    products = {p.sku: p for p in db.scalars(select(Product).where(  # 다른 회사 SKU 는 찾아지지 않아 "없는 SKU" 가 된다
        Product.company_id == company_id, Product.sku.in_({p[1] for p in parsed} - repeated)))} if parsed else {}
    stocks = {r["product_id"]: r for r in stock_service.stock_rows(company_id, db, list(products.values()))} if products else {}

    lines = []
    for n, sku, actual, sheet_text in parsed:
        if sku in repeated:
            problem(n, "DUPLICATE_SKU", sku)
        elif sku not in products:
            problem(n, "UNKNOWN_SKU", sku)
        else:
            r = stocks[products[sku].id]
            system = r["current_stock"]
            lines.append({"row": n, "product_id": r["product_id"], "sku": sku, "name": r["name"], "option": _option(r),
                          "unit": r["unit"], "system_stock": system, "actual": actual, "diff": actual - system,
                          # 실사표를 만든 뒤 입출고가 있었던 품목: 센 시점과 지금 재고 기준이 다를 수 있어 알린다 (막지는 않는다)
                          "sheet_changed": re.fullmatch(r"-?\d+", sheet_text, re.ASCII) is not None and int(sheet_text) != system})
    problems.sort(key=lambda p: p["row"])
    snapshot = hashlib.sha256(json.dumps(sorted((x["product_id"], x["system_stock"]) for x in lines)).encode()).hexdigest()
    return {"lines": lines, "problems": problems, "not_counted": not_counted, "snapshot": snapshot}


def summarize(result: dict, total_rows: int) -> dict:
    """미리보기 응답: 건수·합계와 차이 있는 품목 목록(앞 200개)."""
    lines = result["lines"]
    changes = [x for x in lines if x["diff"]]
    up, down = [x["diff"] for x in changes if x["diff"] > 0], [-x["diff"] for x in changes if x["diff"] < 0]
    changed_sheet = [x["sku"] for x in lines if x["sheet_changed"]]
    return {
        "total_rows": total_rows,
        "counted_count": len(lines),  # 센 품목 (문제 행 제외)
        "unchanged_count": len(lines) - len(changes),
        "increase_count": len(up), "increase_total": sum(up),  # 늘어남 (실제가 더 많음)
        "decrease_count": len(down), "decrease_total": sum(down),  # 줄어듦 (실제가 더 적음)
        "net_total": sum(up) - sum(down),  # 차이 합계 (늘어남 − 줄어듦)
        "not_counted_count": result["not_counted"],  # 실제 수량 빈칸 (세지 않음)
        "change_count": len(changes),
        "changes": [{k: v for k, v in x.items() if k != "product_id"} for x in changes[:MAX_PROBLEMS_SHOWN]],
        "sheet_changed_count": len(changed_sheet), "sheet_changed": changed_sheet[:MAX_PROBLEMS_SHOWN],
        "problem_count": len(result["problems"]), "problems": result["problems"][:MAX_PROBLEMS_SHOWN],
        "snapshot": result["snapshot"],  # 반영 때 그대로 돌려보낸다
    }


def preview(company_id: int, db: Session, filename: str, content: bytes) -> dict:
    """미리보기. 아무것도 쓰지 않는다."""
    headers, rows = read_table(filename, content)
    return summarize(analyze(company_id, db, headers, rows), len(rows))


def commit(company_id: int, db: Session, user_id: int, filename: str, content: bytes, opts) -> dict:
    """반영: 차이가 있는 품목만 조정 이력으로 한 트랜잭션에 쓴다 (commit 은 API 가 한 번만).

    ① 파일 품목을 번호순으로 잠근다 (판매·입고 가져오기와 같은 순서라 서로 엇갈려 멈추지 않는다)
    ② 잠근 뒤 다시 계산하고, 미리보기 지문과 다르면 409 PREVIEW_CHANGED (조용히 다른 숫자로 저장하지 않는다)
    같은 파일을 두 번 반영해도 두 번째는 재고가 이미 바뀌어 지문이 달라 409 가 된다 (다시 미리보기하면 차이 0 → 반영할 것 없음).
    """
    headers, rows = read_table(filename, content)
    sku_col = _columns(headers)[0]
    skus = {_get(r, sku_col).upper() for r in rows} - {""}
    if skus:  # ①
        db.execute(select(Product.id).where(Product.company_id == company_id, Product.sku.in_(skus))
                   .order_by(Product.id).with_for_update()).all()
    result = analyze(company_id, db, headers, rows)  # ②
    if result["snapshot"] != opts.expected_snapshot:
        raise AppError(409, "PREVIEW_CHANGED", "미리보기 이후 재고가 바뀐 품목이 있습니다. 미리보기부터 다시 하세요.")
    if result["problems"] and not opts.exclude_problems:
        raise AppError(409, "IMPORT_HAS_PROBLEMS", f"문제 행이 {len(result['problems'])}건 있어 반영할 수 없습니다.",
                       {"problem_count": len(result["problems"])})
    changes = [x for x in result["lines"] if x["diff"]]
    if not changes:
        raise AppError(409, "NOTHING_TO_IMPORT", "시스템 재고와 차이가 있는 품목이 없습니다.")
    stock_service.register_movements(  # 결과 재고 = 실제 수량 ≥ 0. 음수 검사는 잠금 아래에서 register_movements 가 한 번 더 한다
        company_id, db, user_id, movement_type="ADJUSTMENT", reason=opts.reason,
        rows=[{"product_id": x["product_id"], "quantity": abs(x["diff"]), "direction": "IN" if x["diff"] > 0 else "OUT",
               "movement_date": seoul_today()} for x in changes],
    )
    summary = summarize(result, len(rows))
    return {k: summary[k] for k in ("change_count", "increase_count", "increase_total", "decrease_count", "decrease_total",
                                    "net_total", "unchanged_count", "not_counted_count", "problem_count")}
