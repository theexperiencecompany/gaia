import { useEffect } from "react";
import { Pressable, View } from "react-native";
import Animated, {
  interpolateColor,
  useAnimatedStyle,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import { PencilEdit02Icon, SidebarLeft01Icon } from "@/components/icons";
import { GaiaSlot, SLOT_SIZES } from "@/features/chat/gaia/slots";
import { FloatingHeader } from "@/ui/FloatingHeader";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles, useColors } from "@/ui/theme";

const SPRING = { mass: 1, stiffness: 200, damping: 24 };
const NAME_LINE = 18;
/** While GAIA is away its name takes its place, this much larger. */
const ALONE = 1.25;

/** GAIA's name: under it, or alone in the middle while it is somewhere else in the chat. */
function Name({ name, isAlone }: { name: string; isAlone: boolean }) {
  const styles = useStyles();
  const { text, textSecondary } = useColors();
  const alone = useSharedValue(isAlone ? 1 : 0);
  useEffect(() => {
    alone.set(withSpring(isAlone ? 1 : 0, SPRING));
  }, [alone, isAlone]);
  const style = useAnimatedStyle(() => {
    const share = alone.get();
    return {
      color: interpolateColor(share, [0, 1], [textSecondary, text]),
      transform: [
        { translateY: (-share * (SLOT_SIZES.header + NAME_LINE)) / 2 },
        { scale: 1 + share * (ALONE - 1) },
      ],
    };
  });
  return (
    <Animated.Text
      testID="gaia-name"
      numberOfLines={1}
      maxFontSizeMultiplier={1.2}
      style={[styles.name, style]}
    >
      {name}
    </Animated.Text>
  );
}

interface ChatHeaderProps {
  /** What GAIA is called. */
  name: string;
  /** In a chat GAIA belongs here; on a new one it is in the middle of the page. */
  hasGaia: boolean;
  /** GAIA is down in the chat, working or asking. */
  isAway: boolean;
  onOpenWardrobe: () => void;
  onOpenSidebar: () => void;
  onNewChat: () => void;
}

/** The two round buttons over the thread, and GAIA with its name between them. */
export function ChatHeader({
  name,
  hasGaia,
  isAway,
  onOpenWardrobe,
  onOpenSidebar,
  onNewChat,
}: ChatHeaderProps) {
  const styles = useStyles();
  return (
    <FloatingHeader>
      <View style={styles.side}>
        <GlassIconButton
          icon={SidebarLeft01Icon}
          accessibilityLabel="Open chats"
          testID="chat-menu-button"
          onPress={onOpenSidebar}
        />
      </View>
      {hasGaia ? (
        <Pressable
          testID="chat-header-gaia"
          accessibilityRole="button"
          accessibilityLabel={name}
          accessibilityHint="Opens the wardrobe"
          onPress={() => {
            haptics.tap();
            onOpenWardrobe();
          }}
          style={styles.gaia}
        >
          <GaiaSlot name="header" />
          <Name name={name} isAlone={isAway} />
        </Pressable>
      ) : (
        <View style={styles.gaia} />
      )}
      <View style={styles.side}>
        <GlassIconButton
          icon={PencilEdit02Icon}
          accessibilityLabel="New chat"
          testID="chat-new-button"
          onPress={onNewChat}
        />
      </View>
    </FloatingHeader>
  );
}

const useStyles = themedStyles((colors) => ({
  // The buttons are level with GAIA, not with GAIA and its name.
  side: { height: SLOT_SIZES.header, justifyContent: "center" },
  gaia: { flex: 1, alignItems: "center" },
  name: {
    height: NAME_LINE,
    marginTop: 3,
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 13,
    lineHeight: NAME_LINE,
  },
}));
