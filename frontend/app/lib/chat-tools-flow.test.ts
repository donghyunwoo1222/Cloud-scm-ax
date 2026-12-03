// 챗봇 도구 경로 보강(#390 리뷰) 시험: 카드 링크 허용 목록, 응답 정리, 칩, 보내기 흐름. 실행: npm test (node --test)
import assert from "node:assert/strict";
import test from "node:test";

import { CHIP_PII_TEXT, MORE_CHIPS_TEXT, cardHref, chipView, createAsker, parseToolReply, sendErrorText, toCard, type ToolResult } from "./chat-tools.ts";

const req = { question: "질문", history: [] };
const guide = { kind: "ANSWER", answer: "안내 답", sources: [] };
const tool = { kind: "TOOL", message: "재고 현황", result: { title: "재고 현황", summary: "s", columns: [], rows: [], total: 0, more: false, link: "/inventory" } };
const disabled = { status: 503, code: "CHAT_DISABLED" };

// 가짜 api: 경로별 응답(또는 던질 오류)을 정하고, 부른 경로를 기록한다
function fake(routes: Record<string, unknown | (() => never)>) {
  const calls: string[] = [];
  const post = async (path: string) => {
    calls.push(path);
    const r = routes[path];
    if (typeof r === "function") return (r as () => never)();
    return r;
  };
  return { post, calls };
}
const boom = (e: unknown) => () => { throw e; };

test("cardHref: 화면 경로 허용 목록만 (쿼리·해시·하위 경로 허용)", () => {
  for (const ok of ["/inventory", "/inventory?status=SHORTAGE", "/recommendations", "/purchase-orders/12", "/sales-analytics?days=30&q=a", "/suppliers#x"]) {
    assert.equal(cardHref(ok), ok, ok);
  }
  for (const bad of ["/api/v1/me", "/_next/static/x", "/login", "/inventoryX", "/inventory/../api/v1", "/inventory%2e%2e/api", "/inventory\u0000", "/inventory\u0007?a", "/inventory\n", "//inventory", "https://x/inventory", null]) {
    assert.equal(cardHref(bad), null, String(bad));
  }
});

test("toCard 는 허용 목록을 쓰지만, 출처 링크 규칙(sourceHref)은 그대로다", async () => {
  const mk = (link: string | null): ToolResult => ({ title: "t", summary: "s", columns: [], rows: [], total: 0, more: false, link });
  assert.equal(toCard(mk("/login")).linkHref, null);
  assert.equal(toCard(mk("/suppliers")).linkHref, "/suppliers");
  const { sourceHref } = await import("./chat.ts");
  assert.equal(sourceHref("/login"), "/login"); // 출처 링크는 사이트 안 경로면 모두 허용 (바꾸지 않음)
});

test("parseToolReply: kind 별로 정리하고, 결과 없는 TOOL 은 안내 문장이 보이게 UNSUPPORTED 로 낮춘다", () => {
  assert.equal(parseToolReply(tool)?.kind, "TOOL");
  assert.deepEqual(parseToolReply({ kind: "TOOL", message: "고정 문장", result: null }), { kind: "UNSUPPORTED", message: "고정 문장" });
  assert.deepEqual(parseToolReply({ kind: "NEED_INFO", message: "m", candidates: ["A", 3, "B"] }), { kind: "NEED_INFO", message: "m", candidates: ["A", "B"] });
  assert.deepEqual(parseToolReply({ kind: "GUIDE", message: "g", result: null }), { kind: "GUIDE", message: "g" });
  assert.equal(parseToolReply({ kind: "???", message: "x" }), null);
  assert.equal(parseToolReply(null), null);
});

test("chipView: 8개까지 칩, 넘으면 more", () => {
  const names = Array.from({ length: 10 }, (_, i) => `품목${i}`);
  const v = chipView(names);
  assert.equal(v.names.length, 8);
  assert.equal(v.more, true);
  assert.equal(chipView(names.slice(0, 8)).more, false);
  assert.match(MORE_CHIPS_TEXT, /더 구체적으로/);
});

