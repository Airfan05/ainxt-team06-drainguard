"use client";

import { useEffect, useRef, useState } from "react";
import Mascot from "./mascot";

export default function Welcome({
  onDone
}: {
  onDone: () => void;
}) {
  const [closing, setClosing] = useState(false);
  const overlay = useRef<HTMLDivElement>(null);
  const done = useRef(false);
  const onDoneRef = useRef(onDone);
  const timer = useRef<number | null>(null);

  // Keep the latest callback without re-running the effect: a parent re-render
  // (the 5 s poll) used to tear the effect down, cancel the fade timer and leave
  // the cover stuck on screen, which is what happened on a phone.
  onDoneRef.current = onDone;

  const dismiss = () => {
    if (done.current) return;

    done.current = true;

    try {
      sessionStorage.setItem("drainguard.welcome", "seen");
    } catch {}

    setClosing(true);

    if (timer.current !== null) window.clearTimeout(timer.current);

    timer.current = window.setTimeout(() => {
      delete document.documentElement.dataset.welcome;
      onDoneRef.current();
    }, 320);
  };

  useEffect(() => {
    const root = document.documentElement;

    root.dataset.welcome = "open";
    overlay.current?.focus();

    const handler = () => dismiss();
    const events = [
      "pointerdown",
      "pointerup",
      "touchstart",
      "touchend",
      "click",
      "keydown"
    ] as const;

    events.forEach(event =>
      window.addEventListener(event, handler, { passive: true })
    );

    return () => {
      events.forEach(event =>
        window.removeEventListener(event, handler)
      );

      if (timer.current !== null) {
        window.clearTimeout(timer.current);
        timer.current = null;
      }

      delete root.dataset.welcome;
    };
    // Mount once. Dismissal must not depend on a parent callback identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div
      ref={overlay}
      className={"welcome" + (closing ? " is-closing" : "")}
      role="dialog"
      aria-modal="true"
      aria-label="Welcome to DrainGuard"
      tabIndex={-1}
      onPointerDown={dismiss}
      onTouchStart={dismiss}
      onClick={dismiss}
    >
      <div className="welcome-inner">
        <Mascot size={220} mood="sleeping" />

        <p className="welcome-wordmark">DrainGuard</p>

        <p className="welcome-line">
          Predictive drainage intelligence · software simulation
        </p>
      </div>

      <p className="welcome-hint">
        <span className="welcome-dot" aria-hidden="true" />
        Tap or press any key to begin
      </p>

      {/* A real button: some WebViews swallow taps on plain elements. */}
      <button
        type="button"
        className="welcome-skip"
        onClick={dismiss}
        onPointerDown={dismiss}
        onTouchStart={dismiss}
      >
        Enter dashboard
      </button>
    </div>
  );
}
