import { formatToolName } from "@gaia/shared/utils";
import { Pressable, Text, View } from "react-native";
import { useIntegrations } from "@/components/card-kit/app";
import { Cancel01Icon } from "@/components/icons";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { fonts, themedStyles, useColors } from "@/ui/theme";

interface ToolChipProps {
  name: string;
  category: string | null;
  /** Left out once the message is sent. */
  onRemove?: () => void;
}

/** The tool a message asks GAIA to use. */
export function ToolChip({ name, category, onRemove }: ToolChipProps) {
  const colors = useColors();
  const styles = useStyles();
  const { integrations } = useIntegrations();
  const iconUrl = integrations.find(({ id }) => id === category)?.iconUrl;
  return (
    <View style={styles.chip}>
      <IntegrationIcon
        integrationId={category ?? "general"}
        iconUrl={iconUrl}
        size={17}
      />
      <Text style={styles.name} numberOfLines={1}>
        {formatToolName(name)}
      </Text>
      {onRemove && (
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={`Remove ${formatToolName(name)}`}
          hitSlop={10}
          onPress={onRemove}
        >
          <Cancel01Icon size={14} color={colors.textSecondary} />
        </Pressable>
      )}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  chip: {
    flexDirection: "row",
    alignItems: "center",
    alignSelf: "flex-start",
    maxWidth: "100%",
    gap: 7,
    height: 32,
    paddingHorizontal: 10,
    borderRadius: 16,
    backgroundColor: colors.surfaceStrong,
  },
  name: {
    flexShrink: 1,
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 13,
  },
}));
