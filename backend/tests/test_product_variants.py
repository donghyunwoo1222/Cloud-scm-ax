"""옵션별 SKU 실무 보강 테스트: 공급업체 문서의 옵션 표기, 같은 그룹 옵션 겹침 막기(등록·수정·가져오기). 준비 데이터 world 는 conftest."""

from io import BytesIO  # 엑셀 응답을 메모리에서 읽는다

from openpyxl import load_workbook  # 엑셀 읽기

from app.models import Product, PurchaseOrder  # 품목·발주서 표
from app.services import po_document  # 문서 값·PDF
from app.services.po_reminder import reminder_facts  # 독촉 메일 본문 값
from app.services.products import option_key  # 겹침 비교 키
from tests.helpers import login_as  # 공통 로그인
from tests.test_product_import import csv_file, post  # 가져오기 요청 도구
from tests.test_purchase_orders import add_product, body, line  # 발주 준비 도구

PO = "/api/v1/purchase-orders"
PRODUCTS = "/api/v1/products"


def new_product(world, sku, **fields) -> dict:
    """품목 등록 요청 본문 (기본 공급업체: A업체)."""
    return {"sku": sku, "name": "기본 티셔츠", "unit": "개", "unit_cost": 5000, "default_supplier_id": world["a_supplier"].id, **fields}


def db_product(session, world, key, sku, **fields) -> Product:
    """DB 에 품목 하나 바로 넣기 (회사 key: a/b)."""
    p = Product(company_id=world[f"{key}_company"].id, sku=sku, name="티", unit="개", unit_cost=1,
                default_supplier_id=world[f"{key}_supplier"].id, **fields)
    session.add(p)
    session.commit()
    return p


def test_option_key_ignores_case_and_needs_group():
    assert option_key("TS", "검정", "m", None) == ("TS", "검정", "M", "")  # 사이즈 m 과 M 은 같은 옵션
    assert option_key(None, "검정", "M", None) is None  # 그룹이 없으면 비교하지 않는다


# ----- 공급업체 문서: 같은 이름의 옵션별 SKU 를 공급업체가 구분할 수 있어야 한다 -----
def test_document_xlsx_pdf_and_reminder_show_options(client, session, world):
    black = add_product(session, world, "a", "TS-BK-M", color="검정", size="M")
    white = add_product(session, world, "a", "TS-WH-M", color="흰색", size="M")
    plain = add_product(session, world, "a", "CUP")
    black.name = white.name = "기본 티셔츠"  # 같은 이름, 옵션만 다르다
    session.commit()
    login_as(client, "admin@a.test")
    order = client.post(PO, json=body(world, line(black, 10), line(white, 5), line(plain, 3))).json()["data"]
    assert client.post(f"{PO}/{order['id']}/approve").status_code == 200

    doc = client.get(f"{PO}/{order['id']}/document").json()["data"]
    assert [l["options"] for l in doc["lines"]] == ["검정 / M", "흰색 / M", None]  # 옵션 없는 품목은 null
    assert [po_document.line_label(l) for l in doc["lines"]] == [
        "기본 티셔츠 · 검정 / M (TS-BK-M)", "기본 티셔츠 · 흰색 / M (TS-WH-M)", "품목CUP (CUP)"]
    sheet = load_workbook(BytesIO(client.get(f"{PO}/{order['id']}/document.xlsx").content)).active
    texts = {c.value for row in sheet.iter_rows() for c in row if isinstance(c.value, str)}
    assert {"기본 티셔츠 · 검정 / M (TS-BK-M)", "기본 티셔츠 · 흰색 / M (TS-WH-M)"} <= texts
    assert po_document.build_pdf(doc).startswith(b"%PDF")  # PDF 도 같은 표기 함수로 그린다 (그려지는지만 확인)

    assert client.post(f"{PO}/{order['id']}/order").status_code == 200  # 발주함이어야 독촉할 수 있다
    session.expire_all()
    po = session.get(PurchaseOrder, order["id"])
    labels = [l["label"] for l in reminder_facts(world["a_company"].id, session, po, world["a_admin"])["lines"]]
    assert labels[:2] == ["기본 티셔츠 · 검정 / M (TS-BK-M)", "기본 티셔츠 · 흰색 / M (TS-WH-M)"]


