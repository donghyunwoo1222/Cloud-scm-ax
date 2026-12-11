// 표 간격(#440): 저장된 값 읽기·적용. "wide"(넓게)가 기본이고 "compact"(촘촘하게)만 <html data-density> 로 표시한다.
export type Density = "wide" | "compact";
export const DENSITY_KEY = "scm.density.v1"; // 브라우저에 저장하는 이름

// 저장된 글자를 읽는다. 없거나 알 수 없는 값이면 기본(넓게)
export function parseDensity(raw: string | null | undefined): Density {
  return raw === "compact" ? "compact" : "wide";
}

export function readDensity(): Density {
  try { return parseDensity(window.localStorage.getItem(DENSITY_KEY)); } catch { return "wide"; } // 저장소를 못 쓰면 넓게
}

// 화면(<html>)에 적용한다. 넓게는 속성을 지워 :root 기본값을 쓴다
export function applyDensity(d: Density) {
  if (d === "compact") document.documentElement.dataset.density = "compact";
  else delete document.documentElement.dataset.density;
}

export function saveDensity(d: Density) {
  try { window.localStorage.setItem(DENSITY_KEY, d); } catch { /* 저장 실패해도 이번 화면에서는 바뀐다 */ }
}
