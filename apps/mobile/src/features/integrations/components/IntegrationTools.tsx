import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import { TOOLS_SETUP_FAILED } from "@gaia/shared/integrations";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Skeleton } from "@/components/card-kit/loading";
import { useIntegrationTools } from "../hooks/useIntegrationTools";
import { ToolChips } from "./ToolChips";

const SKELETON_WIDTHS = ["w-24", "w-20", "w-28", "w-16", "w-32", "w-14"];

/** What GAIA can do with an integration, by name. */
export function IntegrationTools({
  integration,
}: {
  integration: MyIntegrationItem;
}) {
  const { tools, isSettingUp, isLoading, isError, refetch } =
    useIntegrationTools(integration);
  if (isError)
    return (
      <View className="flex-row items-center justify-between gap-3">
        <Text className="text-sm text-ink-muted">Couldn't load its tools.</Text>
        <Button size="sm" variant="secondary" onPress={() => void refetch()}>
          <Text>Try again</Text>
        </Button>
      </View>
    );
  if (tools.length === 0 && !isLoading)
    return integration.toolsSetup === "failed" ? (
      <Text className="text-sm text-danger">{TOOLS_SETUP_FAILED}</Text>
    ) : null;
  if (!isLoading) return <ToolChips tools={tools} />;
  return (
    <View className="gap-3">
      <Text className="text-sm font-medium text-ink-muted">
        {isSettingUp ? "Setting up tools" : "Available tools"}
      </Text>
      <View className="flex-row flex-wrap gap-2">
        {SKELETON_WIDTHS.map((width) => (
          <Skeleton key={width} className={`h-7 rounded-full ${width}`} />
        ))}
      </View>
    </View>
  );
}
