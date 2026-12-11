"use client"; // 주소 읽기·저장소·포커스를 브라우저에서 처리한다.

import { usePathname } from "next/navigation"; // 지금 화면 주소
import { KeyboardEvent, useEffect, useId, useRef, useState } from "react";

import styles from "./screen-tour.module.css";
import { CHAT_FAB_TARGET, CLOSED, TOUR_OPEN_EVENT, highlightsChatFab, keyToAction, markSeen, shouldAutoOpen, tourForPath, tourReducer, type TourAction, type TourState } from "./screen-tour";

// 저장소를 못 쓰면(비공개 창 등) null: 자동으로 열지 않고 기록도 건너뛴다
function storage(): Storage | null {
  try { return window.localStorage; } catch { return null; }
}

// 화면 안내 버튼(앱바)이 두 군데(데스크톱 상단 바·모바일 앱바)에 있어서 지금 보이는 쪽으로 포커스를 돌려준다
function focusHelpButton() {
  const buttons = Array.from(document.querySelectorAll<HTMLElement>("[data-tour-button]"));
  (buttons.find((b) => b.offsetParent !== null) ?? buttons[0])?.focus();
}

// 앱바의 "화면 안내" 글자 버튼. 안내가 없는 화면에서는 아무것도 그리지 않는다
export function TourButton() {
  const tour = tourForPath(usePathname());
  if (!tour) return null;
  return (
    <button type="button" className={styles.help} data-tour-button onClick={() => window.dispatchEvent(new Event(TOUR_OPEN_EVENT))}>
      <span className={styles.mark} aria-hidden="true">?</span>화면 안내
    </button>
  );
}

// 챗봇 "사용법" 맨 위: 지금 화면 이름과 안내 열기. onOpen 은 챗봇을 닫는 함수
export function ChatTourLink({ onOpen }: { onOpen: () => void }) {
  const tour = tourForPath(usePathname());
  if (!tour) return null;
  return (
    <p className={styles.chatLink}>
      지금 화면: <strong>{tour.name}</strong>{" "}
      <button type="button" onClick={() => { onOpen(); window.dispatchEvent(new Event(TOUR_OPEN_EVENT)); }}>이 화면 안내 보기</button>
    </p>
  );
}

