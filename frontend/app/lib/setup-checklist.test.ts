// 시작하기 체크리스트 시험. 실행: npm test (node --test)
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { SETUP_STEPS, checklistView, hideChecklist, isChecklistHidden } from "./setup-checklist.ts";

const here = dirname(fileURLToPath(import.meta.url));
const none = { suppliers: 0, products: 0, receipts: 0, sales: 0 };

// 메모리 저장소: 시험용 localStorage
function memoryStore() {
  const data = new Map<string, string>();
  return { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v) };
}

test("단계 순서는 공급업체 → 품목 → 첫 입고 → 첫 판매", () => {
  assert.deepEqual(SETUP_STEPS.map((s) => s.key), ["supplier", "product", "receipt", "sale"]);
});

test("개수가 0이면 모두 미완료, 1 이상이면 그 단계만 완료", () => {
  assert.deepEqual(checklistView(none).steps.map((s) => s.done), [false, false, false, false]);
  const view = checklistView({ ...none, suppliers: 1, products: 3 });
  assert.deepEqual(view.steps.map((s) => s.done), [true, true, false, false]);
  assert.equal(view.doneCount, 2);
  assert.equal(view.allDone, false);
});

test("순서와 상관없이 데이터대로 체크한다 (공급업체 없이 판매만 있어도 판매 단계는 완료)", () => {
  assert.deepEqual(checklistView({ ...none, sales: 2 }).steps.map((s) => s.done), [false, false, false, true]);
});

test("네 단계를 모두 끝내면 allDone", () => {
  const view = checklistView({ suppliers: 1, products: 1, receipts: 1, sales: 1 });
  assert.equal(view.allDone, true);
  assert.equal(view.doneCount, 4);
});

test("링크는 실제 화면 폴더로 간다", () => {
  for (const s of SETUP_STEPS) assert.ok(existsSync(join(here, "../(app)", s.href.slice(1))), s.href);
});

test("숨기기는 저장소에 기억하고, 저장소를 못 쓰면 숨기지 않는다", () => {
  const store = memoryStore();
  assert.equal(isChecklistHidden(store), false);
  hideChecklist(store);
  assert.equal(isChecklistHidden(store), true);
  assert.equal(isChecklistHidden(null), false); // 저장소 없음: 숨김 기록 없음
  assert.doesNotThrow(() => hideChecklist(null));
  const broken = { getItem: () => { throw new Error("x"); }, setItem: () => { throw new Error("x"); } };
  assert.equal(isChecklistHidden(broken), false);
  assert.doesNotThrow(() => hideChecklist(broken));
});
