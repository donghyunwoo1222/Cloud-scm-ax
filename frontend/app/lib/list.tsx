"use client"; // 상태·입력을 다루는 화면 부품이라 브라우저에서 실행

import { FormEvent, ReactNode, useCallback, useEffect, useRef, useState } from "react"; // 폼 제출, 추가 필터 요소, 함수 기억, 요청 번호 보관, 상태

import { apiList, ApiError, Meta } from "./api"; // 목록 API 호출, 서버 오류, 쪽 정보
import { S } from "./styles"; // 화면 공통 스타일

// 목록 화면 공통 상태: 쪽 번호·검색어·비활성 포함 여부를 바꾸면 서버에서 다시 불러온다 (서버 규칙: 20개씩, 최신순)
// initial: 주소에서 읽은 검색어·비활성 포함으로 처음부터 그 조건을 조회한다 (재고 화면 저장된 보기, #452)
export function useList<T>(basePath: string, filters: Record<string, string> = {}, enabled = true, initial: { q?: string; includeInactive?: boolean } = {}) {
  const [page, setPage] = useState(1); // 지금 쪽 (1부터)
  const [q, setQ] = useState(initial.q ?? ""); // 적용된 검색어
  const [includeInactive, setIncludeInactive] = useState(initial.includeInactive ?? false); // 비활성 포함 보기 (기본은 숨김)
  const [rows, setRows] = useState<T[]>([]); // 이 쪽의 행들
  const [meta, setMeta] = useState<Meta | null>(null); // 쪽 정보 (전체 개수 등)
  const [error, setError] = useState<unknown>(null); // 불러오기 오류
  const [settledPath, setSettledPath] = useState(""); // 마지막으로 응답을 받은 목록 주소
  const latestRequest = useRef(0); // 조건을 연달아 바꿨을 때 최신 요청을 구분한다
  const filterKey = JSON.stringify(filters); // 추가 조건(예: 상태·공급업체)을 글자로 바꿔 비교한다 (객체는 매번 새로 만들어져 그대로 비교할 수 없다)

  const params = new URLSearchParams({ page: String(page) }); // 쿼리 문자열 만들기 (예: page=2&q=유통)
  if (q) params.set("q", q); // 검색어가 있을 때만
  for (const [key, value] of Object.entries(JSON.parse(filterKey) as Record<string, string>)) if (value) params.set(key, value); // 값이 있는 추가 조건만
  if (includeInactive) params.set("include_inactive", "true"); // 비활성 포함일 때만
  const path = `${basePath}?${params}`; // 현재 조건을 한 주소로 나타낸다
  const exportParams = new URLSearchParams(params); // 내보내기용 사본: 쪽 정보는 빼고 검색·필터만 남긴다 (#191)
  exportParams.delete("page"); // 내보내기는 필터에 맞는 모든 행이라 쪽 번호가 없다
  exportParams.delete("page_size"); // 예) page=2&page_size=10&status=SHORTAGE&q=컵 → status=SHORTAGE&q=컵
  const exportQuery = exportParams.toString(); // 내보내기 경로 뒤에 붙일 쿼리
  const activePath = useRef(path); // 다른 작업이 끝나 재조회할 때도 그때의 최신 조건을 쓴다

  const reload = useCallback(async () => {
    const requestedPath = activePath.current; // 이번 요청이 조회할 조건을 기록한다
    const request = ++latestRequest.current; // 요청마다 새 번호를 붙인다
    try {
      const result = await apiList<T>(requestedPath); // 서버에서 한 쪽 가져오기
      if (request !== latestRequest.current) return; // 뒤늦게 도착한 이전 필터 결과는 무시한다
      setRows(result.data); // 행 바꾸기
      setMeta(result.meta); // 쪽 정보 바꾸기
      setError(null); // 이전 오류 지우기
    } catch (e) {
      if (request === latestRequest.current) setError(e); // 현재 조건의 오류만 보여준다
    } finally {
      if (request === latestRequest.current) setSettledPath(requestedPath); // 현재 조건의 응답만 완료로 표시한다
    }
  }, []);

  useEffect(() => {
    if (!enabled) return; // 발주 줄마다 있는 품목 선택창은 열린 줄만 조회한다
    activePath.current = path; // 재조회도 현재 필터와 쪽 번호로 요청한다
    reload(); // 처음 열 때와 쪽·검색어·필터가 바뀔 때마다 다시 불러온다
    return () => { latestRequest.current += 1; }; // 조건이 바뀌거나 화면을 닫으면 진행 중인 응답을 무효화한다
  }, [enabled, path, reload]);

  // 검색어·필터가 바뀌면 1쪽부터 다시 본다
  const search = useCallback((nextQ: string) => {
    setQ(nextQ.trim()); // 앞뒤 공백 제거
    setPage(1); // 검색 조건의 첫 쪽을 조회한다
  }, []);
  function toggleInactive(value: boolean) {
    setIncludeInactive(value);
    setPage(1);
  }

  return { rows, meta, error, page, setPage, includeInactive, search, toggleInactive, reload, q, exportQuery, isCurrent: settledPath === path }; // 응답이 현재 조건의 것인지도 알려준다
}

