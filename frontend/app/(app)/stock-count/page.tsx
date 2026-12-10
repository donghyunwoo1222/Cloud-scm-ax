"use client"; // 파일 선택·사유 입력 등 브라우저에서 동작하는 화면

import { useEffect, useRef, useState } from "react";
import { api, apiDownload } from "../../lib/api"; // 서버 호출, 파일 내려받기
import { isPreviewChanged } from "../../lib/import-commit"; // 반영 409(미리보기와 달라짐) 판단 (#258)
import { ErrorText } from "../../lib/list"; // 서버 오류 문장
import { FileDrop } from "../../lib/file-drop"; // 파일 올리기 칸 (끌어 놓기 포함)
import { S } from "../../lib/styles"; // 공통 스타일
import { InfoTip } from "../../lib/tip"; // 보조 설명 말풍선

// 재고 실사 (#420, 주소 /stock-count): 실사표 내려받기 → 실제 수량 채운 파일 올리기 → 미리보기 → 사유 적고 반영.
// 차이가 있는 품목만 실사 조정(ADJUSTMENT) 이력으로 한 번에 기록한다. 열 지정 단계는 없다(우리가 만든 실사표 양식).

type Change = { row: number; sku: string; name: string; option: string; unit: string; system_stock: number; actual: number; diff: number; sheet_changed: boolean };
type Problem = { row: number; reason: string; message: string; sku: string | null };
type Preview = {
  total_rows: number; counted_count: number; unchanged_count: number;
  increase_count: number; increase_total: number; decrease_count: number; decrease_total: number; net_total: number;
  not_counted_count: number; change_count: number; changes: Change[];
  sheet_changed_count: number; sheet_changed: string[];
  problem_count: number; problems: Problem[]; snapshot: string;
};
type Done = { change_count: number; increase_count: number; increase_total: number; decrease_count: number; decrease_total: number; net_total: number };

const STALE_NOTICE = "미리보기 이후 재고가 바뀐 품목이 있어 반영하지 않았어요. 지금 재고로 다시 계산한 미리보기를 확인한 뒤 반영해 주세요";
const signed = (n: number) => (n > 0 ? `+${n.toLocaleString()}` : n.toLocaleString()); // 차이: +2, -3, 0

