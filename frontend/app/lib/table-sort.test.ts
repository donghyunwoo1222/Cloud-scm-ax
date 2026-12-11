import assert from "node:assert/strict";
import test from "node:test";

import { nextSort, parseSort, sortParam, sortRows } from "./table-sort.ts";

const KEYS = ["available", "reorder_point"] as const;

test("숫자 열은 처음 누르면 큰 순, 다시 누르면 작은 순, 한 번 더 누르면 정렬을 끈다(서버 순서)", () => {
  const first = nextSort(null, "available");
  assert.deepEqual(first, { key: "available", desc: true });
  const second = nextSort(first, "available");
  assert.deepEqual(second, { key: "available", desc: false });
  assert.equal(nextSort(second, "available"), null);
  assert.deepEqual(nextSort(second, "reorder_point"), { key: "reorder_point", desc: true }); // 다른 열은 큰 순부터
});

test("주소 값: -열 이름은 큰 순, 허용 목록 밖은 무시한다", () => {
  assert.deepEqual(parseSort("-available", KEYS), { key: "available", desc: true });
  assert.deepEqual(parseSort("reorder_point", KEYS), { key: "reorder_point", desc: false });
  assert.equal(parseSort("-price", KEYS), null);
  assert.equal(parseSort(null, KEYS), null);
  assert.equal(sortParam({ key: "available", desc: true }), "-available");
  assert.equal(sortParam(null), "");
});

test("값이 없는 줄은 맨 뒤로, 같은 값은 원래 순서를 지킨다", () => {
  const rows = [{ id: 1, v: 5 }, { id: 2, v: null }, { id: 3, v: 9 }, { id: 4, v: 5 }];
  const get = (r: { v: number | null }) => r.v;
  assert.deepEqual(sortRows(rows, { key: "v", desc: true }, get).map((r) => r.id), [3, 1, 4, 2]);
  assert.deepEqual(sortRows(rows, { key: "v", desc: false }, get).map((r) => r.id), [1, 4, 3, 2]);
  assert.equal(sortRows(rows, null, get), rows); // 정렬이 꺼지면 서버 순서 그대로
});
