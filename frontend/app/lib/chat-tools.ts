// 챗봇 도구 결과(#388 POST /chat/tools) 화면의 순수 함수와 타입. React·브라우저 저장소를 쓰지 않아 node --test 로 바로 시험한다.
// 서버 계약: backend/app/services/chat_tools.py (_table, _reply)

import { ApiError } from "./api.ts"; // 서버 오류와 전송 오류를 구분한다
import type { Answer, HistoryTurn } from "./chat.ts"; // 기존 안내 답·이력 모양
import { errorText, sourceHref } from "./chat.ts"; // 공통 오류 문장과 화면 링크 검사

export const EMPTY_TEXT = "해당하는 항목이 없습니다"; // 행이 0개일 때

// 서버가 준 결과 표 하나: 열 · 행(열 key 로 꺼내는 값) · 전체 건수 · 더 있는지 · 화면 링크
export type ToolResult = {
  title: string; summary: string;
  columns: { key: string; label: string }[];
  rows: Record<string, string | number | null>[];
  total: number; more: boolean; link: string;
};
export type Chip = { label: string; pick?: string };
// GUIDE 응답의 guide 칸은 구서버에서 없고, 서버에서 안내 답을 만들지 못했을 때는 null이다
export type ToolReply = { kind: "TOOL" | "GUIDE" | "UNSUPPORTED" | "NEED_INFO"; message: string; result?: ToolResult | null; candidates?: string[]; picks?: Chip[]; guide?: Answer | null };

export const CHAT_TIMEOUT_MS = 30_000;
export type ChatApi = <T>(path: string, options: { method: "POST"; body: unknown; timeoutMs: number; signal?: AbortSignal }) => Promise<T>;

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

export function chipsFor(tool: ToolReply): Chip[] {
  if (tool.kind !== "NEED_INFO") return [];
  if (tool.picks === undefined) return chipNames(tool.candidates).map((label) => ({ label }));
  return Array.isArray(tool.picks) ? tool.picks.filter((c) => (
    typeof c?.label === "string" && c.label.trim() !== "" && typeof c.pick === "string" && c.pick.length > 0
  )).slice(0, 8) : [];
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

function rejectsWithGuide(e: unknown): boolean {
  if (!(e instanceof ApiError) || e.status !== 422 || e.code !== "VALIDATION_ERROR") return false;
  if (!Array.isArray(e.details) || e.details.length !== 1) return false;
  const [detail] = e.details;
  return detail?.field === "with_guide" && detail.reason === "Extra inputs are not permitted";
}

export function createAsker(api: ChatApi, paths: { tools: "/chat/tools"; guide: "/chat/guide" }) {
  return async function ask(
    question: string, history: HistoryTurn[], source: SendSource, toolsOff: boolean,
    signal: AbortSignal, onToolsOff?: () => void,
  ): Promise<{ reply: Answer; tool?: ToolReply }> {
    const options = { method: "POST", signal, timeoutMs: CHAT_TIMEOUT_MS } as const;
    const body = { question, history };
    if (viaTools(source, toolsOff)) {
      try {
        const r = source !== "input" ? await api<ToolReply>(paths.tools, { ...options, body })
          : await api<ToolReply>(paths.tools, { ...options, body: { ...body, with_guide: true } }).catch((e: unknown) => {
            signal.throwIfAborted();
            if (!rejectsWithGuide(e)) throw e; // 구서버가 옵션만 거부했을 때는 옛 요청으로 다시 보낸다
            return api<ToolReply>(paths.tools, { ...options, body });
          });
        signal.throwIfAborted();
        if (r.kind !== "GUIDE") return { reply: toAnswer(r), tool: r };
        if (r.guide !== undefined) return { reply: r.guide ?? toAnswer(r) };
      } catch (e) {
        signal.throwIfAborted();
        if (!(e instanceof ApiError && toolsAreOff(e))) throw e;
        onToolsOff?.();
      }
    }
    const reply = await api<Answer>(paths.guide, { ...options, body });
    signal.throwIfAborted();
    return { reply };
  };
}

export async function selectPick(api: ChatApi, pick: string, signal: AbortSignal) {
  const tool = await api<ToolReply>("/chat/tools/pick", { method: "POST", body: { pick }, timeoutMs: CHAT_TIMEOUT_MS, signal });
  signal.throwIfAborted();
  return { reply: toAnswer(tool), tool };
}

export function chipErrorText(e: Parameters<typeof errorText>[0], signed: boolean): string {
  if (signed && (e.code === "CHAT_PICK_INVALID" || e.status === 400 || e.status === 404)) {
    return "시간이 지났어요. 질문을 다시 보내 주세요.";
  }
  if (e.status === 422 && e.code !== "CHAT_PII_BLOCKED") return "후보를 선택하지 못했어요. 질문을 다시 보내 주세요.";
  return errorText(e);
}
