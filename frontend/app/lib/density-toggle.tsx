"use client";

import { useSyncExternalStore } from "react"; // 저장값을 서버 화면과 어긋나지 않게 읽기
import { applyDensity, Density, readDensity, saveDensity } from "./density"; // 표 간격 읽기·적용·저장
import { S } from "./styles"; // 칩 모양 공통 스타일

const CHANGED = "scm:density"; // 이 탭에서 바꿨을 때 다시 그리라는 신호
function subscribe(onChange: () => void) {
  window.addEventListener(CHANGED, onChange);
  return () => window.removeEventListener(CHANGED, onChange);
}
const serverDensity = (): Density => "wide";

// 표가 있는 화면 위쪽의 "표 간격" 칩 2개. 휴대폰(729px 이하)에서는 css(.density-toggle)로 숨긴다
export function DensityToggle() {
  // 서버 화면은 넓게로 그리고, 브라우저에서 저장값으로 바꾼다(서버·브라우저 화면 불일치 방지)
  const density = useSyncExternalStore(subscribe, readDensity, serverDensity);

  function choose(d: Density) {
    applyDensity(d);
    saveDensity(d);
    window.dispatchEvent(new Event(CHANGED));
  }

  const chip = (d: Density, label: string) => (
    <button type="button" aria-pressed={density === d} onClick={() => choose(d)}
      style={{ ...S.statusChip, ...(density === d ? S.statusChipSelected : null) }}>{label}</button>
  );

  return (
    // 숨김 class 는 바깥 div 에: 안쪽 인라인 display:flex 가 css 의 display:none 을 이기기 때문
    <div className="density-toggle">
      <div role="group" aria-label="표 간격" style={{ ...S.chipRow, alignItems: "center", margin: "var(--space-sm) 0" }}>
        <span style={{ fontSize: "var(--text-sm)", color: "var(--color-muted-foreground)" }}>표 간격:</span>
        {chip("wide", "넓게")}
        {chip("compact", "촘촘하게")}
      </div>
    </div>
  );
}
