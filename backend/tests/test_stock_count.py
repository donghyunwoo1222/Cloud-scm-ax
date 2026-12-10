"""재고 실사 일괄 조정(#420) 테스트: 차이 계산, 빈 칸 건너뜀, 문제 행, 미리보기 뒤 재고 변화, 사유 필수, 이중 반영, 실사표 내려받기."""

import csv  # 내려받은 CSV 읽기
import io  # 메모리 위 파일
import json  # options 글자

import pytest  # 테스트 도구
from openpyxl import load_workbook  # 내려받은 엑셀 읽기
from sqlalchemy import select  # 이력 조회

from app.clock import seoul_today  # 서울 기준 오늘
from app.errors import AppError  # 공통 오류
from app.models import InventoryMovement, Product  # 이력, 품목
from app.services import stock as stock_service  # 재고 계산·이력 쓰기
from tests.helpers import login_as  # 공통 로그인

URL = "/api/v1/stock-counts"
HEADER = "SKU,품목명,옵션,단위,시스템 재고,실제 수량\n"


def csv_file(*lines: str) -> bytes:
    return (HEADER + "\n".join(lines) + "\n").encode("utf-8-sig")


def add(session, world, sku, stock=0, company="a", **extra):
    """품목 하나 + 기초 재고(입고). company="b" 면 회사 B."""
    p = Product(company_id=world[f"{company}_company"].id, sku=sku, name=f"{sku} 이름", unit="개", unit_cost=100,
                default_supplier_id=world[f"{company}_supplier"].id, **extra)
    session.add(p)
    session.flush()
    if stock:
        stock_service.register_movement(world[f"{company}_company"].id, session, world[f"{company}_admin"].id, product_id=p.id,
                                        movement_type="RECEIPT", direction="IN", quantity=stock, movement_date=seoul_today())
    session.commit()
    return p


def stock_of(session, world, p):
    return stock_service.current_stock(world["a_company"].id, session, p.id)


def preview(client, content):
    r = client.post(f"{URL}/preview", files={"file": ("count.csv", content)})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def commit(client, content, snapshot, reason="2026-12 월말 실사", **opts):
    options = {"reason": reason, "expected_snapshot": snapshot, **opts}
    return client.post(URL, files={"file": ("count.csv", content)}, data={"options": json.dumps(options)})


def adjustments(session, world):
    return list(session.scalars(select(InventoryMovement).where(
        InventoryMovement.company_id == world["a_company"].id, InventoryMovement.movement_type == "ADJUSTMENT")))


def test_diff_preview_and_commit(client, world, session):
    """늘어남·줄어듦·차이 없음·빈 칸(세지 않음) → 차이 있는 품목만 조정 이력, 반영 뒤 재고 = 실제 수량."""
    up, down, same, skip, zero = (add(session, world, s, 10) for s in ("UP", "DOWN", "SAME", "SKIP", "ZERO"))
    login_as(client)
    content = csv_file("up,,,,10,12", "DOWN,,,,10,7", "SAME,,,,10,10", "SKIP,,,,10,", "ZERO,,,,10,0")
    data = preview(client, content)
    assert (data["counted_count"], data["unchanged_count"], data["increase_count"], data["increase_total"],
            data["decrease_count"], data["decrease_total"], data["net_total"], data["not_counted_count"], data["problem_count"]) \
        == (4, 1, 1, 2, 2, 13, -11, 1, 0)
    assert [(c["sku"], c["system_stock"], c["actual"], c["diff"]) for c in data["changes"]] == [
        ("UP", 10, 12, 2), ("DOWN", 10, 7, -3), ("ZERO", 10, 0, -10)]
    assert "product_id" not in data["changes"][0]  # 내부 번호는 내보내지 않는다
    assert adjustments(session, world) == []  # 미리보기는 쓰지 않는다

    done = commit(client, content, data["snapshot"])
    assert done.status_code == 201, done.text
    assert done.json()["data"]["change_count"] == 3
    assert [stock_of(session, world, p) for p in (up, down, same, skip, zero)] == [12, 7, 10, 10, 0]
    rows = sorted((m.product_id, m.direction, m.quantity, m.reason, m.movement_date) for m in adjustments(session, world))
    today = seoul_today()
    assert rows == sorted([(up.id, "IN", 2, "2026-12 월말 실사", today), (down.id, "OUT", 3, "2026-12 월말 실사", today),
                           (zero.id, "OUT", 10, "2026-12 월말 실사", today)])


