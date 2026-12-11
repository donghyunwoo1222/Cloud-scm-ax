import assert from "node:assert/strict";
import test from "node:test";

import { withQuery } from "./url-query.ts";

test("값이 있으면 넣고 빈 값이면 빼며, 다른 칸(그룹·이력 날짜)은 그대로 둔다", () => {
  assert.equal(withQuery("?group=TS-BASIC", { status: "SHORTAGE", q: "컵" }), "?group=TS-BASIC&status=SHORTAGE&q=%EC%BB%B5");
  assert.equal(withQuery("?status=SHORTAGE&q=%EC%BB%B5&date_from=2026-12-01", { status: "", q: "" }), "?date_from=2026-12-01");
});

test("남는 칸이 없으면 물음표도 없앤다 (/inventory 그대로)", () => {
  assert.equal(withQuery("?status=SHORTAGE", { status: "" }), "");
  assert.equal(withQuery("", { q: "" }), "");
});
