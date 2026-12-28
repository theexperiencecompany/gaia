import type {
  HttpRequestDescription,
  ToolCallsDataEntryData,
} from "../../api/generated";
import { formatToolName } from "../../utils/formatToolName";

const BASH_TOOL_NAME = "bash";
const COMMAND_INPUT = "command";

function inputPath(call: ToolCallsDataEntryData): unknown {
  const { inputs } = call;
  return inputs && typeof inputs === "object"
    ? (inputs as { path?: unknown }).path
    : undefined;
}

// A markdown read returns line-numbered text (`    12\t# Heading`), whose
// prefix stops it parsing as markdown — stripped here for display so
// SKILL.md etc. render properly; the agent still gets the numbered version.
const MARKDOWN_READ_PATH = /\.(md|markdown|mdx)$/i;
export function displayToolOutput(call: ToolCallsDataEntryData): unknown {
  const { output } = call;
  if (call.tool_name === "read" && typeof output === "string") {
    const rawPath = inputPath(call);
    // Only a string path can be a markdown filename; `String({})` would yield "[object Object]".
    if (typeof rawPath === "string" && MARKDOWN_READ_PATH.test(rawPath)) {
      return output.replace(/^ *\d+\t/gm, "");
    }
  }
  return output;
}

// A read/write/edit of any `skill.md` renders as a first-class "… a Skill" step
// with the Settings→Skills plugin icon, instead of the generic tool row.
const SKILL_FILE_PATH = /(^|\/)skill\.md$/i;
const SKILL_TOOL_LABELS: Record<string, string> = {
  read: "Reading a Skill",
  write: "Writing a Skill",
  edit: "Editing a Skill",
};
function skillToolLabel(call: ToolCallsDataEntryData): string | null {
  const label = SKILL_TOOL_LABELS[call.tool_name];
  if (!label) return null;
  const rawPath = inputPath(call);
  return typeof rawPath === "string" && SKILL_FILE_PATH.test(rawPath)
    ? label
    : null;
}

// Strips separators so two labels can be compared for redundancy ("Gmail" vs "Gmail search").
function normalizeLabel(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]/g, "");
}

function categoryLabel(category: string | undefined): string {
  if (!category || category === "unknown") return "";
  return category
    .replaceAll("_", " ")
    .split(" ")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
    .join(" ");
}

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

function deriveToolFailure(call: ToolCallsDataEntryData): ToolFailure | null {
  if (!call.failed) return null;
  return {
    exitCode: call.exit_code ?? null,
    summary: call.failure_summary ?? "",
  };
}

function deriveBashDisplay(
  call: ToolCallsDataEntryData,
  failure: ToolFailure | null,
): BashCallDisplay | null {
  const command = call.inputs?.[COMMAND_INPUT];
  if (call.tool_name !== BASH_TOOL_NAME || typeof command !== "string") {
    return null;
  }
  return {
    command,
    program: call.program ?? null,
    iconProgram: call.icon_program ?? null,
    http: call.http ?? null,
    failure,
  };
}

export function deriveToolCallDisplay(
  call: ToolCallsDataEntryData,
): ToolCallDisplay {
  // The skill label wins over any backend-provided custom message.
  const skillLabel = skillToolLabel(call);
  const failure = deriveToolFailure(call);
  const bash = deriveBashDisplay(call, failure);
  // A finished call has its output; the server words it in the past tense when it has such a label.
  const finishedLabel = call.output == null ? null : call.finished_message;
  const primaryLabel =
    skillLabel ||
    finishedLabel ||
    call.message ||
    formatToolName(call.tool_name);
  const integrationLabel =
    call.integration_name || categoryLabel(call.tool_category);
  // `show_category === false` means the backend sent a curated, user-facing label;
  // the raw tool name under it would only show the user GAIA's internal machinery.
  const secondaryLabel =
    call.show_category === false || bash ? "" : integrationLabel;
  // Hide the secondary when it adds nothing, e.g. "Gmail" under "Gmail search".
  const normPrimary = normalizeLabel(primaryLabel);
  const normSecondary = normalizeLabel(secondaryLabel);
  const hasCategoryText =
    secondaryLabel.length > 0 &&
    normSecondary.length > 0 &&
    !normPrimary.includes(normSecondary) &&
    !normSecondary.includes(normPrimary);
  const hasInputs =
    !!call.inputs &&
    typeof call.inputs === "object" &&
    Object.keys(call.inputs).length > 0;
  const hasOutput = !!call.output && call.output.trim().length > 0;
  const hasDuration = call.duration_ms != null;
  return {
    bash,
    failure,
    skillLabel,
    primaryLabel,
    secondaryLabel,
    hasCategoryText,
    hasInputs,
    hasOutput,
    hasDetails: hasInputs || hasOutput || hasDuration,
  };
}
