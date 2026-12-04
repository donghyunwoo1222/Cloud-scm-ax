// 안내 챗봇(#199) 화면의 순수 함수와 타입. React·브라우저 저장소를 쓰지 않아 node --test 로 바로 시험한다.
// 서버 계약: backend/app/api/chat.py, schemas/chat.py, services/chat_guide.py
import type { OrderEntry } from "./chat-order.ts"; // 발주 초안 확인 카드(#314): 대화 칸에 함께 붙는다
import type { ToolReply } from "./chat-tools.ts"; // 도구 결과 답(#388): 화면 목록의 한 칸에 함께 붙는다

export const MAX_QUESTION = 500; // 질문 글자 수 상한 (서버 스키마와 같다)
export const MAX_TURNS = 10; // 이전 대화로 서버에 보낼 수 있는 질문 수 상한 (서버 history 상한과 같다)

// GET /chat/guide/toc 의 항목 하나
export type GuideItem = { id: string; title: string; path: string | null; target: string; status: string };
// GET /chat/guide/toc 응답
export type Toc = { enabled: boolean; items: GuideItem[] };
// 답에 붙는 출처. path 는 서버가 안내서의 "화면:" 줄로 만든 값이고 null 이면 아직 화면이 없다
export type Source = { id: string; title: string; path: string | null };
// POST /chat/guide 응답
export type Answer = { kind: "ANSWER" | "NOT_FOUND" | "DATA_QUESTION"; answer: string; sources: Source[] };
// 답 하나의 피드백 상태: 보내는 중 / 기록됨 / 실패(그 칸에만 보일 문장). 없으면 아직 안 누름
export type Feedback = { state: "sending" | "done" | "interrupted" } | { state: "error"; message: string };
// 화면 목록의 대화 한 칸. reply 가 null 이면 아직 답을 기다리는 중("보내는 중…")
export type Turn = { key: number; question: string; reply: Answer | null; tool?: ToolReply; order?: OrderEntry; feedback?: Feedback; fromChip?: true; canRetryAsQuestion?: true };
// 서버에 보내는 이전 대화 한 칸: 질문과 출처 ID 만 (답 글은 절대 보내지 않는다)
export type HistoryTurn = { question: string; sources: string[] };

// 이전 대화 만들기: 답이 온 질문만, 질문 글과 출처 ID 만 담는다. 실패해 목록에서 빠진 질문과 대기 중인 질문은 없다
// 예) [성공 A(출처 G-PO), 대기 B] → [{question:"A", sources:["G-PO"]}]
export function buildHistory(turns: Turn[]): HistoryTurn[] {
  return turns
    .filter((t) => t.reply !== null && !t.order && !t.fromChip && !t.canRetryAsQuestion) // 발주 카드·조회로 다시 물을 수 있는 발주 요청·구서버 후보 이름은 이력에서 뺀다
    .map((t) => ({ question: t.question, sources: (t.reply?.sources ?? []).map((s) => s.id) })) // 답 글은 버린다
    .slice(-MAX_TURNS); // 안전장치: 화면이 10개에서 입력을 막으므로 보통은 잘리지 않는다
}

export type SendCheck = "OK" | "EMPTY" | "TOO_LONG" | "FULL"; // 보낼 수 있으면 OK, 아니면 이유

// 보낼 수 있는지: 공백뿐이면 EMPTY, 앞뒤 공백을 뺀 길이가 500자 초과면 TOO_LONG, 성공한 질문이 10개 찼으면 FULL
export function checkSend(text: string, doneCount: number): SendCheck {
  if (doneCount >= MAX_TURNS) return "FULL"; // 새 대화를 시작해야 한다
  const trimmed = text.trim(); // 서버도 앞뒤 공백을 뺀 뒤 길이를 센다
  if (trimmed.length === 0) return "EMPTY";
  if (trimmed.length > MAX_QUESTION) return "TOO_LONG";
  return "OK";
}

// Enter 로 전송할지: Shift+Enter 는 줄바꿈, 한글 조합 중 Enter 는 글자 확정이라 전송하지 않는다
export function shouldSendOnEnter(e: { key: string; shiftKey: boolean; isComposing: boolean }): boolean {
  return e.key === "Enter" && !e.shiftKey && !e.isComposing;
}

