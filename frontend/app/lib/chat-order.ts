// 챗봇 발주 초안(#314 웹) 화면의 순수 함수와 타입. React·브라우저 저장소를 쓰지 않아 node --test 로 바로 시험한다.
// 서버 계약: backend/app/api/chat.py (orders_router), services/chat_order_web.py, services/chat_order.py
// 흐름: 글 → POST /chat/orders(제안, LLM 1번) → 확인 카드 → [확정] POST /chat/orders/confirm 이 초안(DRAFT)을 만든다 / [취소] POST /chat/orders/cancel
// 서버로 보내는 값은 "사용자가 쓴 글"과 "제안이 준 토큰"뿐이다. 카드의 표 값(품목·수량)은 서버로 돌려보내지 않는다.
import { errorText, sourceHref } from "./chat.ts"; // 개인정보·분당 한도·하루 한도 문장과 사이트 안 경로 검사는 기존 챗봇과 같은 것을 쓴다
import { CHAT_TIMEOUT_MS, type ChatApi } from "./chat-tools.ts";

export const ORDER_INTRO = "어떤 품목을 얼마나 발주할까요? (예: 부족한 재고 전부)"; // [발주 초안 만들기]를 누르면 보이는 안내

type ErrorLike = { status: number; code: string; details?: unknown }; // ApiError 와 같은 칸

// POST /chat/orders 응답
export type ProposalReply = {
  outcome: string; message: string; token: string | null; expires_at: string | null;
  lines: { n: number; product: string; quantity: string; warning?: string | null }[];
  excluded?: { n: number; label: string | null; reason_code: string }[];
  truncated?: { total: number; shown: number } | null;
};

export function shouldOfferOrderRetry(reply: ProposalReply): boolean {
  // 전부 제외된 경우에도 NO_LINES를 쓰므로 웹 응답의 첫 문장과 제외 목록을 함께 확인한다.
  return reply?.outcome === "NO_LINES" && reply.excluded?.length === 0
    && typeof reply.message === "string" && reply.message.startsWith("어떤 품목을 몇 개 발주할지 알아듣지 못했어요.");
}

export function recoverOrderQuestion(question: string): { orderModeSince: null; text: string } {
  return { orderModeSince: null, text: question }; // 질문은 입력창에만 되돌리고 전송은 사용자가 한다.
}
// POST /chat/orders/confirm 응답
export type ConfirmReply = { outcome: string; message: string; purchase_orders?: { id: number; po_number: string; path: string }[] };
// POST /chat/orders/cancel 응답
export type CancelReply = { outcome: string; message: string };

// 확인 카드가 그릴 모양. token 은 상태에만 두고 화면에는 그리지 않는다
export type ProposalCard = { token: string; rows: { key: string; product: string; quantity: string; warning?: string }[]; notes: string[]; expiresAt: string | null };
// 카드의 단계: ready(누를 수 있음) → confirming·cancelling(요청 중, 버튼 꺼짐) → created·cancelled·closed(끝, 다시 안 눌림)
export type OrderPhase = "ready" | "confirming" | "cancelling" | "created" | "cancelled" | "closed";
export type PoLink = { key: string; label: string; href: string };
// 끝난 뒤(또는 다시 눌러 볼 수 있는 실패)에 카드 아래에 보일 글. again 이면 [다시 제안받기]를 보여 준다
export type OrderResult = { text: string; tone: "ok" | "info" | "error"; links: PoLink[]; again: boolean };
export type OrderEntry = { card: ProposalCard; phase: OrderPhase; result?: OrderResult };

// 서버 message 에서 "제외·안내" 줄만 뽑는다. 첫 줄은 질문 문장, "• " 줄은 표와 같은 내용이라 빼고, 나머지(건너뛴 번호와 사유 등)를 글자로 보여 준다
// 예) "이대로…?\n• A — 3박스\n2번 B: 추천 수량의 3배를 넘어요" → ["2번 B: 추천 수량의 3배를 넘어요"]
export function noteLines(message: string): string[] {
  return String(message ?? "").split("\n").slice(1).map((l) => l.trim()).filter((l) => l !== "" && !l.startsWith("•"));
}

