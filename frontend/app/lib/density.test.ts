import assert from "node:assert/strict";
import test from "node:test";

import { parseDensity } from "./density.ts";

test("저장된 값이 없거나 잘못되면 넓게, compact 는 그대로 읽는다", () => {
  assert.equal(parseDensity(null), "wide");
  assert.equal(parseDensity(undefined), "wide");
  assert.equal(parseDensity("tiny"), "wide");
  assert.equal(parseDensity("compact"), "compact");
  assert.equal(parseDensity("wide"), "wide");
});
