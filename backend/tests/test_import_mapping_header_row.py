"""#256 머리글 없는 파일의 첫 행: 머리글처럼 보이지 않으면 내용 대신 모양만 LLM 에 보낸다 (DB·LLM 없음)."""

from app.services.import_mapping import llm_payload


def _headers(payload):
    return [c["header"] for c in payload["columns"]]


def test_data_like_first_row_is_sent_as_shape():
    """첫 행이 이름·주소·이메일이면 그대로 가지 않고 모양으로 간다."""
    payload = llm_payload(["홍길동", "서울시 강남구 테헤란로 123", "kim@shop.com"], [["김철수", "부산시", "a@b.com"]])
    text = str(payload)
    for secret in ("홍길동", "강남구", "테헤란로", "kim@shop.com"):
        assert secret not in text
    assert len(payload["columns"]) == 3  # 열 개수는 그대로
    assert _headers(payload)[0] == "가가가"  # 칸별 형식(모양)


def test_one_data_like_cell_makes_whole_row_shape():
    """한 칸만 값처럼 보여도 행 전체를 모양으로 바꾼다 (이름 칸이 머리글처럼 보여도 같이 가린다)."""
    payload = llm_payload(["홍길동", "010-1234-5678"], [])
    assert _headers(payload) == ["가가가", "999-9999-9999"]


def test_normal_headers_unchanged():
    """정상 머리글(템플릿·한글·영문·숫자 섞임)은 그대로 간다."""
    for headers in (["상품 코드", "판매 수량", "판매일"], ["SKU", "Qty(개)", "date"], ["상품명", "단가1", "규격"]):
        assert _headers(llm_payload(headers, [])) == headers
