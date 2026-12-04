import assert from "node:assert/strict";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { api, ApiError } from "./api.ts";
import { buildHistory, chatReducer, errorText, initialChat } from "./chat.ts";
import { createOrderRunner, proposeOrder, toProposalCard, type ProposalReply } from "./chat-order.ts";
import { chipErrorText, chipsFor, createAsker, selectPick, toAnswer, toCard, type ChatApi, type ToolReply } from "./chat-tools.ts";

const paths = { tools: "/chat/tools", guide: "/chat/guide" } as const;
const guide = { kind: "ANSWER", answer: "승인 화면에서 확인하세요.", sources: [{ id: "G-PO", title: "승인", path: "/purchase-orders" }] };
const needInfo = {
  kind: "NEED_INFO", message: "어느 품목인가요?", candidates: ["이전 후보"],
  picks: [{ label: "볼펜 파랑", pick: "test-pick" }],
} satisfies ToolReply;
const result = { title: "입출고", summary: "", columns: [], rows: [], total: 0, more: false, link: "/movements" };
const proposed: ProposalReply = {
  outcome: "OK", token: "test-order", expires_at: null,
  message: "확인\n• 품목\n이전 제외 문구",
  lines: [{ n: 1, product: "볼펜", quantity: "3박스" }],
};

function fake(...replies: unknown[]) {
  const calls: { path: string; options: Parameters<ChatApi>[1] }[] = [];
  const api: ChatApi = async <T>(path: string, options: Parameters<ChatApi>[1]) => {
    calls.push({ path, options });
    assert.ok(replies.length, "예상하지 않은 호출");
    const reply = replies.shift();
    if (reply instanceof Error) throw reply;
    return reply as T;
  };
  return { api, calls, paths: () => calls.map((c) => c.path) };
}

test("공용 API는 기본 시간 제한 없이 요청한다", async (t) => {
  t.mock.method(globalThis, "fetch", async (_: string, init: RequestInit) => {
    assert.equal(init.signal, undefined);
    return Response.json({ data: 1 });
  });
  assert.equal(await api("/example"), 1);
});

test("공용 API는 연결·본문 시간 초과를 TIMEOUT으로, 화면 취소를 원래 취소로 처리한다", async (t) => {
  const timeout = { status: 0, code: "TIMEOUT" };
  const { signal } = new AbortController();
  const fetch = t.mock.method(globalThis, "fetch", async (_: string, init: RequestInit) => {
    assert.notEqual(init.signal, signal);
    await delay(1000, undefined, { signal: init.signal ?? undefined });
    return Response.json({ data: 1 });
  });
  await assert.rejects(api("/example", { timeoutMs: 1, signal }), timeout);
  fetch.mock.mockImplementation(async (_: string, init: RequestInit) => {
    const response = Response.json({ data: 1 });
    response.json = () => delay(1000, { data: 1 }, { signal: init.signal ?? undefined });
    return response;
  });
  await assert.rejects(api("/example", { timeoutMs: 1 }), timeout);

  const abort = new AbortController();
  const request = api("/example", { timeoutMs: 30_000, signal: abort.signal });
  abort.abort();
  await assert.rejects(request, { name: "AbortError" });
});

test("입력 GUIDE는 with_guide에 받은 답과 출처를 쓰고 모든 호출에 30초를 적용한다", async () => {
  const f = fake({ kind: "GUIDE", message: "다른 문장", guide });
  const { signal } = new AbortController();
  const answer = await createAsker(f.api, paths)("승인은 어떻게?", [], "input", false, signal);
  assert.deepEqual(answer, { reply: guide });
  assert.deepEqual(f.calls, [{
    path: paths.tools,
    options: { method: "POST", body: { question: "승인은 어떻게?", history: [], with_guide: true }, timeoutMs: 30_000, signal },
  }]);
});