test("흐름: 입력 질문은 /chat/tools 의 조회 결과를 그대로 쓰고 /chat/guide 는 부르지 않는다", async () => {
  const f = fake({ "/chat/tools": tool, "/chat/guide": guide });
  const r = await createAsker(f.post).ask(req, "input");
  assert.equal(r.tool?.kind, "TOOL");
  assert.deepEqual(f.calls, ["/chat/tools"]);
});

test("흐름: GUIDE 이면 /chat/guide 로 이어 가고 안내 답을 쓴다 (tool 없음)", async () => {
  const f = fake({ "/chat/tools": { kind: "GUIDE", message: "g", result: null, candidates: [] }, "/chat/guide": guide });
  const r = await createAsker(f.post).ask(req, "input");
  assert.equal(r.tool, undefined);
  assert.equal(r.reply.answer, "안내 답");
  assert.deepEqual(f.calls, ["/chat/tools", "/chat/guide"]);
});

test("흐름: 목차 물어보기는 바로 /chat/guide", async () => {
  const f = fake({ "/chat/tools": tool, "/chat/guide": guide });
  await createAsker(f.post).ask(req, "toc");
  assert.deepEqual(f.calls, ["/chat/guide"]);
});

test("흐름: 503 CHAT_DISABLED 면 /chat/guide 로 폴백하고, 그 뒤 질문은 /chat/tools 를 건너뛴다", async () => {
  const f = fake({ "/chat/tools": boom(disabled), "/chat/guide": guide });
  const a = createAsker(f.post);
  assert.equal((await a.ask(req, "input")).reply.answer, "안내 답");
  assert.equal(a.toolsOff, true);
  await a.ask(req, "chip");
  assert.deepEqual(f.calls, ["/chat/tools", "/chat/guide", "/chat/guide"]);
});

test("흐름: 새 대화가 꺼짐 기억을 지우고 다시 /chat/tools 부터 시도한다", async () => {
  const f = fake({ "/chat/tools": boom(disabled), "/chat/guide": guide });
  const a = createAsker(f.post);
  await a.ask(req, "input");
  a.newChat();
  assert.equal(a.toolsOff, false);
  await a.ask(req, "input");
  assert.deepEqual(f.calls, ["/chat/tools", "/chat/guide", "/chat/tools", "/chat/guide"]);
});

test("흐름: 꺼짐이 아닌 오류(429·422·시간 초과·네트워크)는 안내로 넘기지 않고 그대로 던진다", async () => {
  for (const e of [{ status: 429, code: "CHAT_RATE_LIMITED" }, { status: 422, code: "CHAT_PII_BLOCKED" }, { status: 503, code: "LLM_UNAVAILABLE" }, new Error("net")]) {
    const f = fake({ "/chat/tools": boom(e), "/chat/guide": guide });
    const a = createAsker(f.post);
    await assert.rejects(a.ask(req, "input"));
    assert.deepEqual(f.calls, ["/chat/tools"]);
    assert.equal(a.toolsOff, false);
  }
});

test("sendErrorText: 칩이 질문 글 때문에 422 면 칩 전용 안내, 그 밖은 기존 문구", () => {
  const pii = { status: 422, code: "CHAT_PII_BLOCKED", details: [{ where: "question", kinds: ["phone"] }] };
  assert.equal(sendErrorText(pii, "chip"), CHIP_PII_TEXT);
  assert.ok(!CHIP_PII_TEXT.includes("지우고"));
  assert.match(sendErrorText(pii, "input"), /지우고 다시/); // 입력창 질문은 그대로
  const hist = { status: 422, code: "CHAT_PII_BLOCKED", details: [{ where: "history", kinds: ["email"] }] };
  assert.match(sendErrorText(hist, "chip"), /새 대화/); // 이전 대화 탓이면 새 대화 안내
  assert.match(sendErrorText({ status: 429, code: "CHAT_RATE_LIMITED" }, "chip"), /너무 빨라요/);
});
