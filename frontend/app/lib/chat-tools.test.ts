// 챗봇 도구 결과 화면의 순수 함수 시험. 실행: npm test (node --test)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { buildHistory, chatReducer, errorText, hidesInput, showsFeedback, type ChatState } from "./chat.ts";
import { EMPTY_TEXT, chipNames, cellText, toAnswer, toCard, toolsAreOff, viaTools, type ToolReply, type ToolResult } from "./chat-tools.ts";

const here = dirname(fileURLToPath(import.meta.url));
const result = (over: Partial<ToolResult> = {}): ToolResult => ({
  title: "재고 현황", summary: "부족 품목은 2개예요.",
  columns: [{ key: "product", label: "품목" }, { key: "current_stock", label: "현재고" }, { key: "unit", label: "단위" }],
  rows: [{ product: "A 볼펜", current_stock: 1200, unit: "개" }, { product: "B 노트", current_stock: 3, unit: null }],
  total: 2, more: false, link: "/inventory?status=SHORTAGE", ...over,
});

test("toCard: 열·행·링크를 카드 모양으로 바꾼다 (숫자는 쉼표, 빈 칸은 null)", () => {
  const c = toCard(result());
  assert.equal(c.empty, false);
  assert.equal(c.linkHref, "/inventory?status=SHORTAGE");
  assert.equal(c.linkText, "화면에서 보기");
  assert.deepEqual(c.rows[0].cells.map((x) => x.text), ["A 볼펜", "1,200", "개"]);
  assert.deepEqual(c.rows[0].cells.map((x) => x.label), ["품목", "현재고", "단위"]);
  assert.equal(c.rows[1].cells[2].text, null); // 단위가 비면 화면이 숨긴다
});

test("toCard: 결과가 더 있으면 '화면에서 전체 보기'", () => {
  assert.equal(toCard(result({ more: true, total: 40 })).linkText, "화면에서 전체 보기");
});

test("toCard: 빈 결과는 empty, 문장은 고정", () => {
  const c = toCard(result({ rows: [], total: 0 }));
  assert.equal(c.empty, true);
  assert.equal(EMPTY_TEXT, "해당하는 항목이 없습니다");
});

test("toCard: 외부·위험 링크는 렌더링하지 않는다", () => {
  for (const bad of ["https://evil.com", "//evil.com", "javascript:alert(1)", "/\\evil.com", "/a\tb", " /inventory", "inventory", "", "data:text/html,x"]) {
    assert.equal(toCard(result({ link: bad })).linkHref, null, bad);
  }
  assert.equal(toCard(result({ link: null as unknown as string })).linkHref, null);
  assert.equal(toCard(result({ link: "/purchase-orders/12" })).linkHref, "/purchase-orders/12");
});

test("cellText: 글자는 그대로(HTML 로 해석하지 않을 글자), 객체·불리언은 그리지 않는다", () => {
  assert.equal(cellText("<img src=x onerror=alert(1)>"), "<img src=x onerror=alert(1)>");
  assert.equal(cellText(-3), "-3");
  assert.equal(cellText(0), "0");
  assert.equal(cellText(null), null);
  assert.equal(cellText(""), null);
  assert.equal(cellText({ a: 1 }), null);
  assert.equal(cellText(true), null);
  assert.equal(cellText(Number.NaN), null);
});

test("chipNames: 글자 후보만, 최대 8개", () => {
  assert.deepEqual(chipNames(["A", " ", 3, null, "B"]), ["A", "B"]);
  assert.equal(chipNames(Array.from({ length: 20 }, (_, i) => `품목${i}`)).length, 8);
  assert.deepEqual(chipNames(undefined), []);
});

test("toAnswer: 도구 답은 피드백 버튼이 없는 종류, 출처 없음", () => {
  const r: ToolReply = { kind: "NEED_INFO", message: "어느 품목인가요?", candidates: ["A", "B"] };
  const a = toAnswer(r);
  assert.equal(a.answer, "어느 품목인가요?");
  assert.deepEqual(a.sources, []);
  assert.equal(showsFeedback(a), false);
});

