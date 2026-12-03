"use client"; // 링크(Next Link)와 버튼 클릭을 쓴다

import Link from "next/link"; // 화면 이동 링크

import { CardModel, EMPTY_TEXT, MORE_CHIPS_TEXT, ToolReply, chipView, toCard } from "./chat-tools"; // 순수 함수(시험 대상)

// 도구 결과 카드: 제목 · 한 줄 요약 · 표 · 화면 링크. 값은 모두 글자로만 그린다(HTML 로 해석하지 않는다)
// 표는 휴대폰에서 card-table 규칙으로 카드로 바뀐다: 같은 DOM 하나, 칸마다 data-label (값이 없는 칸은 data-empty 로 숨김)
export function ToolCard({ card, onNavigate }: { card: CardModel; onNavigate: () => void }) {
  return (
    <div className="chat-result">
      <strong>{card.title}</strong>
      <p className="chat-result-summary">{card.summary}</p>
      {card.empty ? (
        <p className="chat-result-empty">{EMPTY_TEXT}</p>
      ) : (
        <div className="chat-result-scroll">
          <table className="card-table chat-result-table" role="table" aria-label={card.title}>
            <thead>
              <tr role="row">{card.columns.map((c) => <th key={c.key} role="columnheader" scope="col">{c.label}</th>)}</tr>
            </thead>
            <tbody>
              {card.rows.map((r) => (
                <tr key={r.key} role="row">
                  {r.cells.map((c) => (
                    <td key={c.key} role="cell" data-label={c.label} data-empty={c.text === null ? "" : undefined}>{c.text}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {card.linkHref && <Link className="chat-result-link" href={card.linkHref} onNavigate={onNavigate}>{card.linkText}</Link>}
    </div>
  );
}

// 도구 답 하나: 되묻기면 후보 이름 칩, 조회면 결과 카드. 안내 문장(message)은 호출한 쪽이 위에 그린다
export function ToolBody({ tool, canAsk, onPick, onNavigate }: {
  tool: ToolReply; canAsk: boolean; onPick: (name: string) => void; onNavigate: () => void;
}) {
  const { names: chips, more } = tool.kind === "NEED_INFO" ? chipView(tool.candidates) : { names: [], more: false };
  return (
    <>
      {tool.kind === "TOOL" && <ToolCard card={toCard(tool.result)} onNavigate={onNavigate} />}
      {chips.length > 0 && (
        <div className="chat-chips" role="group" aria-label="후보 이름">
          {chips.map((n, i) => <button key={`${i}-${n}`} type="button" className="chat-chip" disabled={!canAsk} onClick={() => onPick(n)}>{n}</button>)}
        </div>
      )}
      {more && <small className="chat-chips-more">{MORE_CHIPS_TEXT}</small>}
    </>
  );
}
