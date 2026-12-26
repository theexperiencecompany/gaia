// ─── Demo component types ─────────────────────────────────────────────────────

export type FinalCardType =
  | "email"
  | "workflow"
  | "tools"
  | "tasks"
  | "briefing";

export interface ToolStep {
  category: string;
  name: string;
  message: string;
}
