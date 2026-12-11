"""챗봇 SCM 규칙 지식(#431) 테스트: knowledge.md 읽기, 질문에 맞는 항목 고르기(검색 정답률), 문서 숫자와 코드 상수 비교. LLM 은 부르지 않는다."""

import re  # 머리글 세기
from datetime import date  # 계산 날짜 고정

from app.services import chat_guide  # 테스트할 서비스
from app.services.chat_guide import GuideAnswer  # LLM 출력 모양
from app.services.dashboard import DEAD_STOCK_DAYS  # 장기재고 기준
from app.services.recommend import (  # 추천·안전재고 상수와 계산 함수
    MIN_HISTORY_DAYS,
    OVERSTOCK_DAYS,
    REPLENISH_CYCLE_DAYS,
    SAFETY_MIN_HISTORY_DAYS,
    SAFETY_WINDOW_DAYS,
    SALES_WINDOW_DAYS,
    SERVICE_LEVEL_Z,
    calculate_recommendation,
)
from app.services.supplier_performance import (  # 실측 리드타임 상수
    MIN_SAMPLES,
    SUGGEST_GAP_DAYS,
    WINDOW_DAYS,
)

TEXT = chat_guide.KNOWLEDGE_TEXT


# ----- 문서 읽기 -----

def test_knowledge_items_parsed_with_screen_and_synonyms():
    heads = re.findall(r"^## \[([A-Z0-9-]+)\]", TEXT, re.MULTILINE)
    assert [k.id for k in chat_guide.KNOWLEDGE] == heads and len(heads) >= 12
    assert all(h.startswith("K-") for h in heads) and len(set(heads)) == len(heads)
    assert all(k.path and k.path.startswith("/") for k in chat_guide.KNOWLEDGE)  # 근거 링크가 늘 있다
    assert all(len(k.synonyms) >= 3 for k in chat_guide.KNOWLEDGE)  # 찾을 낱말이 있다


def test_knowledge_ids_are_valid_sources_but_not_in_guide_toc():
    out = chat_guide.finalize(GuideAnswer(kind="ANSWER", answer="재주문점은 …", sources=["K-RECO-FORMULA", "G-RECO"]))
    assert [s["id"] for s in out["sources"]] == ["K-RECO-FORMULA", "G-RECO"]
    assert out["sources"][0]["path"] == "/recommendations"  # 링크는 서버가 "화면:" 줄로 만든다
    assert all(i["id"].startswith("G-") for i in chat_guide.toc()["items"])  # 목차는 사용법 안내서 그대로


# ----- 고르기 -----

def test_select_context_adds_only_matching_knowledge_after_whole_guide():
    ctx = chat_guide.select_context("재주문점이 뭐예요?", [])
    assert ctx.startswith(chat_guide.GUIDE_TEXT)  # 안내서는 지금처럼 전부
    assert "## [K-RECO-FORMULA]" in ctx and "## [K-STOCK-VALUE]" not in ctx  # 관련 없는 항목은 넣지 않는다
    assert chat_guide.select_context("질문", []) == chat_guide.GUIDE_TEXT  # 맞는 항목이 없으면 기존과 같다


def test_select_knowledge_is_deterministic_and_capped():
    q = "안전재고 리드타임 재주문점 가용재고 발주 상태 정정 실사 재고 금액 옵션 박스"  # 여러 항목에 걸치는 질문
    first = chat_guide.select_knowledge(q, [])
    assert first == chat_guide.select_knowledge(q, []) and len(first) == chat_guide.MAX_KNOWLEDGE  # 같은 질문 = 같은 항목, 최대 4개


def test_follow_up_uses_previous_question_when_current_has_no_match():
    history = [{"question": "안전재고는 어떻게 정해요?", "sources": ["K-SAFETY"]}]
    assert chat_guide.select_knowledge("그럼 그건 언제 바뀌어요?", history)[:1] == ["K-SAFETY"]


