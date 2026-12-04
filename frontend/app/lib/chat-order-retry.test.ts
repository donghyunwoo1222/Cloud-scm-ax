import assert from "node:assert/strict";
import test from "node:test";

import { proposeOrder, recoverOrderQuestion, shouldOfferOrderRetry, type ProposalReply } from "./chat-order.ts";
import { createAsker, type ChatApi } from "./chat-tools.ts";
import { buildHistory, chatReducer, initialChat } from "./chat.ts";

const misunderstood: ProposalReply = {
  outcome: "NO_LINES", message: "어떤 품목을 몇 개 발주할지 알아듣지 못했어요. 예: '1번 3박스, 2번 빼고' 또는 '전부'.",
  token: null, expires_at: null, lines: [], excluded: [],
};
const allExcluded: ProposalReply = {
  ...misunderstood, excluded: [{ n: 1, label: "볼펜", reason_code: "ALREADY_DRAFT" }],
};
const normalProposal: ProposalReply = {
  ...misunderstood, outcome: "OK", message: "이대로 발주 초안을 만들까요?", token: "mock-token",
  lines: [{ n: 1, product: "볼펜", quantity: "3박스" }],
};

test("입력을 못 알아들은 발주 제안만 질문 복원 안내와 버튼을 켠다", async () => {
  const cases = [
    [misunderstood, true],
    [allExcluded, false],
    [{ ...allExcluded, message: "추천 품목이 모두 이미 발주서에 있어서 새로 만들 게 없어요." }, false],
    [{ ...misunderstood, message: "추천 품목이 모두 이미 발주서에 있어서 새로 만들 게 없어요." }, false],
    [{ ...misunderstood, outcome: "NO_ITEMS", message: "지금 발주를 검토할 품목이 없어요." }, false],
    [normalProposal, false],
  ] as const;
  for (const [response, expected] of cases) {
    assert.equal(shouldOfferOrderRetry(response), expected);
    const result = await proposeOrder(async <T>() => response as T, "재고 얼마야?");
    assert.equal(result.kind === "TEXT" && result.canRetryAsQuestion === true, expected);
  }
});

test("끝내고 질문하기는 입력만 복원하고, 다시 전송할 때 조회 경로를 사용한다", async () => {
  const question = "재고 얼마야?";
  const calls: string[] = [];
  const api: ChatApi = async <T>(path: string) => {
    calls.push(path);
    return (path === "/chat/orders" ? misunderstood : { kind: "NOT_FOUND", message: "확인해 주세요" }) as T;
  };
  const result = await proposeOrder(api, question);
  assert.ok(result.kind === "TEXT" && result.canRetryAsQuestion);
  const pending = chatReducer(initialChat, { type: "SEND_START", key: 1, question });
  const answered = chatReducer(pending, {
    type: "SEND_OK", key: 1, reply: { kind: "DATA_QUESTION", answer: result.text, sources: [] },
    canRetryAsQuestion: result.canRetryAsQuestion,
  });
  const restored = recoverOrderQuestion(answered.turns[0].question);
  assert.deepEqual(restored, { orderModeSince: null, text: question });
  assert.deepEqual(calls, ["/chat/orders"]);

  const history = buildHistory(answered.turns);
  assert.deepEqual(history, []); // 복원한 질문을 조회 요청에 이전 대화로 한 번 더 실을 필요가 없다.
  const ask = createAsker(api, { tools: "/chat/tools", guide: "/chat/guide" });
  await ask(restored.text, history, "input", false, new AbortController().signal);
  assert.deepEqual(calls, ["/chat/orders", "/chat/tools"]);
});