test("리듀서: 도구 답이 칸에 붙고, 이전 대화(history)에는 질문만 들어간다", () => {
  let s: ChatState = { turns: [], error: "", noInput: false };
  s = chatReducer(s, { type: "SEND_START", key: 1, question: "부족한 재고" });
  const tool: ToolReply = { kind: "TOOL", message: "재고 현황", result: result() };
  s = chatReducer(s, { type: "SEND_OK", key: 1, reply: toAnswer(tool), tool });
  assert.equal(s.turns[0].tool?.kind, "TOOL");
  assert.deepEqual(buildHistory(s.turns), [{ question: "부족한 재고", sources: [] }]);
  assert.ok(!JSON.stringify(buildHistory(s.turns)).includes("볼펜")); // 결과 값은 서버로 돌려보내지 않는다
});

test("스위치 꺼짐: 503 CHAT_DISABLED 만 기존 /chat/guide 로 넘어간다", () => {
  assert.equal(toolsAreOff({ status: 503, code: "CHAT_DISABLED" }), true);
  for (const e of [{ status: 429, code: "CHAT_RATE_LIMITED" }, { status: 422, code: "CHAT_PII_BLOCKED" }, { status: 503, code: "LLM_UNAVAILABLE" }, { status: 0, code: "NETWORK_ERROR" }]) {
    assert.equal(toolsAreOff(e), false, e.code);
  }
});

test("경로 고르기: 목차 물어보기는 바로 안내, 입력·칩은 도구 먼저, 꺼짐을 알면 모두 안내", () => {
  assert.equal(viaTools("toc", false), false);
  assert.equal(viaTools("input", false), true);
  assert.equal(viaTools("chip", false), true);
  assert.equal(viaTools("input", true), false);
  assert.equal(viaTools("chip", true), false);
});

test("오류 문구: 한도·꺼짐·개인정보·시간 초과가 각각 알맞다", () => {
  assert.match(errorText({ status: 429, code: "CHAT_RATE_LIMITED", details: { retry_after_seconds: 12 } }), /12초/);
  assert.match(errorText({ status: 429, code: "CHAT_DAILY_LIMIT" }), /오늘은/);
  assert.match(errorText({ status: 503, code: "CHAT_DISABLED" }), /쓸 수 없어요/);
  assert.equal(hidesInput({ status: 503, code: "CHAT_DISABLED" }), true);
  assert.match(errorText({ status: 422, code: "CHAT_PII_BLOCKED", details: [{ where: "question", kinds: ["email"] }] }), /이메일 주소/);
  assert.match(errorText({ status: 503, code: "LLM_UNAVAILABLE", details: { reason: "TIMEOUT" } }), /응답하지 않아요/);
});

test("카드 컴포넌트: 같은 표 하나에 card-table·role·data-label, 값은 글자로만, 링크는 검사 결과만", () => {
  const src = readFileSync(join(here, "chat-tool-card.tsx"), "utf-8");
  assert.match(src, /className="card-table chat-result-table"/);
  assert.match(src, /role="table"/);
  assert.match(src, /role="columnheader"/);
  assert.match(src, /role="cell" data-label=\{c\.label\}/);
  assert.equal((src.match(/<table/g) ?? []).length, 1); // 중복 DOM 없음
  assert.ok(!src.includes("dangerouslySetInnerHTML"));
  assert.match(src, /card\.linkHref &&/);
});

test("패널: 도구 경로는 /chat/tools 먼저, 안내 경로(/chat/guide)와 피드백은 그대로 남아 있다", () => {
  const src = readFileSync(join(here, "chat-panel.tsx"), "utf-8");
  assert.match(src, /"\/chat\/tools"/);
  assert.match(src, /"\/chat\/guide"/);
  assert.match(src, /"\/chat\/guide\/feedback"/);
});