// 서버 chat_order.NOTE와 같은 제외 사유. 새 코드는 일반 안내를 쓴다
const EXCLUSION_TEXT = new Map([
  ["UNKNOWN_NUMBER", "목록에 없는 번호예요"],
  ["DUPLICATE", "같은 번호가 여러 번 있어 건너뛰었어요"],
  ["BAD_QUANTITY", "수량이 올바르지 않아요"],
  ["NOT_DIVISIBLE", "박스 품목이에요. 3박스처럼 박스 수로 보내 주세요"],
  ["TOO_MANY", "추천 수량의 3배를 넘어요"],
  ["ALREADY_DRAFT", "이미 작성 중 발주서에 있어요"],
  ["ALREADY_APPROVED", "이미 승인된 발주서에 있어 제외했어요"],
]);

// 제안 응답 → 확인 카드. 확정할 수 없는 모양(OK 가 아님, 토큰·줄 없음)이면 null
export function toProposalCard(r: ProposalReply): ProposalCard | null {
  if (r?.outcome !== "OK" || typeof r.token !== "string" || r.token === "" || !Array.isArray(r.lines) || r.lines.length === 0) return null;
  const notes = Array.isArray(r.excluded)
    ? r.excluded.flatMap((item) => {
      if (!item || !Number.isInteger(item.n)) return [];
      const label = typeof item.label === "string" && item.label ? ` ${item.label}` : "";
      return [`${item.n}번${label}: ${EXCLUSION_TEXT.get(item.reason_code) ?? "제외했어요"}`];
    })
    : noteLines(r.message);
  if (r.truncated) notes.push(`추천 ${r.truncated.total}개 중 앞 ${r.truncated.shown}개만 보여요`);
  return {
    token: r.token,
    rows: r.lines.map((l, i) => ({
      key: String(i), product: String(l?.product ?? ""), quantity: String(l?.quantity ?? ""),
      warning: typeof l?.warning === "string" && l.warning.trim() ? l.warning : undefined,
    })),
    notes,
    expiresAt: typeof r.expires_at === "string" ? r.expires_at : null,
  };
}

// 만료 시각 안내: 서울 시각 "HH:MM". 모르는 모양이면 null (그러면 안내를 숨긴다)
export function expiresText(iso: string | null): string | null {
  const d = iso ? new Date(iso) : null;
  if (!d || Number.isNaN(d.getTime())) return null;
  return new Intl.DateTimeFormat("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Seoul" }).format(d);
}

// 발주서 링크: 서버가 준 경로가 "/purchase-orders/숫자" 일 때만 (sourceHref 의 사이트 안 경로 검사도 함께 통과해야 한다). 그 밖이면 링크가 없다
const PO_PATH = /^\/purchase-orders\/\d+$/;
export function poLinks(list: unknown): PoLink[] {
  if (!Array.isArray(list)) return [];
  return list.flatMap((p, i) => {
    const href = typeof p?.path === "string" && PO_PATH.test(p.path) ? sourceHref(p.path) : null;
    const label = typeof p?.po_number === "string" && p.po_number !== "" ? p.po_number : `발주서 ${i + 1}`;
    return href ? [{ key: String(i), label, href }] : []; // key 는 순번(서버 id 가 겹쳐도 안전)
  });
}

const toLike = (e: unknown): ErrorLike => (e && typeof (e as ErrorLike).status === "number" ? (e as ErrorLike) : { status: 0, code: "NETWORK_ERROR" });

// 제안·확정·취소의 서버 오류 → 화면 문장. 서버 원문은 내보내지 않는다. off 는 "발주 기능이 꺼짐"(진입 모드를 끝낸다)
export function orderErrorText(e: ErrorLike): { text: string; off: boolean } {
  if (e.code === "CHAT_DISABLED" || (e.status === 503 && e.code !== "LLM_UNAVAILABLE")) {
    return { text: "지금은 챗봇으로 발주 초안을 만들 수 없어요. 발주 추천 화면에서 만들어 주세요.", off: true };
  }
  if (e.status === 502 || e.status === 504) return { text: "서버가 응답하지 않아요. 잠시 뒤 다시 해 주세요.", off: false }; // 시간 초과
  if (["LLM_UNAVAILABLE", "CHAT_RATE_LIMITED", "CHAT_PII_BLOCKED", "CHAT_DAILY_LIMIT", "VALIDATION_ERROR", "NETWORK_ERROR"].includes(e.code) || e.status === 0 || e.status === 403) {
    return { text: errorText(e), off: false }; // 기존 챗봇 문장 재사용 (한도 초 안내·개인정보 종류)
  }
  return { text: "처리하지 못했어요. 잠시 뒤 다시 해 주세요.", off: false };
}

