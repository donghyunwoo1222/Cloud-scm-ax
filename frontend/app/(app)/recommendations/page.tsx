"use client"; // 체크·수량 입력·버튼을 다루는 화면이라 브라우저에서 실행

import Link from "next/link"; // 발주서 상세 링크
import { useSearchParams } from "next/navigation"; // 대시보드에서 선택한 품목 번호
import { Fragment, Suspense, useCallback, useEffect, useRef, useState } from "react"; // 주소를 읽는 화면과 추천 상태
import { SortHeader } from "../../lib/sort-header"; // 누르면 정렬되는 머리 칸 (지시서 6장 C)
import { parseSort, sortParam, sortRows, type Sort } from "../../lib/table-sort"; // 정렬 규칙
import { replaceQuery } from "../../lib/url-query"; // 정렬을 주소에 담는다 (#452 와 같은 방식)

import { ApiError, api } from "../../lib/api"; // 공통 API 호출 함수·오류 종류
import { useConfirmedPost } from "../../lib/confirmed-post"; // 409 CONFIRM_REQUIRED 면 확인창 뒤 다시 보낸다
import { ErrorText } from "../../lib/list"; // 서버 오류 문장
import { Options, skuWithOptions } from "../../lib/options"; // 품목 옵션 요약
import { boxLimit, MAX_ORDER_QUANTITY, PO_LABELS, PoItem, PurchaseOrder, quantityLabel, unitConversion } from "../../lib/po"; // 발주서와 발주단위 환산 표시
import { StatusBadge } from "../../lib/status-badge"; // 색 + 글자 + 아이콘 상태 배지
import { S } from "../../lib/styles"; // 화면 공통 스타일
import styles from "./page.module.css"; // 추천 화면 근거 버튼 스타일

// GET /api/v1/recommendations 응답의 추천 한 줄 (backend/app/services/recommendations.py)
type Item = {
  product_id: number; product_sku: string; product_name: string; // 품목
  color?: string | null; size?: string | null; spec?: string | null; // 품목 옵션
  supplier_id: number; supplier_name: string; unit: string; // 기본 공급업체
  draft: (Pick<Draft, "quantity" | "box_quantity" | "order_unit" | "units_per_box"> & { purchase_order_id: number; po_number: string }) | null; // 이 품목이 든 작성 중 발주서 (서버가 내려준다, #184)
  current_stock: number; in_transit: number; available: number; // 현재고, 발주 진행 중, 가용재고(= 둘의 합)
  avg_daily_sales: number; lead_time_days: number; safety_stock: number; // 일평균(소수), 리드타임, 안전재고
  reorder_point: number; recommended_quantity: number; reason: string; // 재주문점(소수), 추천 수량, 이유 문구
  units_per_box: number | null; recommended_box_quantity: number | null; // 현재 입수와 서버가 올림한 기본 박스 수
  order_unit: string; // 발주단위 이름 (박스 설정이 없으면 재고 단위, #185)
  recommended_order_units: number; // 서버가 발주단위·최소 주문량까지 올린 발주단위 수 (#187, #194)
  min_order_units: number | null; moq_applied: boolean; // 최소 주문량과 그 때문에 늘어났는지 (#194)
  approved: Approved | null; // 승인됨(주문 전) 발주서 요약. 추천 수량에는 반영되지 않는다 (#251)
  safety_stock_suggestion: number | null; safety_stock_note: string | null; // 안전재고 제안(계산값)과 제안하지 않은 이유 (hints=true)
  pending_quantity: number; pending_covers: boolean; // 작성 중 + 승인됨 수량, 그걸 더하면 재주문점을 넘는지 (hints=true)
};
type Approved = { quantity: number; po_count: number; purchase_order_id: number; po_number: string }; // 승인됨 발주서 합계와 대표 발주서
type Excluded = Options & {
  product_id: number; product_sku: string; product_name: string; message: string; // 서버가 제외 사유 문장까지 내려준다
  current_stock: number; unit: string; stockout_suspected: boolean; approved: Approved | null; // 품절 의심 표시 (#255)
};
type Draft = { id: number; po_number: string } & Pick<PoItem, "quantity" | "box_quantity" | "unit" | "order_unit" | "units_per_box">;
type Created = PurchaseOrder & { created: boolean }; // 초안 만들기 응답 한 장 (created: 새로 만들었는지)

