import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const layout = readFileSync(new URL("../(app)/layout.tsx", import.meta.url), "utf8");
const styles = readFileSync(new URL("./styles.ts", import.meta.url), "utf8");
const css = readFileSync(new URL("../globals.css", import.meta.url), "utf8");

test("앱 본문만 사이드바 오른쪽 영역 안에서 중앙에 놓고 기존 폭을 그대로 쓴다", () => {
  assert.match(layout, /<div style=\{S\.content\}[\s\S]*?<main hidden=\{!me\} style=\{S\.main\} className="app-main">/);
  assert.match(css, /\.app-main\s*\{\s*margin-inline: auto;\s*\}/);
  assert.match(styles, /main: \{ padding: "var\(--page-pad\)", maxWidth: 1360, width: "100%" \}/);
});

test("좁은 화면에서 본문은 줄어들 수 있고 넓은 표는 기존 래퍼 안에서 스크롤한다", () => {
  assert.match(css, /\*\s*\{\s*box-sizing: border-box;/);
  assert.match(styles, /content: \{[^}]*minWidth: 0/);
  assert.match(css, /\.table-box\s*\{\s*overflow-x: auto;/);
  assert.match(css, /\.po-paper \.po-scroll\s*\{\s*overflow-x: auto;/);
});
