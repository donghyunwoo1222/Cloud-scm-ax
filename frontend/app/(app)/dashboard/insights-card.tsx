"use client"; // 서버에서 불러온 진단을 상태로 그리는 카드

import Link from "next/link"; // 고칠 화면으로 이동
import { useEffect, useState } from "react"; // 처음 한 번 불러오기, 상태

import { api } from "../../lib/api"; // 공통 API 호출
import { S } from "../../lib/styles"; // 화면 공통 스타일
import styles from "./page.module.css"; // 재고 점검과 같은 목록 모양

// GET /api/v1/insights 응답 (backend/app/services/insights.py). 서버가 중요도 순으로 정렬해 보낸다
type Insight = {
  code: string; severity: "HIGH" | "MEDIUM" | "LOW"; target: string;
  observed: string; basis: string; action: string; link: string; // 관찰(측정값) · 기준 · 제안 · 고칠 화면
  product_id: number | null; supplier_id: number | null; // 대상 번호 (목록 key 용)
};
const SEVERITY: Record<Insight["severity"], string> = { HIGH: "높음", MEDIUM: "중간", LOW: "낮음" }; // 색이 아니라 글자로 구분한다
const PREVIEW = 5; // 처음 보여 줄 줄 수

// 점검 제안 카드: 기록에서 관찰한 숫자 → 제안 → 고칠 화면. 저장하거나 자동으로 바꾸지 않는다.
// 대시보드 요약과 따로 불러와서, 이 카드가 실패해도 나머지 대시보드는 그대로 보인다.
export function InsightsCard() {
  const [items, setItems] = useState<Insight[] | null>(null); // null = 불러오는 중
  const [failed, setFailed] = useState(false); // 불러오기 실패
  const [showAll, setShowAll] = useState(false); // 전체 펼치기

  useEffect(() => {
    api<{ items: Insight[] }>("/insights").then((d) => setItems(d.items)).catch(() => setFailed(true));
  }, []);

  const shown = showAll ? items ?? [] : (items ?? []).slice(0, PREVIEW);
  return (
    <section style={S.sectionCard} aria-labelledby="insights-title" data-tour="dashboard-insights">
      <h2 id="insights-title">점검 제안{items && items.length > 0 && <span style={S.hint}> ({items.length.toLocaleString()}건)</span>}</h2>
      <p style={S.hint}>판매·입출고·발주 기록에서 관찰한 숫자입니다. 원인을 단정하지 않고, 저장하거나 자동으로 바꾸지 않습니다.</p>
      {failed ? <p style={S.hint}>점검 제안을 불러오지 못했습니다.</p>
        : items === null ? <p style={S.hint}>불러오는 중…</p>
        : items.length === 0 ? <p style={S.hint}>지금 기준으로 고칠 점이 없습니다. (자료가 부족한 품목은 진단하지 않습니다)</p>
        : (
          <>
            <ul className={`${styles.reviewList} ${styles.insightList}`} id="insights-list">
              {shown.map((i) => (
                <li key={`${i.code}-${i.product_id ?? ""}-${i.supplier_id ?? ""}`}>
                  <p><strong>[{SEVERITY[i.severity]}]</strong> {i.target}</p>
                  <p>{i.observed}</p>
                  <p>{i.action} <Link href={i.link}>화면에서 고치기</Link></p>
                  <p style={S.hint}>기준: {i.basis}</p>
                </li>
              ))}
            </ul>
            {items.length > PREVIEW && (
              <button className={styles.reviewToggle} type="button" aria-expanded={showAll} aria-controls="insights-list"
                onClick={() => setShowAll(!showAll)}>{showAll ? "접기" : `제안 ${items.length - PREVIEW}건 더 보기`}</button>
            )}
          </>
        )}
    </section>
  );
}
