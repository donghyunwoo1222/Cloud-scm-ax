"""슬랙 표(table) 블록 테스트 (#314 후속). DB·슬랙을 쓰지 않는 순수 함수와, 가짜 클라이언트로 보내는 쪽만 본다.

모양 기준: https://docs.slack.dev/reference/block-kit/blocks/table-block/ (칸 {"type":"raw_text"}, 첫 행 머리글).
실제 슬랙 전송은 하지 않는다(봇 토큰은 사용자만 갖고 있다).
"""

import json  # 블록 속 글자 전체 훑기

import pytest  # 테스트 도구
from slack_sdk.errors import SlackApiError  # 슬랙이 거절한 응답

from app.services import (
    slack_approve,
    slack_client,
    slack_digest,
    slack_events,
    slack_lookup,
    slack_notify,
    slack_table,
)
from tests.helpers import FakeSlackClient  # 가짜 슬랙
from tests.test_recommendations import TODAY  # 고정 날짜
from tests.test_slack_digest import item  # 추천 한 줄 모양

BASE = "https://scm.example.com"


def cells(block: dict) -> list[list[str]]:  # 표 블록 → 글자 행렬
    return [[c["text"] for c in row] for row in block["rows"]]


def only_table(blocks: list[dict]) -> dict:
    tables = [b for b in blocks if b["type"] == "table"]
    assert len(tables) == 1  # 한 메시지에 표는 하나
    return tables[0]


# ----- 표 블록 (순수 함수) -----

def test_table_block_header_first_five_rows_and_raw_text():
    block = slack_table.table_block(["번호", "품목"], [[i, f"A&B{i}"] for i in range(8)])
    assert block["type"] == "table" and len(block["rows"]) == 1 + slack_table.TABLE_ROWS  # 머리글 1 + 5행
    assert cells(block)[0] == ["번호", "품목"] and cells(block)[1] == ["0", "A&B0"]  # raw_text 라 & 를 바꾸지 않는다
    assert all(c["type"] == "raw_text" for row in block["rows"] for c in row)


def test_table_block_blank_cell_and_length_limits():
    block = slack_table.table_block(["a", "b"], [[None, "x" * 500, "여분 칸"]])  # 머리글보다 많은 칸은 버린다
    assert cells(block)[1] == ["-", "x" * slack_table.MAX_CELL]
    wide = slack_table.table_block([str(i) for i in range(30)], [[1] * 30])
    assert len(wide["rows"][0]) == slack_table.MAX_COLS  # 한 행 20칸 한도
    assert len(json.dumps(wide)) < 10_000  # 비공식 1만 자 제한 아래


# ----- 메시지별 블록 -----

def test_digest_table_blocks_limit_footer_and_text():
    items = [item(product_sku=f"S{i}") for i in range(7)] + [item(product_name="A<&>B", unit_factor=100, order_unit="BOX",
                                                                recommended_order_units=3, recommended_arrival_quantity=300)]
    blocks = slack_digest.build_table_blocks(items, TODAY, BASE)
    assert [b["type"] for b in blocks] == ["section", "table", "section"]
    rows = cells(only_table(blocks))
    assert rows[0] == ["번호", "품목", "추천 수량", "쓸 수 있는 재고", "비고"] and len(rows) == 6  # 5행까지만
    assert rows[1][:2] == ["1", "생수 500ml (S0)"]
    assert "외 3개는 웹에서 확인해 주세요: https://scm.example.com/recommendations" in blocks[2]["text"]["text"]
    assert "답장 예: 1번" in blocks[2]["text"]["text"]
    assert slack_digest.build_message(items, TODAY, BASE)  # 알림 문구(text)로 쓰는 글 목록은 그대로 만들어진다


def test_digest_table_row_shows_box_unescaped_and_notes():
    rows = cells(only_table(slack_digest.build_table_blocks([
        item(product_name="A<&>B", unit_factor=100, order_unit="BOX", recommended_order_units=3, recommended_arrival_quantity=300,
             draft={"po_number": "PO-1"}, approved={"quantity": 20}),
    ], TODAY, BASE)))
    assert rows[1] == ["1", "A<&>B (WTR-500)", "3 BOX(300개)", "50개", "작성 중 PO-1 · 승인됨 20개"]


def test_notify_table_blocks_buttons_only_for_visible_rows():
    cell_rows = [[f"PO-{i}", "A업체", "3일"] for i in range(7)]
    numbers = [r[0] for r in cell_rows]
    blocks = slack_notify.build_table_blocks("approval", "📝 승인을 기다리는 발주", cell_rows, BASE, "/purchase-orders", numbers)
    assert [b["type"] for b in blocks] == ["section", "table", "section", *["actions"] * 5]  # 보이는 5행에만 [승인]
    assert [b["elements"][0]["value"] for b in blocks[3:]] == numbers[:5]  # value 는 발주번호뿐
    assert cells(only_table(blocks))[0] == ["발주번호", "공급업체", "작성 후"]
    assert "외 2건은 웹에서 확인해 주세요: https://scm.example.com/purchase-orders" in blocks[2]["text"]["text"]


