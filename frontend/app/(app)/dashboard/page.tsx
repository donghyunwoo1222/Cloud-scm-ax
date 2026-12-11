"use client"; // 서버에서 불러온 요약을 상태로 그리는 화면이라 브라우저에서 실행

import Link from "next/link"; // 발주·재고 화면 링크
import { useEffect, useState } from "react"; // 처음 한 번 실행, 상태

import { api, apiList } from "../../lib/api"; // 공통 API 호출 함수 (한 건, 목록)
import { ErrorText } from "../../lib/list"; // 서버 오류 문장
import { seoulToday } from "../../lib/movement-form"; // 이력 링크에 서울 기준 오늘을 쓴다
import { S, bodyRow } from "../../lib/styles"; // 화면 공통 스타일
import { InsightsCard } from "./insights-card"; // 점검 제안 (#435)
import styles from "./page.module.css"; // 오늘 할 일·재고 점검 모양

// GET /api/v1/dashboard 응답 (backend/app/services/dashboard.py)
type UnitTotals = Record<string, number>; // 단위별 합계
type ValueTotal = { total: number; missing_cost_count: number }; // 금액 합계(원)와 단가 없는 품목 수

type Dashboard = {
  purchase_orders: {
    draft: number; approved: number; ordered: number; incoming_by_unit: UnitTotals;
    due_today?: number; overdue?: number; // 이전 API 응답에는 납기별 건수가 없을 수 있다
  };
  month: { month_start: string; month_end: string; in_count: number; out_count: number }; // 이번 달 입고·출고 기록 건수
  stock_value?: ValueTotal; // 활성 품목 재고 금액 합계 (현재 단가 기준, 이전 응답에는 없을 수 있다)
  overstock_value?: ValueTotal; // 과잉재고 전체의 금액 합계
  dead_stock: { days: number; count: number; items: DeadItem[]; stock_value?: ValueTotal }; // 장기재고 (기준 일수, 전체 건수, 화면에 보일 줄)
  shortage: { count: number; items: ShortItem[] }; // 부족 품목 (전체 건수, 화면에 보일 20줄)
  overstock: { days: number; count: number; items: OverItem[] }; // 과잉재고 (기준 일수 90, 전체 건수, 20줄)
  todo?: { type: string; count: number; href: string }[]; // 오늘 할 일 (서버가 순서·역할·0건 숨김을 정해 보낸다, 이전 응답에는 없을 수 있다)
};
// 할 일 종류별 행동 문장(건수를 넣어 만든다)과 이동 버튼 이름. 현황("승인할 발주서 1건")이 아니라 할 일("발주서 1건 승인하기")로 쓴다
const TODO_TEXT: Record<string, [(n: string) => string, string]> = {
  overdue_receipts: [(n) => `납기 지난 발주서 ${n}건 입고 확인하기`, "지연 발주 열기"],
  review_recommendations: [(n) => `발주 추천 ${n}품목 검토하기`, "추천 보기"],
  approve_orders: [(n) => `발주서 ${n}건 승인하기`, "승인할 발주 열기"],
  send_orders: [(n) => `승인된 발주서 ${n}건 공급업체에 보내기`, "보낼 발주 열기"],
  due_today_receipts: [(n) => `오늘 들어올 발주 ${n}건 입고 처리하기`, "오늘 입고 열기"],
  unknown_stock: [(n) => `판단 불가 품목 ${n}개 확인하기`, "재고 현황 열기"],
};
type ShortItem = { product_id: number; sku: string; name: string; unit: string; current_stock: number; available: number; reorder_point: number; recommended_quantity: number };
type OverItem = { product_id: number; sku: string; name: string; unit: string; current_stock: number; avg_daily_sales: number; stock_value?: number | null };

// 소수는 첫째 자리까지, 정수는 그대로 (추천 화면과 같은 방식, 예: 3.1666 → "3.2", 70 → "70")
const fmt = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1));
type DeadItem = { product_id: number; sku: string; name: string; unit: string; current_stock: number; last_sale_date: string | null; stock_value?: number | null };

