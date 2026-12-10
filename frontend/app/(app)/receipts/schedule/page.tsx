"use client"; // 서버에서 불러온 일정을 상태로 그리는 화면

import Link from "next/link"; // 발주서 상세·입고 등록 링크
import { useEffect, useState } from "react"; // 처음 한 번 불러오기

import { api } from "../../../lib/api"; // 공통 API 호출 함수
import { ErrorText } from "../../../lib/list"; // 서버 오류 문장
import { skuWithOptions } from "../../../lib/options"; // SKU · 옵션 요약
import { quantityLabel, unitConversion } from "../../../lib/po"; // 수량 글자와 발주단위 환산 표시
import { S } from "../../../lib/styles"; // 공통 카드 모양

// GET /api/v1/receipt-schedule 응답 (backend/app/services/receipt_schedule.py)
type Line = {
  purchase_order_id: number; po_number: string; supplier_name: string;
  product_sku: string; product_name: string; color: string | null; size: string | null; spec: string | null;
  unit: string; remaining_quantity: number; order_unit: string | null; units_per_box: number | null; remaining_box_quantity: number | null;
  due_date: string | null;
};
type Group = { key: "OVERDUE" | "TODAY" | "DATE" | "LATER" | "UNSCHEDULED"; date: string | null; line_count: number; quantity_by_unit: Record<string, number>; lines: Line[] };
type Schedule = { today: string; groups: Group[]; truncated: boolean };

const WEEKDAY = ["일", "월", "화", "수", "목", "금", "토"];
// 예) "2026-11-08" → "11월 8일 (일)". 날짜 글자만 바꾸므로 시간대 영향이 없게 UTC 로 읽는다
const dayText = (iso: string) => { const d = new Date(iso + "T00:00:00Z"); return `${d.getUTCMonth() + 1}월 ${d.getUTCDate()}일 (${WEEKDAY[d.getUTCDay()]})`; };
const title = (g: Group) => g.key === "OVERDUE" ? "지연 (예정일이 지남)" : g.key === "TODAY" ? `오늘 · ${dayText(g.date!)}` : g.key === "DATE" ? dayText(g.date!) : g.key === "LATER" ? "그 뒤" : "날짜 없음";
const totalText = (t: Record<string, number>) => Object.entries(t).map(([unit, n]) => quantityLabel(n, unit)).join(", "); // 예) "40개, 30박스"

// 입고 예정 일정 (주소 /receipts/schedule): 발주함 발주의 남은 수량을 예정일별로 묶어 보여 준다
export default function Page() {
  const [data, setData] = useState<Schedule | null>(null); // 불러오기 전 null
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { api<Schedule>("/receipt-schedule").then(setData).catch(setError); }, []);

  return (
    <section>
      <h1>입고 예정</h1>
      <p style={S.sub}>발주함 발주의 남은 수량입니다. 예정일은 회신 납기가 있으면 회신 납기, 없으면 약속 납기입니다.</p>
      <ErrorText error={error} />
      {!data && !error && <p>불러오는 중…</p>}
      {data && data.groups.length === 0 && <p>입고 예정 없음</p>}
      {data?.groups.map((g) => (
        <section key={g.key + (g.date ?? "")} style={{ ...S.card, marginTop: "var(--space-md)" }}>
          <h2 style={{ margin: 0 }}>{title(g)}</h2>
          <p style={{ ...S.sub, whiteSpace: "normal" }}>{g.line_count}건 · {totalText(g.quantity_by_unit)}</p>
          <ul style={{ listStyle: "none", margin: "var(--space-sm) 0 0", padding: 0, display: "grid", gap: "var(--space-sm)" }}>
            {g.lines.map((l) => (
              <li key={l.purchase_order_id + l.product_sku} style={{ display: "flex", flexWrap: "wrap", gap: "var(--space-xs) var(--space-md)", justifyContent: "space-between", borderTop: "1px solid var(--color-border)", paddingTop: "var(--space-sm)" }}>
                <span style={{ minWidth: 0, flex: "1 1 200px" }}>
                  {l.product_name}
                  <span style={{ ...S.sub, whiteSpace: "normal" }}>{skuWithOptions(l.product_sku, l)}</span>
                  <span style={{ ...S.sub, whiteSpace: "normal" }}>{l.supplier_name} · <Link href={"/purchase-orders/" + l.purchase_order_id}>{l.po_number}</Link></span>
                </span>
                <span style={{ textAlign: "right" }}>
                  {l.remaining_box_quantity != null && l.units_per_box != null
                    ? unitConversion(l.remaining_box_quantity, l.order_unit ?? "박스", l.units_per_box, l.unit, "()")
                    : quantityLabel(l.remaining_quantity, l.unit)}
                  {g.key !== "DATE" && g.key !== "TODAY" && l.due_date && <span style={S.sub}>예정 {l.due_date}</span>}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {data?.truncated && <p style={S.sub}>줄이 많아 일부만 보입니다. 위 건수·합계는 전체 기준입니다.</p>}
    </section>
  );
}
