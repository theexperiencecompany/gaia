import {
  CARD_RENDERERS,
  type ToolCardMeta,
  type ToolRenderers,
} from "@shared/cards/renderers";
import type { RenderedToolName, ToolDataMap } from "@shared/chat";
import type React from "react";

const TOOL_RENDERERS: Partial<ToolRenderers> = CARD_RENDERERS;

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
 *  silent drop (`renderTool` returns null), which the render audit records. */
export function hasToolRenderer(name: string): boolean {
  return name in CARD_RENDERERS;
}

export function renderTool<K extends RenderedToolName>(
  name: K,
  data: ToolDataMap[K],
  // Sibling identity is owned by the keyed <React.Fragment> wrapper at the call site.
  card: ToolCardMeta = {},
): React.ReactNode {
  const renderer = TOOL_RENDERERS[name];
  return renderer ? renderer(data, card) : null;
}