// 재주문점이 0이면 퍼센트를 만들 수 없어 수량만 보여 준다.
const stockRatio = (item: ShortItem) => item.reorder_point > 0 ? item.available / item.reorder_point : null;
const SHORTAGE_PREVIEW_LIMIT = 5; // 첫 화면에 보여 줄 부족 품목 수

// 오늘 할 일에서 시작해 재고 점검과 입출고 이력으로 이어진다.
export default function Page() {
  const [data, setData] = useState<Dashboard | null>(null); // 불러온 요약 (불러오기 전 null)
  const [error, setError] = useState<unknown>(null); // 불러오기 오류
  const [hasSupplier, setHasSupplier] = useState<boolean | null>(null); // 첫 설정에서 가능한 다음 단계를 찾는다.
  const [productTotal, setProductTotal] = useState<number | null>(null); // 등록한 품목 수 (부족이 0일 때만 묻는다, 모르면 null)
  const [unknownTotal, setUnknownTotal] = useState<number | null>(null); // 판단 불가 품목 수 (품목이 있고 부족이 0일 때만 묻는다)
  const [showMoreStock, setShowMoreStock] = useState(false);

  useEffect(() => {
    // 처음 열 때 한 번: 요약을 불러오고, 부족이 0일 때만 빈 화면 문구에 필요한 숫자를 더 묻는다
    api<Dashboard>("/dashboard").then(async (d) => {
      setData(d); // 요약 먼저 그린다
      if (d.shortage.count > 0) return; // 부족 품목이 있으면 품목이 있는 게 확실하니 더 묻지 않는다
      try {
        const products = await apiList("/products?page_size=1&include_inactive=true"); // 한 줄만 받아 전체 개수(meta.total)만 본다. 비활성만 있어도 "등록한 품목 있음"
        setProductTotal(products.meta.total); // 0 이면 "첫 품목 등록" 안내
        if (products.meta.total === 0) {
          const suppliers = await apiList("/suppliers?page_size=1"); // 새 품목에는 활성 공급업체가 필요하다.
          setHasSupplier(suppliers.meta.total > 0);
          return;
        }
        const unknown = await apiList("/stock?status=UNKNOWN&page_size=1"); // 판단 불가(데이터 부족 등) 품목 개수
        setUnknownTotal(unknown.meta.total); // "판단 불가 N개" 로 함께 보인다
      } catch {
        // 보조 숫자를 못 불러와도 대시보드는 그대로 보인다 (문구만 기본 문장으로)
      }
    }).catch(setError); // 요약 자체를 못 불러오면 오류 문장
  }, []);

  if (error) return <section><h1>대시보드</h1><ErrorText error={error} /></section>; // 오류면 문장만
  if (!data) return <section><h1>대시보드</h1><p>불러오는 중…</p></section>; // 불러오기 전

  const { month, dead_stock: dead, shortage, overstock: over } = data; // 이름 줄이기
  // 서버가 보낸 품목 안에서 현재고 0을 먼저, 그다음 재주문점에 가장 못 미치는 순으로 보여 준다.
  const shortageItems = [...shortage.items].sort((a, b) =>
    Number(b.current_stock === 0) - Number(a.current_stock === 0) || (stockRatio(a) ?? 1) - (stockRatio(b) ?? 1)
  ).slice(0, SHORTAGE_PREVIEW_LIMIT);
  const won = (n: number) => n.toLocaleString(); // 천 단위 쉼표 (예: 1497 → "1,497")
  const money = (n: number | null | undefined) => (n == null ? "단가 없음" : `${won(n)}원`); // 재고 금액 한 줄
  const missingNote = (v?: ValueTotal) => (v && v.missing_cost_count > 0 ? ` (단가 없음 ${won(v.missing_cost_count)}개 제외)` : ""); // 합계에서 뺀 품목 안내
  const [first, ...rest] = data.todo ?? []; // 서버 순서의 1번이 "먼저 할 일", 나머지는 2번부터 (이전 응답에 todo 가 없으면 빈 목록)
  const todoText = (t: { type: string; count: number }) => TODO_TEXT[t.type] ?? [(n: string) => `${t.type} ${n}건`, "열기"]; // 모르는 종류도 깨지지 않게
  const today = seoulToday();
  const stockLimit = showMoreStock ? 20 : 3;
  const overItems = over.items.slice(0, stockLimit);
  const deadItems = dead.items.slice(0, stockLimit);
  const overScale = Math.max(over.days * 2, ...overItems.map((item) => item.current_stock / item.avg_daily_sales));

  return (
    <section>
      <h1>대시보드</h1>
      {productTotal === 0 && (
        <section style={S.sectionCard}>
          <h2>첫 재고 설정</h2>
          <p>공급업체 등록 → 품목 등록 → 첫 입고</p>
          <div style={{ ...S.buttons, marginTop: "var(--space-sm)" }}>
            {hasSupplier !== true && <Link href="/suppliers" style={S.linkButton}>공급업체 등록</Link>}
            {hasSupplier !== false && <Link href="/products" style={hasSupplier ? S.linkButton : S.linkButtonGhost}>품목 등록</Link>}
          </div>
        </section>
      )}
      {/* 품목이 하나도 없는 회사: 무엇부터 할지 안내 (빈 화면 대신 다음 행동) */}

      <h2 style={S.sectionTitle}>오늘 할 일</h2>
      {/* 순서·역할별 노출·0건 숨김은 서버(todo)가 정한다. 화면은 1번을 크게, 나머지를 번호 순서로 그린다 */}
      {!first ? (
        <div className={styles.firstTodo} data-tour="dashboard-todo">
          <span className={styles.todoText}>
            <strong className={styles.todoTitle}>오늘 할 일이 없습니다</strong>
            {/* 품목이 있을 때만 재고 현황으로 안내한다 (품목 0개면 위 "첫 재고 설정"이 다음 행동, 개수를 모르면 숨김) */}
            {productTotal ? <span style={S.hint}>아래 재고 현황에서 부족·과잉 품목을 살펴볼 수 있습니다.</span> : null}
          </span>
        </div>
      ) : (
        <>
          {/* 고를 필요 없이 바로 하게 1번만 크게 보인다. 지연이면 붉은 테두리에 "지연" 글자도 붙여 색에만 기대지 않는다 */}
          <Link href={first.href} data-tour="dashboard-todo" className={`${styles.firstTodo} ${first.type === "overdue_receipts" ? styles.urgent : ""}`}>
            <span className={styles.todoText}>
              <span className={styles.todoKicker}>먼저 할 일{first.type === "overdue_receipts" && <strong> · 지연</strong>}</span>
              <strong className={styles.todoTitle}>{todoText(first)[0](won(first.count))}</strong>
            </span>
            <span style={S.linkButton}>{todoText(first)[1]}</span>
          </Link>
          {rest.length > 0 && (
            <ol className={styles.todoList} start={2} aria-label="그다음 할 일">
              {rest.map((t) => (
                <li key={t.type} className={t.type === "unknown_stock" ? styles.todoQuiet : undefined}>
                  <Link href={t.href}><span>{todoText(t)[0](won(t.count))}</span><span className={styles.todoGo}>{todoText(t)[1]} →</span></Link>
                </li>
              ))}
            </ol>
          )}
        </>
      )}

      {/* 항목마다 흰 카드 한 장. 카드 안 제목(h2)은 위 여백을 없앤다 */}
      <div style={S.sectionCard} data-tour="dashboard-shortage">
        <h2>발주 검토가 필요한 품목 ({won(shortage.count)}개)</h2>
        {shortage.count === 0 ? (
          productTotal === 0 ? <p style={S.empty}>등록한 품목이 없습니다.</p> : (
            <p style={S.empty}>
              현재 기준에 해당하는 부족 품목이 없습니다.
              {unknownTotal !== null && unknownTotal > 0 && (
                <> (<Link href="/inventory?status=UNKNOWN">판단 불가 {won(unknownTotal)}개</Link>)</>
              )}
              {/* 판단 불가(판매 기록 부족 등) 품목은 "부족 없음"에 숨지 않게 개수를 함께 보이고 재고 현황으로 잇는다 */}
            </p>
          )
        ) : (
          <>
            <div className="table-box">
              <table className="plain-table" style={{ ...S.table, minWidth: 520 }}>{/* 대시보드는 칸선 없이 막대로 한눈에 보인다 */}
                <thead>
                  <tr style={S.headRow}>
                    <th scope="col">품목</th><th scope="col" style={S.num}>현재고</th><th scope="col" style={S.num}>가용재고 / 재주문점</th><th scope="col" style={S.num}>추천 수량</th>
                  </tr>
                </thead>
                <tbody>
                  {shortageItems.map((i) => {
                    const ratio = stockRatio(i);
                    return (
                      <tr key={i.product_id} style={bodyRow(true)}>
                        <th scope="row" style={{ textAlign: "left", fontWeight: 500, background: "transparent", color: "var(--color-foreground)" }}>
                          {/* 품목 이름이 발주 검토 링크다(줄마다 따로 링크를 두지 않는다). 읽기 도구에는 하는 일까지 알린다 */}
                          <Link href={`/recommendations?product_id=${i.product_id}`}
                            aria-label={`${i.name} (${i.sku}) 발주 검토`}>{i.name}</Link><span style={S.sub}>{i.sku}</span>
                        </th>
                        <td style={S.num}>
                          {i.current_stock === 0 ? <strong style={{ color: "var(--color-destructive)" }}>0{i.unit}</strong> : <>{won(i.current_stock)}{i.unit}</>}
                        </td>
                        <td style={{ ...S.num, minWidth: "10rem" }}>
                          <span style={S.nowrap}>{won(i.available)} / {fmt(i.reorder_point)}{i.unit}</span>
                          {/* 막대 하나로 급한 정도를 보인다(숫자 "가용 / 재주문점"은 위 한 줄). 재주문점 0이면 비율이 없어 막대 대신 글자 */}
                          {ratio === null ? <span style={S.sub}>재주문점 0</span> : (
                            <>
                              <span aria-hidden="true" style={{
                                display: "block", marginBlock: "var(--space-xs)", height: "var(--space-sm)",
                                background: "var(--color-muted)", borderRadius: "var(--radius-sm)", overflow: "hidden",
                              }}>
                                <span style={{ display: "block", width: `${ratio * 100}%`, height: "100%", background: "var(--color-primary)" }} />
                              </span>
                            </>
                          )}
                        </td>
                        <td style={S.num}>{won(i.recommended_quantity)}{i.unit}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p style={S.hint}>현재고 0인 품목을 먼저 표시합니다. 가용재고는 현재고와 입고 예정 수량의 합이고, 막대는 재주문점에 대한 가용재고의 비율입니다.</p>
            {shortage.count > shortageItems.length && <p style={S.hint}>
              {shortage.count > shortage.items.length
                ? `최근 등록한 부족 품목 ${won(shortage.items.length)}개 중 ${shortageItems.length}개를 표시합니다.`
                : `부족 품목 ${won(shortage.count)}개 중 ${shortageItems.length}개를 표시합니다.`}
            </p>}
            <p><Link href="/inventory?status=SHORTAGE">부족 품목 전체 보기</Link></p>
          </>
        )}
      </div>

      <p className={styles.orderLink}><Link href="/purchase-orders">발주 목록 전체 보기</Link></p>

      {data.stock_value && (
        <section style={S.sectionCard}>
          <h2>재고 금액 합계</h2>
          <p><strong>{won(data.stock_value.total)}원</strong></p>
          <p style={S.hint}>현재 단가 기준 · 활성 품목의 현재고 × 단가{missingNote(data.stock_value)}</p>
        </section>
      )}

      <section style={S.sectionCard} data-tour="dashboard-review">
        <h2>재고 점검</h2>
        {over.count === 0 && dead.count === 0 ? <p style={S.hint}>현재 기준으로 점검할 재고가 없습니다.</p> : (
          <>
            <div className={styles.reviewGrid} id="stock-review-list">
              {over.count > 0 && <section>
                <h3>과잉재고 <span>{won(over.count)}품목</span></h3>
                <p style={S.hint}>최근 30일 판매 속도 기준 {over.days}일치 이상{data.overstock_value && ` · 합계 ${won(data.overstock_value.total)}원${missingNote(data.overstock_value)}`}</p>
                <ul className={styles.reviewList}>
                  {overItems.map((item) => {
                    const days = item.current_stock / item.avg_daily_sales;
                    return <li key={item.product_id}>
                      <Link href={`/inventory?product_id=${item.product_id}#movement-history`}>{item.name} <span style={S.sub}>{item.sku}</span></Link>
                      <p>현재고 {won(item.current_stock)}{item.unit} · <strong>약 {won(Math.round(days))}일치</strong> · {money(item.stock_value)}</p>
                      <div className={styles.coverageBar} aria-hidden="true">
                        <span style={{ width: `${days / overScale * 100}%` }} />
                        <i style={{ left: `${over.days / overScale * 100}%` }} />
                      </div>
                    </li>;
                  })}
                </ul>
                <p style={S.hint}>막대의 세로선은 {over.days}일 기준입니다.{over.count > overItems.length && ` · ${overItems.length}품목 표시`}</p>
              </section>}
              {dead.count > 0 && <section>
                <h3>장기재고 <span>{won(dead.count)}품목</span></h3>
                <p style={S.hint}>판매가 {dead.days}일 넘게 없는 재고 · 신규 품목 제외{dead.stock_value && ` · 합계 ${won(dead.stock_value.total)}원${missingNote(dead.stock_value)}`}</p>
                <ul className={styles.reviewList}>
                  {deadItems.map((item) => <li key={item.product_id}>
                    <Link href={`/inventory?product_id=${item.product_id}#movement-history`}>{item.name} <span style={S.sub}>{item.sku}</span></Link>
                    <p>현재고 {won(item.current_stock)}{item.unit} · <strong>{item.last_sale_date
                      ? `마지막 판매 ${won(Math.round((Date.parse(today) - Date.parse(item.last_sale_date)) / 86_400_000))}일 전`
                      : "판매 기록 없음"}</strong> · {money(item.stock_value)}</p>
                  </li>)}
                </ul>
                {dead.count > deadItems.length && <p style={S.hint}>재고가 많은 {deadItems.length}품목 표시</p>}
              </section>}
            </div>
            {(over.items.length > 3 || dead.items.length > 3) && (
              <button className={styles.reviewToggle} type="button" aria-expanded={showMoreStock} aria-controls="stock-review-list"
                onClick={() => setShowMoreStock(!showMoreStock)}>{showMoreStock ? "접기" : "점검 품목 더 보기"}</button>
            )}
          </>
        )}
      </section>

      <InsightsCard />

      <Link className={`kpi-card ${styles.monthRow}`} style={S.sectionCard}
        href={`/inventory?date_from=${month.month_start}&date_to=${month.month_end}#movement-history`}>
        <strong>이번 달 입출고</strong>
        <span>입고 <strong>{won(month.in_count)}건</strong> · 출고 <strong>{won(month.out_count)}건</strong></span>
        <span className={styles.monthLink}>입출고 이력 보기</span>
      </Link>
    </section>
  );
}
