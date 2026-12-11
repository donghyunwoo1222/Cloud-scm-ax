// 시작하기 체크리스트 규칙 (대시보드). 화면 없이 시험할 수 있게 계산만 따로 둔다.

export type SetupKey = "supplier" | "product" | "receipt" | "sale";
export type SetupCounts = { suppliers: number; products: number; receipts: number; sales: number }; // 단계별 실제 데이터 개수 (목록 API의 meta.total)

// 단계 순서는 업무 순서: 품목에는 공급업체가 필요하고, 판매(출고)는 재고가 있어야 한다
export const SETUP_STEPS: { key: SetupKey; label: string; hint: string; href: string; action: string }[] = [
  { key: "supplier", label: "공급업체 등록", hint: "물건을 사 오는 곳과 입고 소요일(리드타임)을 적어요.", href: "/suppliers", action: "공급업체 등록하기" },
  { key: "product", label: "품목 등록", hint: "관리할 상품과 기본 공급업체를 정해요.", href: "/products", action: "품목 등록하기" },
  { key: "receipt", label: "첫 입고", hint: "처음 들어온 수량을 기록하면 현재고가 생겨요.", href: "/receipts", action: "입고 등록하기" },
  { key: "sale", label: "첫 판매(출고)", hint: "판매 기록이 쌓여야 발주 추천을 계산할 수 있어요.", href: "/shipments", action: "출고 등록하기" },
];

const COUNT_OF: Record<SetupKey, keyof SetupCounts> = { supplier: "suppliers", product: "products", receipt: "receipts", sale: "sales" };

// 개수가 1 이상이면 그 단계는 끝난 것 (다른 단계와 상관없이 데이터대로 판단)
export function checklistView(counts: SetupCounts) {
  const steps = SETUP_STEPS.map((s) => ({ ...s, done: counts[COUNT_OF[s.key]] > 0 }));
  const doneCount = steps.filter((s) => s.done).length;
  return { steps, doneCount, allDone: doneCount === steps.length };
}

// "숨기기" 기록. 이 브라우저에만 남는다 (화면 안내 투어와 같은 방식)
export const CHECKLIST_HIDDEN_KEY = "scm.setup-checklist.hidden.v1";
type ReadStore = Pick<Storage, "getItem">;
type WriteStore = Pick<Storage, "setItem">;

// 저장소가 없거나 읽다가 오류가 나면 숨김 기록이 없는 것으로 본다 (목록이 보이는 쪽이 안전)
export function isChecklistHidden(storage: ReadStore | null): boolean {
  try { return storage?.getItem(CHECKLIST_HIDDEN_KEY) === "1"; } catch { return false; }
}

// 저장에 실패해도 이번 화면에서는 숨겨진다 (다음 방문에 한 번 더 보일 뿐)
export function hideChecklist(storage: WriteStore | null) {
  try { storage?.setItem(CHECKLIST_HIDDEN_KEY, "1"); } catch { /* 저장 실패는 무시 */ }
}
