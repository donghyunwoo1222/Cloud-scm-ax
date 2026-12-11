// 화면별 첫 방문 안내 시험. 실행: npm test (node --test)
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { CHAT_FAB_TARGET, CLOSED, TOURS, highlightsChatFab, keyToAction, markSeen, shouldAutoOpen, tourForPath, tourReducer, tourStorageKey, type TourAction, type TourState } from "./screen-tour.ts";

const here = dirname(fileURLToPath(import.meta.url));
const guide = readFileSync(join(here, "../../../backend/app/guide/guide.md"), "utf8");

// 메모리 저장소: 시험용 localStorage
function memoryStore(initial: Record<string, string> = {}) {
  const data = new Map(Object.entries(initial));
  return { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v), data };
}
const run = (state: TourState, total: number, ...actions: TourAction[]) => actions.reduce((s, a) => tourReducer(s, a, total), state);

test("처음 방문이면 열리고, 본 적 있으면 열리지 않는다", () => {
  const store = memoryStore();
  assert.equal(shouldAutoOpen(store, "dashboard"), true);
  markSeen(store, "dashboard");
  assert.equal(shouldAutoOpen(store, "dashboard"), false);
  assert.equal(shouldAutoOpen(store, "inventory"), true); // 화면마다 따로 기록한다
});

test("저장소가 없거나 오류를 내면 자동으로 열지 않고 기록도 조용히 건너뛴다", () => {
  const broken = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };
  assert.equal(shouldAutoOpen(null, "dashboard"), false);
  assert.equal(shouldAutoOpen(broken, "dashboard"), false);
  assert.doesNotThrow(() => markSeen(broken, "dashboard"));
  assert.doesNotThrow(() => markSeen(null, "dashboard"));
});

test("봤음 키는 scm.tour.<화면>.v1", () => {
  const store = memoryStore();
  markSeen(store, "po-new");
  assert.deepEqual([...store.data.keys()], ["scm.tour.po-new.v1"]);
  assert.equal(tourStorageKey("dashboard"), "scm.tour.dashboard.v1");
});

test("건너뛰기·다 봤어요·Esc 는 모두 닫히고(= 봤음 기록 대상), 다음 단계로는 닫히지 않는다", () => {
  const open = { open: true, step: 1 };
  assert.deepEqual(tourReducer(open, "finish", 3), CLOSED); // 건너뛰기
  assert.deepEqual(tourReducer({ open: true, step: 2 }, "next", 3), CLOSED); // 마지막 단계의 "다 봤어요"
  assert.deepEqual(tourReducer(open, keyToAction({ key: "Escape" })!, 3), CLOSED); // Esc
  assert.deepEqual(tourReducer({ open: true, step: 0 }, "next", 3), { open: true, step: 1 });
});

test("마지막 단계에서 → 키는 아무 일도 하지 않고 ← 키는 이전 단계로 간다", () => {
  const last = { open: true, step: 2 };
  assert.equal(tourReducer(last, keyToAction({ key: "ArrowRight" })!, 3), last); // 같은 객체 = 변화 없음
  assert.deepEqual(tourReducer(last, keyToAction({ key: "ArrowLeft" })!, 3), { open: true, step: 1 });
  assert.deepEqual(tourReducer({ open: true, step: 0 }, "prev", 3), { open: true, step: 0 }); // 1단계에서 더 못 간다
  assert.equal(keyToAction({ key: "ArrowRight", isComposing: true }), null); // 한글 입력 중에는 무시
  assert.equal(keyToAction({ key: "a" }), null);
});

test("화면 안내 버튼·챗봇으로 다시 열면 항상 1단계부터", () => {
  assert.deepEqual(run({ open: true, step: 2 }, 3, "open"), { open: true, step: 0 });
  assert.deepEqual(run(CLOSED, 3, "open", "next", "next", "finish", "open"), { open: true, step: 0 });
});

test("안내는 4개 화면이고 각 3단계 이내(재고·추천은 2단계), 단계마다 target 이 겹치지 않는다", () => {
  assert.deepEqual(TOURS.map((t) => t.key), ["dashboard", "inventory", "recommendations", "po-new"]);
  for (const t of TOURS) {
    assert.ok(t.steps.length >= 2 && t.steps.length <= 4, t.key);
    assert.equal(new Set(t.steps.map((s) => s.target)).size, t.steps.length, t.key);
  }
  assert.equal(tourForPath("/dashboard/")?.key, "dashboard"); // 끝의 / 는 무시
  assert.equal(tourForPath("/purchase-orders"), undefined); // 목록 화면에는 안내가 없다
});

test("안내 화면 주소는 실제 page.tsx 이고 guide.md 의 화면 줄에도 있다", () => {
  const guideScreens = [...guide.matchAll(/^화면: (.+)$/gm)].map((m) => m[1].trim());
  for (const t of TOURS) {
    assert.ok(existsSync(join(here, "..", "(app)", ...t.path.split("/").filter(Boolean), "page.tsx")), `${t.path} 에 page.tsx 없음`);
    assert.ok(guideScreens.includes(t.path), `${t.path} 가 guide.md 의 화면 줄에 없음`);
  }
});

test("모든 target 이 실제 화면 소스의 data-tour 에 있다", () => {
  const sources = [
    "../(app)/dashboard/page.tsx", "../(app)/dashboard/insights-card.tsx", "../(app)/inventory/page.tsx", "../(app)/recommendations/page.tsx", "./po-form.tsx",
  ].map((p) => readFileSync(join(here, p), "utf8")).join("\n");
  for (const t of TOURS) for (const s of t.steps) {
    assert.ok(sources.includes(`data-tour="${s.target}"`) || sources.includes(`tour="${s.target}"`), `${s.target} 대상 없음`);
  }
});

test("앱바 버튼과 챗봇 연결은 같은 창 이벤트로 이어진다", () => {
  const card = readFileSync(join(here, "screen-tour-card.tsx"), "utf8");
  const layout = readFileSync(join(here, "../(app)/layout.tsx"), "utf8");
  const panel = readFileSync(join(here, "chat-panel.tsx"), "utf8");
  assert.equal((card.match(/dispatchEvent\(new Event\(TOUR_OPEN_EVENT\)\)/g) ?? []).length, 3); // 버튼 + 챗봇 링크 + 처음 방문 자동 열기
  assert.match(card, /addEventListener\(TOUR_OPEN_EVENT/);
  assert.equal((layout.match(/<TourButton \/>/g) ?? []).length, 2); // 데스크톱 상단 바 + 모바일 앱바
  assert.match(panel, /mode === "guide" && screen === "home" && .*<ChatTourLink onOpen=\{onClose\} \/>/);
});

test("대시보드 안내에 점검 제안 단계가 있다", () => {
  const steps = TOURS.find((t) => t.key === "dashboard")!.steps;
  const i = steps.findIndex((s) => s.target === "dashboard-insights");
  assert.ok(i > steps.findIndex((s) => s.target === "dashboard-review")); // 화면 순서: 재고 점검 카드 다음
  assert.equal(steps[i].title, "점검 제안");
});

test("마지막 단계에서만 챗봇 버튼을 강조하고, 닫으면 끈다", () => {
  assert.equal(highlightsChatFab({ open: true, step: 1 }, 3), false);
  assert.equal(highlightsChatFab({ open: true, step: 2 }, 3), true);
  assert.equal(highlightsChatFab(CLOSED, 3), false);
  const popup = readFileSync(join(here, "chat-popup.tsx"), "utf8");
  assert.ok(popup.includes(`data-tour="${CHAT_FAB_TARGET}"`)); // 챗봇 버튼에 표식이 있다
});
