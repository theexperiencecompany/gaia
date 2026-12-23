import { LinearGradient } from "expo-linear-gradient";
import { StyleSheet, Text, View } from "react-native";
import { PencilEdit02Icon, SidebarLeft01Icon } from "@/components/icons";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { fonts, layout, themedStyles, useColors } from "@/ui/theme";

interface ChatHeaderProps {
  title: string | null;
  topInset: number;
  onOpenSidebar: () => void;
  onNewChat: () => void;
}

/** The two round buttons over the thread, and the chat's name between them. */
export function ChatHeader({
  title,
  topInset,
  onOpenSidebar,
  onNewChat,
}: ChatHeaderProps) {
  const colors = useColors();
  const styles = useStyles();
  return (
    <View
      pointerEvents="box-none"
      style={[styles.root, { paddingTop: topInset + 4 }]}
    >
      <LinearGradient
        pointerEvents="none"
        colors={[colors.bg, colors.bgVeil, colors.bgClear]}
        locations={[0, 0.72, 1]}
        style={[
          StyleSheet.absoluteFill,
          { height: topInset + layout.headerHeight + 28 },
        ]}
      />
      <GlassIconButton
        icon={SidebarLeft01Icon}
        accessibilityLabel="Open chats"
        testID="chat-menu-button"
        onPress={onOpenSidebar}
      />
      <Text testID="chat-title" style={styles.title} numberOfLines={1}>
        {title}
      </Text>
      <GlassIconButton
        icon={PencilEdit02Icon}
        accessibilityLabel="New chat"
        testID="chat-new-button"
        onPress={onNewChat}
      />
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  root: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    zIndex: 20,
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    paddingHorizontal: layout.gutter,
  },
  title: {
    flex: 1,
    textAlign: "center",
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 16,
  },
}));
