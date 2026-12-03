// 챗봇 발주 초안 화면의 순수 함수 시험. 실행: npm test (node --test)
import assert from "node:assert/strict";
import test from "node:test";

import { buildHistory, chatReducer, type ChatState } from "./chat.ts";
import { createOrderRunner, expiresText, noteLines, orderErrorText, poLinks, proposeOrder, toProposalCard, type OrderEntry, type ProposalReply } from "./chat-order.ts";

const proposal = (over: Partial<ProposalReply> = {}): ProposalReply => ({
  outcome: "OK", message: "이대로 발주 초안을 만들까요? (아직 만들지 않았어요)\n• A 볼펜 — 3박스\n2번 B 노트: 추천 수량의 3배를 넘어요",
  lines: [{ n: 1, product: "A 볼펜", quantity: "3박스" }], token: "TOKEN.SECRET", expires_at: "2026-12-03T05:30:00+00:00", ...over,
});
type Call = { path: string; body: unknown };
// 가짜 api: 호출을 기록하고 정해진 응답(또는 오류)을 돌려준다
const fake = (answers: unknown[]) => {
  const calls: Call[] = [];
  const api = (async (path: string, o: { body: unknown }) => {
    calls.push({ path, body: o.body });
    const a = answers.shift();
    if (a instanceof Error) throw a;
    return a;
  }) as never;
  return { api, calls };
};
const err = (status: number, code: string, details: unknown = null) => Object.assign(new Error(code), { status, code, details });
const ready = (): OrderEntry => ({ card: toProposalCard(proposal())!, phase: "ready" });

test("제안 → 카드: 표 줄·제외 안내를 모으고 요청에는 글만 실린다", async () => {
  const { api, calls } = fake([proposal()]);
  const o = await proposeOrder(api, "전부 발주해 줘");
  assert.equal(o.kind, "CARD");
  if (o.kind === "CARD") {
    assert.deepEqual(o.card.rows.map((r) => [r.product, r.quantity]), [["A 볼펜", "3박스"]]);
    assert.deepEqual(o.card.notes, ["2번 B 노트: 추천 수량의 3배를 넘어요"]);
  }
  assert.deepEqual(calls, [{ path: "/chat/orders", body: { question: "전부 발주해 줘" } }]);
});

test("제안 → 확정: 요청 본문은 토큰뿐이고 표 값은 실리지 않는다, 발주서 링크가 나온다", async () => {
  const { api, calls } = fake([{ outcome: "OK", message: "x", purchase_orders: [{ id: 7, po_number: "PO-7", path: "/purchase-orders/7" }] }]);
  const done = await createOrderRunner(api).act("1", ready(), "confirm");
  assert.equal(done?.phase, "created");
  assert.deepEqual(done?.result?.links, [{ key: "0", label: "PO-7", href: "/purchase-orders/7" }]);
  assert.deepEqual(calls, [{ path: "/chat/orders/confirm", body: { token: "TOKEN.SECRET" } }]);
  assert.equal(JSON.stringify(calls).includes("A 볼펜"), false);
});

test("제안 → 취소: cancelled 로 끝나고 다시 안 눌린다", async () => {
  const { api, calls } = fake([{ outcome: "OK", message: "x" }, { outcome: "OK", message: "x" }]);
  const run = createOrderRunner(api);
  const done = await run.act("1", ready(), "cancel");
  assert.equal(done?.phase, "cancelled");
  assert.equal(await run.act("1", done!, "confirm"), null); // 끝난 카드
  assert.equal(calls.length, 1);
});

test("만료·이미 처리됨·바뀜: 닫힌 카드, 만료는 다시 제안받기", async () => {
  const run = createOrderRunner(fake([{ outcome: "EXPIRED", message: "" }, { outcome: "ALREADY_DONE", message: "" }, { outcome: "CHANGED", message: "" }]).api);
  const a = await run.act("1", ready(), "confirm");
  assert.equal(a?.phase, "closed"); assert.equal(a?.result?.again, true);
  const b = await run.act("2", ready(), "confirm");
  assert.equal(b?.phase, "closed"); assert.equal(b?.result?.again, false); assert.equal(b?.result?.links[0].href, "/purchase-orders");
  assert.equal((await run.act("3", ready(), "confirm"))?.result?.again, true);
});

test("중복 클릭 방지: 같은 카드에 동시에 두 번 눌러도 요청은 1번, 요청 중 단계가 먼저 알려진다", async () => {
  const { api, calls } = fake([{ outcome: "OK", message: "x", purchase_orders: [] }]);
  const run = createOrderRunner(api);
  const phases: string[] = [];
  const [x, y] = await Promise.all([run.act("1", ready(), "confirm", (e) => phases.push(e.phase)), run.act("1", ready(), "confirm", (e) => phases.push(e.phase))]);
  assert.equal(calls.length, 1);
  assert.equal(x?.phase, "created"); assert.equal(y, null);
  assert.deepEqual(phases, ["confirming"]);
  assert.equal(await run.act("2", { ...ready(), phase: "confirming" }, "confirm"), null); // 요청 중 단계에서는 보내지 않는다
});

