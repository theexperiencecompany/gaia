import {
  Button,
  ContentUnavailableView,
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
  accessibilityLabel,
  background,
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
  shapes,
  tint,
  truncationMode,
} from "@expo/ui/swift-ui/modifiers";
import type { ConversationRecord } from "@gaia/shared/conversation/live";
import { Image as ExpoImage } from "expo-image";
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
import type { UserProfile } from "@/lib/session";
import { GlassSurface } from "@/ui/glass";
import { colors, layout } from "@/ui/theme";
import { conversationTrail, groupConversations } from "./conversation-groups";

interface ChatSidebarProps {
  open: boolean;
  onClose: () => void;
  conversations: readonly ConversationRecord[];
  activeId: string | null;
  onSelectChat: (id: string) => void;
  onNewChat: () => void;
  user: UserProfile;
  onSignOut: () => void;
  onOpenSettings: () => void;
}

const SECTION_HEADER_MODIFIERS = [
  font({ size: 12, weight: "semibold" }),
  foregroundStyle("#8491a8"),
  padding({ leading: 4, top: 2, bottom: 2 }),
];

function initialOf(name: string): string {
  return (name.trim()[0] ?? "G").toUpperCase();
}

/**
 * Slide-over chat-history drawer: a native SwiftUI sidebar list inside a Liquid
 * Glass sheet, with the GAIA wordmark header, a native glass New chat button
 * and a native glass close button.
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
  onOpenSettings,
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
            tintColor="rgba(24,24,27,0.55)"
            style={styles.panelGlass}
          >
            <View
              style={[
                styles.panelInner,
                {
                  paddingTop: insets.top + 6,
                  paddingBottom: Math.max(insets.bottom, 12),
                },
              ]}
            >
              <View style={styles.header}>
                <ExpoImage
                  source={require("@/assets/icons/gaia-wordmark.png")}
                  style={styles.wordmark}
                  contentFit="contain"
                  accessibilityLabel="GAIA"
                  testID="sidebar-wordmark"
                />
                <View style={styles.headerSpacer} />
                <Host
                  matchContents
                  colorScheme="dark"
                  seedColor={colors.accent}
                >
                  <Button
                    onPress={onClose}
                    modifiers={[
                      buttonStyle("glass"),
                      controlSize("regular"),
                      accessibilityLabel("Close chat history"),
                      accessibilityIdentifier("sidebar-close-button"),
                    ]}
                  >
                    <Image systemName="xmark" size={13} color={colors.text} />
                  </Button>
                </Host>
              </View>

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
                  <Button
                    onPress={onNewChat}
                    modifiers={[
                      buttonStyle("glassProminent"),
                      tint(colors.accent),
                      controlSize("large"),
                      padding({ horizontal: 14, top: 4, bottom: 6 }),
                      accessibilityLabel("New chat"),
                      accessibilityIdentifier("sidebar-new-chat"),
                    ]}
                  >
                    <HStack
                      spacing={8}
                      modifiers={[
                        frame({ maxWidth: 10000, alignment: "leading" }),
                      ]}
                    >
                      <Image
                        systemName="square.and.pencil"
                        size={15}
                        color="#03121d"
                      />
                      <Text
                        modifiers={[
                          font({ size: 16, weight: "semibold" }),
                          foregroundStyle("#03121d"),
                        ]}
                      >
                        New chat
                      </Text>
                    </HStack>
                  </Button>

                  {groups.length === 0 ? (
                    <ContentUnavailableView
                      title="No chats yet"
                      systemImage="bubble.left.and.text.bubble.right"
                      description="Start a new chat and it shows up here."
                      modifiers={[frame({ maxWidth: 10000, maxHeight: 10000 })]}
                    />
                  ) : (
                    <List
                      modifiers={[
                        listStyle("sidebar"),
                        scrollContentBackground("hidden"),
                        listSectionSpacing(10),
                        frame({ maxWidth: 10000, maxHeight: 10000 }),
                      ]}
                    >
                      {groups.map((group) => (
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
                                    ? [listRowBackground("#14304a")]
                                    : []),
                                ]}
                              >
                                <HStack spacing={10}>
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
                      ))}
                    </List>
                  )}

                  <Button
                    onPress={onOpenSettings}
                    modifiers={[
                      buttonStyle("plain"),
                      padding({
                        horizontal: 18,
                        top: 10,
                        bottom: 8,
                      }),
                      accessibilityLabel("Settings"),
                      accessibilityIdentifier("sidebar-settings"),
                    ]}
                  >
                    <HStack
                      spacing={10}
                      modifiers={[
                        frame({ maxWidth: 10000, alignment: "leading" }),
                      ]}
                    >
                      <Image systemName="gearshape" size={15} color="#9fb0c7" />
                      <Text
                        modifiers={[
                          font({ size: 15, weight: "regular" }),
                          foregroundStyle("#d6dce9"),
                        ]}
                      >
                        Settings
                      </Text>
                    </HStack>
                  </Button>

                  <Divider modifiers={[padding({ top: 2 })]} />
                  <HStack
                    spacing={10}
                    modifiers={[
                      padding({
                        top: 10,
                        bottom: 2,
                        leading: 14,
                        trailing: 8,
                      }),
                    ]}
                  >
                    <Text
                      modifiers={[
                        font({ size: 14, weight: "semibold" }),
                        foregroundStyle("#e6f4ff"),
                        frame({ width: 32, height: 32 }),
                        background("#17324a", shapes.circle()),
                      ]}
                    >
                      {initialOf(user.name)}
                    </Text>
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
  panelInner: { flex: 1 },
  header: {
    flexDirection: "row",
    alignItems: "center",
    paddingHorizontal: 18,
    paddingTop: 8,
    paddingBottom: 4,
    minHeight: 52,
  },
  wordmark: { width: 132, height: 38 },
  headerSpacer: { flex: 1 },
  host: { flex: 1 },
});
