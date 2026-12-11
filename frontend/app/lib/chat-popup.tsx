"use client"; // 챗봇 열기·닫기와 포커스를 브라우저에서 처리한다.

import { useCallback, useEffect, useRef, useState } from "react";

import { shouldCloseOnKey, type GuideItem } from "./chat";
import { ChatPanel } from "./chat-panel";

export function ChatPopup({ items, tocPending, menuOpen }: { items: GuideItem[]; tocPending: boolean; menuOpen: boolean }) {
  const [open, setOpen] = useState(false);
  const launcher = useRef<HTMLButtonElement>(null);

  const close = useCallback(() => {
    setOpen(false);
    launcher.current?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    if (!open || menuOpen) return; // 메뉴 드로어에 Esc 우선권을 준다.
    function onKey(event: KeyboardEvent) {
      if (!shouldCloseOnKey(event) || document.querySelector("dialog[open], :popover-open")) return;
      close();
    }
    // window의 버블 단계는 React·document의 드롭다운 핸들러 다음에 실행된다.
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, menuOpen, close]);

  return (
    <div className="chat-popup no-print" inert={menuOpen}>
      <button type="button" ref={launcher} className="chat-fab" data-tour="chat-fab" aria-label="사용법 챗봇 열기"
        aria-haspopup="dialog" aria-expanded={open} aria-controls="chat-panel"
        onClick={() => { if (open) close(); else setOpen(true); }}>
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
          strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 3v-3a2 2 0 0 1-1-2V6a2 2 0 0 1 2-2Z" />
          <path d="M8 9h8m-8 4h5" />
        </svg>
        <span className="chat-fab-tooltip" aria-hidden="true">사용법 질문</span>
      </button>
      {/* 닫을 때도 패널을 마운트해 대화·입력·발주 모드를 그대로 둔다. */}
      <ChatPanel items={items} open={open} onClose={close} tocPending={tocPending}
        onNavigate={() => { if (window.matchMedia("(max-width: 729px)").matches) setOpen(false); }} />
    </div>
  );
}