// 출처 링크 고르기: 사이트 안 경로("/" 로 시작, "//"·"/\" 로 시작하지 않음)만 링크로 쓴다. 그 밖(null·http 주소 등)은 링크 없음
// 공백류(탭·줄바꿈 포함)와 역슬래시가 하나라도 있으면 링크가 아니다: 브라우저가 주소의 탭·줄바꿈을 지워 "/(탭)/evil.com" 이 "//evil.com" 이 될 수 있다
export function sourceHref(path: string | null): string | null {
  if (!path || !path.startsWith("/") || path.startsWith("//") || /[\s\\]/.test(path)) return null;
  return path;
}

// 목차 항목의 "물어보기" 질문 글. 예) "발주서 승인" → "발주서 승인 방법을 알려 주세요"
export const askText = (title: string) => `${title} 방법을 알려 주세요`;

// 이 화면 안내: 현재 화면 경로와 맞는 목차 항목을 최대 3개 (같은 경로가 여럿이면 앞에서부터 3개)
// 예) pathname "/purchase-orders/3" 는 path "/purchase-orders" 항목과 맞는다 (사이드 메뉴의 현재 화면 표시와 같은 규칙)
export function itemsForPath(items: GuideItem[], pathname: string): GuideItem[] {
  return items
    .filter((i) => i.path !== null && (pathname === i.path || pathname.startsWith(`${i.path}/`)))
    .slice(0, 3);
}

// 개인정보 종류 이름. 서버가 details 로 주는 값: email / phone / rrn (backend chat_guide._PII)
const PII_NAME: [string, string][] = [["phone", "전화번호"], ["email", "이메일 주소"], ["rrn", "주민등록번호"]];

// 서버가 준 PII 위치 목록(details)에서 "질문"에 든 종류 이름을 모은다. 예) [{where:"question",kinds:["phone"]}] → ["전화번호"]
function piiNames(details: unknown, where: "question" | "history"): string[] {
  if (!Array.isArray(details)) return [];
  const kinds = new Set<string>();
  for (const d of details) {
    if (d && d.where === where && Array.isArray(d.kinds)) d.kinds.forEach((k: unknown) => kinds.add(String(k)));
  }
  return PII_NAME.filter(([kind]) => kinds.has(kind)).map(([, name]) => name);
}

type ErrorLike = { status: number; code: string; details?: unknown }; // ApiError 와 같은 칸 (테스트에서 객체로 흉내 낸다)

const DISABLED = "지금은 사용법 안내를 쓸 수 없어요. 아래 목차에서 찾아보세요.";
const DAILY = "오늘은 사용법 안내를 더 쓸 수 없어요. 내일 다시 쓰거나 목차에서 찾아보세요.";
const TOO_LONG = "대화가 너무 길어요. 새 대화를 시작해 주세요.";

