// 모든 화면이 쓰는 API 호출 함수 하나.
// - 주소는 항상 /api/v1/... 상대 경로: 브라우저는 Next.js 주소로만 요청하고, Next.js 가 백엔드로 전달한다(rewrites).
// - 성공이면 응답의 data 를(목록은 apiList 로 data·meta 를), 실패면 서버의 error.code·message 를 담은 ApiError 를 던진다.
// - 401(로그인 필요)이면 로그인 화면으로 보낸다.

import { loginUrlFor } from "./safe-next.ts"; // 로그인이 풀렸을 때 가던 곳을 기억시키는 로그인 주소

// 서버가 돌려준 오류 한 건 (서버 형식: {"error": {"code", "message", "details"}})
export class ApiError extends Error {
  status: number; // HTTP 상태 코드 (예: 401, 409)
  code: string; // 화면이 분기할 영문 코드 (예: DUPLICATE_SKU)
  details: unknown; // 어느 칸이 문제인지 등 (없으면 null)

  constructor(
    status: number,
    code: string,
    message: string, // 화면에 그대로 보여줄 한국어 문장
    details: unknown = null,
  ) {
    super(message); // Error 의 message 로 저장
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

type Options = {
  method?: "GET" | "POST" | "PATCH"; // 상태를 바꾸는 요청은 POST/PATCH 만 쓴다 (GET 은 읽기만)
  body?: unknown; // 보낼 JSON 본문 (FormData 면 파일 업로드: 그대로 보낸다)
  redirectOn401?: boolean; // 401 이면 로그인 화면으로 보낼지 (로그인 요청 자체는 false)
  headers?: Record<string, string>; // 더 붙일 헤더 (예: Idempotency-Key, #190)
  timeoutMs?: number; // 지정한 요청에만 응답 시간 제한을 둔다
  signal?: AbortSignal; // 화면에서 요청을 취소할 때 쓰는 신호
};

// 목록 응답의 쪽 정보 (서버 meta)
export type Meta = { page: number; page_size: number; total: number };

// 한 건·동작 요청: 성공하면 data 만 돌려준다
export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const json = await request(path, options); // 공통 처리
  return (json?.data ?? null) as T; // data 만 꺼내 준다 (204 면 null)
}

// 목록 요청: data(배열)와 meta(쪽 정보)를 함께 돌려준다
export async function apiList<T>(path: string): Promise<{ data: T[]; meta: Meta }> {
  const json = await request(path, {}); // 공통 처리 (GET)
  return { data: json.data, meta: json.meta }; // 목록 모양 그대로
}

const MAX_PAGES = 100; // 안전장치: 한 번의 apiListAll 이 읽는 쪽 수 (100쪽 × 100개 = 1만 개)

// 목록을 100개씩 끝까지 읽어 한 배열로 돌려준다 (서버의 쪽 크기 상한 100은 그대로 두고, 어떤 항목이든 끝까지 닿게 한다, #184)
// 예) 업체 250곳 → 요청 3번(100 + 100 + 50). path 에 이미 ?조건이 있어도 된다 (예: "/suppliers?include_inactive=true")
// 멈추는 때: ① 빈 쪽이 오면 ② 읽은 개수가 "방금 받은" meta.total 이상이면(읽는 도중 total 이 줄거나 늘어도 그 값을 따른다)
// ③ 100쪽을 넘기면 무한 반복을 막으려고 오류를 던진다
export async function apiListAll<T>(path: string): Promise<T[]> {
  const rows: T[] = []; // 지금까지 읽은 행
  const sep = path.includes("?") ? "&" : "?"; // 조건이 이미 있으면 & 로 잇는다
  for (let page = 1; page <= MAX_PAGES; page++) { // 최대 100쪽
    const result = await apiList<T>(`${path}${sep}page_size=100&page=${page}`); // 한 쪽
    rows.push(...result.data); // 뒤에 붙인다
    if (result.data.length === 0 || rows.length >= result.meta.total) return rows; // 빈 쪽이거나 total 만큼 읽었으면 끝
  }
  throw new Error(`목록이 너무 많아 ${MAX_PAGES}쪽까지 읽고 멈췄습니다. 검색 조건을 좁혀 주세요.`); // 100쪽 넘으면 오류
}

// 요청을 보내고 성공 본문(JSON)을 돌려주거나 ApiError 를 던지는 공통 부분
async function request(path: string, options: Options) {
  const { method = "GET", body, redirectOn401 = true, headers: extra } = options; // 기본값: GET, 401 이면 이동
  const timeout = options.timeoutMs === undefined ? undefined : AbortSignal.timeout(options.timeoutMs);
  const signal = timeout && options.signal ? AbortSignal.any([options.signal, timeout]) : timeout ?? options.signal;
  function checkAbort() {
    if (timeout?.aborted && signal?.reason === timeout.reason) {
      throw new ApiError(0, "TIMEOUT", "응답이 늦어요. 다시 보내 주세요.");
    }
    signal?.throwIfAborted();
  }
  let response: Response; // 서버 응답
  try {
    response = await fetch(`/api/v1${path}`, {
      method, // 요청 방식
      // FormData 는 브라우저가 경계 문자열이 든 Content-Type 을 직접 붙이므로 우리가 지정하지 않는다
      headers: body === undefined || body instanceof FormData ? extra : { "Content-Type": "application/json", ...extra }, // 본문이 JSON 일 때만 표시 + 더 붙일 헤더
      body: body === undefined ? undefined : body instanceof FormData ? body : JSON.stringify(body), // 객체 → JSON 문자열
      credentials: "same-origin", // 같은 주소의 쿠키(로그인 토큰)를 자동으로 붙인다
      signal,
    });
  } catch {
    checkAbort();
    throw new ApiError(0, "NETWORK_ERROR", "서버에 연결할 수 없습니다."); // 서버가 꺼졌거나 네트워크 끊김
  }
  checkAbort();

  if (response.status === 204) return null; // 본문 없는 성공 (예: 로그아웃)

  const json = await response.json().catch(() => null); // JSON 이 아니면 null (예: 백엔드가 꺼져 프록시 오류 화면이 온 경우)
  checkAbort(); // 응답 헤더가 먼저 와도 본문을 받는 동안 취소될 수 있다

  if (response.ok && json) return json; // 성공: 본문 전체 ({"data": ..., "meta": ...})

  if (response.status === 401 && redirectOn401) {
    // 이 함수는 React 컴포넌트 밖이라 useRouter 를 쓸 수 없고, 전체 새로고침으로 이전 사용자의 화면 상태도 비우려고 일부러 쓴다
    window.location.assign(loginUrlFor(window.location.pathname, window.location.search)); // 로그인이 풀렸으면 로그인 화면으로 (지금 화면의 경로를 next 로 붙인다, 이벤트 안이라 window 접근 가능)
  }
  const error = json?.error; // 서버 오류 본문
  throw new ApiError(
    response.status,
    error?.code ?? "UNKNOWN_ERROR", // 서버가 코드를 안 줬으면 공통 코드
    error?.message ?? "요청을 처리하지 못했습니다.", // 서버 문장이 없으면 공통 문장
    error?.details ?? null,
  );
}

// 파일 내려받기 (#191 내보내기): 성공이면 blob → 임시 주소 → 클릭 → 주소 해제, 실패면 서버의 JSON 오류를 ApiError 로 던진다
// 예) apiDownload("/products/export?format=xlsx&q=컵") → products-20261115.xlsx 저장
// shortcut: 파일을 통째로 메모리(blob)에 받는다. 상한(MAX_ROWS)이 서버에 있어 충분하고, 더 커지면 스트리밍 저장으로 바꾼다
export async function apiDownload(path: string, fallbackName = "export"): Promise<void> {
  let response: Response; // 서버 응답
  try {
    response = await fetch(`/api/v1${path}`, { credentials: "same-origin" }); // GET 만 쓴다 (읽기)
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", "서버에 연결할 수 없습니다."); // 서버가 꺼졌거나 네트워크 끊김
  }
  if (!response.ok) {
    if (response.status === 401) {
      window.location.assign(loginUrlFor(window.location.pathname, window.location.search)); // 로그인이 풀렸으면 로그인 화면으로 (경로를 next 로)
    }
    const error = (await response.json().catch(() => null))?.error; // 서버 오류 본문 (예: EXPORT_TOO_LARGE)
    throw new ApiError(response.status, error?.code ?? "UNKNOWN_ERROR", error?.message ?? "내보내지 못했습니다.", error?.details ?? null);
  }
  const name = response.headers.get("Content-Disposition")?.match(/filename="?([^";]+)"?/)?.[1] ?? fallbackName; // 서버가 정한 파일 이름
  const url = URL.createObjectURL(await response.blob()); // 받은 파일을 가리키는 임시 주소
  const link = document.createElement("a"); // 눈에 안 보이는 링크로 저장 창을 띄운다
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url); // 임시 주소 해제
}