const REASON_TEXT: Record<string, string> = {
  ENOUGH_STOCK: "지금은 재고가 충분합니다", INSUFFICIENT_DATA: "기록이 14일이 안 됩니다", NO_SALES_30D: "최근 30일 판매가 없습니다",
}; // NOT_RECOMMENDED 의 품목별 사유 → 문장
const MAX_ITEMS = 1000; // 한 요청에 보낼 수 있는 품목 수 (서버 상한, #184)

// 소수는 첫째 자리까지, 정수는 그대로 (예: 0.2333 → "0.2", 70 → "70"). 서버 이유 문구와 같은 방식
const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1));

// 승인됨 발주 안내: "승인된 발주 56개 (PO-…)" , 여러 장이면 "외 N장". 서버 값이 없으면(null) 아무것도 그리지 않는다 (#251)
function ApprovedNote({ approved, unit }: { approved: Approved | null; unit: string }) {
  if (!approved) return null;
  return (
    <span style={S.sub}>
      승인된 발주 {quantityLabel(approved.quantity, unit)} (<Link href={"/purchase-orders/" + approved.purchase_order_id}>{approved.po_number}</Link>
      {approved.po_count > 1 && ` 외 ${approved.po_count - 1}장`})
    </span>
  );
}

// 발주 추천 화면 (주소 /recommendations): 추천 목록 → 체크·수량 수정 → 발주서 초안 만들기
export default function Page() {
  return <Suspense fallback={<section><h1>발주 추천</h1><p>불러오는 중…</p></section>}><RecommendationRoute /></Suspense>;
}

const RECO_SORT_KEYS = ["available", "reorder_point", "recommended_quantity"] as const; // 정렬할 수 있는 숫자 열 (Item 칸 이름)

function RecommendationRoute() {
  const search = useSearchParams();
  const param = search.get("product_id");
  const sort = parseSort(search.get("sort"), RECO_SORT_KEYS); // 주소가 원본: 즐겨찾기로 열어도 같은 정렬
  const parsed = Number(param);
  const productId = param && /^[1-9]\d*$/.test(param) && Number.isSafeInteger(parsed) ? parsed : null;
  return <Recommendations key={productId ?? "all"} productId={productId} sort={sort} />; // 다른 품목을 열면 선택·입력 상태도 새로 시작한다
}