// 서버 오류 → 화면 문장. 서버 원문과 사유 코드는 화면에 내보내지 않는다
export function errorText(e: ErrorLike): string {
  const reason = (e.details as { reason?: string } | null)?.reason; // LLM_UNAVAILABLE 의 사유
  switch (e.code) {
    case "CHAT_DISABLED":
      return DISABLED;
    case "CHAT_RATE_LIMITED": {
      const wait = (e.details as { retry_after_seconds?: unknown } | null)?.retry_after_seconds;
      return `질문이 너무 빨라요. ${typeof wait === "number" ? wait : 60}초 뒤에 다시 보내 주세요.`;
    }
    case "CHAT_PII_BLOCKED": {
      const names = piiNames(e.details, "question");
      if (names.length === 0 && piiNames(e.details, "history").length > 0) {
        return "이전 대화에 개인정보로 보이는 내용이 있어요. 새 대화를 시작해 주세요."; // 이전 질문에만 있으면 질문을 지워도 소용없다
      }
      return `질문에 ${names.length ? names.join("·") : "개인정보"}로 보이는 내용이 있어 보내지 않았어요. 그 부분을 지우고 다시 보내 주세요.`;
    }
    case "CHAT_DAILY_LIMIT":
      return DAILY;
    case "LLM_UNAVAILABLE":
      if (reason === "DISABLED") return DISABLED;
      if (reason === "DAILY_LIMIT" || reason === "BUDGET") return DAILY; // 회사 상한과 월 예산을 구분하지 않는다
      if (reason === "TIMEOUT" || reason === "UPSTREAM") return "안내 서버가 응답하지 않아요. 잠시 뒤 다시 보내 주세요.";
      if (reason === "BAD_OUTPUT") return "답을 만들지 못했어요. 질문을 조금 바꿔 다시 보내 주세요.";
      if (reason === "TOO_LARGE") return TOO_LONG;
      break; // 모르는 사유는 아래 공통 처리
    case "VALIDATION_ERROR":
      return TOO_LONG;
    case "TIMEOUT":
      return "응답이 늦어요. 다시 보내 주세요.";
    case "NETWORK_ERROR":
      return "서버에 연결할 수 없어요. 인터넷 연결을 확인해 주세요.";
  }
  if (e.status === 0) return "서버에 연결할 수 없어요. 인터넷 연결을 확인해 주세요.";
  if (e.status === 403) return "이 기능을 쓸 권한이 없어요.";
  return "답을 받지 못했어요. 잠시 뒤 다시 보내 주세요.";
}

// 아래 칸에 보여 줄 안내 문장: 입력창이 숨겨졌으면(noInput) 오류 줄과 상관없이 항상 고정 안내(오류가 같은 문장이어도 한 번만),
// 아니면 오류가 있을 때만 그 문장. 예) {noInput:true, error:""} → DISABLED, {noInput:false, error:""} → ""
export function panelNotice(s: { noInput: boolean; error: string }): string {
  return s.noInput ? DISABLED : s.error;
}

// 한글 조합이나 다른 드롭다운에 쓰인 Esc는 챗봇에서 다시 처리하지 않는다.
export function shouldCloseOnKey(e: { key: string; isComposing: boolean; defaultPrevented?: boolean; repeat?: boolean }): boolean {
  return e.key === "Escape" && !e.isComposing && !e.defaultPrevented && !e.repeat;
}

// 이 오류가 오면 입력창을 숨기고 목차만 보여 줄지 (스위치 꺼짐·LLM 꺼짐)
export function hidesInput(e: ErrorLike): boolean {
  return e.code === "CHAT_DISABLED" || (e.code === "LLM_UNAVAILABLE" && (e.details as { reason?: string } | null)?.reason === "DISABLED");
}

// ----- 패널 대화 상태 (리듀서) -----
// 대화 목록·오류 줄·입력 숨김을 바꾸는 곳을 이 함수 하나로 모은다. 한 동작이 바꾸는 칸이 정해져 있어
// "한 곳이 넣은 상태를 다른 곳이 지우는" 실수를 시험(chat.test.ts 의 전이 표)으로 막는다
export type ChatState = { turns: Turn[]; error: string; noInput: boolean };
export const initialChat: ChatState = { turns: [], error: "", noInput: false };

export type ChatAction =
  | { type: "SEND_START"; key: number; question: string; fromChip?: true } // 질문을 "보내는 중…"으로 붙이고 오류 줄을 비운다
  | { type: "SEND_OK"; key: number; reply: Answer; tool?: ToolReply; order?: OrderEntry; canRetryAsQuestion?: true } // 그 질문에 답을 붙인다 (도구 답이면 tool 도)
  | { type: "SEND_FAIL"; key: number; error: string } // 그 질문을 빼고 오류 줄을 쓴다
  | { type: "DISABLED"; key: number; error: string } // SEND_FAIL + 입력창 숨김 (스위치·LLM 꺼짐)
  | { type: "ORDER_SET"; key: number; order: OrderEntry } // 그 칸의 확인 카드 단계·결과만 바꾼다 (새 대화로 칸이 사라졌으면 무시)
  | { type: "NEW_CHAT" } // 대화와 오류 줄을 비운다 (입력 숨김은 그대로)
  | { type: "NOTICE"; error: string } // 후보 선택은 기존 질문 칸을 유지한다
  | { type: "CANCEL_PENDING" } // 패널을 숨길 때 진행 중 상태만 되돌린다
  | { type: "FEEDBACK_START"; key: number } // 그 답 칸만 "보내는 중" (오류 줄·입력 숨김은 건드리지 않는다)
  | { type: "FEEDBACK_OK"; key: number } // 그 답 칸만 "기록됨"
  | { type: "FEEDBACK_FAIL"; key: number; message: string }; // 그 답 칸에만 실패 문장 (다시 누를 수 있다)

