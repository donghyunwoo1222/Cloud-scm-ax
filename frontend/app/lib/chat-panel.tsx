"use client"; // 입력·전송·목록을 브라우저에서 처리

import Link from "next/link"; // 출처·목차의 화면 이동 링크
import { KeyboardEvent, Suspense, useEffect, useLayoutEffect, useReducer, useRef, useState } from "react"; // 상태·대화 리듀서·포커스·스크롤

import { ApiError, api } from "./api"; // 공통 API 호출 함수
import { GuideItem, MAX_QUESTION, MAX_TURNS, buildHistory, canGiveFeedback, chatReducer, checkSend, errorText, feedbackErrorText, hidesInput, initialChat, panelNotice, shouldSendOnEnter, showsFeedback, sourceHref } from "./chat"; // 순수 함수와 타입
import { createOrderRunner, proposeOrder } from "./chat-order"; // 발주 초안 제안·확정·취소
import { OrderCard } from "./chat-order-card"; // 발주 초안 확인 카드
import { ToolBody } from "./chat-tool-card"; // 도구 결과 카드·되묻기 칩
import { Chip, SendSource, chipErrorText, createAsker, selectPick } from "./chat-tools"; // 도구 경로 순수 함수
import { CHAT_MODES, guideMenu, type ChatMode } from "./chat-menu"; // 모드와 가이드 항목
import { ChatTourLink } from "./screen-tour-card"; // "이 화면 안내 보기"
import { useSubmitLock } from "./submit-lock"; // 전송 중 연타 잠금

const ask = createAsker(api, { tools: "/chat/tools", guide: "/chat/guide" });
const requestError = (e: unknown) => e instanceof ApiError ? e : { status: 0, code: "NETWORK_ERROR" };

