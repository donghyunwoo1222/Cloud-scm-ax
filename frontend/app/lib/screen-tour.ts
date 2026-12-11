// 화면별 첫 방문 안내(둘러보기)의 순수 로직: 단계 문장, 주소→화면 찾기, "봤음" 기록, 단계 이동.
// 화면 그리기는 screen-tour-card.tsx 가 맡는다. 여기에는 브라우저 부품(window 등)이 없어 node --test 로 시험한다.

export type TourTerm = { name: string; text: string }; // 용어 한 줄 풀이
export type TourStep = { target: string; title: string; body: string; terms?: TourTerm[] }; // target = 화면의 data-tour 값
export type Tour = { key: string; path: string; name: string; steps: TourStep[] };

// 문장을 크게 바꾸면 키 끝의 v1 을 v2 로 올려 한 번 더 보이게 한다 (tourStorageKey)
export const TOUR_OPEN_EVENT = "scm:open-tour"; // 화면 안내 버튼·챗봇이 보내고 안내 카드가 듣는 창 이벤트

// 용어 풀이는 CLAUDE.md 5장의 공식과 같은 말이다 (숫자를 바꾸면 이 문장도 함께 고친다)
const AVAILABLE: TourTerm = { name: "가용재고", text: "현재고 + 들어오는 중인 발주 수량" };
const REORDER: TourTerm = { name: "재주문점", text: "가용재고가 이 아래로 떨어지면 발주할 때예요. 일평균 판매 × 리드타임 + 안전재고" };

export const TOURS: Tour[] = [
  {
    key: "dashboard", path: "/dashboard", name: "대시보드",
    steps: [
      { target: "dashboard-todo", title: "오늘 할 일",
        body: "가장 먼저 할 일 하나를 크게, 나머지는 순서대로 보여 줘요. 버튼을 누르면 그 일을 하는 화면으로 가요." },
      { target: "dashboard-shortage", title: "발주 검토가 필요한 품목",
        body: "재고가 모자라 곧 발주해야 할 품목이에요. 품목 이름을 누르면 발주 추천 화면으로 가요.",
        terms: [AVAILABLE, REORDER] },
      { target: "dashboard-review", title: "재고 점검",
        body: "너무 많이 쌓였거나(과잉재고) 오래 팔리지 않은(장기재고) 품목이에요. 기준 일수는 카드에 적혀 있어요." },
      { target: "dashboard-insights", title: "점검 제안",
        body: "판매·입출고·발주 기록에서 찾은 고치면 좋을 점을 보여 줘요. 제안의 '화면에서 고치기' 링크를 누르면 고칠 수 있는 화면으로 가요." },
    ],
  },
  {
    key: "inventory", path: "/inventory", name: "재고 현황",
    steps: [
      { target: "inventory-filter", title: "찾기와 거르기",
        body: "품목 이름·SKU로 찾고, 재고 상태(부족·정상·판단 불가)로 좁혀 볼 수 있어요." },
      { target: "inventory-table", title: "재고 표",
        body: "품목 이름을 누르면 입출고 이력이 아래에 열려요. 상태(부족·판단 불가)는 판매 기록으로 계산해요.",
        terms: [
          { name: "현재고", text: "입출고 기록을 모두 더한 수량" },
          { name: "일평균 판매", text: "최근 30일(오늘 포함) 판매 출고 ÷ 30. 폐기·기타 출고는 빼요" },
        ] },
    ],
  },
  {
    key: "recommendations", path: "/recommendations", name: "발주 추천",
    steps: [
      { target: "reco-list", title: "추천 목록",
        body: "추천 품목이 있으면 이 표에 나와요. 품목 줄의 '자세히'를 누르면 계산 이유가 펼쳐져요.",
        terms: [
          AVAILABLE,
          { name: "추천 수량", text: "리드타임과 다음 보충 기간(지금은 14일로 가정) 동안 팔릴 양 + 안전재고 − 가용재고" },
        ] },
      { target: "reco-make", title: "발주서 만들기",
        body: "발주할 품목을 체크하고 '발주서 초안 만들기'를 누르면 공급업체별 '작성 중' 발주서가 만들어져요. 승인은 발주 화면에서 해요." },
    ],
  },
  {
    key: "po-new", path: "/purchase-orders/new", name: "발주서 작성",
    steps: [
      { target: "po-supplier", title: "공급업체와 납기",
        body: "먼저 공급업체를 골라요. 공급업체마다 리드타임이 정해져 있어요.",
        terms: [{ name: "리드타임", text: "주문하고 물건이 들어올 때까지 걸리는 날수" }] },
      { target: "po-lines", title: "품목과 수량",
        body: "품목을 고르고 수량과 단가를 확인해요. '기본 품목 추가'는 그 공급업체의 기본 품목을 한 번에 넣어요." },
      { target: "po-save", title: "저장과 승인",
        body: "저장하면 '작성 중' 초안이 돼요. 관리자가 승인해야 다음 단계로 넘어가요." },
    ],
  },
];

