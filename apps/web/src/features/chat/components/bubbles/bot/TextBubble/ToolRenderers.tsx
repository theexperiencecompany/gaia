import { CARD_RENDERERS } from "@shared/cards/renderers";
import type { RenderedToolName, ToolDataMap } from "@shared/chat";

// Utility type: union of all possible tool_name/data pairs
export type ToolDataUnion = {
  [K in RenderedToolName]: { tool_name: K; data: ToolDataMap[K] };
}[RenderedToolName];

export function getTypedData<K extends RenderedToolName>(
  entry: ToolDataUnion,
  toolName: K,
): ToolDataMap[K] | undefined {
  return entry.tool_name === toolName
    ? (entry.data as ToolDataMap[K])
    : undefined;
}

/** Whether a card's tool has a renderer registered at all. A missing one is a
 *  silent drop (renderToolCard returns null), which the render audit records. */
export function hasToolRenderer(name: string): boolean {
  return name in CARD_RENDERERS;
}