// 안내 챗봇 패널. 대화는 이 컴포넌트의 React 상태(메모리)에만 있다: 새로고침하면 사라지고, 닫아도(hidden) 유지되고, 화면을 옮겨도 유지된다
// (패널을 감싼 (app) 레이아웃이 계속 떠 있어서). 질문·답 글은 어디에도 저장하거나 기록하지 않는다
export function ChatPanel({ items, open, onClose, onNavigate, tocPending }: {
  tocPending: boolean; // 목차 요청 응답을 기다리는 중
  items: GuideItem[]; // 목차 (레이아웃이 한 번 받아 온 것)
  open: boolean; // 열려 있는지 (닫히면 숨기기만 한다)
  onClose: () => void; // 닫기 버튼
  onNavigate: () => void; // 출처·목차 링크로 이동할 때 (모바일 시트는 여기서 닫는다)
}) {
  const lock = useSubmitLock(); // 전송 중 잠금: 연타해도 1번
  const [chat, dispatch] = useReducer(chatReducer, initialChat); // 대화 목록·오류 줄·입력 숨김 (바꾸는 규칙은 chat.ts 의 chatReducer 한 곳)
  const { turns, error, noInput } = chat;
  const [text, setText] = useState(""); // 입력 중인 글
  const [screen, setScreen] = useState<"home" | "toc" | "conversation">("home"); // 첫 화면, 목차, 대화
  const [tocReturn, setTocReturn] = useState<"home" | "conversation">("home"); // 목차를 연 곳으로 돌아간다
  const [query, setQuery] = useState(""); // 목차 제목 검색
  const [mode, setMode] = useState<ChatMode>("guide"); // 입력 글을 어디로 보낼지 사용자가 고른다
  const search = useRef<HTMLInputElement>(null); // 목차로 이동할 때 검색창에 포커스
  const homeToc = useRef<HTMLButtonElement>(null); // 첫 화면으로 돌아올 때 목차 버튼에 포커스
  const conversationBack = useRef<HTMLButtonElement>(null); // 대화로 돌아올 때 뒤로 버튼에 포커스
  const seq = useRef(0); // 대화 칸 번호
  const requests = useRef<AbortController>(null); // 열린 패널에서 시작한 요청은 같은 취소 신호를 쓴다
  const input = useRef<HTMLTextAreaElement>(null); // 입력창 (열면 포커스)
  const closeRef = useRef<HTMLButtonElement>(null); // 입력창이 없으면 닫기 버튼으로 포커스를 옮긴다.
  const body = useRef<HTMLDivElement>(null); // 스크롤 영역 (새 답이 오면 아래로)
  const panel = useRef<HTMLElement>(null); // 패널 전체 (포커스가 안에 있는지 확인)
  const fullNew = useRef<HTMLButtonElement>(null); // 10개 찼을 때의 [새 대화] 버튼
  const refocus = useRef(false); // 입력창이 사라질 때 포커스가 패널 안에 있었는지
  const toolsOff = useRef(false); // 도구 경로가 꺼져 있다고(503 CHAT_DISABLED) 한 번 알게 되면 이후 질문은 바로 /chat/guide (패널을 새로 열 때까지)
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
    if (open) (input.current ?? closeRef.current)?.focus({ preventScroll: true }); // 열 때 본문 스크롤을 건드리지 않고 입력창으로 옮긴다.
  }, [open, closeRef]);

  useEffect(() => {
    if ((full || noInput) && refocus.current) (fullNew.current ?? closeRef.current)?.focus(); // 입력창이 사라져 포커스가 길을 잃지 않게 (패널 안에 있었을 때만)
    refocus.current = false;
  }, [full, noInput, closeRef]);

  useEffect(() => {
    if (body.current) {
      body.current.scrollTop = screen === "conversation" ? body.current.scrollHeight : 0;
    }
  }, [screen, turns]); // 대화는 최신 답으로, 첫 화면과 목차는 맨 위로

  // 안내 항목과 사용법 입력은 안내 경로를 쓰고, 조회 입력과 후보 칩은 기존 도구 경로를 쓴다.
  async function send(question: string, source: SendSource, fromInput = false) {
    await lock.run(async () => {
      const signal = requests.current!.signal;
      const key = ++seq.current;
      dispatch({ type: "SEND_START", key, question, fromChip: source === "chip" ? true : undefined });
      setScreen("conversation");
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

  // 발주 초안 제안은 /chat/orders 로 보낸다. 모드는 사용자가 위의 선택 버튼에서 바꾼다.
  async function sendOrder(question: string) {
    await lock.run(async () => {
      const signal = requests.current!.signal;
      const key = ++seq.current;
      dispatch({ type: "SEND_START", key, question });
      setScreen("conversation");
      const o = await proposeOrder(api, question, signal); // 오류는 안에서 문장으로 바뀌어 온다 (던지지 않는다)
      if (signal.aborted) return;
      if (o.kind === "FAIL") {
        dispatch({ type: "SEND_FAIL", key, error: o.text }); // 질문은 목록에서 빼고 입력창 글은 남긴다
        return;
      }
      refocus.current = panel.current?.contains(document.activeElement) ?? false;
      if (o.kind === "CARD") {
        dispatch({ type: "SEND_OK", key, reply: { kind: "DATA_QUESTION", answer: "", sources: [] }, order: { card: o.card, phase: "ready" } });
      } else {
        dispatch({ type: "SEND_OK", key, reply: { kind: "DATA_QUESTION", answer: o.text, sources: [] }, canRetryAsQuestion: o.canRetryAsQuestion });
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
    setMode("order"); // 카드의 다시 제안받기는 발주 모드와 입력창으로 이동한다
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
    if (mode === "order") void sendOrder(text.trim());
    else void send(text.trim(), mode === "guide" ? "toc" : "input", true);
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
    dispatch({ type: "NEW_CHAT" }); // 목록·이전 대화·오류 줄을 비운다. 기능 꺼짐 상태는 남긴다.
    setScreen("home");
    setMode("guide");
    setText("");
    setQuery("");
    requestAnimationFrame(() => {
      if (!controller.signal.aborted) (input.current ?? closeRef.current)?.focus();
    });
  }

  function showToc() {
    setTocReturn(screen === "conversation" ? "conversation" : "home");
    setQuery("");
    setScreen("toc");
    requestAnimationFrame(() => search.current?.focus({ preventScroll: true }));
  }

  function goBack(target: "home" | "conversation") {
    setScreen(target); // 처음으로 돌아가도 새 대화를 누르기 전까지 이전 질문과 입력은 남긴다
    requestAnimationFrame(() => {
      (target === "home" ? homeToc.current ?? input.current : conversationBack.current)?.focus({ preventScroll: true });
    });
  }

  function askItem(item: GuideItem) {
    input.current?.focus({ preventScroll: true });
    void send(item.title, "toc"); // 첫 화면 칩과 목차는 같은 안내 요청을 한 번 보낸다
  }

  const notice = panelNotice({ noInput, error });
  const canAsk = !lock.busy && !noInput && !full;
  const { popular, groups, count } = guideMenu(items, query);
  const searching = query.trim().length > 0;
  const tocStatus = count > 0 ? "" : tocPending
    ? "목차를 불러오는 중…"
    : "목차를 불러올 수 없어요. 입력창에서 직접 질문해 주세요.";

  return (
    <section id="chat-panel" ref={panel} className="chat-panel" role="dialog" aria-label="사용법 안내 챗봇" hidden={!open}>
      <div className="chat-head">
        <strong>사용법 안내</strong>
        <button type="button" disabled={turns.length === 0 && screen === "home" && !text && mode === "guide"} onClick={newChat}>새 대화</button>
        <button type="button" ref={closeRef} className="chat-close" aria-label="사용법 안내 닫기" onClick={onClose}>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
        </button>
      </div>
      {screen !== "home" && (
        <div className="chat-back-bar">
          {screen === "toc"
            ? <button type="button" className="chat-nav" onClick={() => goBack(tocReturn)}>← 뒤로</button>
            : <button type="button" className="chat-nav" ref={conversationBack} onClick={() => goBack("home")}>← 처음으로</button>}
        </div>
      )}
      <div className="chat-body" ref={body}>
        {mode === "guide" && screen === "home" && <Suspense fallback={null}><ChatTourLink onOpen={onClose} /></Suspense>}
        {screen === "home" && (
          <section className="chat-menu" aria-label="자주 묻는 질문">
            <div className="chat-chips">
              {popular.map((item) => (
                <button key={item.id} type="button" className="chat-chip chat-faq" disabled={!canAsk}
                  onClick={() => askItem(item)}>{item.title}</button>
              ))}
            </div>
            {tocStatus ? <p role="status" className="chat-mode-hint">{tocStatus}</p> : (
              <button type="button" ref={homeToc} className="chat-nav" onClick={showToc}>
                전체 목차 보기 (3개 묶음 · {count}개) ▸
              </button>
            )}
          </section>
        )}
        {screen === "toc" && (
          <section className="chat-menu" aria-labelledby="chat-toc-title">
            <h2 id="chat-toc-title">전체 목차</h2>
            <input ref={search} type="search" value={query} aria-label="목차에서 찾기" placeholder="목차에서 찾기"
              onChange={(event) => setQuery(event.target.value)} />
            {groups.length === 0 && <p role="status" className="chat-mode-hint">일치하는 항목이 없어요.</p>}
            {groups.map((group) => (
              <details key={group.title} className="chat-toc" open={searching || undefined}>
                <summary>{group.title}</summary>
                <ul>
                  {group.items.map((item) => (
                    <li key={item.id}>
                      <button type="button" className="chat-toc-item" disabled={!canAsk}
                        onClick={() => askItem(item)}>{item.title}</button>
                    </li>
                  ))}
                </ul>
              </details>
            ))}
          </section>
        )}
        {screen === "conversation" && (
          <div className="chat-log" role="log" aria-live="polite" aria-label="대화">
            {turns.map((t) => (
              <div key={t.key} className="chat-turn">
                <p className="chat-q">{t.question}{t.reply === null && <small> 보내는 중…</small>}</p>
                {t.reply && (
                  <div className="chat-a">
                    {!t.order && t.tool?.kind !== "TOOL" && <p className="chat-text">{t.reply.answer}</p>}{/* 조회 결과는 message 가 카드 제목과 같아 카드만 그린다 */}
                    {t.canRetryAsQuestion && mode === "order" && !noInput && !full && t.key === turns.at(-1)?.key && (
                      <p className="chat-mode-hint chat-mode-warning">발주와 관련 없는 질문이면 입력창 위에서 사용법 또는 데이터 조회 모드로 바꿔 주세요.</p>
                    )}
                    {t.order && <OrderCard entry={t.order} onAct={(a) => void actOrder(t.key, a)} onAgain={startOrder} onNavigate={onNavigate} />}
                    {t.tool && (
                      <ToolBody tool={t.tool}
                        canPick={(chip) => !lock.busy && !noInput && t.key === turns.at(-1)?.key && (!full || Boolean(chip.pick))}
                        onPick={(chip) => void chooseChip(t.key, chip)} onNavigate={onNavigate} />
                    )}
                    {t.reply.kind === "NOT_FOUND" && count > 0 && <button type="button" onClick={showToc}>목차 보기</button>}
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
        )}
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
            <div className="chat-modes" role="group" aria-label="질문 모드">
              {CHAT_MODES.map(({ id, label }) => (
                <button key={id} type="button" aria-pressed={mode === id} disabled={lock.busy}
                  onClick={() => setMode(id)}>{label}</button>
              ))}
            </div>
            <p id="chat-mode-hint" className={mode === "order" ? "chat-mode-hint chat-mode-warning" : "chat-mode-hint"} aria-live="polite">
              {CHAT_MODES.find(({ id }) => id === mode)?.hint}
            </p>
            <form onSubmit={(e) => { e.preventDefault(); submit(); }}>
              <textarea ref={input} rows={2} maxLength={MAX_QUESTION} value={text} readOnly={lock.busy} aria-label="질문"
                aria-describedby="chat-mode-hint"
                placeholder="Enter 전송, Shift+Enter 줄바꿈"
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
