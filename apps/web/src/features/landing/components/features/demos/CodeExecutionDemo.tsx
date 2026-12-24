"use client";

import { Tick01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import ChatDemo from "../../demo/founders-demo/ChatDemo";
import type { ChatMessage } from "../../demo/founders-demo/types";
import type { ToolStep } from "../../demo/types";

// ─── Tool Steps ────────────────────────────────────────────────────────────────

const CODE_EXECUTION_TOOLS: ToolStep[] = [
  {
    category: "e2b",
    name: "execute_code",
    message: `import pandas as pd
df = pd.read_csv("sales.csv")
top = df.groupby("region").sum().sort_values(ascending=False)
print(top.head(3))`,
  },
];

// ─── Code Output Card ─────────────────────────────────────────────────────────

const OUTPUT_ROWS = [
  { region: "North America", value: "$2.4M", up: true },
  { region: "Europe", value: "$1.8M", up: true },
  { region: "APAC", value: "$1.1M", up: false },
];

function CodeOutputCard() {
  return (
    <div className={surfaceVariants()}>
      {/* Header */}
      <div className="mb-3 flex items-center gap-2">
        <div className="flex h-5 w-5 items-center justify-center rounded bg-tag-green-soft">
          <span className="text-3xs font-medium text-tag-green">e2b</span>
        </div>
        <span className="text-2xs font-medium text-ink-muted">
          execute_code
        </span>
        <span className="ml-auto flex items-center gap-1 text-3xs text-tag-green">
          <Tick01Icon height={12} />
          done in 1.2s
        </span>
      </div>

      {/* Code panel */}
      <div
        className={surfaceVariants({
          tone: "inset",
          size: "sm",
          className: "mb-2 font-mono text-2xs leading-relaxed",
        })}
      >
        <div>
          <span className="text-tag-blue">import</span>{" "}
          <span className="text-ink-body">pandas</span>{" "}
          <span className="text-tag-blue">as</span>{" "}
          <span className="text-ink-body">pd</span>
        </div>
        <div className="mt-1">
          <span className="text-ink-body">df</span>{" "}
          <span className="text-ink-faint">=</span>{" "}
          <span className="text-ink-body">pd</span>
          <span className="text-ink-faint">.</span>
          <span className="text-tag-yellow">read_csv</span>
          <span className="text-ink-faint">(</span>
          <span className="text-tag-green">"sales.csv"</span>
          <span className="text-ink-faint">)</span>
        </div>
        <div>
          <span className="text-ink-body">top</span>{" "}
          <span className="text-ink-faint">=</span>{" "}
          <span className="text-ink-body">df</span>
          <span className="text-ink-faint">.</span>
          <span className="text-tag-yellow">groupby</span>
          <span className="text-ink-faint">(</span>
          <span className="text-tag-green">"region"</span>
          <span className="text-ink-faint">).</span>
          <span className="text-tag-yellow">sum</span>
          <span className="text-ink-faint">().</span>
          <span className="text-tag-yellow">sort_values</span>
          <span className="text-ink-faint">(</span>
          <span className="text-tag-yellow">ascending</span>
          <span className="text-ink-faint">=</span>
          <span className="text-tag-blue">False</span>
          <span className="text-ink-faint">)</span>
        </div>
        <div>
          <span className="text-tag-yellow">print</span>
          <span className="text-ink-faint">(</span>
          <span className="text-ink-body">top</span>
          <span className="text-ink-faint">.</span>
          <span className="text-tag-yellow">head</span>
          <span className="text-ink-faint">(</span>
          <span className="text-tag-violet">3</span>
          <span className="text-ink-faint">))</span>
        </div>
      </div>

      {/* Output panel */}
      <div
        className={surfaceVariants({
          tone: "inset",
          size: "sm",
          className: "space-y-1 font-mono text-2xs",
        })}
      >
        <div className="mb-1 flex items-center justify-between text-3xs text-ink-faint">
          <span>region</span>
          <span>revenue</span>
        </div>
        {OUTPUT_ROWS.map((row) => (
          <div key={row.region} className="flex items-center justify-between">
            <span className="text-ink-body">{row.region}</span>
            <span className={row.up ? "text-tag-green" : "text-ink-muted"}>
              {row.value}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

// ─── Messages ─────────────────────────────────────────────────────────────────

const CODE_EXECUTION_MESSAGES: ChatMessage[] = [
  {
    id: "ce1",
    role: "user",
    content: "Summarize regional sales from sales.csv",
  },
  {
    id: "ce2",
    role: "thinking",
    content: "",
    delay: 600,
  },
  {
    id: "ce3",
    role: "tools",
    content: "",
    tools: CODE_EXECUTION_TOOLS,
    delay: 900,
  },
  {
    id: "ce4",
    role: "card",
    content: "",
    cardContent: <CodeOutputCard />,
    delay: 500,
  },
  {
    id: "ce5",
    role: "assistant",
    content:
      "North America leads at $2.4M, followed by Europe at $1.8M. APAC is third at $1.1M, solid growth but still a gap to close.",
    delay: 700,
  },
];

// ─── Component ─────────────────────────────────────────────────────────────────

export default function CodeExecutionDemo() {
  return (
    <div className="w-full">
      <ChatDemo messages={CODE_EXECUTION_MESSAGES} minHeight={260} />
    </div>
  );
}
