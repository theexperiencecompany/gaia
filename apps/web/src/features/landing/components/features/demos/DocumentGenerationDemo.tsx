"use client";

import { DocumentAttachmentIcon, Download02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { IconTile } from "@/components/shared/IconTile";
import ChatDemo from "../../demo/founders-demo/ChatDemo";
import type { ChatMessage } from "../../demo/founders-demo/types";
import type { ToolStep } from "../../demo/types";

// ─── Tool Steps ────────────────────────────────────────────────────────────────

const DOCUMENT_TOOLS: ToolStep[] = [
  {
    category: "notion",
    name: "notion_read_page",
    message: "Reading Q1 roadmap page",
  },
  {
    category: "googlesheets",
    name: "sheets_read",
    message: "Pulling milestone data",
  },
];

// ─── Document Card ─────────────────────────────────────────────────────────────

function DocumentCard() {
  return (
    <div className={surfaceVariants()}>
      <div className={surfaceVariants({ tone: "inset", size: "sm" })}>
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <IconTile>
              <DocumentAttachmentIcon className="h-5 w-5 text-ink-body" />
            </IconTile>
            <div className="min-w-0">
              <p className="text-sm font-medium text-ink">
                Q1 Product Roadmap Summary
              </p>
              <div className="mt-1 flex items-center gap-2">
                <span className="rounded-full bg-tag-cyan-soft px-2 py-0.5 text-3xs font-medium text-tag-cyan">
                  PDF
                </span>
                <span className="text-xs text-ink-faint">142 KB</span>
                <span className="text-xs text-ink-faint">·</span>
                <span className="text-xs text-ink-faint">4 pages</span>
              </div>
            </div>
          </div>
          <button
            type="button"
            className={surfaceVariants({
              tone: "raised",
              size: "sm",
              pad: "none",
              className:
                "flex shrink-0 items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-ink-body transition-all duration-200 hover:bg-tint active:scale-95",
            })}
          >
            <Download02Icon className="h-3.5 w-3.5" />
            Download
          </button>
        </div>
      </div>
    </div>
  );
}

// ─── Messages ──────────────────────────────────────────────────────────────────

const DOCUMENT_MESSAGES: ChatMessage[] = [
  {
    id: "dg1",
    role: "user",
    content: "Generate a PDF summary of our Q1 product roadmap",
  },
  {
    id: "dg2",
    role: "thinking",
    content: "",
    delay: 600,
  },
  {
    id: "dg3",
    role: "tools",
    content: "",
    tools: DOCUMENT_TOOLS,
    delay: 1000,
  },
  {
    id: "dg4",
    role: "card",
    content: "",
    cardContent: <DocumentCard />,
    delay: 500,
  },
  {
    id: "dg5",
    role: "assistant",
    content:
      "Done. I compiled the Q1 roadmap into a 4-page PDF covering all milestones, priorities, and owners. Ready to download or share.",
    delay: 700,
  },
];

// ─── Component ─────────────────────────────────────────────────────────────────

export default function DocumentGenerationDemo() {
  return (
    <div className="w-full">
      <ChatDemo messages={DOCUMENT_MESSAGES} minHeight={260} />
    </div>
  );
}
