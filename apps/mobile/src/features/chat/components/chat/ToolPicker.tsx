import type { ToolInfo } from "@gaia/shared/api/generated";
import { ChevronDown, ChevronRight } from "@gaia/shared/cards/brand-icons";
import { type ToolSection, toolSections } from "@gaia/shared/tool-utils";
import { formatToolName } from "@gaia/shared/utils";
import { FlashList } from "@shopify/flash-list";
import { useRouter } from "expo-router";
import { useMemo, useState } from "react";
import {
  ActivityIndicator,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Cancel01Icon } from "@/components/icons";
import { useTools } from "@/features/chat/hooks/useTools";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { SearchField } from "@/ui/SearchField";
import { colors, fonts } from "@/ui/theme";

interface ToolPickerProps {
  isOpen: boolean;
  onClose: () => void;
  onPick: (tool: ToolInfo) => void;
}

type Row =
  | { kind: "app"; section: ToolSection; isOpen: boolean }
  | { kind: "tool"; tool: ToolInfo };

const rowKey = (row: Row) =>
  row.kind === "app"
    ? row.section.category
    : `${row.tool.category}/${row.tool.name}`;

/** An app opens to its tools; while searching, every app that matches is open. */
function pickerRows(
  sections: readonly ToolSection[],
  openApp: string | null,
  isSearching: boolean,
): Row[] {
  return sections.flatMap((section) => {
    const isOpen =
      !section.isLocked && (isSearching || section.category === openApp);
    const app: Row = { kind: "app", section, isOpen };
    return isOpen
      ? [app, ...section.tools.map((tool): Row => ({ kind: "tool", tool }))]
      : [app];
  });
}

function AppRow({
  section,
  isOpen,
  onPress,
}: {
  section: ToolSection;
  isOpen: boolean;
  onPress: () => void;
}) {
  const Chevron = isOpen ? ChevronDown : ChevronRight;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={section.isLocked ? undefined : { expanded: isOpen }}
      onPress={onPress}
      style={({ pressed }) => [styles.app, pressed && styles.pressed]}
    >
      <IntegrationIcon
        integrationId={section.category}
        iconUrl={section.iconUrl}
        size={24}
      />
      <Text style={styles.appName} numberOfLines={1}>
        {section.name}
      </Text>
      {section.isLocked ? (
        <Text style={styles.connect}>Connect</Text>
      ) : (
        <>
          <Text style={styles.count}>{section.tools.length}</Text>
          <Chevron width={16} height={16} color={colors.textMuted} />
        </>
      )}
    </Pressable>
  );
}

/** Web's tools list as the system's page sheet: pick one, and the message asks GAIA to use it. */
export function ToolPicker({ isOpen, onClose, onPick }: ToolPickerProps) {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const [search, setSearch] = useState("");
  const [openApp, setOpenApp] = useState<string | null>(null);
  const { data, isPending, isError, refetch } = useTools(isOpen);
  const rows = useMemo(
    () =>
      pickerRows(
        toolSections(data?.tools ?? [], search),
        openApp,
        search.trim() !== "",
      ),
    [data, search, openApp],
  );

  const close = () => {
    setSearch("");
    setOpenApp(null);
    onClose();
  };
  const pressApp = ({ category, isLocked }: ToolSection) => {
    if (isLocked) {
      close();
      router.push("/settings/connected-apps");
      return;
    }
    setOpenApp((current) => (current === category ? null : category));
  };

  const note = () => {
    if (isPending) return <ActivityIndicator color={colors.textMuted} />;
    if (isError)
      return (
        <Pressable accessibilityRole="button" onPress={() => void refetch()}>
          <Text style={styles.note}>
            Couldn't load your tools. Tap to try again.
          </Text>
        </Pressable>
      );
    return <Text style={styles.note}>No tools found</Text>;
  };

  return (
    <Modal
      visible={isOpen}
      animationType="slide"
      presentationStyle="pageSheet"
      onRequestClose={close}
    >
      <View style={styles.sheet} testID="tool-picker">
        <View style={styles.top}>
          <View style={styles.search}>
            <SearchField
              label="Search tools"
              value={search}
              onChange={setSearch}
              testID="tool-picker-search"
            />
          </View>
          <GlassIconButton
            icon={Cancel01Icon}
            iconSize={18}
            accessibilityLabel="Close tools"
            onPress={close}
          />
        </View>
        <FlashList
          data={rows}
          keyExtractor={rowKey}
          getItemType={({ kind }) => kind}
          keyboardShouldPersistTaps="handled"
          keyboardDismissMode="on-drag"
          contentContainerStyle={{ paddingBottom: insets.bottom + 16 }}
          ListEmptyComponent={<View style={styles.empty}>{note()}</View>}
          renderItem={({ item }) =>
            item.kind === "app" ? (
              <AppRow
                section={item.section}
                isOpen={item.isOpen}
                onPress={() => pressApp(item.section)}
              />
            ) : (
              <Pressable
                accessibilityRole="button"
                onPress={() => {
                  onPick(item.tool);
                  close();
                }}
                style={({ pressed }) => [
                  styles.tool,
                  pressed && styles.pressed,
                ]}
              >
                <Text style={styles.toolName} numberOfLines={1}>
                  {formatToolName(item.tool.name)}
                </Text>
              </Pressable>
            )
          }
        />
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  sheet: { flex: 1, backgroundColor: colors.bgElevated },
  top: { flexDirection: "row", alignItems: "center", gap: 10, padding: 16 },
  search: { flex: 1 },
  app: {
    height: 52,
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    paddingHorizontal: 20,
  },
  appName: {
    flex: 1,
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 16,
  },
  count: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 14,
  },
  connect: {
    color: colors.accent,
    fontFamily: fonts.medium,
    fontSize: 14,
  },
  tool: {
    minHeight: 44,
    justifyContent: "center",
    paddingLeft: 56,
    paddingRight: 20,
  },
  toolName: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 15,
  },
  pressed: { backgroundColor: colors.surface },
  empty: { paddingTop: 48, alignItems: "center" },
  note: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 15,
  },
});
