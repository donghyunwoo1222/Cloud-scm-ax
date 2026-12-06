// 로그인 뒤 돌아갈 주소(next)를 검사한다. 통과하면 그 경로를, 하나라도 걸리면 항상 "/dashboard"를 돌려준다.
// 규칙: docs/06-system-design/channels-and-deeplinks.md 의 C-(1)~(8).
// ⚠ 허용 경로 14개는 서버가 알림 링크를 만드는 쪽과 같아야 한다. 서버(backend/app/services/slack_digest.py 의 WEB_PATH,
//   slack_events.py 의 WEB_ORDERS_PATH)에는 허용 목록 상수가 없고 경로 둘이 따로 적혀 있다. 화면을 더하면 문서 표와 여기를 함께 고친다.

const FALLBACK = "/dashboard"; // 실패하면 가는 곳
const MAX_LENGTH = 200; // 허용 경로는 훨씬 짧다. 너무 긴 값은 디코딩 전에 버린다

// 허용 경로 14개 (문서 표 순서). {id}는 숫자만
const ALLOWED = [
  /^\/dashboard$/,
  /^\/inventory$/,
  /^\/recommendations$/,
  /^\/purchase-orders$/,
  /^\/purchase-orders\/\d{1,9}$/, // 번호는 9자리까지: DB 정수(21억) 범위 안
  /^\/purchase-orders\/\d{1,9}\/document$/,
  /^\/receipts$/,
  /^\/shipments$/,
  /^\/products$/,
  /^\/suppliers$/,
  /^\/suppliers\/\d{1,9}$/,
  /^\/company$/,
  /^\/slack$/,
  /^\/users$/,
];

// 쿼리를 살려도 되는 경로와, 그 경로가 받는 쿼리 키·값 허용 목록. 서버(대시보드·알림)가 실제로 만드는 모양만 둔다
// 예) /inventory?status=SHORTAGE. 값은 화면(inventory/page.tsx 의 STATUS_LABEL)이 받는 3개와 같다. 새 쿼리를 더하면 문서 표와 여기를 함께 고친다
const ALLOWED_QUERY: Record<string, Record<string, string[]>> = {
  "/inventory": { status: ["SHORTAGE", "NORMAL", "UNKNOWN"] },
};

// raw: 주소창의 next 값 그대로(아직 디코딩 안 한 것). 디코딩은 이 함수 안에서 정확히 한 번만 한다
export function safeNext(raw: unknown): string {
  // 문자열이 아니거나 너무 길면 거절 (예: undefined, 1000자 문자열)
  if (typeof raw !== "string" || raw.length > MAX_LENGTH) return FALLBACK;

  // 딱 한 번만 디코딩. 깨진 인코딩은 거절 (예: %E0%A4%A). 두 번 풀면 %252F 가 검사 뒤에 // 로 바뀔 수 있다
  let path: string;
  try {
    path = decodeURIComponent(raw);
  } catch {
    return FALLBACK;
  }

  // 공백·제어문자 거절 (예: "/dashboard\n", 줄바꿈으로 헤더·주소를 속이는 값)
  if (/[\s\u0000-\u001f\u007f-\u009f]/.test(path)) return FALLBACK;
  // /로 시작하지 않으면 거절 (예: https://evil.com, javascript:alert(1))
  if (!path.startsWith("/")) return FALLBACK;
  // 백슬래시 거절: 브라우저가 \ 를 / 로 읽는다 (예: /\evil.com → //evil.com). %5C 도 위에서 디코딩되어 여기서 걸린다 (C-8)
  if (path.includes("\\")) return FALLBACK;
  // .. 거절 (예: /purchase-orders/../users)
  if (path.includes("..")) return FALLBACK;
  // 첫 글자 뒤에 // 가 있으면 거절. slice(1)이라 시작하는 // 도 걸린다 (예: //evil.com 은 다른 사이트 주소)
  if (path.slice(1).includes("//")) return FALLBACK;
  // 해시(#)는 항상 거절 (예: /products#a)
  if (path.includes("#")) return FALLBACK;

  // 쿼리(?)는 허용 목록에 있는 경로의 "키=값" 하나일 때만 통과. 문자열을 그대로 비교하므로 중복 키·추가 키·% 인코딩 우회는 모두 불일치로 거절된다
  const q = path.indexOf("?");
  if (q !== -1) {
    const base = path.slice(0, q);
    const [key, value, ...rest] = path.slice(q + 1).split("=");
    // 예) /inventory?status=SHORTAGE 만 통과. /inventory?status=A&status=B, /inventory?x=1, /products?q=a 는 거절
    // 직접 적은 키만 본다: constructor·__proto__·toString 같은 키가 객체 기본 속성으로 잡혀 오류가 나지 않게 (옛 브라우저도 되는 hasOwnProperty)
    const own = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);
    const keys = own(ALLOWED_QUERY, base) ? ALLOWED_QUERY[base] : {};
    const values = own(keys, key) ? keys[key] : [];
    return rest.length === 0 && values.includes(value) ? path : FALLBACK;
  }
  // 허용 경로 14개 중 하나여야 통과 (예: /login, /products/new, /purchase-orders/abc 는 거절)
  if (!ALLOWED.some((re) => re.test(path))) return FALLBACK;

  return path;
}

// 로그인이 풀렸을 때 보낼 로그인 주소. 지금 경로가 허용 경로면 "/login?next=<경로>", 아니면 그냥 "/login"
// pathname 은 location.pathname, search 는 location.search(예: "?status=SHORTAGE"). 경로+쿼리가 허용 목록을 통과하면 둘 다 붙이고,
// 쿼리 검사가 실패하면 경로만 붙인다. 예) /inventory + ?status=SHORTAGE → /login?next=%2Finventory%3Fstatus%3DSHORTAGE
// 예) /products + ?q=컵 → /login?next=%2Fproducts. /login, /change-password, /products/new 는 허용 밖이라 "/login"
export function loginUrlFor(pathname: string, search = ""): string {
  const full = pathname + search; // 해시(location.hash)는 아예 받지 않는다
  const target = safeNext(full) === full ? full : pathname; // 쿼리 검사 실패면 경로만
  return safeNext(target) === target ? "/login?next=" + encodeURIComponent(target) : "/login";
}