def test_notify_table_blocks_without_buttons_and_no_link():
    blocks = slack_notify.build_table_blocks("overdue", "⏰ 납기가 지난 발주", [["PO-1", "A", "12/3", "3일"]], "", "/purchase-orders")
    assert [b["type"] for b in blocks] == ["section", "table", "section"]
    assert "웹의 '발주서' 화면에서 확인해 주세요." in blocks[2]["text"]["text"] and "http" not in json.dumps(blocks)


def lookup_reply(rows, total=None):
    return {"kind": "TOOL", "result": {"title": "재고 조회", "summary": "부족 2건", "link": "/inventory", "total": total or len(rows),
                                      "columns": [{"key": "name", "label": "품목"}, {"key": "stock", "label": "현재고"}], "rows": rows}}


def test_lookup_table_blocks(monkeypatch):
    monkeypatch.setattr(slack_lookup.settings, "app_base_url", BASE)
    blocks = slack_lookup.table_blocks(lookup_reply([{"name": "A<&>", "stock": 3}, {"name": "B", "stock": None}], total=9))
    assert [b["type"] for b in blocks] == ["section", "table", "section"]
    assert cells(blocks[1]) == [["품목", "현재고"], ["A<&>", "3"], ["B", "-"]]
    assert blocks[0]["text"]["text"] == "*재고 조회*\n부족 2건"
    assert "나머지 7건은 사이트에서" in blocks[2]["text"]["text"] and slack_lookup.NO_PRICE in blocks[2]["text"]["text"]


@pytest.mark.parametrize("reply", [{"kind": "ASK", "message": "어떤 품목?"}, lookup_reply([])])
def test_lookup_without_rows_has_no_table(reply):
    assert slack_lookup.table_blocks(reply) is None  # 되묻기·자료 없음은 글만


# ----- 표가 거절되면 글 목록으로 대체 -----

class RejectTable(FakeSlackClient):
    """표 블록이 든 메시지만 invalid_blocks 로 거절하는 가짜 슬랙."""

    def post_message(self, channel, text, thread_ts=None, blocks=None):
        if blocks and any(b.get("type") == "table" for b in blocks):
            raise SlackApiError("bad", {"error": "invalid_blocks"})
        super().post_message(channel, text, thread_ts, blocks)


def dm():
    return slack_events.Dm("Ev1", "T1", "U1", "D1", "재고 알려줘", None)


def test_events_send_falls_back_to_text_blocks_when_table_rejected(monkeypatch):
    fake = RejectTable()
    monkeypatch.setattr(slack_client, "get_client", lambda: fake)
    table = slack_table.table_message("제목", ["a"], [["1"]], "맺음")
    text_blocks = [slack_table.section("글 목록")]
    slack_events._send(dm(), "알림 문구", text_blocks, table)
    assert fake.sent == [("D1", "알림 문구", None)] and fake.blocks == [text_blocks]  # 알림이 사라지지 않고 글로 한 번 간다


def test_send_with_fallback_other_errors_do_not_resend():
    calls = []

    def send(blocks):
        calls.append(blocks)
        raise TimeoutError

    with pytest.raises(TimeoutError):
        slack_table.send_with_fallback(send, [{"type": "table"}], [{"type": "section"}])
    assert calls == [[{"type": "table"}]]  # 시간 초과는 이미 갔을 수 있어 다시 보내지 않는다


def test_send_with_fallback_sends_once_when_no_table_or_same():
    calls = []
    slack_table.send_with_fallback(calls.append, None, [{"type": "section"}])
    slack_table.send_with_fallback(calls.append, None, None)
    same = [{"type": "section"}]
    slack_table.send_with_fallback(calls.append, same, same)
    assert calls == [[{"type": "section"}], None, same]


# ----- 승인 버튼과 표가 함께 있어도 -----

def test_replace_button_keeps_table_and_other_buttons():
    blocks = slack_notify.build_table_blocks("approval", "제목", [["PO-1", "A", "3일"], ["PO-2", "A", "3일"]], BASE, "/purchase-orders",
                                             ["PO-1", "PO-2"])
    new = slack_approve.replace_button(blocks, "PO-1", "✅ 승인했어요")
    assert [b["type"] for b in new] == ["section", "table", "section", "section", "actions"]  # 누른 줄만 결과 문구로
    assert new[1] == blocks[1] and new[4]["elements"][0]["value"] == "PO-2"


# ----- 링크 미리보기 끄기 -----

def test_client_turns_off_unfurl(monkeypatch):
    class Web:  # slack_sdk WebClient 대신 받은 인자를 적어 둔다
        calls: list = []  # noqa: RUF012

        def chat_postMessage(self, **kw):
            self.calls.append(("post", kw))

        def chat_update(self, **kw):
            self.calls.append(("update", kw))

    client = slack_client.SlackClient("x")  # WebClient 는 만들기만 하고 부르지 않는다
    client._web = Web()
    client.post_message("D1", "글", None, [{"type": "section"}])
    client.update_message("D1", "1.0", "글", [{"type": "section"}])
    assert [(name, kw["unfurl_links"], kw["unfurl_media"]) for name, kw in Web.calls] == [("post", False, False), ("update", False, False)]
