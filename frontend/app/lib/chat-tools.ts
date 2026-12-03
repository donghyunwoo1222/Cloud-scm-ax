// 챗봇 도구 결과(#388 POST /chat/tools) 화면의 순수 함수와 타입. React·브라우저 저장소를 쓰지 않아 node --test 로 바로 시험한다.
// 서버 계약: backend/app/services/chat_tools.py (_table, _reply)

import type { Answer } from "./chat.ts"; // 기존 안내 답 모양 (도구 답도 대화 목록에는 이 모양으로 넣는다)
import { errorText, sourceHref } from "./chat.ts"; // 사이트 안 경로인지 검사 (출처 링크와 같은 규칙)

export const EMPTY_TEXT = "해당하는 항목이 없습니다"; // 행이 0개일 때

// 서버가 준 결과 표 하나: 열 · 행(열 key 로 꺼내는 값) · 전체 건수 · 더 있는지 · 화면 링크
export type ToolResult = {
  title: string; summary: string;
  columns: { key: string; label: string }[];
  rows: Record<string, string | number | null>[];
  total: number; more: boolean; link: string | null;
};
// POST /chat/tools 응답: kind 마다 칸이 정해진 구분 유니언. GUIDE 는 "사용 방법 질문"이라는 뜻이라 화면은 기존 /chat/guide 로 이어 보낸다
export type ToolReply =
  | { kind: "TOOL"; message: string; result: ToolResult } // 조회 결과 (표)
  | { kind: "NEED_INFO"; message: string; candidates: string[] } // 되묻기 (후보 이름)
  | { kind: "UNSUPPORTED" | "GUIDE"; message: string }; // 고정 안내 문장만

// 서버 응답(믿지 않는 값) → ToolReply. 모양이 어긋난 TOOL(결과 표 없음)은 UNSUPPORTED 로 낮춰 안내 문장이 그대로 보이게 하고, 모르는 kind 는 null
export function parseToolReply(raw: unknown): ToolReply | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as { kind?: unknown; message?: unknown; result?: unknown; candidates?: unknown };
  const message = typeof r.message === "string" ? r.message : "";
  switch (r.kind) {
    case "TOOL":
      return r.result && typeof r.result === "object" ? { kind: "TOOL", message, result: r.result as ToolResult } : { kind: "UNSUPPORTED", message };
    case "NEED_INFO":
      return { kind: "NEED_INFO", message, candidates: Array.isArray(r.candidates) ? r.candidates.filter((c): c is string => typeof c === "string") : [] };
    case "UNSUPPORTED":
    case "GUIDE":
      return { kind: r.kind, message };
    default:
      return null;
  }
}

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

