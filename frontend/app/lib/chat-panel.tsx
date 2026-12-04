"use client"; // 입력·전송·목록을 브라우저에서 처리

import Link from "next/link"; // 출처·목차의 화면 이동 링크
import { usePathname } from "next/navigation"; // 지금 화면 경로 ("이 화면 안내")
import { KeyboardEvent, useEffect, useLayoutEffect, useReducer, useRef, useState } from "react"; // 상태·대화 리듀서·포커스·스크롤

import { ApiError, api } from "./api"; // 공통 API 호출 함수
import { GuideItem, MAX_QUESTION, MAX_TURNS, askText, buildHistory, canGiveFeedback, chatReducer, checkSend, errorText, feedbackErrorText, hidesInput, initialChat, itemsForPath, panelNotice, shouldCloseOnKey, shouldSendOnEnter, showsFeedback, sourceHref } from "./chat"; // 순수 함수와 타입
import { ORDER_INTRO, createOrderRunner, proposeOrder, recoverOrderQuestion } from "./chat-order"; // 발주 초안 제안·확정·취소·질문 복원
import { OrderCard } from "./chat-order-card"; // 발주 초안 확인 카드
import { ToolBody } from "./chat-tool-card"; // 도구 결과 카드·되묻기 칩
import { Chip, SendSource, chipErrorText, createAsker, selectPick } from "./chat-tools"; // 도구 경로 순수 함수
import { useSubmitLock } from "./submit-lock"; // 전송 중 연타 잠금

const ask = createAsker(api, { tools: "/chat/tools", guide: "/chat/guide" });
const requestError = (e: unknown) => e instanceof ApiError ? e : { status: 0, code: "NETWORK_ERROR" };

