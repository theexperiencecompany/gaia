import type { ReactNode } from "react";
import { useWindowDimensions } from "react-native";
import { Drawer, useDrawerProgress } from "react-native-drawer-layout";
import Animated, {
  interpolate,
  useAnimatedStyle,
} from "react-native-reanimated";
import { themedStyles, useColors } from "@/ui/theme";

const DRAWER_SHARE = 0.83;
const OPEN_CORNER = 40;

/** The chat as a sheet: its corners round as it slides off the drawer. */
function ChatSheet({ children }: { children: ReactNode }) {
  const styles = useStyles();
  const progress = useDrawerProgress();
  const corners = useAnimatedStyle(() => ({
    borderRadius: interpolate(
      progress.value,
      [0, 0.2],
      [0, OPEN_CORNER],
      "clamp",
    ),
  }));
  return (
    <Animated.View style={[styles.sheet, corners]}>{children}</Animated.View>
  );
}

interface ChatDrawerProps {
  isOpen: boolean;
  onOpen: () => void;
  onClose: () => void;
  sidebar: ReactNode;
  children: ReactNode;
}

/** The chats list lies behind the chat; swiping right anywhere uncovers it. */
export function ChatDrawer({
  isOpen,
  onOpen,
  onClose,
  sidebar,
  children,
}: ChatDrawerProps) {
  const colors = useColors();
  const styles = useStyles();
  const { width } = useWindowDimensions();
  return (
    <Drawer
      open={isOpen}
      onOpen={onOpen}
      onClose={onClose}
      drawerType="back"
      drawerStyle={{ width: width * DRAWER_SHARE, backgroundColor: colors.bg }}
      style={styles.behind}
      overlayStyle={styles.overlay}
      overlayAccessibilityLabel="Close chats"
      swipeEdgeWidth={width}
      renderDrawerContent={() => sidebar}
    >
      <ChatSheet>{children}</ChatSheet>
    </Drawer>
  );
}

const useStyles = themedStyles((colors) => ({
  behind: { flex: 1, backgroundColor: colors.bg },
  sheet: {
    flex: 1,
    overflow: "hidden",
    backgroundColor: colors.bg,
    borderCurve: "continuous",
  },
  overlay: { backgroundColor: colors.scrim },
}));
