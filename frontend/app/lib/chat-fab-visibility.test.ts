import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const layout = readFileSync(new URL("../(app)/layout.tsx", import.meta.url), "utf8");
const popup = readFileSync(new URL("./chat-popup.tsx", import.meta.url), "utf8");
const panel = readFileSync(new URL("./chat-panel.tsx", import.meta.url), "utf8");
const styles = readFileSync(new URL("./styles.ts", import.meta.url), "utf8");
const css = readFileSync(new URL("../globals.css", import.meta.url), "utf8");

test("목차가 아직 없거나 요청이 실패해도 버튼을 표시하고 서버가 응답한 enabled는 그대로 쓴다", () => {
  assert.match(layout, /const unavailableToc: Toc = \{ enabled: true, items: \[\] \}/);
  assert.match(layout, /const toc = remoteToc \?\? unavailableToc/);
  assert.match(layout, /api<Toc>\("\/chat\/guide\/toc"\)\.then\(setRemoteToc\)\.catch\(\(\) => setRemoteToc\(unavailableToc\)\)/);
  assert.match(layout, /const chatReady = !!me && !me\.must_change_password && !!toc\?\.enabled;/);
  assert.match(layout, /tocPending=\{remoteToc === null\}/);
  assert.match(popup, /tocPending=\{tocPending\}/);
  assert.match(panel, /tocStatus \? <p role="status"[\s\S]*? : \(/);
  assert.match(panel, /목차를 불러오는 중/);
  assert.match(panel, /목차를 불러올 수 없어요/);
});

test("플로팅 버튼과 팝업은 본문 flex 밖에 있고, 본문에는 기존 폭 상한만 둔다", () => {
  assert.match(layout, /<main hidden=\{!me\} style=\{S\.main\}[\s\S]*?<\/main>\s*(?:\{\/\*[\s\S]*?\*\/\}\s*)?<\/div>\s*<\/div>\s*(?:\{\/\*[\s\S]*?\*\/\}\s*)?\{chatReady && toc && \(\s*<ChatPopup/);
  assert.match(css, /\.chat-fab\s*\{\s*position: fixed;/);
  assert.match(css, /\.chat-panel\s*\{\s*position: fixed;/);
  assert.match(styles, /main: \{ padding: "var\(--page-pad\)", maxWidth: 1360, width: "100%" \}/);
  assert.doesNotMatch(styles.match(/^\s+(?:shell|content|main):.+$/gm)?.join("\n") ?? "", /chat|360px|marginRight|paddingRight|gridTemplateColumns/);
});

test("데스크톱 사이드바는 화면 높이를 채우고 긴 메뉴는 내부에서 스크롤한다", () => {
  assert.match(css, /\.sidebar\s*\{\s*position: sticky;\s*top: 0;\s*align-self: flex-start;\s*height: 100vh;\s*height: 100dvh;[^\n]*\n\s*overflow-y: auto;/);
});
