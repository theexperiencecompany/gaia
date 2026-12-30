import type { HttpRequestDescription } from "../../api/generated";

/** How a tool call ended badly: optional exit code (for bash) and the server's one-line summary. */
export interface ToolFailure {
  exitCode: number | null;
  summary: string;
}

/** Backwards-compatible alias for bash tool failure display. */
export type BashFailure = ToolFailure;

/** A bash call as its row shows it; the server describes the command, the web only draws it. */
export interface BashCallDisplay {
  command: string;
  program: string | null;
  iconProgram: string | null;
  http: HttpRequestDescription | null;
  failure: ToolFailure | null;
}

export interface ToolCallDisplay {
  bash: BashCallDisplay | null;
  failure: ToolFailure | null;
  skillLabel: string | null;
  primaryLabel: string;
  secondaryLabel: string;
  hasCategoryText: boolean;
  hasInputs: boolean;
  hasOutput: boolean;
  hasDetails: boolean;
}
