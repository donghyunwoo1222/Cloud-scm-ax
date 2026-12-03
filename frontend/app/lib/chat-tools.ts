// 챗봇 도구 결과(#388 POST /chat/tools) 화면의 순수 함수와 타입. React·브라우저 저장소를 쓰지 않아 node --test 로 바로 시험한다.
// 서버 계약: backend/app/services/chat_tools.py (_table, _reply)

import type { Answer } from "./chat.ts"; // 기존 안내 답 모양 (도구 답도 대화 목록에는 이 모양으로 넣는다)
import { sourceHref } from "./chat.ts"; // 사이트 안 경로인지 검사 (출처 링크와 같은 규칙)

export const EMPTY_TEXT = "해당하는 항목이 없습니다"; // 행이 0개일 때

// 서버가 준 결과 표 하나: 열 · 행(열 key 로 꺼내는 값) · 전체 건수 · 더 있는지 · 화면 링크
export type ToolResult = {
  title: string; summary: string;
  columns: { key: string; label: string }[];
  rows: Record<string, string | number | null>[];
  total: number; more: boolean; link: string;
};
// POST /chat/tools 응답. GUIDE 는 "사용 방법 질문"이라는 뜻이라 화면은 기존 /chat/guide 로 이어 보낸다
export type ToolReply = { kind: "TOOL" | "GUIDE" | "UNSUPPORTED" | "NEED_INFO"; message: string; result?: ToolResult | null; candidates?: string[] };

// 카드가 그릴 모양: 링크는 검사를 통과한 사이트 안 경로만, 값이 없는 칸(null·빈 글)은 null 로 둬 화면이 숨긴다
export type CardModel = {
  title: string; summary: string;
  columns: { key: string; label: string }[];
  rows: { key: string; cells: { key: string; label: string; text: string | null }[] }[];
  empty: boolean; // true 면 표 대신 EMPTY_TEXT
  linkHref: string | null; linkText: string;
};

// 칸 값 → 글자. 숫자는 천 단위 쉼표, 글자는 그대로, 빈 값은 null. (React 가 글자로만 그려 HTML 로 해석되지 않는다)
export function cellText(v: unknown): string | null {
  if (v === null || v === undefined || v === "") return null;
  if (typeof v === "number") return Number.isFinite(v) ? v.toLocaleString("ko-KR") : null;
  if (typeof v === "string") return v;
  return null; // 객체·불리언은 서버가 주지 않는 모양이라 그리지 않는다
}

// 서버 결과 → 카드 모양. 예) rows [] → empty true, link "https://evil" → linkHref null
export function toCard(r: ToolResult): CardModel {
  const rows = Array.isArray(r.rows) ? r.rows : [];
  const columns = Array.isArray(r.columns) ? r.columns : [];
  return {
    title: r.title, summary: r.summary, columns,
    rows: rows.map((row, i) => ({ key: String(i), cells: columns.map((c) => ({ key: c.key, label: c.label, text: cellText(row?.[c.key]) })) })),
    empty: rows.length === 0,
    linkHref: sourceHref(typeof r.link === "string" ? r.link : null),
    linkText: r.more ? "화면에서 전체 보기" : "화면에서 보기",
  };
}

// 되묻기 후보 이름: 글자이고 비어 있지 않은 것만, 최대 8개 (칩이 너무 많아지지 않게)
export function chipNames(candidates: unknown): string[] {
  if (!Array.isArray(candidates)) return [];
  return candidates.filter((c): c is string => typeof c === "string" && c.trim() !== "").slice(0, 8);
}

// 대화 목록에는 기존 Answer 모양으로 넣는다: 출처 없음, 피드백 버튼이 안 뜨는 종류(DATA_QUESTION). 글은 서버의 고정 문장
export function toAnswer(r: ToolReply): Answer {
  return { kind: "DATA_QUESTION", answer: r.message ?? "", sources: [] };
}

// 도구 경로가 "꺼져 있다"는 신호(503 CHAT_DISABLED)인지. 이때만 기존 /chat/guide 로 넘어가고, 그 밖의 오류는 그대로 보여 준다
export function toolsAreOff(e: { status: number; code: string }): boolean {
  return e.status === 503 && e.code === "CHAT_DISABLED";
}

// 도구 경로로 보낼지: 입력창 질문과 되묻기 칩만. 목차의 [물어보기]는 안내 질문이라 바로 /chat/guide (LLM 호출 1번 절약)
export type SendSource = "input" | "toc" | "chip";
export const viaTools = (source: SendSource, off: boolean): boolean => !off && source !== "toc";