// 결과 카드 링크 허용 목록: 서버가 만드는 화면 경로만 (뒤에 쿼리·해시 허용). 출처 링크(sourceHref)와 달리 카드에만 적용한다
const CARD_PATHS = /^\/(inventory|recommendations|purchase-orders|sales-analytics|suppliers)(?:[/?#]|$)/;
// 예) "/inventory?status=SHORTAGE" OK, "/api/v1/x"·"/_next/x"·"/inventory/../api"·"/inventory%2e%2e/"·제어문자 포함은 null
export function cardHref(path: string | null): string | null {
  const href = sourceHref(path); // 사이트 안 경로인지(공백류·역슬래시·// 거부)
  if (!href || /[\u0000-\u001f\u007f]/.test(href) || /\.\.|%2e|%2f|%5c/i.test(href)) return null;
  return CARD_PATHS.test(href) ? href : null;
}

// 서버 결과 → 카드 모양. 예) rows [] → empty true, link "https://evil" → linkHref null
export function toCard(r: ToolResult): CardModel {
  const rows = Array.isArray(r.rows) ? r.rows : [];
  const columns = Array.isArray(r.columns) ? r.columns : [];
  return {
    title: r.title, summary: r.summary, columns,
    rows: rows.map((row, i) => ({ key: String(i), cells: columns.map((c) => ({ key: c.key, label: c.label, text: cellText(row?.[c.key]) })) })),
    empty: rows.length === 0,
    linkHref: cardHref(typeof r.link === "string" ? r.link : null),
    linkText: r.more ? "화면에서 전체 보기" : "화면에서 보기",
  };
}

// 되묻기 후보 칩: 글자이고 비어 있지 않은 후보 중 앞 8개만 칩으로, 더 있으면 more (칩이 너무 많아지지 않게)
export const MAX_CHIPS = 8;
export const MORE_CHIPS_TEXT = "더 있어요. 이름을 더 구체적으로 입력해 주세요";
export function chipView(candidates: unknown): { names: string[]; more: boolean } {
  const all = Array.isArray(candidates) ? candidates.filter((c): c is string => typeof c === "string" && c.trim() !== "") : [];
  return { names: all.slice(0, MAX_CHIPS), more: all.length > MAX_CHIPS };
}
export const chipNames = (candidates: unknown): string[] => chipView(candidates).names;

// 대화 목록에는 기존 Answer 모양으로 넣는다: 출처 없음, 피드백 버튼이 안 뜨는 종류(DATA_QUESTION). 글은 서버의 고정 문장
export function toAnswer(r: { message: string }): Answer {
  return { kind: "DATA_QUESTION", answer: r.message ?? "", sources: [] };
}

// 도구 경로가 "꺼져 있다"는 신호(503 CHAT_DISABLED)인지. 이때만 기존 /chat/guide 로 넘어가고, 그 밖의 오류는 그대로 보여 준다
export function toolsAreOff(e: { status: number; code: string }): boolean {
  return e.status === 503 && e.code === "CHAT_DISABLED";
}

// 도구 경로로 보낼지: 입력창 질문과 되묻기 칩만. 목차의 [물어보기]는 안내 질문이라 바로 /chat/guide (LLM 호출 1번 절약)
export type SendSource = "input" | "toc" | "chip";
export const viaTools = (source: SendSource, off: boolean): boolean => !off && source !== "toc";

// ----- 질문 보내기 흐름 (api 를 주입해 시험한다) -----
export type Post = (path: string, body: unknown) => Promise<unknown>; // 예) (path, body) => api(path, { method: "POST", body })
export type AskRequest = { question: string; history: { question: string; sources: string[] }[] };
export type AskResult = { reply: Answer; tool?: ToolReply };

// 질문 하나를 보내는 흐름. 꺼짐(503 CHAT_DISABLED)을 한 번 알면 새 대화까지 기억해 /chat/tools 를 건너뛴다.
// 입력창·칩 질문은 /chat/tools 먼저, 답이 GUIDE(사용 방법)이거나 모르는 종류면 /chat/guide 로 잇는다. 꺼짐 말고 다른 오류는 그대로 던진다
export function createAsker(post: Post, paths = { tools: "/chat/tools", guide: "/chat/guide" }) {
  let off = false; // 도구 경로가 꺼져 있다고 알게 됐는지
  return {
    get toolsOff() { return off; },
    newChat() { off = false; }, // 새 대화는 꺼짐 기억을 지운다 (그 사이 스위치가 켜졌을 수 있다)
    async ask(req: AskRequest, source: SendSource): Promise<AskResult> {
      if (viaTools(source, off)) {
        try {
          const tool = parseToolReply(await post(paths.tools, req));
          if (tool && tool.kind !== "GUIDE") return { reply: toAnswer(tool), tool };
        } catch (e) {
          const like = e as { status?: unknown; code?: unknown } | null;
          if (!(like && typeof like.status === "number" && typeof like.code === "string" && toolsAreOff({ status: like.status, code: like.code }))) throw e;
          off = true;
        }
      }
      return { reply: (await post(paths.guide, req)) as Answer };
    },
  };
}

export const CHIP_PII_TEXT = "이 이름은 안전 규칙 때문에 보낼 수 없습니다. 화면에서 직접 찾아 주세요."; // 칩 이름이 개인정보 필터에 걸렸을 때

// 보내기 실패 → 화면 문장. 칩 질문이 질문 글 때문에 422 로 막히면 "지우고 다시" 대신 칩 전용 안내 (지울 입력 글이 없다)
export function sendErrorText(e: { status: number; code: string; details?: unknown }, source: SendSource): string {
  const inQuestion = Array.isArray(e.details) && e.details.some((d) => d && d.where === "question");
  return source === "chip" && e.code === "CHAT_PII_BLOCKED" && inQuestion ? CHIP_PII_TEXT : errorText(e);
}
