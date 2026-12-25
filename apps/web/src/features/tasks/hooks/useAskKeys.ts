"use client";

import { useEffect, useEffectEvent } from "react";

const isTyping = (target: EventTarget | null) =>
  target instanceof HTMLElement &&
  target.closest("input, textarea, [contenteditable='true']") !== null;

/** Command or Control with Enter says yes; the arrow keys go through the asks while nothing is being typed. */
export function useAskKeys({
  onYes,
  onBack,
  onNext,
}: {
  onYes?: () => void;
  onBack?: () => void;
  onNext?: () => void;
}) {
  const onKey = useEffectEvent((event: KeyboardEvent) => {
    if (event.repeat || event.defaultPrevented) return;
    const isYes = event.key === "Enter" && (event.metaKey || event.ctrlKey);
    const steps: Record<string, (() => void) | undefined> = {
      ArrowLeft: onBack,
      ArrowRight: onNext,
    };
    const act = isYes ? onYes : steps[event.key];
    if (!act || (!isYes && isTyping(event.target))) return;
    event.preventDefault();
    act();
  });
  useEffect(() => {
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
