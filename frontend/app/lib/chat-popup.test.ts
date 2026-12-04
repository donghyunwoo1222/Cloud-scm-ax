import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { chatReducer, initialChat, shouldCloseOnKey } from "./chat.ts";

const layout = readFileSync(new URL("../(app)/layout.tsx", import.meta.url), "utf8");
const popup = readFileSync(new URL("./chat-popup.tsx", import.meta.url), "utf8");
const panel = readFileSync(new URL("./chat-panel.tsx", import.meta.url), "utf8");

test("챗봇 진입은 로그인 후 앱의 플로팅 버튼 한 곳에서 제공한다", () => {
  assert.match(layout, /chatReady = !!me && !me\.must_change_password && !!toc\?\.enabled/);
  assert.match(layout, /chatReady && toc && \([\s\S]*?<ChatPopup /);
  assert.doesNotMatch(layout, /사용법 질문|chat-open/);
  assert.match(popup, /aria-label="사용법 챗봇 열기"/);
  assert.match(popup, /aria-expanded=\{open\} aria-controls="chat-panel"/);
});

test("플로팅 버튼과 패널 닫기 버튼은 같은 닫기 동작과 포커스 복귀를 쓴다", () => {
  assert.match(popup, /setOpen\(false\);\s*launcher\.current\?\.focus\(/);
  assert.match(popup, /if \(open\) close\(\); else setOpen\(true\)/);
  assert.match(popup, /<ChatPanel items=\{items\} open=\{open\} onClose=\{close\}/);
  assert.match(panel, /className="chat-close"[^>]*onClick=\{onClose\}/);
  assert.match(panel, /if \(open\) \(input\.current \?\? closeRef\.current\)\?\.focus\(\{ preventScroll: true \}\)/);
});

test("Esc는 열린 팝업에서 처리하며 먼저 소비된 Esc와 한글 조합은 넘긴다", () => {
  const escape = { key: "Escape", isComposing: false };
  assert.equal(shouldCloseOnKey(escape), true);
  assert.equal(shouldCloseOnKey({ ...escape, isComposing: true }), false);
  assert.equal(shouldCloseOnKey({ ...escape, defaultPrevented: true }), false);
  assert.equal(shouldCloseOnKey({ ...escape, repeat: true }), false);
  assert.match(popup, /if \(!open \|\| menuOpen\) return/);
  assert.match(popup, /dialog\[open\], :popover-open/);
  assert.match(popup, /window\.addEventListener\("keydown", onKey\)/);
});

test("닫기는 패널을 숨기고 완료된 대화와 편집 중인 상태를 초기화하지 않는다", () => {
  assert.match(popup, /<ChatPanel items=\{items\} open=\{open\}/);
  assert.doesNotMatch(popup, /open\s*&&\s*\(?\s*<ChatPanel/);
  assert.match(panel, /role="dialog" aria-label="사용법 안내 챗봇" hidden=\{!open\}/);
  const pending = chatReducer(initialChat, { type: "SEND_START", key: 1, question: "재고 얼마야?" });
  const answered = chatReducer(pending, { type: "SEND_OK", key: 1, reply: { kind: "DATA_QUESTION", answer: "모의 응답", sources: [] } });
  assert.deepEqual(chatReducer(answered, { type: "CANCEL_PENDING" }), answered);
});
