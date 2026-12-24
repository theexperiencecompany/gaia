"use client";

import { surfaceVariants } from "@shared/cards/surface";
import ChatDemo from "../../demo/founders-demo/ChatDemo";
import type { ChatMessage } from "../../demo/founders-demo/types";

// ─── Task Confirmation Card ─────────────────────────────────────────────────

function TaskCreatedCard() {
  return (
    <div className={surfaceVariants()}>
      <div className={surfaceVariants({ tone: "inset", size: "sm" })}>
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium text-ink">
              Call Alex about Q4 budget review
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <span className="rounded-full bg-tag-cyan-soft px-2 py-0.5 text-3xs font-medium text-tag-cyan">
                Tomorrow
              </span>
              <span className="rounded-full bg-tag-red-soft px-2 py-0.5 text-3xs font-medium text-tag-red">
                P1
              </span>
              <span className="rounded-full bg-tag-violet-soft px-2 py-0.5 text-3xs font-medium text-tag-violet">
                @finance
              </span>
            </div>
          </div>
          <span className="shrink-0 rounded-full bg-tag-green-soft px-2 py-0.5 text-3xs font-medium text-tag-green">
            Task created ✓
          </span>
        </div>
      </div>
    </div>
  );
}

// ─── Messages ──────────────────────────────────────────────────────────────

const TODOS_MESSAGES: ChatMessage[] = [
  {
    id: "td1",
    role: "user",
    content: "call Alex tomorrow @finance p1 about Q4 budget review",
  },
  {
    id: "td2",
    role: "thinking",
    content: "",
    delay: 500,
  },
  {
    id: "td3",
    role: "card",
    content: "",
    cardContent: <TaskCreatedCard />,
    delay: 700,
  },
  {
    id: "td4",
    role: "assistant",
    content:
      "Done. I've created a P1 task under @finance to call Alex tomorrow about the Q4 budget review.",
    delay: 600,
  },
];

// ─── Component ─────────────────────────────────────────────────────────────

export default function TodosDemo() {
  return (
    <div className="w-full">
      <ChatDemo messages={TODOS_MESSAGES} minHeight={220} />
    </div>
  );
}
