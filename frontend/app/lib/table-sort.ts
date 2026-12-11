// 표 열 정렬 규칙 (지시서 6장 C). 화면 없이 시험할 수 있게 판단만 따로 둔다
// 주소에는 ?sort=-available(큰 순) / ?sort=available(작은 순)로 담는다. 없으면 서버 순서

export type Sort = { key: string; desc: boolean } | null; // 정렬 중인 열과 큰 순 여부 (null 이면 정렬 끔)

// 숫자 열: 처음 누르면 큰 순 → 작은 순 → 끔. 다른 열을 누르면 그 열의 큰 순부터
export function nextSort(current: Sort, key: string): Sort {
  if (!current || current.key !== key) return { key, desc: true };
  return current.desc ? { key, desc: false } : null;
}

// 주소 값 읽기. 허용 목록 밖의 열 이름은 무시한다 (예: "-price" → null)
export function parseSort(param: string | null, keys: readonly string[]): Sort {
  if (!param) return null;
  const desc = param.startsWith("-");
  const key = desc ? param.slice(1) : param;
  return keys.includes(key) ? { key, desc } : null;
}

export function sortParam(sort: Sort): string {
  return sort ? `${sort.desc ? "-" : ""}${sort.key}` : ""; // 빈 값이면 주소에서 뺀다
}

// 한 번에 다 받은 목록을 화면에서 정렬한다. 값이 없는 줄은 맨 뒤, 같은 값은 원래(서버) 순서를 지킨다
export function sortRows<T>(rows: T[], sort: Sort, value: (row: T, key: string) => number | null): T[] {
  if (!sort) return rows;
  return [...rows].sort((a, b) => {
    const x = value(a, sort.key);
    const y = value(b, sort.key);
    if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1;
    return sort.desc ? y - x : x - y;
  });
}
