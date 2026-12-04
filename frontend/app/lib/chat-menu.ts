import type { GuideItem } from "./chat.ts";

// 안내서 제목은 복사하지 않고 목차 API에서 ID로 찾아 쓴다.
const POPULAR_IDS = ["G-RECO", "G-PO-APPROVE", "G-PO-REMIND", "G-CORRECTION", "G-PRODUCT-IMPORT"];

const GUIDE_GROUPS = [
  { title: "시작하기", ids: ["G-START", "G-SUPPLIER", "G-PRODUCT"] },
  {
    title: "재고 업무",
    ids: ["G-IMPORTS", "G-PRODUCT-IMPORT", "G-RECEIPT", "G-SHIPMENT", "G-SALES-IMPORT",
      "G-RECEIPT-IMPORT", "G-STOCK", "G-SALES-ANALYTICS", "G-CORRECTION"],
  },
  {
    title: "구매 업무",
    ids: ["G-RECO", "G-PO-CREATE", "G-PO-APPROVE", "G-PO-SEND", "G-PO-REMIND", "G-PO-RECEIVE"],
  },
];

export const CHAT_MODES = [
  { id: "guide", label: "사용법", hint: "화면 사용법을 물어보세요" },
  { id: "data", label: "데이터 조회", hint: "예: 부족한 재고 알려 줘" },
  { id: "order", label: "발주 초안", hint: "입력한 모든 말을 발주 요청으로 처리해요. 다른 질문은 위에서 모드를 바꾸세요" },
] as const;

export type ChatMode = (typeof CHAT_MODES)[number]["id"];

export function guideMenu(items: GuideItem[], query: string) {
  const byId = new Map(items.map((item) => [item.id, item])); // 목록 순서는 위의 업무 순서를 따른다
  const select = (ids: string[]) => ids.map((id) => byId.get(id)).filter((item) => item !== undefined);
  const groups = GUIDE_GROUPS.map(({ title, ids }) => ({ title, items: select(ids) }));
  const count = groups.reduce((total, group) => total + group.items.length, 0);
  const keyword = query.trim().toLowerCase();

  return {
    popular: select(POPULAR_IDS),
    count, // 검색 결과와 무관하게 전체 목차 항목 수를 표시한다
    groups: keyword ? groups.map((group) => ({
      ...group,
      items: group.items.filter((item) => item.title.toLowerCase().includes(keyword)),
    })).filter((group) => group.items.length > 0) : groups,
  };
}