def test_problem_rows(client, world, session):
    """SKU 빈칸·음수·소수·글자·없는 SKU·다른 회사 SKU·같은 SKU 중복(모든 행)은 문제 행. 제외하고 반영하면 나머지만."""
    ok = add(session, world, "OK", 5)
    dup = add(session, world, "DUP", 5)
    add(session, world, "THEIRS", 5, company="b")
    inactive = add(session, world, "OFF", 5, is_active=False)  # 비활성도 실사 대상
    login_as(client)
    content = csv_file(",,,,,3", "OK,,,,5,-1", "OK,,,,5,1.5", "OK,,,,5,abc", "NOPE,,,,0,1", "THEIRS,,,,5,1",
                       "DUP,,,,5,1", "DUP,,,,5,2", "OK,,,,5,8", "OFF,,,,5,2")
    data = preview(client, content)
    assert [(p["row"], p["reason"]) for p in data["problems"]] == [
        (2, "MISSING_SKU"), (3, "INVALID_QUANTITY"), (4, "INVALID_QUANTITY"), (5, "INVALID_QUANTITY"),
        (6, "UNKNOWN_SKU"), (7, "UNKNOWN_SKU"), (8, "DUPLICATE_SKU"), (9, "DUPLICATE_SKU")]
    assert data["counted_count"] == 2

    blocked = commit(client, content, data["snapshot"])
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "IMPORT_HAS_PROBLEMS"
    assert adjustments(session, world) == []
    assert commit(client, content, data["snapshot"], exclude_problems=True).status_code == 201
    assert (stock_of(session, world, ok), stock_of(session, world, dup), stock_of(session, world, inactive)) == (8, 5, 2)
    other = session.scalar(select(Product).where(Product.sku == "THEIRS"))
    assert stock_service.current_stock(world["b_company"].id, session, other.id) == 5  # 남의 품목은 그대로