export default function Page() {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [reason, setReason] = useState(""); // 조정 사유 (필수)
  const [exclude, setExclude] = useState(false);
  const [done, setDone] = useState<Done | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [inputKey, setInputKey] = useState(0);
  const sending = useRef(false); // 더블클릭 방지 (서버도 지문으로 이중 반영을 막는다)
  const previewHeading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { previewHeading.current?.focus(); }, [preview]); // 미리보기가 아래에 생기므로 포커스를 옮겨 알린다

  async function run(job: () => Promise<void>) {
    if (sending.current) return;
    sending.current = true; setBusy(true); setError(null);
    try { await job(); } catch (e) { setError(e); } finally { sending.current = false; setBusy(false); }
  }

  const form = (upload: File, options?: object) => {
    const f = new FormData();
    f.append("file", upload);
    if (options) f.append("options", JSON.stringify(options));
    return f;
  };

  const load = (f: File | null) => run(async () => {
    setFile(f); setPreview(null); setDone(null); setExclude(false);
    if (f) { setNotice(null); setPreview(await api<Preview>("/stock-counts/preview", { method: "POST", body: form(f) })); }
  });

  const commit = () => run(async () => {
    if (!file || !preview) return;
    try {
      setDone(await api<Done>("/stock-counts", { method: "POST", body: form(file, { reason, expected_snapshot: preview.snapshot, exclude_problems: exclude }) }));
      setPreview(null);
    } catch (e) {
      if (!isPreviewChanged(e)) throw e;
      setNotice(STALE_NOTICE); // 조용히 다른 숫자로 저장하지 않고, 새 차이를 보여 준 뒤 다시 누르게 한다
      setPreview(await api<Preview>("/stock-counts/preview", { method: "POST", body: form(file) }));
    }
  });

  const blockReason = !preview || preview.change_count === 0 ? null
    : !reason.trim() ? "사유를 적으면 반영할 수 있습니다"
    : preview.problem_count > 0 && !exclude ? "문제 행을 파일에서 고치거나, 제외하고 반영을 체크하세요" : null;

  return (
    <section>
      <h1>재고 실사</h1>
      <p style={S.hint}>
        창고에서 센 수량을 파일 하나로 올려, 시스템 재고와 다른 품목만 한 번에 실사 조정합니다{" "}
        <InfoTip detail="실사표의 '실제 수량' 칸에 센 수량을 적어 올리세요. 빈 칸은 세지 않은 품목으로 보고 건너뜁니다(0으로 보지 않습니다). 반영하는 순간의 재고로 차이를 다시 계산합니다. 파일은 .csv·.xlsx, 5MB·5,000행 이하이고 저장하지 않습니다." />
      </p>

      <div style={S.sectionCard}>
        <h2 style={{ marginTop: 0 }}>1. 실사표 내려받기</h2>
        <p style={{ ...S.hint, marginTop: 0 }}>모든 품목(비활성 포함)의 SKU·품목명·옵션·단위·지금 시스템 재고와 빈 &apos;실제 수량&apos; 칸이 들어 있습니다.</p>
        <div style={ROW}>
          <button type="button" disabled={busy} onClick={() => run(() => apiDownload("/stock-counts/sheet?format=xlsx"))}>엑셀(xlsx) 내려받기</button>
          <button type="button" disabled={busy} onClick={() => run(() => apiDownload("/stock-counts/sheet?format=csv"))}>CSV 내려받기</button>
        </div>
      </div>

      <div style={S.sectionCard}>
        <h2 style={{ marginTop: 0 }}>2. 센 수량을 채운 파일 올리기</h2>
        <FileDrop key={inputKey} label="실사 파일" disabled={busy} fileName={file?.name}
          meta={preview ? `데이터 ${preview.total_rows.toLocaleString()}행` : undefined} onFile={(f) => void load(f)} />
      </div>

      {preview && !done && (
        <div style={S.sectionCard}>
          <h2 ref={previewHeading} tabIndex={-1} style={{ marginTop: 0, outline: "none" }}>3. 미리보기</h2>
          {notice && <p role="alert" style={{ ...S.error, marginTop: 0 }}>{notice}</p>}
          <p style={{ margin: 0, fontVariantNumeric: "tabular-nums" }}>
            <strong>센 품목 {preview.counted_count.toLocaleString()}개</strong>
            {" "}· 차이 없음 {preview.unchanged_count.toLocaleString()}개
            {" "}· 늘어남 {preview.increase_count.toLocaleString()}개(+{preview.increase_total.toLocaleString()})
            {" "}· 줄어듦 {preview.decrease_count.toLocaleString()}개(-{preview.decrease_total.toLocaleString()})
            {" "}· 차이 합계 {signed(preview.net_total)}
          </p>
          {preview.not_counted_count > 0 && <p style={{ ...S.hint, margin: "var(--space-xs) 0 0" }}>실제 수량이 빈 칸인 {preview.not_counted_count.toLocaleString()}행은 세지 않은 것으로 보고 건너뜁니다.</p>}

          {preview.sheet_changed_count > 0 && (
            <p role="alert" style={{ ...S.error, ...BLOCK }}>
              <strong>확인 필요</strong> 실사표를 만든 뒤 입출고가 있었던 품목 {preview.sheet_changed_count}개: {preview.sheet_changed.slice(0, 10).join(", ")}{preview.sheet_changed_count > 10 && " 등"}.
              센 뒤에 생긴 입출고라면 실제 수량에 반영해 고친 뒤 다시 올리세요. 차이는 지금 재고 기준으로 계산했습니다.
            </p>
          )}

          {preview.change_count > 0 && (
            <>
              <h3 style={SUB}>조정할 품목 {preview.change_count}개 {preview.change_count > preview.changes.length && <span style={{ ...S.hint, fontWeight: 400 }}>(앞 {preview.changes.length}개만 표시)</span>}</h3>
              <div className="table-box">
                <table style={S.table}>
                  <thead><tr style={S.headRow}><th style={S.num}>파일 줄</th><th>SKU</th><th>품목명</th><th style={S.num}>시스템</th><th style={S.num}>실제</th><th style={S.num}>차이</th></tr></thead>
                  <tbody>
                    {preview.changes.map((c) => (
                      <tr key={c.sku} style={S.row}>
                        <td style={S.num}>{c.row}</td><td>{c.sku}</td>
                        <td>{c.name}{c.option && <span style={S.hint}> ({c.option})</span>}</td>
                        <td style={S.num}>{c.system_stock.toLocaleString()} {c.unit}</td>
                        <td style={S.num}>{c.actual.toLocaleString()} {c.unit}</td>
                        <td style={{ ...S.num, fontWeight: 600 }}>{signed(c.diff)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
          {preview.change_count === 0 && preview.counted_count > 0 && <p role="status" style={{ ...S.ok, ...BLOCK }}>센 품목이 모두 시스템 재고와 같습니다. 조정할 것이 없습니다.</p>}

          {preview.problem_count > 0 && (
            <>
              <h3 style={{ ...SUB, color: "var(--color-destructive)" }}>문제 행 {preview.problem_count}건 {preview.problem_count > preview.problems.length && <span style={{ ...S.hint, fontWeight: 400 }}>(앞 {preview.problems.length}건만 표시)</span>}</h3>
              <div className="table-box">
                <table style={S.table}>
                  <thead><tr style={S.headRow}><th style={S.num}>파일 줄</th><th>SKU</th><th>사유</th></tr></thead>
                  <tbody>
                    {preview.problems.map((p) => (
                      <tr key={p.row} style={S.row}><td style={S.num}>{p.row}</td><td>{p.sku ?? "-"}</td><td>{p.message}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {preview.change_count > 0 && (
            <div style={ACTIONS}>
              <label className="field" style={{ flex: "1 1 260px" }}>
                <span className="field-label">사유 *</span>
                <input value={reason} maxLength={500} disabled={busy} placeholder="예: 2026-12 월말 실사" aria-invalid={!reason.trim()}
                  onChange={(e) => setReason(e.target.value)} />
              </label>
              {preview.problem_count > 0 && (
                <label style={CHECK}>
                  <input type="checkbox" checked={exclude} disabled={busy} onChange={(e) => setExclude(e.target.checked)} />
                  문제 행 {preview.problem_count}건 제외하고 반영
                </label>
              )}
              <button type="button" className="primary-action" disabled={busy || !!blockReason} aria-describedby={blockReason ? "commit-block-reason" : undefined} onClick={() => void commit()}>
                {busy ? "반영 중…" : `${preview.change_count}개 품목 실사 조정`}
              </button>
              <InfoTip label="반영 전에 알아 둘 점" detail="품목마다 실사 조정 이력 한 줄(늘림 또는 줄임)이 오늘 날짜로 남고, 되돌릴 수 없습니다(잘못된 건은 재고 현황에서 정정). 반영하는 순간 재고가 미리보기와 다르면 아무것도 쓰지 않고 다시 미리보기를 요청합니다." />
              {blockReason && <span id="commit-block-reason" style={S.hint}>{blockReason}</span>}
            </div>
          )}
        </div>
      )}

      {done && (
        <div style={S.sectionCard}>
          <p style={{ ...S.ok, marginTop: 0 }} role="status">
            {done.change_count.toLocaleString()}개 품목을 실사 조정했습니다. 늘어남 {done.increase_count}개(+{done.increase_total.toLocaleString()}),
            줄어듦 {done.decrease_count}개(-{done.decrease_total.toLocaleString()}), 차이 합계 {signed(done.net_total)}.
          </p>
          <button type="button" onClick={() => { setFile(null); setDone(null); setReason(""); setInputKey((k) => k + 1); }}>다른 파일 올리기</button>
        </div>
      )}

      <ErrorText error={error} />
    </section>
  );
}

const BLOCK = { marginTop: "var(--space-md)" } as const;
const ROW = { display: "flex", flexWrap: "wrap", gap: "var(--space-sm)" } as const; // 390px 에서는 버튼이 줄바꿈된다
const SUB = { margin: "var(--space-lg) 0 var(--space-sm)", fontSize: "var(--text-base)" } as const;
const ACTIONS = { display: "flex", flexWrap: "wrap", alignItems: "flex-end", gap: "var(--space-sm) var(--space-md)", marginTop: "var(--space-lg)", paddingTop: "var(--space-md)", borderTop: "1px solid var(--color-border)" } as const;
const CHECK = { display: "inline-flex", alignItems: "center", gap: "var(--space-xs)", minHeight: "var(--control-min)" } as const;
