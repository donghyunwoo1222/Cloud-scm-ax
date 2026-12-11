import type { CSSProperties } from "react";
import { nextSort, type Sort } from "./table-sort";

// 누르면 정렬되는 표 머리 칸 (지시서 6장 C). 정렬 상태는 aria-sort 로 화면 읽기 프로그램에도 알린다
export function SortHeader({ label, col, sort, onSort, className, style }: {
  label: string; // 머리 글자 (예: "가용재고")
  col: string; // 이 열의 정렬 이름 (주소의 ?sort= 값)
  sort: Sort; // 지금 정렬
  onSort: (next: Sort) => void; // 다음 정렬로 바꾸기
  className?: string;
  style?: CSSProperties;
}) {
  const active = sort?.key === col;
  const mark = active ? (sort.desc ? "▼" : "▲") : "↕"; // 큰 순 ▼, 작은 순 ▲, 정렬 안 함 ↕
  return (
    <th role="columnheader" scope="col" aria-sort={active ? (sort.desc ? "descending" : "ascending") : "none"} className={className} style={style}>
      <button type="button" className="sort-button" onClick={() => onSort(nextSort(sort, col))}>
        {label}<span aria-hidden="true" className="sort-mark">{mark}</span>
      </button>
    </th>
  );
}
