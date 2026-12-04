import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { CHAT_MODES, guideMenu } from "./chat-menu.ts";
import { createAsker, type ChatApi } from "./chat-tools.ts";
import type { GuideItem } from "./chat.ts";

const panel = readFileSync(new URL("./chat-panel.tsx", import.meta.url), "utf8");
const guide = readFileSync(new URL("../../../backend/app/guide/guide.md", import.meta.url), "utf8");
const items: GuideItem[] = Array.from(guide.matchAll(/^## \[(G-[\w-]+)\] (.+)$/gm), ([, id, title]) => ({
  id, title, path: null, target: "", status: "",
}));

test("첫 화면 칩은 안내서의 실제 ID와 제목을 지정된 순서로 표시한다", () => {
  assert.deepEqual(guideMenu(items, "").popular.map(({ id, title }) => [id, title]), [
    ["G-RECO", "발주 추천 보는 법과 제외 사유"],
    ["G-PO-APPROVE", "발주서 승인 (관리자만)"],
    ["G-PO-REMIND", "납기 지난 발주 독촉 메일 보내기"],
    ["G-CORRECTION", "잘못 입력한 입출고 정정"],
    ["G-PRODUCT-IMPORT", "품목 가져오기"],
  ]);
  assert.match(panel, /screen === "home"[\s\S]+?popular\.map/);
});

test("전체 목차는 세 묶음으로 열리고 뒤로 가면 열었던 화면으로 돌아간다", () => {
  const { groups, count } = guideMenu(items, "");
  assert.equal(count, 18);
  assert.deepEqual(groups.map(({ title, items }) => [title, items.length]), [
    ["시작하기", 3], ["재고 업무", 9], ["구매 업무", 6],
  ]);
  assert.match(panel, /전체 목차 보기 \(3개 묶음 · \{count\}개\)/);
  assert.match(panel, /setTocReturn\(screen === "conversation" \? "conversation" : "home"\)[\s\S]+?setScreen\("toc"\)/);
  assert.match(panel, /goBack\(tocReturn\)\}>← 뒤로/);
  assert.match(panel, /<details [^>]+>[\s\S]+?<summary>\{group\.title\}<\/summary>/);
});

test("목차 검색은 제목에 검색어가 포함된 항목만 남기고 전체 개수는 유지한다", () => {
  const { groups, count } = guideMenu(items, "  가져오기  ");
  assert.equal(count, 18);
  assert.deepEqual(groups.map(({ title, items }) => [title, items.map(({ id }) => id)]), [[
    "재고 업무", ["G-IMPORTS", "G-PRODUCT-IMPORT", "G-SALES-IMPORT", "G-RECEIPT-IMPORT"],
  ]]);
  assert.deepEqual(guideMenu(items, "일치 없음").groups, []);
  assert.match(panel, /type="search" value=\{query\}[\s\S]+?setQuery\(event\.target\.value\)/);
});

test("세 모드 전환은 선택 상태만 바꾸고 입력 글은 그대로 둔다", () => {
  assert.deepEqual(CHAT_MODES.map(({ label }) => label), ["사용법", "데이터 조회", "발주 초안"]);
  assert.match(panel, /aria-pressed=\{mode === id\}[^\n]*\n\s*onClick=\{\(\) => setMode\(id\)\}/);
  assert.match(panel, /<textarea [^>]*value=\{text\}/);
  assert.match(panel, /if \(mode === "order"\) void sendOrder\(text\.trim\(\)\)/);
  assert.match(panel, /mode === "guide" \? "toc" : "input", true/);
});

test("발주 초안 모드에서 주황색 안내와 알아듣지 못한 경우의 모드 변경 안내를 표시한다", () => {
  assert.equal(CHAT_MODES[2].hint, "입력한 모든 말을 발주 요청으로 처리해요. 다른 질문은 위에서 모드를 바꾸세요");
  assert.match(panel, /mode === "order" \? "chat-mode-hint chat-mode-warning"/);
  assert.match(panel, /t\.canRetryAsQuestion && mode === "order"[\s\S]+?모드로 바꿔 주세요/);
});

test("첫 전송을 시작하면 대화만 보여 주고, 새 대화는 첫 화면과 기본 모드 및 빈 입력으로 돌아간다", () => {
  assert.equal([...panel.matchAll(/type: "SEND_START"[^\n]+\n\s*setScreen\("conversation"\)/g)].length, 2);
  assert.match(panel, /screen === "conversation" && \([\s\S]+?<div className="chat-log"/);
  assert.match(panel, /goBack\("home"\)\}>← 처음으로/);
  assert.match(panel, /function newChat\(\)[\s\S]+?\.abort\(\)[\s\S]+?type: "NEW_CHAT"[\s\S]+?setScreen\("home"\);\s*setMode\("guide"\);\s*setText\(""\);\s*setQuery\(""\)/);
});

test("칩과 목차의 동일한 안내 전송 경로는 제목 그대로 POST를 한 번만 보낸다", async () => {
  assert.equal([...panel.matchAll(/onClick=\{\(\) => askItem\(item\)\}/g)].length, 2);
  assert.match(panel, /send\(item\.title, "toc"\)/);
  const calls: unknown[] = [];
  const api: ChatApi = async <T>(path: string, options: Parameters<ChatApi>[1]) => {
    calls.push({ path, method: options.method, body: options.body });
    return { kind: "ANSWER", answer: "모의 응답", sources: [] } as T;
  };
  const ask = createAsker(api, { tools: "/chat/tools", guide: "/chat/guide" });
  const question = guideMenu(items, "").popular[0].title;
  await ask(question, [], "toc", false, new AbortController().signal);
  assert.deepEqual(calls, [{ path: "/chat/guide", method: "POST", body: { question, history: [] } }]);
});