function Recommendations({ productId, sort }: { productId: number | null; sort: Sort }) {
  const onSort = (next: Sort) => replaceQuery({ sort: sortParam(next) }); // 주소만 고친다(화면·입력값은 그대로)
  const [items, setItems] = useState<Item[] | null>(null); // 추천 목록 (불러오기 전 null)
  const [excluded, setExcluded] = useState<Excluded[]>([]); // 제외된 품목
  const [drafts, setDrafts] = useState<Record<number, Draft>>({}); // 품목 id → 그 품목이 든 작성 중 발주서
  const [loadError, setLoadError] = useState<unknown>(null); // 목록 불러오기 오류
  const [checked, setChecked] = useState<Record<number, boolean>>({}); // 품목 id → 골랐는지
  const [expandedId, setExpandedId] = useState<number | null>(productId); // 대시보드에서 온 품목은 근거를 펼쳐 둔다
  const [qty, setQty] = useState<Record<number, { value: string; units: number | null }>>({}); // 입수가 바뀌면 이전 수량을 재사용하지 않는다
  const [busy, setBusy] = useState(false); // 만드는 중이면 버튼 잠금·글자 변경
  const sending = useRef(false); // 상태값은 다음 화면 갱신 뒤에야 바뀌어 더블클릭을 못 막으므로 즉시 바뀌는 ref 로 한 번 더 막는다
  const [result, setResult] = useState<Created[]>([]); // 마지막으로 성공한 초안들
  const [error, setError] = useState<unknown>(null); // 초안 만들기 오류
  const post = useConfirmedPost(); // 승인된 발주에 이미 있는 품목이면 한 번 확인받는다

  const load = useCallback(async () => {
    setLoadError(null); // 다시 시도하면 오류 문장을 지운다
    try {
      const rec = await api<{ items: Item[]; excluded: Excluded[] }>("/recommendations?hints=true"); // 추천은 요청할 때 서버가 계산한다 (초안 여부도 품목마다 함께 온다)
      const map: Record<number, Draft> = {}; // 품목 id → 작성 중 발주서
      for (const i of rec.items) { // 서버가 준 draft 를 화면이 쓰던 모양으로 옮긴다
        if (i.draft) map[i.product_id] = {
          id: i.draft.purchase_order_id, po_number: i.draft.po_number, quantity: i.draft.quantity, box_quantity: i.draft.box_quantity,
          unit: i.unit, order_unit: i.draft.order_unit, units_per_box: i.draft.units_per_box,
        }; // 저장된 수량과 단위를 그대로 쓴다
      }
      setItems(productId === null ? rec.items : rec.items.filter((i) => i.product_id === productId));
      setExcluded(productId === null ? rec.excluded : rec.excluded.filter((i) => i.product_id === productId));
      setDrafts(map); // 체크·수량 입력은 그대로 둔다
    } catch (e) {
      setLoadError(e); // 화면에 "다시 시도" 버튼과 함께 보인다
    }
  }, [productId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- 화면이 열릴 때 목록을 불러와 상태에 넣는 것이 이 효과의 목적이다
    load();
  }, [load]);

  // 보낼 줄: 고른 품목 중 지금 목록에 있고 작성 중 초안에 없는 것 (초안에 있는 줄은 체크를 막아 두었다)
  const selected = (items ?? []).filter((i) => checked[i.product_id] && !drafts[i.product_id]);
  const supplierCount = new Set(selected.map((i) => i.supplier_id)).size; // 같은 업체의 품목은 여러 개 골라도 업체 한 곳으로 센다
  const linkedDrafts = new Set<number>(); // 초안 상세 링크를 표에 먼저 배치하고 안내에서는 중복을 피한다
  const editOf = (i: Item) => {
    const edit = qty[i.product_id];
    return edit && edit.units === i.units_per_box ? edit.value : undefined;
  };
  const quantityOf = (i: Item) => editOf(i) ?? String(i.recommended_order_units); // 기본값은 최소 주문량까지 반영한 서버 값 (#194)
  const maxFor = (i: Item) => i.units_per_box != null ? boxLimit(i.units_per_box) : MAX_ORDER_QUANTITY;

  async function createDrafts() {
    if (sending.current) return; // 이미 만드는 중이면 두 번째 클릭은 버린다
    const invalid = selected.find((i) => {
      const count = Number(quantityOf(i));
      return !Number.isInteger(count) || count < 1 || count > maxFor(i);
    });
    if (invalid) {
      setResult([]);
      setError(`${invalid.product_sku} 발주 수량은 1~${maxFor(invalid).toLocaleString("ko-KR")}${invalid.units_per_box != null ? invalid.order_unit : " (재고 단위)"}로 입력하세요.`);
      return;
    }
    const belowMoq = selected.filter((i) => i.min_order_units != null && Number(quantityOf(i)) < i.min_order_units)
      .map((i) => `- ${i.product_name}: 최소 ${i.min_order_units}${i.order_unit}, 입력 ${quantityOf(i)}${i.order_unit}`);
    if (belowMoq.length && !window.confirm(`최소 주문량보다 적은 품목이 있습니다.\n${belowMoq.join("\n")}\n그대로 초안을 만들까요?`)) return; // 막지 않고 확인만 (#194)
    sending.current = true; // 즉시 잠금
    setBusy(true); // 버튼 잠금·"만드는 중…"
    const body = {
      items: selected.map((i) => {
        const product_id = i.product_id;
        if (i.units_per_box == null) return { product_id, quantity: Number(quantityOf(i)) };
        const edit = editOf(i); // 박스 수를 고치지 않았으면 서버가 최신 추천으로 다시 올림한다
        return edit === undefined ? { product_id } : { product_id, box_quantity: Number(edit) };
      }),
    };
    try {
      const orders = await post<Created[]>("/recommendations/drafts", body, Object.fromEntries(selected.map((i) => [i.product_id, i.product_name])));
      if (orders === null) return; // 확인창에서 취소: 아무것도 만들지 않았다 (체크·수량 유지)
      setError(null);
      setResult(orders); // 만든(또는 추가한) 발주서 링크를 보여 준다
      await load(); // 방금 넣은 품목이 "초안 작성 중" 으로 바뀌게 다시 불러온다
    } catch (e) {
      setResult([]);
      setError(e); // 입력값(체크·수량)은 지우지 않는다
    } finally {
      sending.current = false; // 성공·실패 모두 다시 누를 수 있게 푼다
      setBusy(false);
    }
  }

  if (loadError) return (
    <section>
      <h1>발주 추천</h1>
      <ErrorText error={loadError} />
      <button type="button" onClick={load}>다시 시도</button>
    </section>
  ); // 추천 조회 실패
  if (!items) return <section><h1>발주 추천</h1><p>불러오는 중…</p></section>; // 불러오기 전

  const allInDraft = items.length > 0 && items.every((i) => drafts[i.product_id]); // 작업 가능한 품목이 하나도 없는지 확인한다
  const stockouts = excluded.filter((e) => e.stockout_suspected).length; // 품절 의심 품목 수 (#255)
  const excludedRows = [...excluded].sort((a, b) => Number(b.stockout_suspected) - Number(a.stockout_suspected)); // 품절 의심을 먼저, 나머지는 서버 순서 그대로

  return (
    <section>
      <h1>발주 추천</h1>
      <p style={S.hint}>최근 30일 판매를 기준으로 지금 발주가 필요한 품목입니다. 고른 품목은 공급업체별 발주서 초안(작성 중)으로 만들어지고, 승인은 발주 화면에서 합니다.</p>
      {productId !== null && <p><Link href="/recommendations">전체 발주 추천 보기</Link></p>}
      {stockouts > 0 && <p role="status"><StatusBadge kind="danger">품절 의심</StatusBadge> {stockouts}개 품목이 재고 0인데 최근 30일 판매가 없습니다. <a href="#excluded">제외된 품목에서 확인</a></p>}

      {/* 선택 요약과 작업 버튼은 표의 가로 스크롤 밖에 둔다 */}
      {items.length > 0 && (
        <form data-tour="reco-make" style={{ ...S.toolbar, alignItems: "center" }} onSubmit={(e) => { e.preventDefault(); void createDrafts(); }}>
          {/* 모든 추천 품목에 초안이 있으면 버튼이 잠긴 이유를 안내한다 */}
          {allInDraft ? <span role="status" style={S.hint}>추천 품목이 모두 초안에 들어 있습니다.</span>
            : <span role="status" style={S.num}>{selected.length}품목 선택 · 공급업체 {supplierCount}곳</span>}
          {/* 기존 제출 제한과 처리 중 잠금을 유지한다 */}
          <button type="submit" disabled={busy || selected.length === 0 || selected.length > MAX_ITEMS}>
            {busy ? "만드는 중…" : "발주서 초안 만들기"}
          </button>
          {selected.length > MAX_ITEMS && <span style={S.error}>한 번에 {MAX_ITEMS}개까지 만들 수 있습니다. 선택을 줄여 주세요.</span>}
        </form>
      )}

      {items.length === 0 ? <p style={S.empty}>{productId === null ? "지금 발주가 필요한 품목이 없습니다." : "선택한 품목은 현재 발주 추천 대상이 아닙니다."}</p> : (
        <div className="table-box" data-tour="reco-list">
          {/* 좁은 화면에서는 이 상자 안에서만 가로로 스크롤한다 */}
          {/* 휴대폰에서는 CSS 가 같은 표를 카드로 바꾼다. 표 의미가 사라지지 않게 role 을 직접 달아 둔다 */}
          <table style={S.table} className={styles.cards} role="table" aria-label="발주 추천 품목">
            <thead role="rowgroup">
              <tr style={S.headRow} role="row">
                <th role="columnheader" scope="col">선택</th>{/* 초안에 넣을 품목 선택 */}
                <th role="columnheader" scope="col" style={S.midCol}>품목</th>{/* 품목명과 근거 요약 */}
                <th role="columnheader" scope="col" style={S.midCol}>공급업체</th>{/* 공급업체명과 리드타임 */}
                <th role="columnheader" scope="col">상태</th>{/* 품절 위험과 발주 필요 */}
                {/* 숫자 머리 칸: 누르면 큰 순 → 작은 순 → 서버 순서. 발주 수량은 입력값이 아니라 서버 추천 수량으로 정렬한다 */}
                <SortHeader label="가용재고" col="available" sort={sort} onSort={onSort} className={styles.numericColumn} style={S.num} />
                <SortHeader label="재주문점" col="reorder_point" sort={sort} onSort={onSort} className={styles.numericColumn} style={S.num} />
                <SortHeader label="발주 수량" col="recommended_quantity" sort={sort} onSort={onSort} className={styles.numericColumn} style={S.num} />
              </tr>
            </thead>
            <tbody role="rowgroup">
              {sortRows(items, sort, (i, key) => i[key as (typeof RECO_SORT_KEYS)[number]]).map((i) => {
                const draft = drafts[i.product_id]; // 작성 중인 초안에 이미 들어 있는 품목인지 확인한다
                const linkDraft = draft && !linkedDrafts.has(draft.id); // 같은 초안은 처음 보이는 곳에서만 연결한다
                if (linkDraft) linkedDrafts.add(draft.id); // 같은 초안의 다음 품목에서는 번호만 표시한다
                const cover = i.current_stock / i.avg_daily_sales; // 기존 표시용 커버 일수 계산 (판매가 있는 품목만 추천된다)
                const picked = !draft && !!checked[i.product_id]; // 초안에 이미 든 품목은 선택할 수 없다
                const cell = picked ? S.selectedRow : undefined; // 선택한 품목은 본문과 펼친 근거의 배경을 강조한다
                const open = expandedId === i.product_id; // 이 품목의 근거가 펼쳐졌는지 확인한다
                const evidenceId = "recommendation-evidence-" + i.product_id; // 버튼과 펼쳐진 근거를 연결한다
                const boxCount = Number(quantityOf(i)); // 보조 문구에는 입력한 발주단위 수를 재고 단위로 환산한다
                return (
                  <Fragment key={i.product_id}>
                    <tr style={S.row} role="row" className={styles.mainRow}>
                      <td role="cell" className={styles.pickCell} style={picked ? { ...S.selectedRow, ...S.selectedMark } : undefined}>
                        {/* 선택한 줄의 첫 칸에는 기존 파란 세로줄을 표시한다 */}
                        {draft ? (
                          <span className={styles.locked}>{/* 초안에 든 품목은 잠금 그림과 글자로 표시한다 */}
                            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                              <rect x="5" y="10" width="14" height="11" rx="2" />{/* 잠금 몸체 */}
                              <path d="M8 10V7a4 4 0 1 1 8 0v3" />{/* 잠금 고리 */}
                            </svg>
                            선택 불가
                          </span>
                        ) : (
                          <label className={styles.pickTarget}>{/* 체크박스 주변을 눌러도 이 품목을 선택한다 */}
                            <input type="checkbox" aria-label={i.product_sku + " 선택"} checked={picked}
                              onChange={(e) => setChecked({ ...checked, [i.product_id]: e.target.checked })} />
                          </label>
                        )}
                      </td>
                      <td role="cell" className={styles.itemCell} style={cell}>
                        {i.product_name}<span style={S.sub}>{skuWithOptions(i.product_sku, i)}</span>
                        {/* 접힌 상태에서도 서버가 준 두 숫자로 짧은 판단 근거를 보여 준다 */}
                        <button type="button" className={styles.evidenceToggle} aria-expanded={open} aria-controls={evidenceId}
                          onClick={() => setExpandedId(open ? null : i.product_id)}>{/* 다른 품목을 열면 이전 근거는 닫힌다 */}
                          <span>현재 {quantityLabel(i.current_stock, i.unit)} · 하루 {fmt(i.avg_daily_sales)}{i.unit} 판매 · 입고까지 {i.lead_time_days}일</span>
                          <span className={styles.evidenceAction}>{open ? "접기" : "자세히"}</span>
                        </button>
                      </td>
                      <td role="cell" className={styles.supplierCell} data-label="공급업체" style={cell}>{i.supplier_name}<span style={S.sub}>리드타임 {i.lead_time_days}일</span></td>
                      <td role="cell" className={styles.statusCell} style={{ ...S.nowrap, ...cell }}>
                        {/* 기존 표시 기준을 유지한다. 커버 일수가 리드타임 이하면 품절 위험이다 */}
                        {cover <= i.lead_time_days ? <StatusBadge kind="danger">품절 위험</StatusBadge> : <StatusBadge kind="info">발주 필요</StatusBadge>}
                        {draft && <span style={S.sub}>초안 작성 중 ({linkDraft ? <Link href={"/purchase-orders/" + draft.id}>{draft.po_number}</Link> : draft.po_number})</span>}
                        <ApprovedNote approved={i.approved} unit={i.unit} />{/* 이미 승인한 수량을 또 발주하지 않게 알린다 */}
                        {i.pending_covers && <span role="note" style={{ ...S.sub, whiteSpace: "normal" }}><strong>중복 주의</strong> 승인·작성 중 발주 {quantityLabel(i.pending_quantity, i.unit)}를 더하면 충분합니다. 새로 만들기 전에 확인하세요.
                          {" "}<Link href={"/purchase-orders/" + (i.approved ?? i.draft)!.purchase_order_id}>{(i.approved ?? i.draft)!.po_number} 열기</Link></span>}
                      </td>
                      <td role="cell" className={`${styles.numericColumn} ${styles.availCell}`} data-label="가용재고" style={{ ...S.num, ...S.key, ...cell }}>{quantityLabel(i.available, i.unit)}</td>{/* 서버의 가용재고 */}
                      <td role="cell" className={`${styles.numericColumn} ${styles.reorderCell}`} data-label="재주문점" style={{ ...S.num, ...S.key, ...cell }}>{fmt(i.reorder_point)}{i.unit}</td>{/* 서버의 재주문점 */}
                      <td role="cell" className={`${styles.numericColumn} ${styles.qtyCell}`} data-label="발주 수량" style={{ ...S.num, ...cell }}>
                        {draft ? (
                          <>{/* 편집 칸 없이 서버에 저장된 초안 수량을 보여 준다 */}
                            <span className={styles.draftQuantity}>{/* 상태와 저장된 수량을 한 줄에서 읽는다 */}
                              <StatusBadge kind="unknown" icon="draft">초안</StatusBadge>{/* 연필 아이콘으로 작성 중인 수량임을 나타낸다 */}
                              <strong>{draft.box_quantity != null ? unitConversion(draft.box_quantity, draft.order_unit ?? "박스", draft.units_per_box ?? 1, draft.unit, "()") : draft.quantity}</strong>
                            </span>{/* 발주단위 초안은 "3BOX (300EA)" */}
                            {draft.quantity !== i.recommended_quantity && <span style={S.sub}>추천 <strong>{quantityLabel(i.recommended_quantity, i.unit)}</strong></span>}
                          </>
                        ) : (
                          <>{/* 선택 가능한 품목만 수량을 고칠 수 있고 추천 수량은 서버 값이다 */}
                            <input type="number" inputMode="numeric" min={1} max={maxFor(i)} step={1}
                              aria-label={i.product_sku + (i.units_per_box != null ? ` 발주 ${i.order_unit} 수` : " 발주 수량")}
                              style={S.numInput} value={quantityOf(i)}
                              onChange={(e) => setQty({ ...qty, [i.product_id]: { value: e.target.value, units: i.units_per_box } })} />
                            {i.units_per_box != null && <> {i.order_unit}<span style={S.sub}>
                              {unitConversion(boxCount > 0 ? boxCount : 1, i.order_unit, i.units_per_box, i.unit, "=")}
                            </span></>}{/* 단위 이름은 표시만, 입력 즉시 "3BOX = 300EA" */}
                            <span style={S.sub}>{i.units_per_box != null || i.moq_applied ? "필요 수량" : "추천"} {quantityLabel(i.recommended_quantity, i.unit)}</span>
                            {i.moq_applied && <span style={S.sub}><strong>최소 주문량 적용</strong> ({i.min_order_units}{i.order_unit})</span>}
                            {/* 부족분보다 많이 주문하게 된 이유. 늘어난 양은 근거 문구에 숫자로 있다 */}
                          </>
                        )}
                      </td>
                    </tr>
                    {/* 펼친 품목 아래에만 구분되는 바탕의 근거 상자를 표시한다 */}
                    <tr id={evidenceId} hidden={!open} role="row" className={styles.evidenceRow}>
                      <td role="cell" colSpan={7} style={cell}>
                        <div className={styles.evidencePanel}>
                          <h3 className={styles.evidenceTitle}>추천 근거 · {i.product_name}</h3>{/* 어떤 품목의 근거인지 제목으로 표시한다 */}
                          <dl className={styles.evidenceFacts}>
                            <div><dt>현재고</dt><dd style={S.num}>{i.current_stock}</dd></div>{/* 서버의 현재고 */}
                            <div><dt>발주 진행 중</dt><dd style={S.num}>{i.in_transit}</dd></div>{/* 서버의 미입고 발주 수량 */}
                            <div><dt>일평균 판매</dt><dd style={S.num}>{fmt(i.avg_daily_sales)}</dd></div>{/* 서버의 일평균을 표시용으로 반올림한다 */}
                            <div><dt>재고 커버 일수</dt><dd style={S.num}>{fmt(cover)}일</dd></div>{/* 기존 화면의 커버 일수 */}
                          </dl>
                          <p className={styles.evidenceReason}>가용 {quantityLabel(i.available, i.unit)} ≤ 재주문점 {fmt(i.reorder_point)}{i.unit}</p>
                          <p className={styles.evidenceReason}>{i.reason}</p>{/* 서버의 전체 이유를 그대로 보여 준다 */}
                          <SafetyNote item={i} />
                        </div>
                      </td>
                    </tr>
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {result.length > 0 && (
        <div role="status" style={S.ok}>
          {result.map((o) => (
            <p key={o.id}>
              {/* 표에 초안 행이 없을 때만 성공 안내에서 상세 링크를 제공한다 */}
              {linkedDrafts.has(o.id) ? o.po_number : <Link href={"/purchase-orders/" + o.id}>{o.po_number}</Link>} ({o.supplier_name}){" "}
              {o.created ? "발주서 초안을 새로 만들었습니다." : "기존 초안에 추가했습니다."}
            </p>
          ))}
        </div>
      )}
      <DraftError error={error} linkedDrafts={linkedDrafts} onReload={() => { setError(null); load(); }} />
      {/* 새로고침하면 지난 오류 문장은 지운다 (체크·수량은 그대로) */}

      {(productId === null || excluded.length > 0) && <h2 id="excluded" style={{ ...S.sectionTitle, scrollMarginTop: "calc(var(--app-bar-height) + var(--space-md))" }}>추천에서 제외된 품목</h2>}
      {excluded.length === 0 ? (productId === null && <p style={S.empty}>제외된 품목이 없습니다.</p>) : (
        <div className="table-box">
        <table style={S.table} className={styles.cards} role="table" aria-label="추천에서 제외된 품목">
          <thead role="rowgroup"><tr style={S.headRow} role="row"><th role="columnheader">품목</th><th role="columnheader">상태</th><th role="columnheader">제외 사유</th></tr></thead>
          <tbody role="rowgroup">
            {excludedRows.map((e) => (
              <tr key={e.product_id} style={S.row} role="row" className={styles.excludedRow}>
                <td role="cell" className={styles.itemCell}>{e.product_name}<span style={S.sub}>{skuWithOptions(e.product_sku, e)}</span></td>
                <td role="cell" className={styles.statusCell} style={S.nowrap}>{e.stockout_suspected ? <StatusBadge kind="danger">품절 의심</StatusBadge> : <StatusBadge kind="unknown">판단 불가</StatusBadge>}</td>
                <td role="cell" className={styles.reasonCell} data-label="제외 사유">
                  {e.message}{/* 제외 사유는 서버 문장을 그대로 보여 준다 */}
                  {e.stockout_suspected && <span style={S.sub}>
                    현재 {quantityLabel(e.current_stock, e.unit)}. 품절이라 판매가 멈췄을 수 있습니다. 판매 기록이 없어 추천 수량은 없으니 <Link href="/purchase-orders/new">발주서 작성</Link>에서 수량을 정하세요.
                  </span>}
                  <ApprovedNote approved={e.approved} unit={e.unit} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
    </section>
  );
}

// 안전재고 제안: 설정값(가정)과 계산값이 다를 때만 보이고, 제안하지 않았으면 이유를 보인다. 저장은 품목 화면에서 사람이 한다
function SafetyNote({ item: i }: { item: Item }) {
  if (i.safety_stock_suggestion == null) return i.safety_stock_note ? <p style={S.hint}>안전재고 제안 없음: {i.safety_stock_note}</p> : null;
  if (i.safety_stock_suggestion === i.safety_stock) return null;
  return (
    <p className={styles.evidenceReason}>
      현재 안전재고 {quantityLabel(i.safety_stock, i.unit)}(설정값) / 제안 {quantityLabel(i.safety_stock_suggestion, i.unit)}(계산값, 최근 60일 변동 기준) · <Link href="/products">품목에서 수정</Link>
      <span style={{ ...S.sub, whiteSpace: "normal" }}>평균이 아니라 하루하루 판매가 들쭉날쭉한 정도로 계산합니다. 판매가 고르면 작게, 들쭉날쭉하면 크게 나옵니다(서비스 수준 95%).</span>
    </p>
  );
}

// 초안 만들기 오류 표시: 코드별로 안내를 덧붙이고, 그 밖은 서버 문장 그대로
function DraftError({ error, linkedDrafts, onReload }: { error: unknown; linkedDrafts: ReadonlySet<number>; onReload: () => void }) {
  if (typeof error === "string") return <p role="alert" style={S.error}>{error}</p>; // 화면에서 검증한 입력 오류
  if (!(error instanceof ApiError)) return <ErrorText error={error} />; // 오류 없음(null) 또는 알 수 없는 오류
  if (error.code === "NOT_RECOMMENDED" && Array.isArray(error.details)) return (
    <div role="alert" style={S.error}>
      <p>지금은 추천 대상이 아닌 품목이 있습니다. 추천 목록을 새로고침하세요.</p>
      <ul>
        {(error.details as { sku: string; reason: string }[]).map((d) => <li key={d.sku}>{d.sku}: {REASON_TEXT[d.reason] ?? d.reason}</li>)}
      </ul>
      <button type="button" onClick={onReload}>추천 목록 새로고침</button>
    </div>
  ); // 목록을 본 뒤 입고 등으로 재고가 바뀐 경우
  const order = error.details as { purchase_order_id?: number; po_number?: string } | null; // DUPLICATE_ITEM 이면 기존 초안 정보
  if (error.code === "DUPLICATE_ITEM" && order?.purchase_order_id) return (
    <p role="alert" style={S.error}>
      {error.message} {!linkedDrafts.has(order.purchase_order_id) && <Link href={"/purchase-orders/" + order.purchase_order_id}>{order.po_number} 열기</Link>}{/* 표에 이미 같은 링크가 있으면 안내만 표시한다 */}
    </p>
  ); // 이미 초안에 든 품목 (같은 요청을 두 번 보낸 경우 포함)
  return <ErrorText error={error} labels={PO_LABELS} />; // INACTIVE_REFERENCE·422 등: 서버 문장 그대로
}
