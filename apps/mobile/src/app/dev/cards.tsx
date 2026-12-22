import {
  isGroupedToolCard,
  type RenderedToolName,
  TOOL_FIXTURES,
  type ToolDataMap,
} from "@gaia/shared/chat";
import { Redirect, useLocalSearchParams } from "expo-router";
import { ScrollView, Text, View } from "react-native";
import { SafeAreaView } from "@/components/safe-area-view";
import { renderToolCard } from "@/features/chat/tool-cards/renderers";

/** Every tool card on its sample data, for comparing with web's /dev/tool-gallery. `?tool=` shows one. */
export default function CardGallery() {
  const { tool } = useLocalSearchParams<{ tool?: string }>();
  if (!__DEV__) return <Redirect href="/" />;
  const fixtures = TOOL_FIXTURES.filter(
    ({ toolName }) => !tool || toolName === tool,
  );
  return (
    <SafeAreaView className="flex-1 bg-[#111111]">
      <ScrollView contentContainerStyle={{ padding: 16, gap: 24 }}>
        {fixtures.map(({ toolName, label, data }) => (
          <View key={toolName} testID={`card-${toolName}`} style={{ gap: 8 }}>
            <Text style={{ color: "#71717a", fontSize: 12 }}>{label}</Text>
            {renderToolCard(
              toolName as RenderedToolName,
              // A fixture is one call's payload; the timeline hands a grouped card a list.
              (isGroupedToolCard(toolName)
                ? [data]
                : data) as ToolDataMap[RenderedToolName],
            )}
          </View>
        ))}
      </ScrollView>
    </SafeAreaView>
  );
}
