import type { MenuAction } from "@gaia/shared/cards/menu";
import { Modal, Pressable, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { create } from "zustand";
import { useHold } from "@/lib/holds";
import { fonts, themedStyles, useColors } from "@/ui/theme";

interface OpenSheet {
  actions: MenuAction[];
  onClose: () => void;
  title?: string;
}

const useSheet = create<{ sheet: OpenSheet | null }>(() => ({ sheet: null }));

/** Android's own dialog holds three buttons, so menus are this sheet; iPhone's is in show-actions.ios.ts. */
export function showActions(
  actions: MenuAction[],
  onClose: () => void,
  title?: string,
) {
  useSheet.setState({ sheet: { actions, onClose, title } });
}

/** Draws the open menu over everything; mounted once, at the root. */
export function ActionSheetHost() {
  const colors = useColors();
  const styles = useStyles();
  const sheet = useSheet((state) => state.sheet);
  const insets = useSafeAreaInsets();
  useHold(sheet !== null);
  const close = () => {
    useSheet.setState({ sheet: null });
    sheet?.onClose();
  };
  const actions = sheet?.actions ?? [];
  return (
    <Modal
      visible={sheet !== null}
      transparent
      statusBarTranslucent
      navigationBarTranslucent
      animationType="fade"
      onRequestClose={close}
    >
      <Pressable
        accessibilityLabel="Close menu"
        style={styles.scrim}
        onPress={close}
      >
        <View style={[styles.sheet, { marginBottom: insets.bottom + 12 }]}>
          {sheet?.title && <Text style={styles.hint}>{sheet.title}</Text>}
          {actions.length === 1 && actions[0].hint && (
            <Text style={styles.hint}>{actions[0].hint}</Text>
          )}
          {actions.map(({ id, label, icon: Icon, isDestructive, onPress }) => {
            const color = isDestructive ? colors.danger : colors.text;
            return (
              <Pressable
                key={id}
                accessibilityRole="menuitem"
                android_ripple={{ color: colors.surfaceStrong }}
                style={styles.action}
                onPress={() => {
                  close();
                  onPress();
                }}
              >
                {Icon && <Icon width={20} height={20} color={color} />}
                <Text style={[styles.label, { color }]}>{label}</Text>
              </Pressable>
            );
          })}
        </View>
      </Pressable>
    </Modal>
  );
}

const useStyles = themedStyles((colors) => ({
  scrim: {
    flex: 1,
    justifyContent: "flex-end",
    paddingHorizontal: 12,
    backgroundColor: colors.scrim,
  },
  sheet: {
    overflow: "hidden",
    borderRadius: 28,
    paddingVertical: 8,
    backgroundColor: colors.card,
  },
  hint: {
    paddingHorizontal: 22,
    paddingVertical: 12,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 14,
  },
  action: {
    minHeight: 52,
    flexDirection: "row",
    alignItems: "center",
    gap: 16,
    paddingHorizontal: 22,
  },
  label: { fontFamily: fonts.medium, fontSize: 16 },
}));