// 제안 결과(오류 응답 아님)의 outcome → 안내 글. LLM 오류는 우리 문장으로 바꾸고, 나머지 서버 message 는 고정 문장이라 그대로 쓴다
const LLM_TEXT: Record<string, string> = {
  LLM_DISABLED: "지금은 챗봇으로 발주 초안을 만들 수 없어요. 발주 추천 화면에서 만들어 주세요.",
  LLM_TIMEOUT: "응답이 늦어지고 있어요. 잠시 뒤 다시 보내 주세요.",
  LLM_UPSTREAM: "응답이 늦어지고 있어요. 잠시 뒤 다시 보내 주세요.",
  LLM_DAILY_LIMIT: "오늘은 챗봇을 더 쓸 수 없어요. 발주 추천 화면에서 만들어 주세요.",
  LLM_BUDGET: "오늘은 챗봇을 더 쓸 수 없어요. 발주 추천 화면에서 만들어 주세요.",
  LLM_BAD_OUTPUT: "요청을 이해하지 못했어요. 품목과 수량을 조금 바꿔 다시 보내 주세요.",
  LLM_TOO_LARGE: "글이 너무 길어요. 줄여서 다시 보내 주세요.",
};

// 제안 한 번의 결과: 카드가 생기거나(CARD), 안내 글(TEXT, end=true 면 진입 모드를 끝냄), 요청 실패(FAIL, 질문을 목록에서 빼고 오류 줄)
export type ProposeOutcome =
  | { kind: "CARD"; card: ProposalCard }
  | { kind: "TEXT"; text: string; end: boolean; canRetryAsQuestion?: true }
  | { kind: "FAIL"; text: string; end: boolean };

export async function proposeOrder(api: ChatApi, question: string, signal?: AbortSignal): Promise<ProposeOutcome> {
  let r: ProposalReply;
  try {
    r = await api<ProposalReply>("/chat/orders", { method: "POST", body: { question }, timeoutMs: CHAT_TIMEOUT_MS, signal }); // 사용자가 쓴 글만 보낸다 (history 없음)
  } catch (e) {
    const { text, off } = orderErrorText(toLike(e));
    return { kind: "FAIL", text, end: off };
  }
  const card = toProposalCard(r);
  if (card) return { kind: "CARD", card };
  const end = ["LLM_DISABLED", "NOT_LINKED", "LLM_DAILY_LIMIT", "LLM_BUDGET"].includes(r?.outcome); // 다시 써 봐야 소용없는 경우
  const text = LLM_TEXT[r?.outcome] ?? (typeof r?.message === "string" && r.message !== "" ? r.message : "발주 초안을 제안하지 못했어요. 다시 보내 주세요.");
  return { kind: "TEXT", text, end, ...(shouldOfferOrderRetry(r) && { canRetryAsQuestion: true }) };
}

const AGAIN = "다시 제안받으려면 아래 버튼을 눌러 주세요.";
type Settled = { phase: OrderPhase; result: OrderResult };

