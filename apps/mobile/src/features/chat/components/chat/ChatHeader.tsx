import { LinearGradient } from "expo-linear-gradient";
import { StyleSheet, Text, View } from "react-native";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { GlassSurface } from "@/ui/glass";
import { colors, fonts, layout, radii } from "@/ui/theme";

interface ChatHeaderProps {
  title: string | null;
  topInset: number;
  onOpenSidebar: () => void;
  onNewChat: () => void;
}

/** Floating glass chrome above the thread: menu, conversation title pill, new chat. */
export function ChatHeader({
  title,
  topInset,
  onOpenSidebar,
  onNewChat,
}: ChatHeaderProps) {
  return (
    <View
      pointerEvents="box-none"
      style={[styles.root, { paddingTop: topInset + 6 }]}
    >
      <LinearGradient
        pointerEvents="none"
        colors={["rgba(5,7,13,0.96)", "rgba(5,7,13,0.72)", "rgba(5,7,13,0)"]}
        locations={[0, 0.55, 1]}
        style={[styles.fade, { height: topInset + layout.headerHeight + 30 }]}
      />
      <View style={styles.row}>
        <GlassIconButton
          icon="line.3.horizontal"
          onPress={onOpenSidebar}
          accessibilityLabel="Open chat history"
          testID="chat-menu-button"
        />
        <View style={styles.spacer} />
        <GlassIconButton
          icon="square.and.pencil"
          onPress={onNewChat}
          accessibilityLabel="New chat"
          testID="chat-new-button"
          iconSize={17}
        />
      </View>
      {title ? (
        <View
          pointerEvents="none"
          style={[styles.titleWrap, { top: topInset + 6 }]}
        >
          <GlassSurface glassStyle="regular" style={styles.titlePill}>
            <Text
              testID="chat-title"
              style={styles.titleText}
              numberOfLines={1}
            >
              {title}
            </Text>
          </GlassSurface>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    zIndex: 20,
    paddingHorizontal: 12,
  },
  fade: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
  },
  row: {
    height: layout.headerHeight,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  spacer: { flex: 1 },
  titleWrap: {
    position: "absolute",
    left: 74,
    right: 74,
    height: layout.headerHeight,
    alignItems: "center",
    justifyContent: "center",
  },
  titlePill: {
    maxWidth: "100%",
    borderRadius: radii.pill,
    paddingHorizontal: 14,
    paddingVertical: 7,
    overflow: "hidden",
  },
  titleText: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 14,
    letterSpacing: -0.1,
  },
});