test("guide 누락은 구서버 안내 경로, null은 고정 문장, 목차는 바로 안내 경로", async () => {
  const { signal } = new AbortController();
  const legacy = fake({ kind: "GUIDE", message: "서버 안내" }, guide);
  const answer = await createAsker(legacy.api, paths)("승인은 어떻게?", [], "input", false, signal);
  assert.deepEqual(answer, { reply: guide });
  assert.deepEqual(legacy.paths(), [paths.tools, paths.guide]);
  assert.deepEqual(legacy.calls[1].options, { method: "POST", body: { question: "승인은 어떻게?", history: [] }, timeoutMs: 30_000, signal });

  const failed = fake({ kind: "GUIDE", message: "목차에서 확인해 주세요.", guide: null });
  assert.deepEqual(await createAsker(failed.api, paths)("승인", [], "input", false, signal), {
    reply: { kind: "DATA_QUESTION", answer: "목차에서 확인해 주세요.", sources: [] },
  });
  assert.deepEqual(failed.paths(), [paths.tools]);

  const toc = fake(guide);
  await createAsker(toc.api, paths)("승인", [], "toc", false, signal);
  assert.deepEqual(toc.paths(), [paths.guide]);
  assert.equal(toc.calls[0].options.timeoutMs, 30_000);
});

test("새 대화나 패널 닫기 뒤에 늦게 온 GUIDE가 두 번째 요청을 시작하지 않는다", async () => {
  const f = fake({ kind: "GUIDE", message: "구서버" });
  const controller = new AbortController();
  const sent = createAsker(f.api, paths)("질문", [], "input", false, controller.signal);
  controller.abort();
  await assert.rejects(sent, { name: "AbortError" });
  assert.deepEqual(f.paths(), [paths.tools]);
});

test("with_guide만 거부하는 구서버 422에서 옛 본문으로 한 번 재시도한다", async () => {
  const { signal } = new AbortController();
  const unsupported = new ApiError(422, "VALIDATION_ERROR", "", [{ field: "with_guide", reason: "Extra inputs are not permitted" }]);
  const legacy = fake(unsupported, { kind: "GUIDE", message: "" }, guide);
  assert.deepEqual(await createAsker(legacy.api, paths)("승인", [], "input", false, signal), { reply: guide });
  assert.deepEqual(legacy.paths(), [paths.tools, paths.tools, paths.guide]);
  assert.deepEqual(legacy.calls[1].options.body, { question: "승인", history: [] });

  const generic = new ApiError(422, "VALIDATION_ERROR", "", [{ field: "question", reason: "Field required" }]);
  const bad = fake(generic);
  await assert.rejects(createAsker(bad.api, paths)("승인", [], "input", false, signal), generic);
  assert.deepEqual(bad.paths(), [paths.tools]);
});

test("서명 칩은 토큰만 보내고 원래 질문에 결과를 붙인다. 결과 링크는 기존 검사를 거친다", async () => {
  const f = fake({ kind: "TOOL", result, message: "입출고" });
  const { signal } = new AbortController();
  let state = chatReducer(initialChat, { type: "SEND_START", key: 1, question: "볼펜 입출고" });
  state = chatReducer(state, { type: "SEND_OK", key: 1, reply: toAnswer(needInfo), tool: needInfo });
  const [chip] = chipsFor(needInfo);
  assert.deepEqual(chip, needInfo.picks[0]);
  const answer = await selectPick(f.api, chip.pick!, signal);
  state = chatReducer(state, { type: "SEND_OK", key: 1, ...answer });
  assert.deepEqual(buildHistory(state.turns), [{ question: "볼펜 입출고", sources: [] }]);
  assert.deepEqual(f.calls, [{
    path: "/chat/tools/pick",
    options: { method: "POST", body: { pick: "test-pick" }, timeoutMs: 30_000, signal },
  }]);
  assert.equal(toCard(answer.tool.result!).linkHref, "/movements");
  assert.equal(toCard({ ...answer.tool.result!, link: "//example.com" }).linkHref, null);
});

test("구서버 후보는 질문으로 한 번만 보내고 이력에서 제외한다", async () => {
  const f = fake({ kind: "TOOL", result, message: "입출고" });
  const { signal } = new AbortController();
  assert.deepEqual(chipsFor({ ...needInfo, picks: [] }), []);
  const [chip] = chipsFor({ ...needInfo, picks: undefined });
  assert.deepEqual(chip, { label: "이전 후보" });
  const turn = chatReducer(initialChat, { type: "SEND_START", key: 1, question: chip.label, fromChip: true });
  const answer = await createAsker(f.api, paths)(chip.label, [], "chip", false, signal);
  assert.deepEqual(f.calls[0].options.body, { question: chip.label, history: [] });
  assert.deepEqual(buildHistory(chatReducer(turn, { type: "SEND_OK", key: 1, ...answer }).turns), []);
});

