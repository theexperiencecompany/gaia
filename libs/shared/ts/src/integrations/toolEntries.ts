import type { IntegrationToolApproval } from "../api/generated";
import { formatToolName } from "../utils/formatToolName";
import { toTitleCase } from "../utils/formatters";

export const escapeRegExp = (value: string): string =>
  value.replace(/[.*+?^${}()|[\]\\]/g, String.raw`\$&`);

export interface IntegrationToolEntry {
  name: string;
  /** The row's label: the tool's, plus the argument value a per-value rule covers. */
  label: string;
  /** The tool's own label, which `@` mentions offer once per tool. */
  mentionLabel: string;
  destructive: boolean;
  /** The server's HIL key for this tool's approval override; sent back unchanged. */
  approvalKey: string;
}

/**
 * A rule the server keeps per argument value (its `rule_value`, e.g. `send`)
 * names that value after the tool's label, so each row says what it allows.
 */
const ruleLabel = (label: string, ruleValue: string | null | undefined) =>
  ruleValue ? `${label}: ${toTitleCase(ruleValue)}` : label;

/** An integration's tools with readable labels, without the integration's own name in front. */
export function integrationToolEntries(
  tools: readonly IntegrationToolApproval[],
  categoryPrefix?: string,
): IntegrationToolEntry[] {
  const prefixRegex = categoryPrefix
    ? new RegExp(String.raw`^${escapeRegExp(categoryPrefix)}\s*`, "i")
    : null;
  return tools.map((tool) => {
    const formatted = formatToolName(tool.name);
    const stripped = prefixRegex
      ? formatted.replace(prefixRegex, "").trim()
      : formatted;
    // "Gmailsearch" without its prefix is "search", which needs its capital back.
    const label = toTitleCase(stripped || formatted);
    return {
      name: tool.name,
      label: ruleLabel(label, tool.rule_value),
      mentionLabel: label,
      destructive: tool.destructive ?? false,
      approvalKey: tool.approval_key,
    };
  });
}

/** Said in place of the tools when the server could not discover them. */
export const TOOLS_SETUP_FAILED =
  "Couldn't load this integration's tools. Try reconnecting it.";
