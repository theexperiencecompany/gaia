import { type ReactNode, useLayoutEffect, useRef, useState } from "react";
import { Keyboard, Pressable, StyleSheet, View } from "react-native";
import Animated, {
  LayoutAnimationConfig,
  useAnimatedRef,
  useAnimatedStyle,
} from "react-native-reanimated";
import { ArrowDown02Icon } from "@/components/icons";
import { FloatingFooter, useFooterSpace } from "@/ui/FloatingFooter";
import { useHeaderSpace } from "@/ui/FloatingHeader";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { useRestingThread } from "../hooks/useRestingThread";
import { slides, useCue, useMotion } from "../motion";
import { FooterContext, ThreadContext } from "../thread-context";

/** Far enough under its place for what floats to be out of sight. */
const OUT_OF_SIGHT = 160;
/** How long a preview's drag takes, before it lets go. */
const DRAG_MS = 700;

interface Footer {
  id: string;
  content: ReactNode;
}

interface ConversationProps {
  /** Names what is being said now; a new one takes the view. */
  stepKey: string;
  reservedFooter: number;
  /** Lands a turn that is still arriving. */
  onTap: () => void;
  children: ReactNode;
}

/** One thread from edge to edge: everything said, and what the person can say next. */
export function Conversation({
  stepKey,
  reservedFooter,
  onTap,
  children,
}: ConversationProps) {
  const motion = useMotion();
  const headerSpace = useHeaderSpace();
  const space = useFooterSpace();
  const scrollRef = useAnimatedRef<Animated.ScrollView>();
  const { thread, mover, isReading } = useRestingThread({
    scrollRef,
    stepKey,
    headerSpace,
    space,
    reservedFooter,
  });
  const { offset, reveal, floor, clearance } = mover;
  const content = useRef<View>(null);
  // The rows were added before this runs, and are only measured after it.
  useLayoutEffect(() => thread.setContent(content.current), [thread]);
  const [rowPlace] = useState(() => ({
    addRow: thread.addRow,
    offset,
    reveal,
  }));
  const [footer, setFooter] = useState<Footer | null>(null);
  const [footerPlace] = useState(() => ({
    show: (id: string, content: ReactNode) => {
      thread.float(id);
      setFooter({ id, content });
    },
    hide: (id: string) => {
      thread.unfloat(id);
      setFooter((current) => (current?.id === id ? null : current));
    },
  }));
  const threadStyle = useAnimatedStyle(() => ({ minHeight: floor.get() }));
  const clearanceStyle = useAnimatedStyle(() => ({
    height: clearance.get(),
  }));

  useCue("drag", (by) => {
    thread.onDragStart();
    scrollRef.current?.scrollTo({ y: Number(by), animated: true });
    setTimeout(thread.onDragEnd, DRAG_MS);
  });
  useCue("return", thread.returnToRest);

  return (
    <FooterContext.Provider value={footerPlace}>
      <ThreadContext.Provider value={rowPlace}>
        <Animated.ScrollView
          ref={scrollRef}
          testID="onboarding-thread"
          style={styles.thread}
          contentContainerStyle={{ paddingTop: headerSpace }}
          keyboardShouldPersistTaps="handled"
          keyboardDismissMode="interactive"
          showsVerticalScrollIndicator={false}
          scrollEventThrottle={1}
          onLayout={({ nativeEvent }) =>
            thread.onViewport(nativeEvent.layout.height)
          }
          onScrollBeginDrag={thread.onDragStart}
          onScrollEndDrag={({ nativeEvent: { velocity } }) => {
            if (Math.abs(velocity?.y ?? 0) < 0.1) thread.onDragEnd();
          }}
          onMomentumScrollEnd={thread.onDragEnd}
        >
          <Pressable
            accessible={false}
            onPress={() => {
              Keyboard.dismiss();
              onTap();
            }}
          >
            <Animated.View style={threadStyle}>
              <View ref={content} collapsable={false} onLayout={thread.check}>
                {/* What was there when they came is simply there. */}
                <LayoutAnimationConfig skipEntering>
                  {children}
                </LayoutAnimationConfig>
              </View>
              <Animated.View style={clearanceStyle} />
            </Animated.View>
          </Pressable>
        </Animated.ScrollView>
      </ThreadContext.Provider>
      <FloatingFooter space={space} onResize={thread.onFooter}>
        {isReading ? (
          <View style={styles.back} pointerEvents="box-none">
            <GlassIconButton
              icon={ArrowDown02Icon}
              size={38}
              iconSize={18}
              onPress={thread.returnToRest}
              accessibilityLabel="Back to the question"
              testID="onboarding-back-to-question"
            />
          </View>
        ) : null}
        {footer ? (
          <Animated.View
            key={footer.id}
            entering={slides(motion, "in", OUT_OF_SIGHT)}
            exiting={slides(motion, "out", OUT_OF_SIGHT)}
          >
            {footer.content}
          </Animated.View>
        ) : null}
      </FloatingFooter>
    </FooterContext.Provider>
  );
}

const styles = StyleSheet.create({
  thread: { flex: 1 },
  back: {
    position: "absolute",
    left: 0,
    right: 0,
    bottom: "100%",
    paddingBottom: 12,
    alignItems: "center",
  },
});