# 질문 30개 → 꼭 골라져야 하는 항목. 실무자가 실제로 물을 만한 말투로 적는다
EVAL = [
    ("재주문점이 뭐예요?", "K-RECO-FORMULA"),
    ("추천 수량은 어떻게 계산해요", "K-RECO-FORMULA"),
    ("언제 발주해야 하는지 어떻게 정해요?", "K-RECO-FORMULA"),
    ("일평균은 며칠 기준이에요", "K-RECO-FORMULA"),
    ("이 품목 왜 추천됐어요?", "K-RECO-FORMULA"),
    ("이 품목은 왜 추천에서 빠졌어요?", "K-RECO-EXCLUDE"),
    ("데이터 부족이 무슨 뜻이에요", "K-RECO-EXCLUDE"),
    ("INSUFFICIENT_DATA 는 언제 나와요?", "K-RECO-EXCLUDE"),
    ("판단 불가는 왜 떠요", "K-RECO-EXCLUDE"),
    ("가용재고가 뭐예요?", "K-AVAILABLE"),
    ("승인된 발주도 오는 중 수량에 들어가요?", "K-AVAILABLE"),
    ("안전재고는 얼마로 해야 해요?", "K-SAFETY"),
    ("안전재고 제안값은 어떻게 나와요", "K-SAFETY"),
    ("리드타임은 어디에 저장해요?", "K-LEADTIME"),
    ("실측 리드타임은 평균이에요 중앙값이에요?", "K-LEADTIME"),
    ("납기 준수율은 어떻게 계산해요", "K-LEADTIME"),
    ("과잉재고 기준이 뭐예요?", "K-STOCK-STATUS"),
    ("장기재고는 며칠 안 팔리면이에요", "K-STOCK-STATUS"),
    ("발주서 상태는 어떤 순서로 바뀌어요?", "K-PO-STATES"),
    ("부분 입고되면 상태가 어떻게 돼요", "K-PO-STATES"),
    ("발주 취소는 언제까지 할 수 있어요?", "K-PO-STATES"),
    ("입출고를 잘못 입력했는데 지울 수 있어요?", "K-CORRECTION"),
    ("정정은 어떻게 해요", "K-CORRECTION"),
    ("재고가 마이너스가 될 수 있어요?", "K-STOCK-RULES"),
    ("현재고는 어떻게 계산돼요", "K-STOCK-RULES"),
    ("실사해서 수량이 다르면 어떻게 맞춰요?", "K-STOCK-COUNT"),
    ("재고 금액은 무슨 단가 기준이에요?", "K-STOCK-VALUE"),
    ("같은 티셔츠 색상별로 재고를 따로 볼 수 있어요?", "K-VARIANT"),
    ("최소 주문량(MOQ)이 있으면 추천이 어떻게 돼요", "K-ORDER-UNIT"),
    ("SCM 이 무슨 뜻이에요?", "K-TERMS"),
]


def test_retrieval_hit_rate_at_least_90_percent():
    """검색 정답률: 정답 항목이 고른 항목(최대 4개) 안에 있는 비율. 85% 아래로 떨어지면 임베딩 전환을 검토한다(설계 기록)."""
    misses = [(q, want, chat_guide.select_knowledge(q, [])) for q, want in EVAL if want not in chat_guide.select_knowledge(q, [])]
    rate = 1 - len(misses) / len(EVAL)
    assert len(EVAL) == 30 and rate >= 0.9, misses


# ----- 문서와 코드가 어긋나지 않게 -----

def test_knowledge_numbers_match_code_constants():
    """기준 숫자를 코드에서 바꾸고 문서를 안 고치면 실패한다."""
    expected = [
        f"최근 {SALES_WINDOW_DAYS}일(오늘 포함)",
        f"보충 주기 {REPLENISH_CYCLE_DAYS}일",
        f"오늘까지 {MIN_HISTORY_DAYS}일이 안 됐습니다",
        f"{OVERSTOCK_DAYS}일치 이상",
        f"올림({SERVICE_LEVEL_Z} × 최근 {SAFETY_WINDOW_DAYS}일",
        f"첫 입출고 후 {SAFETY_MIN_HISTORY_DAYS}일이 안 되면",
        f"{DEAD_STOCK_DAYS}일 넘게 팔리지 않은",
        f"최근 {WINDOW_DAYS}일 동안",
        f"{MIN_SAMPLES}건 미만",
        f"{SUGGEST_GAP_DAYS}일 이상 다르면",
    ]
    assert [p for p in expected if p not in TEXT] == []


def test_knowledge_examples_match_the_real_calculation():
    """문서의 숫자 예시는 실제 계산 함수로 다시 계산해도 같다."""
    today, first = date(2026, 12, 11), date(2026, 1, 1)  # 데이터 부족이 아니게 첫 기록은 충분히 오래 전
    r = calculate_recommendation(today, first, True, 300, 50, 0, 5, 20)  # 일평균 10, 리드타임 5, 안전재고 20, 현재고 50
    assert (r.reorder_point, r.recommended_quantity) == (70, 160)
    assert "재주문점 10 × 5 + 20 = 70" in TEXT and "= 160개" in TEXT
    r = calculate_recommendation(today, first, True, 300, 50, 160, 5, 20)  # 160개가 오는 중 → 가용재고 210
    assert r.recommended_quantity is None and "가용재고가 210이라 추천하지 않습니다" in TEXT
    r = calculate_recommendation(today, first, True, 7, 0, 0, 5, 2)  # S12 소수 올림
    assert r.recommended_quantity == 7 and "6.43 → 7개" in TEXT
