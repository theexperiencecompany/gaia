import { useEffect } from "react";
import { Pressable, Text, View } from "react-native";
import Animated, {
  interpolateColor,
  useAnimatedStyle,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import {
  HourglassIcon,
  PencilEdit02Icon,
  SidebarLeft01Icon,
} from "@/components/icons";
import { GaiaSlot, SLOT_SIZES } from "@/features/chat/gaia/slots";
import type { TemporaryStage } from "@/features/chat/temporary/useTemporaryStage";
import { FloatingHeader } from "@/ui/FloatingHeader";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { GlassSurface } from "@/ui/glass";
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

/** Ends the temporary chat on screen, where a new chat is otherwise started. */
function EndChatButton({ onPress }: { onPress: () => void }) {
  const styles = useStyles();
  return (
    <Pressable
      testID="chat-end-button"
      accessibilityRole="button"
      accessibilityLabel="End temporary chat"
      hitSlop={8}
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => ({ opacity: pressed ? 0.8 : 1 })}
    >
      <GlassSurface interactive style={styles.end}>
        <Text style={styles.endLabel} maxFontSizeMultiplier={1.2}>
          End
        </Text>
      </GlassSurface>
    </Pressable>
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
  /** Absent where a chat cannot be made temporary. */
  temporary?: TemporaryStage;
}

/** The two round buttons over the thread, and GAIA with its name between them. */
export function ChatHeader({
  name,
  hasGaia,
  isAway,
  onOpenWardrobe,
  onOpenSidebar,
  onNewChat,
  temporary,
}: ChatHeaderProps) {
  const styles = useStyles();
  const isTemporary = temporary?.isOpen === true;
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
          <Name name={isTemporary ? "Temporary chat" : name} isAlone={isAway} />
        </Pressable>
      ) : (
        <View style={styles.gaia} />
      )}
      <View style={styles.side}>
        {temporary && isTemporary ? (
          <EndChatButton onPress={temporary.onEnd} />
        ) : (
          <View style={styles.buttons}>
            {temporary && !hasGaia ? (
              <GlassIconButton
                icon={HourglassIcon}
                accessibilityLabel={
                  temporary.next ? "Make it an ordinary chat" : "Temporary chat"
                }
                testID="chat-temporary-button"
                isOn={temporary.next !== null}
                onPress={temporary.onToggle}
              />
            ) : null}
            <GlassIconButton
              icon={PencilEdit02Icon}
              accessibilityLabel="New chat"
              testID="chat-new-button"
              onPress={onNewChat}
            />
          </View>
        )}
      </View>
    </FloatingHeader>
  );
}

const useStyles = themedStyles((colors) => ({
  // The buttons are level with GAIA, not with GAIA and its name.
  side: { height: SLOT_SIZES.header, justifyContent: "center" },
  buttons: { flexDirection: "row", gap: 10 },
  end: {
    height: 44,
    borderRadius: 22,
    paddingHorizontal: 18,
    alignItems: "center",
    justifyContent: "center",
  },
  endLabel: { color: colors.text, fontFamily: fonts.semibold, fontSize: 15 },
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
