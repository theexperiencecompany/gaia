import {
  Button,
  Divider,
  Host,
  HStack,
  Image,
  List,
  Section,
  Spacer,
  Text,
  VStack,
} from "@expo/ui/swift-ui";
import {
  accessibilityIdentifier,
  buttonStyle,
  controlSize,
  font,
  foregroundStyle,
  frame,
  lineLimit,
  listRowBackground,
  listSectionSpacing,
  listStyle,
  padding,
  scrollContentBackground,
  truncationMode,
} from "@expo/ui/swift-ui/modifiers";
import { useEffect, useMemo } from "react";
import { Pressable, StyleSheet, useWindowDimensions, View } from "react-native";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import Animated, {
  Easing,
  runOnJS,
  useAnimatedStyle,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import type { Conversation } from "@/features/chat/types";
import type { UserProfile } from "@/lib/session";
import { GlassSurface } from "@/ui/glass";
import { colors, layout } from "@/ui/theme";
import { conversationTrail, groupConversations } from "./conversation-groups";

interface ChatSidebarProps {
  open: boolean;
  onClose: () => void;
  conversations: readonly Conversation[];
  activeId: string | null;
  onSelectChat: (id: string) => void;
  onNewChat: () => void;
  user: UserProfile;
  onSignOut: () => void;
}

const SECTION_HEADER_MODIFIERS = [
  font({ size: 12, weight: "semibold" }),
  foregroundStyle("#8491a8"),
  padding({ leading: 2, top: 6, bottom: 2 }),
];

/**
 * Slide-over chat-history drawer. The panel is a Liquid Glass sheet holding a
 * real SwiftUI List (native sidebar rows, sections, truncation, hit states)
 * driven by the same conversations the chat screen uses.
 */
export function ChatSidebar({
  open,
  onClose,
  conversations,
  activeId,
  onSelectChat,
  onNewChat,
  user,
  onSignOut,
}: ChatSidebarProps) {
  const insets = useSafeAreaInsets();
  const { width: windowWidth } = useWindowDimensions();
  const panelWidth = Math.min(windowWidth * 0.86, layout.sidebarWidth);

  const progress = useSharedValue(0);
  const dragX = useSharedValue(0);

  useEffect(() => {
    progress.value = withTiming(open ? 1 : 0, {
      duration: open ? 320 : 240,
      easing: Easing.out(Easing.cubic),
    });
    if (open) dragX.value = 0;
  }, [dragX, open, progress]);

  const panelStyle = useAnimatedStyle(() => ({
    transform: [
      { translateX: (progress.value - 1) * panelWidth + dragX.value },
    ],
  }));
  const scrimStyle = useAnimatedStyle(() => ({ opacity: progress.value }));

  const pan = useMemo(
    () =>
      Gesture.Pan()
        .activeOffsetX([-18, 18])
        .failOffsetY([-12, 12])
        .onUpdate((event) => {
          dragX.value = Math.min(0, event.translationX);
        })
        .onEnd((event) => {
          if (
            event.translationX < -panelWidth * 0.26 ||
            event.velocityX < -650
          ) {
            runOnJS(onClose)();
            dragX.value = 0;
            return;
          }
          dragX.value = withTiming(0, { duration: 180 });
        }),
    [dragX, onClose, panelWidth],
  );

  const groups = useMemo(
    () => groupConversations(conversations),
    [conversations],
  );
  const now = useMemo(() => new Date(), [open]);

  return (
    <View
      pointerEvents={open ? "auto" : "none"}
      style={styles.overlay}
      accessibilityElementsHidden={!open}
      importantForAccessibility={open ? "auto" : "no-hide-descendants"}
    >
      <Animated.View style={[styles.scrim, scrimStyle]}>
        <Pressable
          testID="sidebar-scrim"
          accessibilityLabel="Close chat history"
          style={StyleSheet.absoluteFill}
          onPress={onClose}
        />
      </Animated.View>

      <GestureDetector gesture={pan}>
        <Animated.View
          style={[styles.panel, { width: panelWidth }, panelStyle]}
          testID="sidebar-panel"
        >
          <GlassSurface
            glassStyle="regular"
            tintColor="rgba(9,14,24,0.40)"
            style={styles.panelGlass}
          >
            <View
              style={[
                styles.hostWrap,
                {
                  paddingTop: insets.top + 2,
                  paddingBottom: Math.max(insets.bottom, 10),
                },
              ]}
            >
              <Host
                style={styles.host}
                colorScheme="dark"
                seedColor={colors.accent}
              >
                <VStack
                  spacing={0}
                  modifiers={[
                    frame({
                      maxWidth: 10000,
                      maxHeight: 10000,
                      alignment: "topLeading",
                    }),
                  ]}
                >
                  <HStack
                    spacing={10}
                    modifiers={[
                      padding({
                        top: 8,
                        bottom: 10,
                        leading: 18,
                        trailing: 12,
                      }),
                    ]}
                  >
                    <Image
                      systemName="sparkles"
                      size={18}
                      color={colors.accent}
                    />
                    <Text
                      modifiers={[
                        font({ size: 27, weight: "bold" }),
                        foregroundStyle(colors.text),
                      ]}
                    >
                      Gaia
                    </Text>
                    <Spacer />
                    <Button
                      systemImage="xmark"
                      label=""
                      onPress={onClose}
                      modifiers={[
                        buttonStyle("glass"),
                        accessibilityIdentifier("sidebar-close-button"),
                      ]}
                    />
                  </HStack>

                  <List
                    modifiers={[
                      listStyle("plain"),
                      scrollContentBackground("hidden"),
                      listSectionSpacing(12),
                      frame({ maxWidth: 10000, maxHeight: 10000 }),
                    ]}
                  >
                    <Section>
                      <Button
                        onPress={onNewChat}
                        modifiers={[
                          buttonStyle("plain"),
                          accessibilityIdentifier("sidebar-new-chat"),
                        ]}
                      >
                        <HStack spacing={11}>
                          <Image
                            systemName="square.and.pencil"
                            size={15}
                            color={colors.accent}
                          />
                          <Text
                            modifiers={[
                              font({ size: 16, weight: "semibold" }),
                              foregroundStyle("#3cc8ff"),
                            ]}
                          >
                            New chat
                          </Text>
                          <Spacer />
                        </HStack>
                      </Button>
                    </Section>

                    {groups.length === 0 ? (
                      <Section>
                        <Text
                          modifiers={[
                            font({ size: 14, weight: "regular" }),
                            foregroundStyle("#7f8ba1"),
                            padding({ top: 10, bottom: 10, leading: 4 }),
                          ]}
                        >
                          No chats yet. Start a new one.
                        </Text>
                      </Section>
                    ) : (
                      groups.map((group) => (
                        <Section
                          key={group.label}
                          header={
                            <Text modifiers={SECTION_HEADER_MODIFIERS}>
                              {group.label}
                            </Text>
                          }
                        >
                          {group.items.map((chat) => {
                            const active = chat.id === activeId;
                            return (
                              <Button
                                key={chat.id}
                                onPress={() => onSelectChat(chat.id)}
                                modifiers={[
                                  buttonStyle("plain"),
                                  accessibilityIdentifier(
                                    `sidebar-chat-${chat.id}`,
                                  ),
                                  ...(active
                                    ? [listRowBackground("#162033")]
                                    : []),
                                ]}
                              >
                                <HStack spacing={10}>
                                  <Image
                                    systemName={
                                      active
                                        ? "bubble.left.fill"
                                        : "bubble.left"
                                    }
                                    size={13}
                                    color={active ? colors.accent : "#8491a8"}
                                  />
                                  <Text
                                    modifiers={[
                                      font({
                                        size: 15,
                                        weight: active ? "semibold" : "regular",
                                      }),
                                      foregroundStyle(
                                        active ? "#ffffff" : "#d6dce9",
                                      ),
                                      lineLimit(1),
                                      truncationMode("tail"),
                                    ]}
                                  >
                                    {chat.title}
                                  </Text>
                                  <Spacer />
                                  <Text
                                    modifiers={[
                                      font({ size: 11, weight: "regular" }),
                                      foregroundStyle("#6f7b91"),
                                    ]}
                                  >
                                    {conversationTrail(chat.updatedAt, now)}
                                  </Text>
                                </HStack>
                              </Button>
                            );
                          })}
                        </Section>
                      ))
                    )}
                  </List>

                  <Divider />
                  <HStack
                    spacing={10}
                    modifiers={[
                      padding({
                        top: 10,
                        bottom: 4,
                        leading: 16,
                        trailing: 10,
                      }),
                    ]}
                  >
                    <Image
                      systemName="person.crop.circle.fill"
                      size={30}
                      color="#8491a8"
                    />
                    <VStack spacing={1} alignment="leading">
                      <Text
                        modifiers={[
                          font({ size: 14, weight: "semibold" }),
                          foregroundStyle(colors.text),
                          lineLimit(1),
                        ]}
                      >
                        {user.name}
                      </Text>
                      <Text
                        modifiers={[
                          font({ size: 11, weight: "regular" }),
                          foregroundStyle("#7f8ba1"),
                          lineLimit(1),
                          truncationMode("middle"),
                        ]}
                      >
                        {user.email}
                      </Text>
                    </VStack>
                    <Spacer />
                    <Button
                      label="Sign out"
                      role="destructive"
                      onPress={onSignOut}
                      modifiers={[
                        buttonStyle("borderless"),
                        controlSize("small"),
                        accessibilityIdentifier("sidebar-sign-out"),
                      ]}
                    />
                  </HStack>
                </VStack>
              </Host>
            </View>
          </GlassSurface>
        </Animated.View>
      </GestureDetector>
    </View>
  );
}

const styles = StyleSheet.create({
  overlay: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    zIndex: 60,
  },
  scrim: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: colors.scrim,
  },
  panel: {
    position: "absolute",
    top: 0,
    bottom: 0,
    left: 0,
    shadowColor: "#000000",
    shadowOpacity: 0.45,
    shadowRadius: 26,
    shadowOffset: { width: 8, height: 0 },
  },
  panelGlass: {
    flex: 1,
    borderTopRightRadius: 30,
    borderBottomRightRadius: 30,
    overflow: "hidden",
    backgroundColor: colors.glassTint,
  },
  hostWrap: { flex: 1 },
  host: { flex: 1 },
});