// 안내 챗봇 패널. 대화는 이 컴포넌트의 React 상태(메모리)에만 있다: 새로고침하면 사라지고, 닫아도(hidden) 유지되고, 화면을 옮겨도 유지된다
// (패널을 감싼 (app) 레이아웃이 계속 떠 있어서). 질문·답 글은 어디에도 저장하거나 기록하지 않는다
export function ChatPanel({ items, open, onClose, onNavigate, closeRef }: {
  items: GuideItem[]; // 목차 (레이아웃이 한 번 받아 온 것)
  open: boolean; // 열려 있는지 (닫히면 숨기기만 한다)
  onClose: () => void; // 닫기 버튼·ESC
  onNavigate: () => void; // 출처·목차 링크로 이동할 때 (모바일 시트는 여기서 닫는다)
  closeRef: React.RefObject<HTMLButtonElement | null>; // 닫기 버튼 (입력창이 없을 때 포커스를 받는다)
}) {
  const pathname = usePathname(); // 예) /purchase-orders/3
  const lock = useSubmitLock(); // 전송 중 잠금: 연타해도 1번
  const [chat, dispatch] = useReducer(chatReducer, initialChat); // 대화 목록·오류 줄·입력 숨김 (바꾸는 규칙은 chat.ts 의 chatReducer 한 곳)
  const { turns, error, noInput } = chat;
  const [text, setText] = useState(""); // 입력 중인 글
  const [tocOpen, setTocOpen] = useState(true); // 목차 펼침 (대화를 시작하면 접는다)
  const seq = useRef(0); // 대화 칸 번호
  const requests = useRef<AbortController>(null); // 열린 패널에서 시작한 요청은 같은 취소 신호를 쓴다
  const input = useRef<HTMLTextAreaElement>(null); // 입력창 (열면 포커스)
  const body = useRef<HTMLDivElement>(null); // 스크롤 영역 (새 답이 오면 아래로)
  const panel = useRef<HTMLElement>(null); // 패널 전체 (포커스가 안에 있는지 확인)
  const fullNew = useRef<HTMLButtonElement>(null); // 10개 찼을 때의 [새 대화] 버튼
  const refocus = useRef(false); // 입력창이 사라질 때 포커스가 패널 안에 있었는지
  const toc = useRef<HTMLDetailsElement>(null); // 목차 ("목차 보기" 버튼이 여기로 옮긴다)
  const toolsOff = useRef(false); // 도구 경로가 꺼져 있다고(503 CHAT_DISABLED) 한 번 알게 되면 이후 질문은 바로 /chat/guide (패널을 새로 열 때까지)
  const [orderModeSince, setOrderModeSince] = useState<number | null>(null); // 모드를 켠 시점의 질문 번호. 이전 모드의 복원 버튼은 다시 띄우지 않는다.
  const orderMode = orderModeSince !== null; // 켜져 있는 동안 입력창 글은 /chat/orders로 간다.
  const orderRunner = useRef<ReturnType<typeof createOrderRunner>>(null); // 처음 쓸 때 한 번만 만든다
  orderRunner.current ??= createOrderRunner(api); // 카드의 확정·취소 (같은 카드 연타는 1번)
  const feedbackBusy = useRef(new Set<number>()); // 피드백을 보내는 중인 답 칸 (같은 순간 두 번 눌러도 1번만)

  const history = buildHistory(turns);
  const doneCount = turns.filter((t) => t.reply !== null && !t.order && !t.canRetryAsQuestion).length; // 마지막 입력칸에서도 같은 글을 다시 물어볼 수 있게 한다
  const verdict = checkSend(text, doneCount); // 보낼 수 있는지
  const full = doneCount >= MAX_TURNS && !noInput; // 10개 차면 입력 대신 새 대화 안내

  useLayoutEffect(() => {
    if (!open) {
      dispatch({ type: "CANCEL_PENDING" }); // 닫아도 남는 대화에서 대기 표시와 카드 잠금을 풀어 준다
      return;
    }
    requests.current = new AbortController();
    return () => requests.current?.abort(); // 패널 숨김과 언마운트 모두 같은 요청을 취소한다
  }, [open]);

  useEffect(() => {
    if (open) (input.current ?? closeRef.current)?.focus(); // 열 때만 입력창으로, 입력창이 없으면 닫기 버튼으로
  }, [open, closeRef]);

  useEffect(() => {
    if ((full || noInput) && refocus.current) (fullNew.current ?? closeRef.current)?.focus(); // 입력창이 사라져 포커스가 길을 잃지 않게 (패널 안에 있었을 때만)
    refocus.current = false;
  }, [full, noInput, closeRef]);

  useEffect(() => {
    if (body.current && turns.length > 0) body.current.scrollTop = body.current.scrollHeight; // 새 질문·답이 보이게 아래로
  }, [turns]);

  // 질문 하나를 보낸다. source: input(입력창) / toc(목차 [물어보기], 입력 중인 글을 건드리지 않고 안내 질문이라 바로 /chat/guide) / chip(되묻기 후보)
  async function send(question: string, source: SendSource) {
    const fromInput = source === "input";
    await lock.run(async () => {
      const signal = requests.current!.signal;
      const key = ++seq.current;
      dispatch({ type: "SEND_START", key, question, fromChip: source === "chip" ? true : undefined });
      setTocOpen(false);
      try {
        const answer = await ask(question, history, source, toolsOff.current, signal, () => { toolsOff.current = true; });
        if (signal.aborted) return;
        refocus.current = panel.current?.contains(document.activeElement) ?? false; // 아직 입력창이 있을 때의 포커스 위치
        dispatch({ type: "SEND_OK", key, ...answer });
        if (fromInput) setText(""); // 성공하면 입력창을 비운다
      } catch (e) {
        if (signal.aborted) return;
        if (!fromInput) setText((cur) => cur || question); // 입력창의 글은 그대로 두고, 목차에서 보낸 질문은 비어 있을 때만 돌려놓는다
        const like = requestError(e);
        if (hidesInput(like)) {
          refocus.current = panel.current?.contains(document.activeElement) ?? false;
          dispatch({ type: "DISABLED", key, error: errorText(like) }); // 실패한 질문은 빼고 입력창을 숨긴다
        } else {
          dispatch({ type: "SEND_FAIL", key, error: source === "chip" ? chipErrorText(like, false) : errorText(like) });
        }
      }
    });
  }

  async function chooseChip(key: number, chip: Chip) {
    (input.current ?? fullNew.current ?? closeRef.current)?.focus(); // 선택한 버튼이 카드로 바뀌어도 포커스를 잃지 않는다
    if (!chip.pick) return send(chip.label, "chip");
    const pick = chip.pick;
    await lock.run(async () => {
      const signal = requests.current!.signal;
      dispatch({ type: "NOTICE", error: "" });
      try {
        const answer = await selectPick(api, pick, signal);
        if (!signal.aborted) dispatch({ type: "SEND_OK", key, ...answer }); // 원래 질문 칸에 결과만 붙인다
      } catch (e) {
        if (!signal.aborted) dispatch({ type: "NOTICE", error: chipErrorText(requestError(e), true) });
      }
    });
  }

  // 발주 초안 제안: 입력창 글을 /chat/orders 로 보낸다(LLM 1번). 카드가 뜨면 모드를 끝내고, 안내 글이면 모드를 유지해 다시 쓰게 한다
  async function sendOrder(question: string) {
    await lock.run(async () => {
      const signal = requests.current!.signal;
      const key = ++seq.current;
      dispatch({ type: "SEND_START", key, question });
      setTocOpen(false);
      const o = await proposeOrder(api, question, signal); // 오류는 안에서 문장으로 바뀌어 온다 (던지지 않는다)
      if (signal.aborted) return;
      if (o.kind === "FAIL") {
        if (o.end) setOrderModeSince(null);
        dispatch({ type: "SEND_FAIL", key, error: o.text }); // 질문은 목록에서 빼고 입력창 글은 남긴다
        return;
      }
      refocus.current = panel.current?.contains(document.activeElement) ?? false;
      if (o.kind === "CARD") {
        dispatch({ type: "SEND_OK", key, reply: { kind: "DATA_QUESTION", answer: "", sources: [] }, order: { card: o.card, phase: "ready" } });
        setOrderModeSince(null);
      } else {
        dispatch({ type: "SEND_OK", key, reply: { kind: "DATA_QUESTION", answer: o.text, sources: [] }, canRetryAsQuestion: o.canRetryAsQuestion });
        if (o.end) setOrderModeSince(null);
      }
      setText("");
    });
  }

  // 확인 카드의 [확정]·[취소]. 요청 중 단계는 러너가 onPhase 로 먼저 알려 버튼이 바로 꺼진다
  async function actOrder(key: number, action: "confirm" | "cancel") {
    const order = turns.find((t) => t.key === key)?.order;
    if (!order) return;
    const signal = requests.current!.signal;
    const next = await orderRunner.current!.act(String(key), order, action, (e) => dispatch({ type: "ORDER_SET", key, order: e }), signal);
    if (next && !signal.aborted) dispatch({ type: "ORDER_SET", key, order: next });
  }

  function startOrder() {
    setOrderModeSince(seq.current);
    requestAnimationFrame(() => input.current?.focus());
  }

  function endOrder(question?: string) {
    const next = recoverOrderQuestion(question ?? text);
    setOrderModeSince(next.orderModeSince);
    setText(next.text);
    input.current?.focus();
  }

  // 답 하나에 "도움이 됐어요(true) / 아니에요(false)". 질문 전송 잠금과 따로 움직이고, 패널 오류 줄·입력 숨김·입력 글은 건드리지 않는다
  async function sendFeedback(key: number, helpful: boolean) {
    if (feedbackBusy.current.has(key)) return;
    feedbackBusy.current.add(key);
    dispatch({ type: "FEEDBACK_START", key });
    const signal = requests.current!.signal;
    try {
      await api("/chat/guide/feedback", { method: "POST", body: { helpful }, signal });
      if (!signal.aborted) dispatch({ type: "FEEDBACK_OK", key });
    } catch (e) {
      if (!signal.aborted) dispatch({ type: "FEEDBACK_FAIL", key, message: feedbackErrorText(requestError(e)) });
    } finally {
      feedbackBusy.current.delete(key);
    }
  }

  function submit() {
    if (verdict !== "OK") return; // 빈 글·초과·10개 참
    if (orderMode) void sendOrder(text.trim());
    else void send(text.trim(), "input");
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (shouldSendOnEnter({ key: e.key, shiftKey: e.shiftKey, isComposing: e.nativeEvent.isComposing })) {
      e.preventDefault(); // 줄바꿈 대신 전송
      submit();
    }
  }

  function newChat() {
    requests.current?.abort();
    const controller = new AbortController();
    requests.current = controller;
    setOrderModeSince(null);
    dispatch({ type: "NEW_CHAT" }); // 목록·이전 대화·오류 줄을 비운다 (입력 중인 글과 입력 숨김은 남긴다)
    setTocOpen(true);
    requestAnimationFrame(() => {
      if (!controller.signal.aborted) (input.current ?? closeRef.current)?.focus();
    });
  }

  function showToc() {
    setTocOpen(true);
    requestAnimationFrame(() => toc.current?.scrollIntoView({ block: "start" })); // 펼쳐진 뒤 목차로 옮긴다
  }

  const notice = panelNotice({ noInput, error }); // 입력창이 숨겨지면 새 대화를 눌러도 안내 문장은 남는다
  const canAsk = !lock.busy && !noInput && !full; // 목차의 [물어보기] 사용 가능 여부
  const here = turns.length === 0 ? itemsForPath(items, pathname) : []; // 대화가 비어 있을 때만 "이 화면 안내"

  // 목차 한 줄: 제목(링크 또는 "준비 중") + [물어보기]
  const row = (item: GuideItem) => {
    const href = sourceHref(item.path);
    return (
      <li key={item.id} className="chat-toc-row">
        {href ? <Link href={href} onNavigate={onNavigate}>{item.title}</Link> : <span>{item.title} <small>(준비 중)</small></span>}
        <button type="button" className="chat-ask" disabled={!canAsk} onClick={() => void send(askText(item.title), "toc")}
          aria-label={`${item.title} 물어보기`}>물어보기</button>
      </li>
    );
  };

  return (
    <section id="chat-panel" ref={panel} className="chat-panel no-print" aria-label="사용법 안내" hidden={!open}
      onKeyDown={(e) => { if (shouldCloseOnKey({ key: e.key, isComposing: e.nativeEvent.isComposing })) onClose(); }}>
      {/* ESC: 키 이벤트는 포커스가 패널 안에 있을 때만 여기로 온다 */}
      <div className="chat-head">
        <strong>사용법 안내</strong>
        <button type="button" disabled={turns.length === 0} onClick={newChat}>새 대화</button>
        <button type="button" ref={closeRef} className="chat-close" aria-label="사용법 안내 닫기" onClick={onClose}>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
        </button>
      </div>
      <div className="chat-body" ref={body}>
        {here.length > 0 && (
          <section className="chat-here" aria-label="이 화면 안내">
            <h2>이 화면 안내</h2>
            <ul>{here.map(row)}</ul>
          </section>
        )}
        <div className="chat-log" role="log" aria-live="polite" aria-label="대화">
          {turns.map((t) => (
            <div key={t.key} className="chat-turn">
              <p className="chat-q">{t.question}{t.reply === null && <small> 보내는 중…</small>}</p>
              {t.reply && (
                <div className="chat-a">
                  {!t.order && t.tool?.kind !== "TOOL" && <p className="chat-text">{t.reply.answer}</p>}{/* 조회 결과는 message 가 카드 제목과 같아 카드만 그린다 */}
                  {t.canRetryAsQuestion && orderModeSince !== null && t.key > orderModeSince && !noInput && !full && t.key === turns.at(-1)?.key && (
                    <div className="chat-order-retry">
                      <p>발주와 관련 없는 질문이면 발주 모드를 끝내고 질문해 주세요.</p>
                      <button type="button" disabled={lock.busy} onClick={() => endOrder(t.question)}>끝내고 질문하기</button>
                    </div>
                  )}
                  {t.order && <OrderCard entry={t.order} onAct={(a) => void actOrder(t.key, a)} onAgain={startOrder} onNavigate={onNavigate} />}
                  {t.tool && (
                    <ToolBody tool={t.tool}
                      canPick={(chip) => !lock.busy && !noInput && t.key === turns.at(-1)?.key && (!full || Boolean(chip.pick))}
                      onPick={(chip) => void chooseChip(t.key, chip)} onNavigate={onNavigate} />
                  )}
                  {t.reply.kind === "NOT_FOUND" && <button type="button" onClick={showToc}>목차 보기</button>}
                  {t.reply.sources.map((s) => {
                    const href = sourceHref(s.path); // 링크는 서버가 준 경로만, 사이트 안 경로일 때만
                    return (
                      <div key={s.id} className="chat-source">
                        <span>{s.title}</span>
                        {href ? <Link href={href} onNavigate={onNavigate}>화면으로 이동</Link> : <small>준비 중</small>}
                      </div>
                    );
                  })}
                  {showsFeedback(t.reply) && (
                    <div className="chat-feedback" role="group" aria-label="이 답이 도움이 됐나요?">
                      <button type="button" disabled={!canGiveFeedback(t.feedback)} onClick={() => void sendFeedback(t.key, true)}>도움이 됐어요</button>
                      <button type="button" disabled={!canGiveFeedback(t.feedback)} onClick={() => void sendFeedback(t.key, false)}>아니에요</button>
                      {t.feedback?.state === "done" && <small>의견 고마워요</small>}
                      {t.feedback?.state === "error" && <small className="chat-feedback-error">{t.feedback.message}</small>}
                      {t.feedback?.state === "interrupted" && <small>의견 전송 여부를 확인할 수 없어요.</small>}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
        <details className="chat-toc" ref={toc} open={tocOpen} onToggle={(e) => setTocOpen(e.currentTarget.open)}>
          <summary>목차</summary>
          <ul>{items.map(row)}</ul>
        </details>
      </div>
      <div className="chat-foot">
        {notice && <p role="alert" className="chat-error">{notice}</p>}
        {full ? (
          <div className="chat-full">
            <p>대화가 길어졌어요. 새 대화를 시작해 주세요</p>
            <button type="button" ref={fullNew} onClick={newChat}>새 대화</button>
          </div>
        ) : !noInput && (
          <>
          {orderMode ? (
            <div className="chat-order-intro">
              <div className="chat-order-mode">
                <strong id="chat-order-mode-status" role="status">발주 초안 만드는 중</strong>
                <button type="button" onClick={() => endOrder()}>발주 초안 끝내기</button>
              </div>
              <p>{ORDER_INTRO}</p>
            </div>
          ) : (
            <button type="button" className="chat-order-start" disabled={lock.busy} onClick={startOrder}>발주 초안 만들기</button>
          )}
          <form onSubmit={(e) => { e.preventDefault(); submit(); }}>
            <textarea ref={input} rows={2} maxLength={MAX_QUESTION} value={text} readOnly={lock.busy} aria-label="질문"
              aria-describedby={orderMode ? "chat-order-mode-status" : undefined}
              placeholder={orderMode ? "예: 부족한 재고 전부 (Enter 전송)" : "사용법을 물어보세요 (Enter 전송, Shift+Enter 줄바꿈)"}
              onChange={(e) => setText(e.target.value)} onKeyDown={onKeyDown} />
            <div className="chat-send-row">
              <small>{text.length}/{MAX_QUESTION}</small>
              <button type="submit" disabled={verdict !== "OK" || lock.busy}>{lock.busy ? "보내는 중…" : "보내기"}</button>
            </div>
          </form>
          </>
        )}
      </div>
    </section>
  );
}
