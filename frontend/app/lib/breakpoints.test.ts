// 화면 중단점이 480 / 729·730 / 1100 만 쓰이는지, 발주서 문서 글씨가 12px 이상인지 시험 (#381). 실행: npm test (node --test)
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const appDir = join(here, ".."); // frontend/app

// app 아래 css·ts·tsx 파일을 모두 모은다
function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return walk(p);
    return /\.(css|tsx?)$/.test(name) && !name.endsWith(".test.ts") ? [p] : [];
  });
}
const files = walk(appDir);

test("@media·matchMedia 폭은 480·729·730·1100 만 쓴다", () => {
  const allowed = new Set(["480", "729", "730", "1100"]);
  for (const f of files) {
    const src = readFileSync(f, "utf8");
    // @media 줄 또는 matchMedia 안의 (max|min)-width 값만 본다 (max-width: 240px 같은 일반 속성은 제외)
    for (const m of src.matchAll(/(?:@media|matchMedia\()[^{\n]*/g)) {
      for (const w of m[0].matchAll(/(?:max|min)-width:\s*(\d+)px/g)) {
        assert.ok(allowed.has(w[1]), `${f}: 허용되지 않은 중단점 ${w[1]}px`);
      }
    }
  }
});

test("발주서 문서 화면에 12px 미만 글씨가 없다", () => {
  const doc = files.filter((f) => f.includes(join("[id]", "document")));
  assert.ok(doc.length > 0);
  for (const f of doc) {
    const src = readFileSync(f, "utf8");
    assert.ok(!/fontSize:\s*(?:[1-9]|1[01])\b/.test(src), `${f}: 12px 미만 fontSize`);
  }
});