// 마지막 단계에서는 챗봇 버튼도 같은 테두리로 가리킨다 (data-tour 값은 chat-popup.tsx 의 버튼에 있다)
export const CHAT_FAB_TARGET = "chat-fab";
export const highlightsChatFab = (state: TourState, total: number) => state.open && total > 0 && state.step === total - 1;

// 주소(pathname)에 맞는 안내. 화면 주소가 같을 때만 찾고(끝의 / 는 무시) 없으면 undefined
export function tourForPath(pathname: string): Tour | undefined {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  return TOURS.find((tour) => tour.path === path);
}

// "봤음" 기록 키. 예) scm.tour.dashboard.v1
export const tourStorageKey = (key: string) => `scm.tour.${key}.v1`;

type ReadStore = Pick<Storage, "getItem">;
type WriteStore = Pick<Storage, "setItem">;

// 처음 방문이면 true. 저장소가 없거나 읽다가 오류가 나면(비공개 창 등) 자동으로 열지 않는다
export function shouldAutoOpen(storage: ReadStore | null, key: string): boolean {
  if (!storage) return false;
  try { return storage.getItem(tourStorageKey(key)) === null; } catch { return false; }
}

// 봤다고 기록한다. 저장하지 못해도 안내는 닫힌다
export function markSeen(storage: WriteStore | null, key: string) {
  try { storage?.setItem(tourStorageKey(key), "1"); } catch { /* 저장 실패는 무시: 다음 방문에 한 번 더 보일 뿐 */ }
}

export type TourState = { open: boolean; step: number }; // step 은 0부터
export type TourAction = "open" | "next" | "prev" | "finish" | "key-next";
export const CLOSED: TourState = { open: false, step: 0 };

// next = "다음" 버튼(마지막 단계에서는 "다 봤어요"라 닫힘), key-next = → 키(마지막 단계에서는 아무 일 없음)
export function tourReducer(state: TourState, action: TourAction, total: number): TourState {
  switch (action) {
    case "open": return { open: true, step: 0 }; // 버튼·챗봇으로 다시 열면 항상 1단계부터
    case "prev": return state.open ? { open: true, step: Math.max(0, state.step - 1) } : state;
    case "key-next": return state.open && state.step < total - 1 ? { open: true, step: state.step + 1 } : state;
    case "next": return !state.open ? state : state.step < total - 1 ? { open: true, step: state.step + 1 } : CLOSED;
    case "finish": return CLOSED;
  }
}

// 카드 안에서 누른 키 → 동작. 한글 입력 중(isComposing)이거나 상관없는 키는 null
export function keyToAction(event: { key: string; isComposing?: boolean }): TourAction | null {
  if (event.isComposing) return null;
  if (event.key === "ArrowRight") return "key-next";
  if (event.key === "ArrowLeft") return "prev";
  if (event.key === "Escape") return "finish";
  return null;
}
