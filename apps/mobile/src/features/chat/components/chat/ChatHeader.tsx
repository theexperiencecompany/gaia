import { Button, Host, HStack, Image, Spacer, VStack } from "@expo/ui/swift-ui";
import {
  accessibilityIdentifier,
  accessibilityLabel,
  buttonStyle,
  controlSize,
  frame,
  padding,
} from "@expo/ui/swift-ui/modifiers";
import { LinearGradient } from "expo-linear-gradient";
import { StyleSheet, Text, View } from "react-native";
import { GlassSurface } from "@/ui/glass";
import { colors, fonts, layout, radii } from "@/ui/theme";

interface ChatHeaderProps {
  title: string | null;
  topInset: number;
  onOpenSidebar: () => void;
  onNewChat: () => void;
}

/** Floating glass chrome above the thread: native glass toolbar buttons, title pill. */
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
        colors={[
          "rgba(17,17,17,0.96)",
          "rgba(17,17,17,0.72)",
          "rgba(17,17,17,0)",
        ]}
        locations={[0, 0.55, 1]}
        style={[styles.fade, { height: topInset + layout.headerHeight + 30 }]}
      />
      <Host
        style={styles.host}
        colorScheme="dark"
        seedColor={colors.accent}
        pointerEvents="box-none"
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
            spacing={0}
            modifiers={[
              padding({ horizontal: 12 }),
              frame({ maxWidth: 10000, alignment: "leading" }),
            ]}
          >
            <Button
              onPress={onOpenSidebar}
              modifiers={[
                buttonStyle("glass"),
                controlSize("regular"),
                accessibilityLabel("Open chat history"),
                accessibilityIdentifier("chat-menu-button"),
              ]}
            >
              <Image
                systemName="line.3.horizontal"
                size={17}
                color={colors.text}
              />
            </Button>
            <Spacer />
            <Button
              onPress={onNewChat}
              modifiers={[
                buttonStyle("glass"),
                controlSize("regular"),
                accessibilityLabel("New chat"),
                accessibilityIdentifier("chat-new-button"),
              ]}
            >
              <Image
                systemName="square.and.pencil"
                size={17}
                color={colors.text}
              />
            </Button>
          </HStack>
        </VStack>
      </Host>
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
  },
  fade: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
  },
  host: {
    height: layout.headerHeight,
  },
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