// 안내 카드. 화면을 어둡게 덮지 않는 비모달 대화상자이고, 단계마다 data-tour 대상에 테두리를 그린다
export function ScreenTour() {
  const tour = tourForPath(usePathname());
  const key = tour?.key;
  const total = tour?.steps.length ?? 0;
  const [state, setState] = useState<TourState>(CLOSED);
  const [atTop, setAtTop] = useState(false); // 대상이 화면 아래쪽이면 카드를 위로 올려 가리지 않게
  const [shownKey, setShownKey] = useState(key); // 화면이 바뀌었는지 알아채는 용도
  const nextButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const bodyId = useId();

  // 화면(주소)이 바뀌면 이전 화면의 안내는 닫는다 (렌더 중 상태 조정)
  if (key !== shownKey) {
    setShownKey(key);
    setState(CLOSED);
  }

  function act(action: TourAction) {
    const after = tourReducer(state, action, total);
    if (after === state) return; // 마지막 단계의 → 키처럼 아무 일도 없는 경우
    setState(after);
    if (state.open && !after.open && key) { // 끝·건너뛰기·Esc: 봤다고 기록하고 버튼으로 포커스를 돌린다
      markSeen(storage(), key);
      focusHelpButton();
    }
  }

  // 화면 안내 버튼·챗봇이 보내는 "다시 열기" 요청 (처음 방문 자동 열기도 같은 길로 보낸다)
  useEffect(() => {
    if (!key) return;
    const onOpen = () => setState({ open: true, step: 0 });
    window.addEventListener(TOUR_OPEN_EVENT, onOpen);
    if (shouldAutoOpen(storage(), key)) window.dispatchEvent(new Event(TOUR_OPEN_EVENT));
    return () => window.removeEventListener(TOUR_OPEN_EVENT, onOpen);
  }, [key]);

  // 열리면 "다음" 버튼으로 포커스
  useEffect(() => {
    if (state.open) nextButton.current?.focus({ preventScroll: true });
  }, [state.open]);

  // 지금 단계의 대상에 테두리. 화면 데이터가 늦게 그려져도 따라가도록 DOM 변화를 지켜본다
  const target = state.open ? tour?.steps[state.step]?.target : undefined;
  useEffect(() => {
    if (!target) return;
    let marked: Element | null = null;
    let scrolled = false;
    const mark = () => {
      const el = document.querySelector(`[data-tour="${target}"]`);
      if (el === marked) return;
      marked?.classList.remove(styles.active, styles.spot);
      marked?.removeAttribute("data-tour-active");
      marked = el;
      el?.classList.add(styles.active, styles.spot);
      el?.setAttribute("data-tour-active", "true");
      if (el && !scrolled) { scrolled = true; el.scrollIntoView({ block: "start" }); }
      // 페이지 끝이라 더 못 올리면 대상이 아래쪽에 남는다: 그때는 카드를 위로 보낸다
      if (el) { const r = el.getBoundingClientRect(); setAtTop((r.top + r.bottom) / 2 > window.innerHeight / 2); } // 대상의 가운데가 화면 아래쪽이면
    };
    mark();
    let frame = 0;
    const observer = new MutationObserver(() => { cancelAnimationFrame(frame); frame = requestAnimationFrame(mark); });
    observer.observe(document.body, { childList: true, subtree: true });
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      marked?.classList.remove(styles.active, styles.spot);
      marked?.removeAttribute("data-tour-active");
    };
  }, [target]);

  // 마지막 단계에서는 챗봇 버튼에도 같은 테두리 (없으면 아무 일 없음, 스크롤은 하지 않는다)
  const fab = highlightsChatFab(state, total);
  useEffect(() => {
    if (!fab) return;
    const el = document.querySelector(`[data-tour="${CHAT_FAB_TARGET}"]`);
    el?.classList.add(styles.active);
    el?.setAttribute("data-tour-active", "true");
    return () => { el?.classList.remove(styles.active); el?.removeAttribute("data-tour-active"); };
  }, [fab]);

  if (!tour || !state.open) return null;
  const step = tour.steps[state.step];
  const last = state.step === total - 1;

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    const action = keyToAction(event.nativeEvent);
    if (!action) return;
    event.preventDefault(); // Esc 가 챗봇·드로어까지 닫지 않게, 화살표가 화면을 밀지 않게
    event.stopPropagation();
    act(action);
  }

  return (
    <section className={`${styles.card} ${atTop ? styles.top : ""} no-print`} role="dialog" aria-labelledby={titleId} aria-describedby={bodyId} onKeyDown={onKeyDown}>
      <p className={styles.count}>{state.step + 1} / {total}</p>
      <h2 id={titleId} className={styles.title}>{step.title}</h2>
      <div id={bodyId}>
        <p className={styles.body}>{step.body}</p>
        {step.terms && (
          <dl className={styles.terms}>
            {step.terms.map((term) => <div key={term.name}><dt>{term.name}</dt><dd>{term.text}</dd></div>)}
          </dl>
        )}
        {last && <p className={styles.chatHint}>입고 정정처럼 특정 작업 방법은 오른쪽 아래 챗봇의 사용법에서 찾을 수 있어요.</p>}
      </div>
      <div className={styles.actions}>
        <button type="button" className={styles.skip} onClick={() => act("finish")}>건너뛰기</button>
        <button type="button" onClick={() => act("prev")} disabled={state.step === 0}>이전</button>
        <button type="button" ref={nextButton} onClick={() => act("next")}>{last ? "다 봤어요" : "다음"}</button>
      </div>
      <p className={styles.foot}>← → 키로 넘기고 Esc로 닫아요. 오른쪽 위 화면 안내 버튼으로 언제든 다시 볼 수 있어요.</p>
    </section>
  );
}
