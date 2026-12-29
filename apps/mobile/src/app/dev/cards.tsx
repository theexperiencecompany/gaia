import { renderToolCard } from "@gaia/shared/cards/renderers";
import {
  isGroupedToolCard,
  type RenderedToolName,
  type ToolDataMap,
} from "@gaia/shared/chat";
import { TOOL_FIXTURES } from "@gaia/shared/chat/fixtures";
import { Redirect, useLocalSearchParams } from "expo-router";
import { type ReactNode, useRef, useState } from "react";
import { ScrollView, Text, View } from "react-native";
import { useIntegrations } from "@/components/card-kit/app";
import { SafeAreaView } from "@/components/safe-area-view";
import { useColors } from "@/ui/theme";

const MARGIN = 16;
/** Long enough for a card's data and images to settle. */
const MEASURE_AFTER_MS = 4_000;

/** How far the widest thing in a card reaches past the chat's right margin. */
function overflowPx(root: View): number {
  const limit = root.getBoundingClientRect().right;
  const furthest = (element: Element): number => {
    // What scrolls sideways is meant to reach past the edge.
    if (element.tagName.includes("ScrollView"))
      return element.getBoundingClientRect().right;
    return Math.max(
      element.getBoundingClientRect().right,
      ...Array.from(element.children, furthest),
    );
  };
  return Math.round(furthest(root as unknown as Element) - limit);
}

/** One card with its name, and in red how far it runs off the screen if it does. */
function MeasuredCard({
  name,
  label,
  onMeasured,
  children,
}: MeasuredCardProps) {
  const colors = useColors();
  const card = useRef<View>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const [overflow, setOverflow] = useState(0);
  const measure = () => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      if (!card.current) return;
      const px = overflowPx(card.current);
      setOverflow(px);
      onMeasured(name, px);
    }, MEASURE_AFTER_MS);
  };
  return (
    <View testID={`card-${name}`} style={{ gap: 8 }}>
      <Text
        style={{
          color: overflow > 1 ? colors.danger : colors.textMuted,
          fontSize: 12,
        }}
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
  onMeasured: (name: string, overflow: number) => void;
  children: ReactNode;
}

/** Every tool card on its sample data, for comparing with web's /dev/tool-gallery. `?tool=` shows one. */
export default function CardGallery() {
  const { tool } = useLocalSearchParams<{ tool?: string }>();
  const [measured, setMeasured] = useState<Record<string, number>>({});
  const onMeasured = (name: string, overflow: number) =>
    setMeasured((current) => ({ ...current, [name]: overflow }));
  const { integrations } = useIntegrations();
  const needsKey = integrations.find(
    ({ authType, status }) => authType === "bearer" && status !== "connected",
  );
  if (!__DEV__) return <Redirect href="/" />;
  const tooWide = Object.entries(measured).filter(([, px]) => px > 1);
  const fixtures = TOOL_FIXTURES.filter(
    ({ toolName }) => !tool || toolName === tool,
  );
  return (
    <SafeAreaView className="flex-1 bg-page">
      <ScrollView contentContainerStyle={{ padding: MARGIN, gap: 24 }}>
        <Text className="text-ink-strong" style={{ fontSize: 15 }}>
          {`${Object.keys(measured).length} of ${fixtures.length + 2} measured, ${tooWide.length} too wide\n${tooWide.map(([name, px]) => `${name} +${px}`).join("\n")}`}
        </Text>
        <MeasuredCard
          name="control"
          label="Control: must measure 40 too wide"
          onMeasured={onMeasured}
        >
          <View
            style={{ height: 8, marginRight: -40, backgroundColor: "red" }}
          />
        </MeasuredCard>
        <MeasuredCard
          name="integration_needing_key"
          label="Integration needing an API key"
          onMeasured={onMeasured}
        >
          {renderToolCard("integration_connection_required", [
            {
              integration_id: needsKey?.id ?? "",
              integration_name: needsKey?.name ?? "",
              expired: false,
              add_account: false,
              connected_accounts: [],
              reconnect_account: null,
            },
          ])}
        </MeasuredCard>
        {fixtures.map(({ toolName, label, data }) => (
          <MeasuredCard
            key={toolName}
            name={toolName}
            label={label}
            onMeasured={onMeasured}
          >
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
