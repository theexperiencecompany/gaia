import {
  CARD_RENDERERS,
  type ToolCardMeta,
  type ToolRenderers,
} from "@gaia/shared/cards/renderers";
import {
  type RenderedToolName,
  type ToolDataMap,
  toolCardLabel,
} from "@gaia/shared/chat";
import type { ReactNode } from "react";
import { Box, Text } from "@/components/card-kit";
import { PuzzleIcon } from "@/components/icons";

const TOOL_RENDERERS: Partial<ToolRenderers> = CARD_RENDERERS;

/** Keeps the place of a card this build cannot draw, named rather than dropped. */
function UnknownCard({ toolName }: { toolName: string }) {
  return (
    <Box className="flex w-full items-center gap-3 rounded-2xl bg-zinc-800 p-4">
      <PuzzleIcon className="size-5 text-zinc-400" />
      <Box className="flex-1">
        <Text className="text-sm font-medium text-zinc-100">
          {toolCardLabel(toolName)}
        </Text>
        <Text className="text-xs text-zinc-400">
          Update the app to see this card.
        </Text>
      </Box>
    </Box>
  );
}

export function renderToolCard<K extends RenderedToolName>(
  toolName: K,
  data: ToolDataMap[K],
  card: ToolCardMeta = {},
): ReactNode {
  const renderer = TOOL_RENDERERS[toolName];
  return renderer ? renderer(data, card) : <UnknownCard toolName={toolName} />;
}