# ----- 같은 그룹 옵션 겹침 -----
def test_create_same_option_in_group_is_409(client, world):
    login_as(client)
    assert client.post(PRODUCTS, json=new_product(world, "TS-BK-M", color="검정", size="M", group_code="ts")).status_code == 201
    r = client.post(PRODUCTS, json=new_product(world, "TS-BK-M2", color="검정", size="m", group_code="TS"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_OPTION"
    assert "TS-BK-M" in r.json()["error"]["message"]  # 어느 품목과 겹치는지 알려 준다
    assert client.post(PRODUCTS, json=new_product(world, "TS-BK-L", color="검정", size="L", group_code="TS")).status_code == 201  # 다른 사이즈
    assert client.post(PRODUCTS, json=new_product(world, "OT-BK-M", color="검정", size="M", group_code="OTHER")).status_code == 201  # 다른 그룹
    assert client.post(PRODUCTS, json=new_product(world, "NG-BK-M", color="검정", size="M")).status_code == 201  # 그룹 없음은 비교 안 함


def test_update_into_duplicate_is_409_but_inactive_is_free(client, world):
    login_as(client)
    first = client.post(PRODUCTS, json=new_product(world, "A-M", color="검정", size="M", group_code="G")).json()["data"]
    second = client.post(PRODUCTS, json=new_product(world, "A-L", color="검정", size="L", group_code="G")).json()["data"]
    r = client.patch(f"{PRODUCTS}/{second['id']}", json={"size": "M"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_OPTION"
    assert client.patch(f"{PRODUCTS}/{first['id']}", json={"unit_cost": 6000}).status_code == 200  # 옵션과 무관한 수정은 그대로
    assert client.patch(f"{PRODUCTS}/{first['id']}", json={"is_active": False}).status_code == 200  # 단종(비활성)하면
    assert client.patch(f"{PRODUCTS}/{second['id']}", json={"size": "M"}).status_code == 200  # 같은 옵션을 새 SKU 로 이어 쓸 수 있다
    r = client.patch(f"{PRODUCTS}/{first['id']}", json={"is_active": True})  # 옛 SKU 를 다시 켜면 겹친다
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_OPTION"


def test_existing_duplicates_do_not_block_unrelated_edits(client, world, session):
    a = db_product(session, world, "a", "OLD-A", group_code="G", color="검정")
    db_product(session, world, "a", "OLD-B", group_code="G", color="검정")  # 이 기능 전에 만들어진 겹침
    login_as(client)
    assert client.patch(f"{PRODUCTS}/{a.id}", json={"name": "이름만 수정"}).status_code == 200


def test_other_company_same_option_is_allowed(client, world, session):
    db_product(session, world, "b", "B-1", group_code="G", color="검정")
    login_as(client)
    assert client.post(PRODUCTS, json=new_product(world, "A-1", color="검정", group_code="G")).status_code == 201  # 회사가 다르면 무관


def test_import_flags_duplicate_options_in_file_and_db(client, world, session):
    db_product(session, world, "a", "DB-BK-M", group_code="TS", color="검정", size="M")
    login_as(client)
    content = csv_file(
        "N-WH-M,티,개,1000,,,,,,흰색,M,,ts",  # 새 옵션: 통과
        "N-WH-M2,티,개,1000,,,,,,흰색,m,,TS",  # 파일 안 앞 행과 겹침
        "N-BK-M,티,개,1000,,,,,,검정,M,,TS",  # 등록된 품목과 겹침
        "N-BK-L,티,개,1000,,,,,,검정,L,,TS",  # 통과
    )
    data = post(client, "/preview", content, world).json()["data"]
    assert (data["new_count"], data["problem_count"]) == (2, 2)
    assert [(p["row"], p["reason"]) for p in data["problems"]] == [(3, "DUPLICATE_OPTION"), (4, "DUPLICATE_OPTION")]
    assert "DB-BK-M" in data["problems"][1]["message"]


def test_import_swapping_options_between_file_rows_is_allowed(client, world, session):
    """파일에 있는 품목끼리 옵션을 맞바꾸면 DB 값이 아니라 파일 값으로 센다 (사이즈 열 = 11번째)."""
    db_product(session, world, "a", "X-1", group_code="TS", size="M")
    db_product(session, world, "a", "X-2", group_code="TS", size="L")
    login_as(client)
    data = post(client, "/preview", csv_file("X-1,,,,,,,,,,L,,", "X-2,,,,,,,,,,M,,"), world).json()["data"]
    assert (data["update_count"], data["problem_count"]) == (2, 0)