// 확정·취소 응답의 outcome → 끝난 카드. 서버가 모르는 코드를 주면 서버의 고정 문장을 그대로 보여 준다(닫힌 카드)
function settled(action: "confirm" | "cancel", r: ConfirmReply | CancelReply): Settled {
  switch (r?.outcome) {
    case "OK":
      return action === "confirm"
        ? { phase: "created", result: { text: "발주 초안을 만들었어요. 승인된 발주가 아니라 초안이에요. 승인은 발주서 화면에서 관리자가 해요.", tone: "ok", links: poLinks((r as ConfirmReply).purchase_orders), again: false } }
        : { phase: "cancelled", result: { text: "취소했어요. 아무것도 만들지 않았어요.", tone: "info", links: [], again: false } };
    case "ALREADY_DONE":
      return { phase: "closed", result: { text: "이미 처리된 요청이에요. 발주서 목록에서 확인해 주세요.", tone: "info", links: [{ key: "list", label: "발주서 목록", href: "/purchase-orders" }], again: false } };
    case "EXPIRED":
      return { phase: "closed", result: { text: `확인 시간이 지났어요. ${AGAIN}`, tone: "error", links: [], again: true } };
    case "CHANGED":
    case "INVALID_TOKEN":
      return { phase: "closed", result: { text: `품목 정보가 바뀌었거나 확인 정보가 올바르지 않아요. ${AGAIN}`, tone: "error", links: [], again: true } };
    case "WRONG_USER":
      return { phase: "closed", result: { text: "요청한 사람만 확인할 수 있어요.", tone: "error", links: [], again: false } };
    case "BLOCKED_ALREADY_IN_ORDER": { // 이미 발주서에 든 품목: 같은 카드로는 성공할 수 없어 닫고, 새로 제안받게 한다 (서버 message 는 고정 문장)
      const msg = typeof r?.message === "string" && r.message !== "" ? r.message : "이미 발주서에 든 품목이 있어요.";
      return { phase: "closed", result: { text: `${msg} ${AGAIN}`, tone: "error", links: [{ key: "list", label: "발주서 목록", href: "/purchase-orders" }], again: true } };
    }
    default: {
      const text = typeof r?.message === "string" && r.message !== "" ? r.message : "처리하지 못했어요. 발주 추천 화면에서 확인해 주세요.";
      return { phase: "closed", result: { text, tone: "error", links: [], again: false } };
    }
  }
}

// 확정·취소 요청이 실패(오류 응답)했을 때: 꺼짐이면 카드를 닫고, 그 밖이면 다시 누를 수 있게 ready 로 돌린다.
// 다시 눌러도 같은 토큰은 서버가 한 번만 받아 주므로 초안이 두 번 만들어지지 않는다(이미 만들어졌으면 ALREADY_DONE)
function failed(e: unknown, action: "confirm" | "cancel"): Settled {
  const like = toLike(e);
  const { text, off } = orderErrorText(like);
  return off || like.status === 403 || like.code === "VALIDATION_ERROR" // 다시 눌러도 안 되는 오류는 닫는다

    ? { phase: "closed", result: { text, tone: "error", links: [], again: false } }
    : { phase: "ready", result: { text: action === "confirm" ? `${text} 다시 눌러도 같은 초안이 두 번 만들어지지 않아요.` : `${text} 다시 눌러 주세요.`, tone: "error", links: [], again: false } };
}

// 카드 하나의 [확정]·[취소] 실행기. api 를 주입받는다. 같은 카드에서 요청 중이거나 이미 끝났으면 요청을 보내지 않고 null (연타 방지)
export function createOrderRunner(api: ChatApi) {
  const busy = new Set<string>(); // 요청 중인 카드의 key (상태 갱신보다 먼저 막으려고 일반 집합으로 즉시 잠근다)
  return {
    async act(cardKey: string, entry: OrderEntry, action: "confirm" | "cancel", onPhase?: (e: OrderEntry) => void, signal?: AbortSignal): Promise<OrderEntry | null> {
      if (entry.phase !== "ready" || busy.has(cardKey)) return null;
      busy.add(cardKey);
      onPhase?.({ ...entry, phase: action === "confirm" ? "confirming" : "cancelling", result: undefined }); // 버튼이 곧바로 꺼지게
      try {
        const path = action === "confirm" ? "/chat/orders/confirm" : "/chat/orders/cancel";
        const r = await api<ConfirmReply | CancelReply>(path, { method: "POST", body: { token: entry.card.token }, timeoutMs: CHAT_TIMEOUT_MS, signal }); // 토큰만 보낸다
        return { ...entry, ...settled(action, r) };
      } catch (e) {
        return { ...entry, ...failed(e, action) };
      } finally {
        busy.delete(cardKey);
      }
    },
  };
}

// 카드 버튼을 누를 수 있는지: ready 일 때만 (요청 중·끝난 카드는 꺼진다)
export const canAct = (e: OrderEntry): boolean => e.phase === "ready";