// 검색창 + "비활성 포함" 선택 (onSearch 를 주지 않으면 검색창은 숨긴다: 검색이 없는 목록 API 용)
export function ListControls({
  placeholder, // 검색창 안내 문구
  includeInactive, // 지금 비활성 포함 여부
  onSearch, // 검색 실행
  onToggleInactive, // 비활성 포함 바꾸기
  tableFilter, // 검색과 비활성 사이에 넣을 표 필터
  searchInput, // 부모가 검색 입력과 지우기를 직접 관리할 때 사용한다
  tour, // 화면 안내(screen-tour)가 강조할 대상 이름 (data-tour 속성으로만 쓴다)
}: {
  placeholder?: string;
  includeInactive?: boolean;
  onSearch?: (q: string) => void;
  onToggleInactive?: (value: boolean) => void;
  tableFilter?: ReactNode; // 필터를 넘긴 화면에서만 표 도구막대 스타일을 쓴다
  searchInput?: { value: string; onChange: (value: string) => void; maxLength: number }; // 입력값·변경 함수·글자 수 상한
  tour?: string;
}) {
  const [text, setText] = useState(""); // 부모가 관리하지 않는 화면의 검색 입력
  const value = searchInput?.value ?? text; // 관리 주체에 맞는 값을 사용한다

  function submit(event: FormEvent) {
    event.preventDefault(); // 새로고침 막기
    onSearch?.(value); // 검색 버튼을 누르거나 Enter를 치면 입력값으로 검색한다
  }

  return (
    <form onSubmit={submit} data-tour={tour} style={tableFilter ? S.tableToolbar : S.searchBar}>
      {onSearch && (
        <>
          {/* 재고 화면은 입력을 받아 지연 검색하고 다른 화면은 기존 제출 방식으로 검색한다. */}
          <input value={value} maxLength={searchInput?.maxLength} onChange={(e) => (searchInput?.onChange ?? setText)(e.target.value)} placeholder={placeholder} aria-label="검색어" style={tableFilter ? { maxWidth: "100%" } : undefined} />
          <button type="submit">검색</button>
        </>
      )}
      {tableFilter}{/* 지정한 화면에서만 추가 필터를 표시한다. */}
      {onToggleInactive && <label style={tableFilter ? undefined : S.inlineLabel}>
        <input type="checkbox" checked={includeInactive} onChange={(e) => onToggleInactive(e.target.checked)} /> 비활성 포함
      </label>}
    </form>
  );
}

// 쪽 이동: 이전 / "2 / 5쪽 (전체 87개)" / 다음
export function Pager({ meta, onPage }: { meta: Meta | null; onPage: (page: number) => void }) {
  if (!meta) return null; // 아직 불러오기 전
  const last = Math.max(1, Math.ceil(meta.total / meta.page_size)); // 마지막 쪽 (예: 87개, 20개씩 → 5쪽)
  return (
    <div style={S.pager}>
      <button type="button" disabled={meta.page <= 1} onClick={() => onPage(meta.page - 1)}>
        이전
      </button>
      <span>
        {meta.page} / {last}쪽 (전체 {meta.total}개)
      </span>
      <button type="button" disabled={meta.page >= last} onClick={() => onPage(meta.page + 1)}>
        다음
      </button>
    </div>
  );
}

// 문제 칸의 한글 이름. 줄 목록 안의 칸(예: "items.0.quantity")은 "1번째 줄 수량" 으로 바꾼다
function fieldName(field: string, labels: Record<string, string>): string {
  const row = field.match(/^\w+\.(\d+)\.(\w+)$/); // 목록이름.줄번호.칸이름 모양인지
  if (row) return `${Number(row[1]) + 1}번째 줄 ${labels[row[2]] ?? row[2]}`; // 줄 번호는 0부터라 1을 더한다
  return labels[field] ?? field; // 그 밖에는 칸 이름 그대로 찾는다
}

// 서버 오류를 그대로 보여준다. 입력값 오류면 어느 칸인지(labels 로 한글 이름)도 덧붙인다
// id 를 주면 입력칸의 aria-describedby 로 이어 붙일 수 있는 안내 상자(.error-box)로 그린다 (#438)
export function ErrorText({ error, labels = {}, id }: { error: unknown; labels?: Record<string, string>; id?: string }) {
  if (!error) return null; // 오류 없음
  const look = id ? { id, className: "error-box" } : { style: S.error }; // 상자 모양 또는 기존 빨간 글자
  if (!(error instanceof ApiError)) return <p role="alert" {...look}>알 수 없는 오류가 났습니다.</p>;
  const fields = Array.isArray(error.details) // details 가 [{field, reason}, ...] 모양이면
    ? (error.details as { field?: string }[]).map((d) => fieldName(d.field ?? "", labels)).filter(Boolean)
    : []; // 칸 이름만 모은다
  return (
    <p role="alert" {...look}>
      {error.message}
      {/* 서버 문장 그대로 (예: "이미 같은 SKU 의 품목이 있습니다.") */}
      {fields.length > 0 && ` (${fields.join(", ")})`}
      {/* 예: "입력값을 확인해 주세요. (리드타임)" */}
    </p>
  );
}
