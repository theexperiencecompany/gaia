import type { ToolInfo } from "../api/generated";
import { formatToolName } from "../utils/formatToolName";

/** One app's tools, as a picker lists them. */
export interface ToolSection {
  category: string;
  name: string;
  iconUrl: string | null;
  /** The app has to be connected before its tools work. */
  isLocked: boolean;
  tools: ToolInfo[];
}

/** Whether a tool answers a search by its own name or its app's. */
export function matchesToolSearch(tool: ToolInfo, search: string): boolean {
  const query = search.trim().toLowerCase();
  return [formatToolName(tool.name), tool.category, tool.display_name].some(
    (text) => text.toLowerCase().includes(query),
  );
}

/** The tools a search finds, by app: the ones ready to use first, then the apps to connect. */
export function toolSections(
  tools: readonly ToolInfo[],
  search: string,
): ToolSection[] {
  const sections = new Map<string, ToolSection>();
  for (const tool of tools) {
    if (!matchesToolSearch(tool, search)) continue;
    const section = sections.get(tool.category);
    if (section) section.tools.push(tool);
    else
      sections.set(tool.category, {
        category: tool.category,
        name: tool.display_name,
        iconUrl: tool.icon_url,
        isLocked: tool.locked,
        tools: [tool],
      });
  }
  return [...sections.values()].sort(
    (a, b) =>
      Number(a.isLocked) - Number(b.isLocked) || a.name.localeCompare(b.name),
  );
}
