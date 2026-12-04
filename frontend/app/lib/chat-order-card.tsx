"use client"; // 링크(Next Link)와 버튼 클릭을 쓴다

import Link from "next/link"; // 발주서 이동 링크
import { useEffect, useRef } from "react"; // 끝난 뒤 결과 글로 포커스를 옮긴다

import { OrderEntry, canAct, expiresText } from "./chat-order"; // 순수 함수(시험 대상)

// 발주 초안 확인 카드: 제안한 품목·수량 표 + 제외·안내 + [확정] [취소]. 서버가 준 값은 모두 글자로만 그린다(HTML 로 해석하지 않는다). 토큰은 그리지 않는다
// 표는 휴대폰에서 card-table 규칙으로 카드로 바뀐다(같은 DOM 하나, 칸마다 data-label)
export function OrderCard({ entry, onAct, onAgain, onNavigate }: {
  entry: OrderEntry; onAct: (action: "confirm" | "cancel") => void; onAgain: () => void; onNavigate: () => void;
}) {
  const { card, phase, result } = entry;
  const resultRef = useRef<HTMLDivElement>(null); // 버튼이 사라져도 키보드 포커스가 body 로 떨어지지 않게
  const settledNow = phase === "created" || phase === "cancelled" || phase === "closed";
  useEffect(() => { if (settledNow) resultRef.current?.focus(); }, [settledNow]);
  const until = phase === "ready" ? expiresText(card.expiresAt) : null; // 만료 안내는 아직 누를 수 있을 때만
  const live = phase === "confirming" ? "초안을 만드는 중…" : phase === "cancelling" ? "취소하는 중…" : "";
  return (
    <div className="chat-result chat-order">
      <strong>발주 초안 확인</strong>
      <p className="chat-result-summary">이대로 발주 초안을 만들까요?{until && ` ${until}까지 확정할 수 있어요.`}</p>
      <div className="chat-result-scroll">
        <table className="card-table chat-result-table" role="table" aria-label="발주 초안 품목">
          <thead>
            <tr role="row"><th role="columnheader" scope="col">품목</th><th role="columnheader" scope="col">수량</th></tr>
          </thead>
          <tbody>
            {card.rows.map((r) => (
              <tr key={r.key} role="row">
                <td role="cell" data-label="품목" data-empty={!r.product && !r.warning ? "" : undefined}>
                  {r.product}{r.warning && <small className="chat-order-warning">{r.warning}</small>}
                </td>
                <td role="cell" data-label="수량" data-empty={r.quantity === "" ? "" : undefined}>{r.quantity}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {card.notes.length > 0 && (
        <ul className="chat-order-notes" aria-label="제외·안내">{card.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
      )}
      {(phase === "ready" || phase === "confirming" || phase === "cancelling") && (
        <div className="chat-order-actions">
          <button type="button" className="primary-action" disabled={!canAct(entry)} onClick={() => onAct("confirm")}>{phase === "confirming" ? "만드는 중…" : "확정"}</button>
          <button type="button" disabled={!canAct(entry)} onClick={() => onAct("cancel")}>{phase === "cancelling" ? "취소하는 중…" : "취소"}</button>
        </div>
      )}
      <div ref={resultRef} tabIndex={-1} role="status" aria-live="polite" className={result ? `chat-order-result chat-order-${result.tone}` : "chat-order-sr"}>
        {live}
        {result && <p>{result.text}</p>}
        {result && result.links.length > 0 && (
          <p>{result.links.map((l) => <Link key={l.key} className="chat-result-link" href={l.href} onNavigate={onNavigate}>{l.label}</Link>)}</p>
        )}
      </div>
      {result?.again && <button type="button" onClick={onAgain}>다시 제안받기</button>}
    </div>
  );
}
