"use client"; // 인쇄 버튼과 불러오기를 다루는 화면이라 브라우저에서 실행

import Link from "next/link"; // 발주서 상세로 돌아가기
import { useParams } from "next/navigation"; // 주소의 [id]
import { Suspense, useEffect, useState } from "react"; // 처음 한 번 불러오기, 상태, 주소 번호를 기다릴 자리

import { api } from "../../../../lib/api"; // 공통 API 호출 함수
import { ErrorText } from "../../../../lib/list"; // 오류 문장
import { can, PurchaseOrder } from "../../../../lib/po"; // 메일 버튼은 서버 allowed_actions 로 판단
import { StampSeal } from "../../../../lib/stamp-seal"; // 원형 도장 (#263)
import { S } from "../../../../lib/styles"; // 화면 공통 스타일
import { EmailLogSection } from "../email-log"; // 메일 발송 이력 (#182)
import { MailPanel } from "./mail-panel"; // 메일 미리보기·발송 (#158)

// GET /api/v1/purchase-orders/{id}/document 응답. 금액·한글 금액·납품장소 대체는 모두 서버가 계산한다(엑셀과 같은 값).
type Doc = {
  po_number: string; status: string; order_date: string;
  supplier: { name: string; contact_name: string | null; phone: string | null; email: string | null };
  buyer: { name: string; business_number: string | null; representative: string | null; phone: string | null; address: string | null; author_name: string };
  // 외화 발주(currency != KRW)는 금액이 "1000.00" 같은 글자, vat·total_korean 은 null (부가세 제외 표기, #267)
  currency: string;
  lines: { no: number; product_name: string; product_sku: string; options: string | null; unit: string; quantity: number; unit_price: number | string; amount: number | string; note: string }[];
  supply_total: number | string; vat: number | null; total: number | string; total_korean: string | null;
  due_date: string | null; delivery_address: string | null; payment_terms: string | null; memo: string | null;
  freight_terms: string | null; special_terms: string | null; // 값이 있을 때만 발주 조건에 줄이 생긴다
  // 승인 기록 (#263). 승인자·시각은 승인 칸이 빈 발주서면 null. stamp 는 서버가 계산한 값을 그대로 그린다
  approval: { approver_name: string | null; approved_at: string | null; company_name: string; stamp: { lines: string[]; ratio: number } };
};

const won = (n: number) => n.toLocaleString("ko-KR"); // 836000 → 836,000
// 금액 글자: 원화는 숫자, 외화는 서버가 자릿수를 맞춰 준 글자라 소수점 앞에만 쉼표를 넣는다 ("1000.00" → "1,000.00"). 숫자로 바꾸지 않아 오차가 없다
const money = (v: number | string) => { const [i, f] = String(v).split("."); return i.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (f ? `.${f}` : ""); };
const bizNo = (n: string | null) => (n && n.length === 10 ? `${n.slice(0, 3)}-${n.slice(3, 5)}-${n.slice(5)}` : n ?? ""); // 1234567890 → 123-45-67890
const MIN_ROWS = 5; // 목업처럼 빈 줄을 채워 양식 모양을 유지한다