def test_stock_changed_after_preview(client, world, session):
    """미리보기 뒤 다른 출고로 재고가 바뀌면 409 PREVIEW_CHANGED, 아무것도 쓰지 않는다 (조용히 다른 숫자로 저장하지 않음)."""
    p = add(session, world, "MOVE", 10)
    login_as(client)
    content = csv_file("MOVE,,,,10,8")
    data = preview(client, content)
    stock_service.register_movement(world["a_company"].id, session, world["a_admin"].id, product_id=p.id,
                                    movement_type="DISPOSAL", direction="OUT", quantity=1, movement_date=seoul_today())
    session.commit()
    r = commit(client, content, data["snapshot"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "PREVIEW_CHANGED"
    assert adjustments(session, world) == [] and stock_of(session, world, p) == 9
    again = preview(client, content)  # 다시 미리보기하면 지금 재고(9) 기준 차이 −1
    assert again["changes"][0]["diff"] == -1
    assert commit(client, content, again["snapshot"]).status_code == 201 and stock_of(session, world, p) == 8


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_reason_required(client, world, session, reason):
    add(session, world, "R", 1)
    login_as(client)
    content = csv_file("R,,,,1,2")
    snapshot = preview(client, content)["snapshot"]
    options = {"expected_snapshot": snapshot} | ({} if reason is None else {"reason": reason})
    r = client.post(URL, files={"file": ("c.csv", content)}, data={"options": json.dumps(options)})
    assert r.status_code == 422 and adjustments(session, world) == []


def test_same_file_twice_is_not_applied_twice(client, world, session):
    """같은 미리보기로 두 번 반영 → 두 번째 409. 다시 미리보기 → 차이 0 → 반영할 것 없음 409."""
    p = add(session, world, "TWICE", 10)
    login_as(client)
    content = csv_file("TWICE,,,,10,4")
    snapshot = preview(client, content)["snapshot"]
    assert commit(client, content, snapshot).status_code == 201
    second = commit(client, content, snapshot)
    assert second.status_code == 409 and second.json()["error"]["code"] == "PREVIEW_CHANGED"
    fresh = preview(client, content)
    assert fresh["change_count"] == 0 and fresh["unchanged_count"] == 1
    third = commit(client, content, fresh["snapshot"])
    assert third.status_code == 409 and third.json()["error"]["code"] == "NOTHING_TO_IMPORT"
    assert stock_of(session, world, p) == 4 and len(adjustments(session, world)) == 1


def test_sheet_changed_warning(client, world, session):
    """파일의 시스템 재고와 지금 재고가 다르면 (실사표를 만든 뒤 입출고) 미리보기에 알린다. 막지는 않는다."""
    add(session, world, "LATE", 7)
    login_as(client)
    data = preview(client, csv_file("LATE,,,,5,6"))
    assert (data["sheet_changed_count"], data["sheet_changed"], data["changes"][0]["diff"]) == (1, ["LATE"], -1)


def test_missing_columns_422(client, world, session):
    login_as(client)
    r = client.post(f"{URL}/preview", files={"file": ("c.csv", "SKU,수량\nA,1\n".encode())})
    assert r.status_code == 422


def test_sheet_download_and_round_trip(client, world, session):
    """실사표: 우리 회사 품목만(비활성 포함), SKU 순, 실제 수량 빈칸, 수식 주입 방어. CSV 를 채워 그대로 올리면 반영된다."""
    add(session, world, "B-2", 3, color="검정", size="M")
    add(session, world, "A-1", 0, is_active=False)
    add(session, world, "=EVIL", 2)
    add(session, world, "THEIRS", 9, company="b")
    login_as(client)
    sheet = client.get(f"{URL}/sheet", params={"format": "xlsx"})
    assert sheet.status_code == 200
    rows = list(load_workbook(io.BytesIO(sheet.content)).worksheets[0].iter_rows(values_only=True))
    assert rows[0] == ("SKU", "품목명", "옵션", "단위", "시스템 재고", "실제 수량")
    assert [r[0] for r in rows[1:]] == ["=EVIL", "A-1", "B-2"]
    assert rows[3][2:] == ("검정 / M", "개", 3, None)

    body = client.get(f"{URL}/sheet", params={"format": "csv"}).content
    table = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
    assert table[1][0] == "'=EVIL" and b"THEIRS" not in body
    for r in table[1:]:
        r[5] = "5"  # 모두 5개로 셌다
    out = io.StringIO()
    csv.writer(out).writerows(table)
    filled = out.getvalue().encode("utf-8-sig")
    data = preview(client, filled)
    assert (data["counted_count"], data["problem_count"], data["sheet_changed_count"]) == (3, 0, 0)
    assert commit(client, filled, data["snapshot"]).status_code == 201
    stocks = {p.sku: stock_service.current_stock(world["a_company"].id, session, p.id)
              for p in session.scalars(select(Product).where(Product.company_id == world["a_company"].id))}
    assert stocks == {"=EVIL": 5, "A-1": 5, "B-2": 5}


def test_register_movements_adjustment_rules(world, session):
    """조정 묶음 쓰기: 사유 필수, 품목당 한 줄, 다른 회사 품목 404."""
    p = add(session, world, "U", 5)
    theirs = add(session, world, "T", 5, company="b")
    cid, uid = world["a_company"].id, world["a_admin"].id
    row = {"product_id": p.id, "quantity": 1, "direction": "OUT", "movement_date": seoul_today()}
    with pytest.raises(AppError) as e:
        stock_service.register_movements(cid, session, uid, movement_type="ADJUSTMENT", rows=[row])
    assert e.value.status == 422
    with pytest.raises(AppError) as e:
        stock_service.register_movements(cid, session, uid, movement_type="ADJUSTMENT", reason="x", rows=[row, row])
    assert e.value.status == 422
    with pytest.raises(AppError) as e:
        stock_service.register_movements(cid, session, uid, movement_type="ADJUSTMENT", reason="x",
                                         rows=[{**row, "product_id": theirs.id}])
    assert e.value.status == 404
    with pytest.raises(AppError) as e:  # 잠금 아래 음수 검사
        stock_service.register_movements(cid, session, uid, movement_type="ADJUSTMENT", reason="x", rows=[{**row, "quantity": 6}])
    assert e.value.status == 409
