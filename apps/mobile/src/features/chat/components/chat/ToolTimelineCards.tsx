import type { TimelineCard } from "@gaia/shared/api/generated";
import { Fragment } from "react";
import { View } from "react-native";
import { renderToolCard } from "@/features/chat/tool-cards/renderers";

interface ToolTimelineCardsProps {
  cards: readonly TimelineCard[];
  isStreaming: boolean;
}

/** The turn's cards, already grouped, de-duplicated and keyed by the server. */
export function ToolTimelineCards({
  cards,
  isStreaming,
}: ToolTimelineCardsProps) {
  if (cards.length === 0) return null;
  return (
    <View className="w-full gap-3">
      {cards.map(({ key, card }) => (
        <Fragment key={key}>
          {renderToolCard(card.tool_name, card.data, {
            timestamp: card.timestamp,
            isStreaming,
          })}
        </Fragment>
      ))}
    </View>
  );
}