function Document() {
  const { id } = useParams<{ id: string }>(); // 주소의 발주서 번호
  const [doc, setDoc] = useState<Doc | null>(null); // 문서 값
  const [error, setError] = useState<unknown>(null); // 불러오기 오류 (승인 전 409, 다른 회사 404)
  const [order, setOrder] = useState<PurchaseOrder | null>(null); // 발주서 상세 (allowed_actions 용). 못 불러오면 null → 메일 버튼 숨김
  const [mailOpen, setMailOpen] = useState(false); // 메일 미리보기 펼침
  const [version, setVersion] = useState(0); // 메일을 보낸 뒤 문서(상태)를 다시 불러온다

  useEffect(() => {
    api<Doc>(`/purchase-orders/${id}/document`).then(setDoc).catch(setError);
    api<PurchaseOrder>(`/purchase-orders/${id}`).then(setOrder).catch(() => setOrder(null)); // 실패하면 버튼만 숨는다 (문서는 그대로)
  }, [id, version]);

  if (!doc) return <section><h1>발주서 문서</h1><ErrorText error={error} /><Link href={`/purchase-orders/${id}`}>발주서 상세로</Link></section>;

  const blanks = Array.from({ length: Math.max(0, MIN_ROWS - doc.lines.length) }, (_, i) => doc.lines.length + i + 1); // 빈 줄 번호
  const { supplier: s, buyer: b, approval: ap } = doc;
  const fx = doc.currency !== "KRW"; // 외화: 부가세 줄·한글 금액 없음
  const cur = fx ? ` (${doc.currency})` : ""; // 외화 표는 열 머리에 통화를 적는다
  const conditions: [string, string | null][] = [["납기일자", doc.due_date], ["납품장소", doc.delivery_address], ["지불조건", doc.payment_terms], ["기타", doc.memo]];
  if (doc.freight_terms) conditions.push(["운송조건", doc.freight_terms]);
  if (doc.special_terms) conditions.push(["특약", doc.special_terms]);

  return (
    <section>
      <div className="no-print" style={{ ...S.buttons, marginBottom: "var(--space-md)" }}>
        <Link href={`/purchase-orders/${id}`} style={S.linkButtonGhost}>발주서 상세로</Link>
        <button type="button" className="primary-action" onClick={() => window.print()}>인쇄 · PDF 저장</button>
        {/* 엑셀은 같은 주소의 GET 이라 링크 하나로 내려받는다 (로그인 쿠키가 자동으로 붙는다) */}
        <a href={`/api/v1/purchase-orders/${id}/document.xlsx`} download style={S.linkButtonGhost}>엑셀</a>
        {/* 메일은 서버가 허용할 때만 (승인됨 첫 발송·발주함 다시 보내기) */}
        {order && can(order, "email") && (
          <button type="button" aria-expanded={mailOpen} onClick={() => setMailOpen((o) => !o)}>{mailOpen ? "메일 닫기" : "메일 보내기"}</button>
        )}
      </div>
      {mailOpen && <MailPanel id={id} onSent={() => setVersion((v) => v + 1)} />}
      {mailOpen && <div className="no-print"><EmailLogSection orderId={id} refreshKey={version} /></div>}

      <div className="po-paper">
        <div className="po-scroll"><div className="po-sheet">
          <h2>발 주 서</h2>
          <table>
            <colgroup><col style={{ width: 72 }} /><col /><col style={{ width: 150 }} /><col style={{ width: 82 }} /><col /></colgroup>
            <tbody>
              <tr>
                <th colSpan={2}>수신처</th>
                <td rowSpan={4} className="c" style={{ lineHeight: 1.9 }}>발주번호<br /><b style={{ fontWeight: 500 }}>{doc.po_number}</b><br />발주일자<br />{doc.order_date}</td>
                <th colSpan={2}>발주처</th>
              </tr>
              <tr><td className="lb">상 호</td><td>{s.name}</td><td className="lb">상 호</td>
                {/* 도장은 발주처 상호 칸 오른쪽 끝에 글자 위로 겹쳐 찍는다 (실제 도장처럼). multiply+투명도로 밑의 글자가 비쳐 읽히게 한다 (#263) */}
                <td style={{ position: "relative" }}>
                  {b.name}
                  <span style={{ position: "absolute", right: 2, top: "50%", transform: "translateY(-58%)", lineHeight: 0, pointerEvents: "none", mixBlendMode: "multiply", opacity: 0.85 }}>
                    <StampSeal stamp={ap.stamp} companyName={ap.company_name} size={72} />
                  </span>
                </td>
              </tr>
              <tr><td className="lb">담당자</td><td>{s.contact_name}</td><td className="lb">사업자번호</td><td>{bizNo(b.business_number)}</td></tr>
              <tr><td className="lb">연락처</td><td>{s.phone}</td><td className="lb">대표자</td><td>{b.representative}</td></tr>
              <tr>
                <td className="lb">이메일</td><td>{s.email}</td>
                <td className="c" style={{ fontSize: 12, color: "#666" }}>공급업체 정보</td>
                <td className="lb">담당자</td><td>{b.author_name} <span style={{ color: "#666" }}>(작성자)</span></td>
              </tr>
              <tr><td colSpan={3} style={{ borderTop: 0, borderRight: 0, borderBottom: 0 }} /><td className="lb">연락처</td><td>{b.phone}</td></tr>
              <tr><td colSpan={2} className="lb">주 소</td><td colSpan={3}>{b.address}</td></tr>
            </tbody>
          </table>

          <div className="total-box">
            {fx ? <>합계금액 : <b style={{ fontWeight: 500 }}>{doc.currency} {money(doc.total)}</b> (부가세 제외)</>
              : <>합계금액 : 일금 <b style={{ fontWeight: 500 }}>{doc.total_korean}</b> 원정 (₩{won(doc.total as number)}), 부가세 포함</>}
          </div>

          <table style={{ borderTop: 0 }}>
            <colgroup><col style={{ width: 34 }} /><col /><col style={{ width: 46 }} /><col style={{ width: 58 }} /><col style={{ width: 76 }} /><col style={{ width: 92 }} /><col style={{ width: 100 }} /></colgroup>
            {/* 머리 줄은 thead: 인쇄하면 2쪽째부터도 쪽마다 다시 나온다 (#264). 합계 줄은 쪽마다 반복되면 안 되니 tfoot 이 아니라 tbody */}
            <thead>
              <tr><th>No.</th><th>품목명 (SKU)</th><th>단위</th><th>수량</th><th>단가{cur}</th><th>공급가액{cur}</th><th>비고</th></tr>
            </thead>
            <tbody>
              {doc.lines.map((l) => (
                <tr key={l.no}>
                  <td className="c">{l.no}</td><td>{l.product_name}{l.options && ` · ${l.options}`} ({l.product_sku})</td><td className="c">{l.unit}</td>
                  <td className="r">{won(l.quantity)}</td><td className="r">{money(l.unit_price)}</td><td className="r">{money(l.amount)}</td>
                  <td style={{ fontSize: 12 }}>{l.note}</td>
                </tr>
              ))}
              {blanks.map((n) => <tr key={n}><td className="c">{n}</td><td /><td /><td /><td /><td /><td /></tr>)}
              {fx ? (
                <tr><th colSpan={5}>합계 (부가세 제외)</th><td className="r" colSpan={2}><b style={{ fontWeight: 500 }}>{doc.currency} {money(doc.total)}</b></td></tr>
              ) : (<>
                <tr><th colSpan={5}>공급가액 합계</th><td className="r" colSpan={2}>{won(doc.supply_total as number)}</td></tr>
                <tr><th colSpan={5}>부가세 (10%)</th><td className="r" colSpan={2}>{won(doc.vat as number)}</td></tr>
                <tr><th colSpan={5}>합계</th><td className="r" colSpan={2}><b style={{ fontWeight: 500 }}>{won(doc.total as number)}</b></td></tr>
              </>)}
            </tbody>
          </table>

          {/* 발주 조건 ~ 승인 줄은 한 묶음: 인쇄 때 쪽 경계에서 갈리지 않게 한다 (승인 줄만 다음 쪽으로 떨어지지 않게, #264) */}
          <div className="po-keep">
          <table style={{ borderTop: 0 }}>
            <tbody>
              {conditions.map(([label, value], i) => (
                <tr key={label}>{i === 0 && <td className="lb" rowSpan={conditions.length}>발주<br />조건</td>}<td>{i + 1}) {label} : {value ?? ""}</td></tr>
              ))}
            </tbody>
          </table>
          <p className="c" style={{ margin: "14px 0 0" }}>위와 같이 발주합니다.</p>
          {/* 승인 기록: "위와 같이 발주합니다." 아래 가운데 한 줄. 도장은 발주처 상호 칸에 있다 */}
          <p className="c" style={{ margin: "6px 0 0", fontSize: 12 }}>
            승인 : {ap.approver_name ?? "-"} · {ap.approved_at ?? "-"}{" "}
            {/* "전자 승인 표시": 시스템에 남은 승인 기록을 표시한 것이며 법적 인감을 대체하지 않는다 */}
            <span style={{ fontSize: 12, color: "#666" }}>(전자 승인 표시)</span>
          </p>
          {/* 승인 뒤 상호가 바뀐 경우에만 승인 때 이름을 따로 보인다 (같으면 중복 표시 안 함) */}
          {ap.company_name !== b.name && <p className="c" style={{ margin: "2px 0 0", fontSize: 12, color: "#666" }}>승인 시점 상호 : {ap.company_name}</p>}
          </div>
        </div></div>
      </div>
    </section>
  );
}

// 주소의 번호는 화면이 열릴 때 알 수 있어 Suspense 로 감싼다 (빌드 때 미리 그리는 동안 기다릴 자리)
export default function Page() {
  return (
    <Suspense fallback={<p>불러오는 중…</p>}>
      <Document />
    </Suspense>
  );
}
