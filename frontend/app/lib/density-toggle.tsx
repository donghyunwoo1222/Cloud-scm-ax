"use client";

import { useState } from "react"; // 선택 상태
import { applyDensity, Density, readDensity, saveDensity } from "./density"; // 표 간격 읽기·적용·저장
import { S } from "./styles"; // 칩 모양 공통 스타일

// 표가 있는 화면 위쪽의 "표 간격" 칩 2개. 휴대폰(729px 이하)에서는 css(.density-toggle)로 숨긴다
export function DensityToggle() {
  // 이 화면은 로그인 확인 뒤에야 그려져 서버 화면과 어긋나지 않으므로 저장값을 바로 읽는다(레이아웃의 사이드 메뉴 접기와 같은 방식)
  const [density, setDensity] = useState<Density>(() => (typeof window === "undefined" ? "wide" : readDensity()));

  function choose(d: Density) {
    setDensity(d);
    applyDensity(d);
    saveDensity(d);
  }

  const chip = (d: Density, label: string) => (
    <button type="button" aria-pressed={density === d} onClick={() => choose(d)}
      style={{ ...S.statusChip, ...(density === d ? S.statusChipSelected : null) }}>{label}</button>
  );

  return (
    <div className="density-toggle" role="group" aria-label="표 간격" style={{ ...S.chipRow, alignItems: "center", margin: "var(--space-sm) 0" }}>
      <span style={{ fontSize: "var(--text-sm)", color: "var(--color-muted-foreground)" }}>표 간격:</span>
      {chip("wide", "넓게")}
      {chip("compact", "촘촘하게")}
    </div>
  );
}