test("확정 중 네트워크 오류: ready 로 돌아와 다시 누를 수 있고, 꺼짐(503)이면 닫힌다", async () => {
  const run = createOrderRunner(fake([err(0, "NETWORK_ERROR"), err(503, "CHAT_DISABLED")]).api);
  const a = await run.act("1", ready(), "confirm");
  assert.equal(a?.phase, "ready"); assert.equal(a?.result?.tone, "error");
  const b = await run.act("1", ready(), "confirm");
  assert.equal(b?.phase, "closed");
});

test("제안 오류: 429·개인정보 422·꺼짐 503·시간 초과", async () => {
  const text = async (e: Error) => (await proposeOrder(fake([e]).api, "q")) as { kind: string; text: string; end: boolean };
  const rate = await text(err(429, "CHAT_RATE_LIMITED", { retry_after_seconds: 30 }));
  assert.match(rate.text, /30초/); assert.equal(rate.end, false);
  assert.match((await text(err(429, "CHAT_DAILY_LIMIT"))).text, /오늘/);
  assert.match((await text(err(422, "CHAT_PII_BLOCKED", [{ where: "question", kinds: ["phone"] }]))).text, /전화번호/);
  const off = await text(err(503, "CHAT_DISABLED"));
  assert.equal(off.kind, "FAIL"); assert.equal(off.end, true);
  assert.match((await text(err(504, "UNKNOWN_ERROR"))).text, /응답하지 않아요/);
  const llm = (await proposeOrder(fake([proposal({ outcome: "LLM_TIMEOUT", token: null, lines: [] })]).api, "q")) as { kind: string; text: string };
  assert.equal(llm.kind, "TEXT"); assert.match(llm.text, /늦어/);
});

test("제안 결과가 카드가 아니면 서버 안내 글을 그대로(글자로) 보여 준다", async () => {
  const o = await proposeOrder(fake([{ outcome: "NO_LINES", message: "알아듣지 못했어요", lines: [], token: null, expires_at: null }]).api, "q");
  assert.deepEqual(o, { kind: "TEXT", text: "알아듣지 못했어요", end: false });
  assert.equal(toProposalCard(proposal({ token: null })), null);
  assert.equal(toProposalCard(proposal({ lines: [] })), null);
});

test("링크 허용 목록: /purchase-orders/숫자 만, 그 밖은 링크가 없다", () => {
  const mk = (path: string) => poLinks([{ id: 1, po_number: "PO-1", path }]);
  assert.equal(mk("/purchase-orders/12").length, 1);
  for (const bad of ["https://evil.com", "//evil.com", "/purchase-orders/12/../x", "/purchase-orders/x", "/dashboard", "/purchase-orders/1\t", "javascript:alert(1)", "/purchase-orders/1?next=//evil"]) {
    assert.equal(mk(bad).length, 0, bad);
  }
  assert.deepEqual(poLinks(null), []);
});

test("카드 표 값과 토큰은 history 에 들어가지 않는다 (발주 칸은 제외)", () => {
  let s: ChatState = { turns: [], error: "", noInput: false };
  const reply = { kind: "DATA_QUESTION" as const, answer: "", sources: [] };
  s = chatReducer(s, { type: "SEND_START", key: 1, question: "재고 알려 줘" });
  s = chatReducer(s, { type: "SEND_OK", key: 1, reply });
  s = chatReducer(s, { type: "SEND_START", key: 2, question: "전부 발주" });
  s = chatReducer(s, { type: "SEND_OK", key: 2, reply, order: ready() });
  assert.deepEqual(buildHistory(s.turns), [{ question: "재고 알려 줘", sources: [] }]);
  s = chatReducer(s, { type: "ORDER_SET", key: 2, order: { ...ready(), phase: "created" } });
  assert.equal(s.turns[1].order?.phase, "created");
  assert.deepEqual(chatReducer(s, { type: "ORDER_SET", key: 9, order: ready() }).turns, s.turns); // 없는 칸은 무시
});

test("보조 함수: 제외 줄 뽑기·만료 시각·오류 문구", () => {
  assert.deepEqual(noteLines("머리\n• 표 줄\n\n사유 줄"), ["사유 줄"]);
  assert.equal(expiresText("2026-12-03T05:30:00+00:00"), "14:30"); // 서울 시각
  assert.equal(expiresText("bad"), null);
  assert.equal(orderErrorText({ status: 500, code: "X" }).off, false);
});

test("BLOCKED_ALREADY_IN_ORDER: 닫힌 카드, 서버 문장 + 다시 제안받기 + 발주서 목록 링크", async () => {
  const run = createOrderRunner(fake([{ outcome: "BLOCKED_ALREADY_IN_ORDER", message: "A 볼펜은 이미 발주서에 있어요." }]).api);
  const r = await run.act("1", ready(), "confirm");
  assert.equal(r?.phase, "closed");
  assert.equal(r?.result?.again, true);
  assert.match(r?.result?.text ?? "", /A 볼펜은 이미 발주서에 있어요\./);
  assert.deepEqual(r?.result?.links.map((l) => l.href), ["/purchase-orders"]);
});

test("BLOCKED_ALREADY_IN_ORDER: message 가 비면 기본 문구", async () => {
  const run = createOrderRunner(fake([{ outcome: "BLOCKED_ALREADY_IN_ORDER", message: "" }]).api);
  const r = await run.act("1", ready(), "confirm");
  assert.match(r?.result?.text ?? "", /^이미 발주서에 든 품목이 있어요\./);
  assert.equal(r?.result?.again, true);
});
