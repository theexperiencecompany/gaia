"use client";

import type { ToolTimeline } from "@shared/api/generated";
import { ToolThread } from "@shared/cards/thread/ToolThread";
import { useReducedMotion } from "motion/react";
import {
  type ReactNode,
  type RefObject,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

/** A lively spring as CSS has it: a hint of overshoot on landing. */
const SETTLE = "cubic-bezier(0.3, 1.35, 0.5, 1)";
const GATHER_MS = 420;
/** Each icon leaves a moment after the one before it. */
const STAGGER_MS = 35;

const pictureIn = (icon: Element) =>
  icon.querySelector("img")?.src ?? icon.querySelector("svg")?.innerHTML;

/** As the list closes, every app's icon flies from its row onto the pile. */
function useGathering(
  ref: RefObject<HTMLElement | null>,
  isExpanded: boolean,
): void {
  const isCalm = useReducedMotion() ?? false;
  const wasExpanded = useRef(isExpanded);
  /** How many rows had been seen before this render. */
  const seen = useRef(0);
  useLayoutEffect(() => {
    const isClosing = wasExpanded.current && !isExpanded;
    wasExpanded.current = isExpanded;
    const root = ref.current;
    const rows = [...(root?.querySelectorAll(".step-icon") ?? [])];
    const lastSeen = Math.max(0, seen.current - 1);
    seen.current = rows.length;
    if (!isClosing || isCalm || !root) return;
    const pile = [...root.querySelectorAll<HTMLElement>(".pile-icon")];
    for (const [index, icon] of pile.entries()) {
      const at = rows.findIndex((one) => pictureIn(one) === pictureIn(icon));
      // The last call ends as the list closes: it leaves with the one before it, never from under the answer.
      const row = rows[Math.min(at, lastSeen)];
      if (!row) continue;
      const from = row.getBoundingClientRect();
      const to = icon.getBoundingClientRect();
      const x = from.left + from.width / 2 - to.left - to.width / 2;
      const y = from.top + from.height / 2 - to.top - to.height / 2;
      icon.animate(
        { translate: [`${x}px ${y}px`, "0 0"] },
        {
          duration: GATHER_MS,
          delay: index * STAGGER_MS,
          easing: SETTLE,
          fill: "backwards",
        },
      );
    }
  });
}

interface LiveToolsProps {
  timeline: ToolTimeline;
  isStreaming: boolean;
  /** GAIA is still at it: the list stands open, and what it finishes is thrown onto it. */
  isWorking: boolean;
  /** What GAIA does now, where nothing beside the list says it: the list says so itself, and stays closed until it is pressed. */
  now?: ReactNode;
}

/** "Used N tools": open while GAIA works, closed onto its pile of icons when the answer comes, unless the reader has pressed it. */
export function LiveTools({
  timeline,
  isStreaming,
  isWorking,
  now,
}: Readonly<LiveToolsProps>) {
  const ref = useRef<HTMLDivElement>(null);
  const [pressed, setPressed] = useState<boolean | null>(null);
  const isExpanded = pressed ?? (isWorking && now === undefined);
  useGathering(ref, isExpanded);
  return (
    <div ref={ref} data-working={isWorking || undefined} className="live-tools">
      <ToolThread
        timeline={timeline}
        isStreaming={isStreaming}
        progress="finished"
        expansion={{ isExpanded, onChange: setPressed }}
        label={now}
      />
    </div>
  );
}
