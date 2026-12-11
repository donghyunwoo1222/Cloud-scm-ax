// 화면 조건을 주소(?…)에 담는 도구 (#452). 즐겨찾기·링크 공유로 같은 보기를 다시 연다
// 예) withQuery("?group=TS", { status: "SHORTAGE", q: "" }) → "?group=TS&status=SHORTAGE"
export function withQuery(search: string, changes: Record<string, string>): string {
  const params = new URLSearchParams(search); // 지금 주소의 조건 (다른 칸은 건드리지 않는다)
  for (const [key, value] of Object.entries(changes)) {
    if (value) params.set(key, value); // 값이 있으면 넣거나 바꾼다
    else params.delete(key); // 빈 값이면 뺀다 (기본값은 주소에 남기지 않는다)
  }
  const query = params.toString();
  return query ? `?${query}` : ""; // 남는 칸이 없으면 물음표도 없앤다
}

// 주소만 바꾸고 화면은 그대로 둔다. replaceState 라 뒤로 가기 기록이 늘지 않고, Next.js 의 useSearchParams 도 새 값을 읽는다
export function replaceQuery(changes: Record<string, string>) {
  const next = withQuery(window.location.search, changes);
  if (next === window.location.search) return; // 같으면 아무 일도 하지 않는다
  window.history.replaceState(null, "", window.location.pathname + next + window.location.hash);
}
