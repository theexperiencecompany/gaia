import type { IntegrationToolEntry } from "@gaia/shared/integrations";
import { View } from "react-native";
import { Chip } from "@/components/card-kit/chip";
import { Text } from "@/components/card-kit/elements";

/** An integration's tools by name, and how many there are. */
export function ToolChips({
  tools,
}: {
  tools: readonly IntegrationToolEntry[];
}) {
  return (
    <View className="gap-3">
      <Text className="text-sm font-medium text-ink-muted">
        {`Available tools (${tools.length})`}
      </Text>
      <View className="flex-row flex-wrap gap-2">
        {tools.map(({ approvalKey, name, label }) => (
          <Chip key={`${name}-${approvalKey}`}>
            <Chip.Label>{label}</Chip.Label>
          </Chip>
        ))}
      </View>
    </View>
  );
}