test("서명 칩 400과 422는 각각 다시 질문할 수 있는 문장을 표시한다", async () => {
  const { signal } = new AbortController();
  for (const [error, text] of [
    [new ApiError(400, "CHAT_PICK_INVALID", ""), "시간이 지났어요. 질문을 다시 보내 주세요."],
    [new ApiError(422, "VALIDATION_ERROR", ""), "후보를 선택하지 못했어요. 질문을 다시 보내 주세요."],
  ] as const) {
    const f = fake(error);
    await assert.rejects(selectPick(f.api, "test-pick", signal), (e: ApiError) => chipErrorText(e, true) === text);
    assert.deepEqual(f.paths(), ["/chat/tools/pick"]);
  }
});

test("발주 확인 카드는 구조화된 제외 이유, 잘림, 품목 경고를 쓰고 누락 시 기존 문구를 사용한다", () => {
  const card = toProposalCard({
    ...proposed,
    lines: [{ ...proposed.lines[0], warning: "⚠ 최소 주문량 5박스보다 적어요" }],
    excluded: [{ n: 2, label: "노트", reason_code: "ALREADY_APPROVED" }, { n: 3, label: null, reason_code: "constructor" }],
    truncated: { total: 30, shown: 20 },
  });
  assert.deepEqual(card?.notes, ["2번 노트: 이미 승인된 발주서에 있어 제외했어요", "3번: 제외했어요", "추천 30개 중 앞 20개만 보여요"]);
  assert.equal(card?.rows[0].warning, "⚠ 최소 주문량 5박스보다 적어요");
  assert.deepEqual(toProposalCard({ ...proposed, excluded: [], truncated: null })?.notes, []);
  assert.deepEqual(toProposalCard(proposed)?.notes, ["이전 제외 문구"]);
});

test("30초를 넘긴 발주 확정은 같은 토큰으로 다시 누를 수 있고 취소도 30초를 적용한다", async () => {
  const timeout = new ApiError(0, "TIMEOUT", "");
  const f = fake(proposed, timeout, { outcome: "ALREADY_DONE" }, { outcome: "OK" });
  const { signal } = new AbortController();
  const proposal = await proposeOrder(f.api, "전부 발주", signal);
  assert.equal(proposal.kind, "CARD");
  const ready = { card: proposal.card, phase: "ready" } as const;
  const run = createOrderRunner(f.api);
  const retry = await run.act("1", ready, "confirm", undefined, signal);
  assert.equal(retry?.phase, "ready");
  assert.ok(retry.result?.text.startsWith("응답이 늦어요. 다시 보내 주세요."));
  assert.equal(errorText(timeout), "응답이 늦어요. 다시 보내 주세요.");
  assert.equal((await run.act("1", retry, "confirm", undefined, signal))?.phase, "closed");
  assert.equal((await run.act("2", ready, "cancel", undefined, signal))?.phase, "cancelled");
  assert.deepEqual(f.paths(), ["/chat/orders", "/chat/orders/confirm", "/chat/orders/confirm", "/chat/orders/cancel"]);
  assert.ok(f.calls.every(({ options }) => options.timeoutMs === 30_000 && options.signal === signal));
  assert.deepEqual(f.calls[1].options.body, f.calls[2].options.body);
});

test("패널을 숨기면 답 없는 질문은 사라지고 확정 중이던 카드가 다시 활성화된다", () => {
  const card = toProposalCard(proposed)!;
  let state = chatReducer(initialChat, { type: "SEND_START", key: 1, question: "전부 발주" });
  state = chatReducer(state, { type: "SEND_OK", key: 1, reply: toAnswer(needInfo), order: { card, phase: "confirming" } });
  state = chatReducer(state, { type: "SEND_START", key: 2, question: "다음 질문" });
  state = chatReducer(state, { type: "FEEDBACK_START", key: 1 });
  state = chatReducer(state, { type: "CANCEL_PENDING" });
  assert.deepEqual(state.turns.map((t) => t.key), [1]);
  assert.equal(state.turns[0].order?.phase, "ready");
  assert.equal(state.turns[0].feedback?.state, "interrupted");
});