// 한 칸의 피드백만 바꾼다. 새 대화로 그 칸이 사라졌으면 상태를 그대로 돌려준다
function withFeedback(s: ChatState, key: number, feedback: Feedback): ChatState {
  if (!s.turns.some((t) => t.key === key)) return s;
  return { ...s, turns: s.turns.map((t) => (t.key === key ? { ...t, feedback } : t)) };
}

export function chatReducer(s: ChatState, a: ChatAction): ChatState {
  switch (a.type) {
    case "SEND_START":
      return { ...s, error: "", turns: [...s.turns, { key: a.key, question: a.question, reply: null, ...(a.fromChip && { fromChip: true }) }] };
    case "SEND_OK":
      return { ...s, turns: s.turns.map((t) => (t.key === a.key ? { ...t, reply: a.reply, tool: a.tool, order: a.order, ...(a.canRetryAsQuestion && { canRetryAsQuestion: true }) } : t)) }; // 새 대화로 사라진 칸이면 아무것도 붙이지 않는다
    case "SEND_FAIL":
      return { ...s, error: a.error, turns: s.turns.filter((t) => t.key !== a.key) };
    case "DISABLED":
      return { ...s, error: a.error, noInput: true, turns: s.turns.filter((t) => t.key !== a.key) };
    case "ORDER_SET":
      return { ...s, turns: s.turns.map((t) => (t.key === a.key && t.order ? { ...t, order: a.order } : t)) };
    case "NEW_CHAT":
      return { ...s, turns: [], error: "" };
    case "NOTICE":
      return { ...s, error: a.error };
    case "CANCEL_PENDING":
      return {
        ...s,
        turns: s.turns.filter((t) => t.reply !== null).map((t) => {
          const order = t.order?.phase === "confirming" || t.order?.phase === "cancelling"
            ? { ...t.order, phase: "ready" as const } : t.order;
          // 피드백은 이미 기록됐을 수 있어 패널을 다시 열어도 같은 답에 재전송하지 않는다
          const feedback = t.feedback?.state === "sending" ? { state: "interrupted" as const } : t.feedback;
          return order === t.order && feedback === t.feedback ? t : { ...t, order, feedback };
        }),
      };
    case "FEEDBACK_START":
      return withFeedback(s, a.key, { state: "sending" });
    case "FEEDBACK_OK":
      return withFeedback(s, a.key, { state: "done" });
    case "FEEDBACK_FAIL":
      return withFeedback(s, a.key, { state: "error", message: a.message });
  }
}

// ----- 피드백 ("도움이 됐어요 / 아니에요") -----

// 버튼을 보일 답: ANSWER 만 (NOT_FOUND·DATA_QUESTION 은 서버 고정 문장이라 평가할 내용이 없다)
export const showsFeedback = (reply: Answer | null): boolean => reply?.kind === "ANSWER";

// 다시 누를 수 있는지: 아직 안 눌렀거나 실패했을 때만 (보내는 중·기록됨이면 꺼진다)
export const canGiveFeedback = (f: Feedback | undefined): boolean => !f || f.state === "error";

// 피드백 실패 문장 (서버 원문 미노출). 스위치가 꺼졌으면 따로 알린다
export function feedbackErrorText(e: ErrorLike): string {
  return e.code === "CHAT_DISABLED" ? "지금은 의견을 보낼 수 없어요." : "의견을 보내지 못했어요. 잠시 뒤 다시 눌러 주세요.";
}
