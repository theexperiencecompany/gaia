import { renderToolCard } from "@shared/cards/renderers";
import type { RenderedToolName, ToolDataMap, ToolFixture } from "@shared/chat";
import { isGroupedToolCard } from "@shared/chat";
import type { JSX } from "react";
import { hasToolRenderer } from "@/features/chat/components/bubbles/bot/TextBubble/ToolRenderers";
import { GalleryToolCalls } from "./GalleryToolCalls";

/** A fixture's card as the chat draws it, or a notice naming the tool when the web has no card for it. */
export default function GalleryToolCard({
  fixture: { toolName, data },
}: Readonly<{
  fixture: ToolFixture;
}>): JSX.Element {
  if (toolName === "tool_calls_data")
    return <GalleryToolCalls calls={Array.isArray(data) ? data : [data]} />;
  if (!hasToolRenderer(toolName))
    return (
      <div className="rounded-2xl bg-zinc-900 p-3 text-sm text-zinc-500">
        No web renderer for{" "}
        <span className="font-mono text-zinc-400">{toolName}</span>
      </div>
    );
  // A fixture is one call's payload; the timeline hands a grouped card a list of them.
  const card = isGroupedToolCard(toolName) ? [data] : data;
  return (
    <>
      {renderToolCard(
        toolName as RenderedToolName,
        card as ToolDataMap[RenderedToolName],
      )}
    </>
  );
}
