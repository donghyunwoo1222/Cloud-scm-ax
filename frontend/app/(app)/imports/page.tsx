"use client"; // 다른 가져오기 화면들과 같은 틀(로그인 확인은 레이아웃이 한다)

import Link from "next/link"; // 화면 이동 링크

import { S } from "../../lib/styles"; // 화면 공통 스타일

// 가져오기 종류 카드 (#379). 어떤 파일을 올릴 때 쓰는지 한 줄로 설명하고, 품목 / 품목·입고의 차이를 분명히 쓴다
const CARDS = [
  { href: "/sales-import", title: "판매 데이터 가져오기", text: "쇼핑몰 주문 파일을 올려 판매 출고로 한 번에 기록합니다. 발주 추천과 판매 분석에 쓰입니다." },
  { href: "/product-import", title: "품목 가져오기", text: "품목 정보(이름·단위·단가 등)만 새로 등록하거나 고칩니다. 재고 수량은 바뀌지 않습니다." },
  { href: "/receipt-import", title: "품목·입고 가져오기", text: "입고 목록 파일로 새 품목을 등록하고 기초 재고(입고)까지 함께 넣습니다." },
];

// 가져오기 허브: 종류를 고르면 기존 가져오기 화면으로 이동한다 (각 화면의 기능은 그대로)
export default function ImportsPage() {
  return (
    <section>
      <h1>가져오기</h1>
      <p style={S.hint}>엑셀·CSV 파일을 올려 한꺼번에 반영합니다. 어떤 파일인지에 맞는 항목을 고르세요.</p>
      <div style={{ ...S.kpiGrid, gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))" }}>{/* 240px: 휴대폰(390px)에서는 카드가 한 줄에 한 장 */}
        {CARDS.map((c) => (
          <div key={c.href} style={{ ...S.card, display: "flex", flexDirection: "column", gap: "var(--space-sm)" }}>
            <h2 style={{ margin: 0 }}>{c.title}</h2>
            <p style={{ ...S.hint, margin: 0, flex: 1 }}>{c.text}</p>
            <p style={{ margin: 0 }}><Link href={c.href} style={S.linkButton} aria-label={`${c.title} 화면으로 이동`}>이동</Link></p>
          </div>
        ))}
      </div>
    </section>
  );
}
