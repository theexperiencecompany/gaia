import type { TimelineCard } from "@gaia/shared/api/generated";
import React from "react";
import { View } from "react-native";
import { TOOL_RENDERERS } from "@/features/chat/tool-cards/renderers";

/**
 * Renders the server's timeline cards with the ported GAIA tool-card registry.
 * Each card carries `tool_name` + `data`, keyed stably by the server per call.
 */
export function ToolTimelineCards({
  cards,
}: {
  cards: readonly TimelineCard[];
}) {
  if (cards.length === 0) return null;
  return (
    <View className="flex-col w-full">
      {cards.map(({ key, card }, index) => {
        const baseKey = key || `card-${index}`;
        const renderer = TOOL_RENDERERS[card.tool_name];
        if (!renderer) return null;
        return (
          <React.Fragment key={baseKey}>
            {renderer(card.data, baseKey)}
          </React.Fragment>
        );
      })}
    </View>
  );
}
