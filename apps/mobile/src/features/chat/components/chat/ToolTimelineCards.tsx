import type { TimelineCard } from "@gaia/shared/api/generated";
import React from "react";
import { View } from "react-native";
import { renderToolCard } from "@/features/chat/tool-cards/renderers";

/**
 * Renders the server's timeline cards with the mobile card registry. The
 * server folds grouped tools, de-dupes and keys every card, so this only
 * dispatches by tool_name — the same contract web renders from.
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
        return (
          <React.Fragment key={baseKey}>
            {renderToolCard(card.tool_name, card.data, baseKey)}
          </React.Fragment>
        );
      })}
    </View>
  );
}
