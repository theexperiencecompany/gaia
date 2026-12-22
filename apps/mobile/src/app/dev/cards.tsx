import { renderToolCard } from "@gaia/shared/cards/renderers";
import {
  isGroupedToolCard,
  type RenderedToolName,
  TOOL_FIXTURES,
  type ToolDataMap,
} from "@gaia/shared/chat";
import { Redirect, useLocalSearchParams } from "expo-router";
import { type ReactNode, useCallback, useRef, useState } from "react";
import { ScrollView, Text, View } from "react-native";
import { SafeAreaView } from "@/components/safe-area-view";

const MARGIN = 16;
/** Long enough for a card's data and images to settle. */
const MEASURE_AFTER_MS = 4_000;

/** How far the widest thing in a card reaches past the chat's right margin. */
function overflowPx(root: View): number {
  const limit = root.getBoundingClientRect().right;
  const furthest = (element: Element): number => {
    // What scrolls sideways is meant to reach past the edge.
    if (
      element.scrollWidth > element.clientWidth + 1 &&
      element.clientWidth > 0
    )
      return element.getBoundingClientRect().right;
    return Math.max(
      element.getBoundingClientRect().right,
      ...Array.from(element.children, furthest),
    );
  };
  return Math.round(furthest(root as unknown as Element) - limit);
}

/** One card with its name, and in red how far it runs off the screen if it does. */
function MeasuredCard({ name, label, children }: MeasuredCardProps) {
  const card = useRef<View>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const [overflow, setOverflow] = useState(0);
  const measure = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      if (card.current) setOverflow(overflowPx(card.current));
    }, MEASURE_AFTER_MS);
  }, []);
  return (
    <View testID={`card-${name}`} style={{ gap: 8 }}>
      <Text
        style={{ color: overflow > 1 ? "#ff6b6b" : "#71717a", fontSize: 12 }}
      >
        {overflow > 1 ? `${name} OVERFLOWS BY ${overflow}` : label}
      </Text>
      <View ref={card} onLayout={measure}>
        {children}
      </View>
    </View>
  );
}

interface MeasuredCardProps {
  name: string;
  label: string;
  children: ReactNode;
}

/** Every tool card on its sample data, for comparing with web's /dev/tool-gallery. `?tool=` shows one. */
export default function CardGallery() {
  const { tool } = useLocalSearchParams<{ tool?: string }>();
  if (!__DEV__) return <Redirect href="/" />;
  const fixtures = TOOL_FIXTURES.filter(
    ({ toolName }) => !tool || toolName === tool,
  );
  return (
    <SafeAreaView className="flex-1 bg-[#111111]">
      <ScrollView contentContainerStyle={{ padding: MARGIN, gap: 24 }}>
        {fixtures.map(({ toolName, label, data }) => (
          <MeasuredCard key={toolName} name={toolName} label={label}>
            {renderToolCard(
              toolName as RenderedToolName,
              // A fixture is one call's payload; the timeline hands a grouped card a list.
              (isGroupedToolCard(toolName)
                ? [data]
                : data) as ToolDataMap[RenderedToolName],
            )}
          </MeasuredCard>
        ))}
      </ScrollView>
    </SafeAreaView>
  );
}
