import { type ReactNode, useLayoutEffect, useRef, useState } from "react";
import { Pressable, StyleSheet, View } from "react-native";
import Animated, {
  LayoutAnimationConfig,
  useAnimatedRef,
  useAnimatedStyle,
  useSharedValue,
} from "react-native-reanimated";
import { ArrowDown02Icon } from "@/components/icons";
import { FloatingFooter, useFooterSpace } from "@/ui/FloatingFooter";
import { useHeaderSpace } from "@/ui/FloatingHeader";
import { GlassIconButton } from "@/ui/GlassIconButton";
import type { TextInputRef } from "@/ui/SearchField";
import { useRestingThread } from "../hooks/useRestingThread";
import { appears, fadesOut, useMotion } from "../motion";
import type { OwnWordsPrompt } from "../own-words-prompt";
import { useCue } from "../rehearsal";
import { OWN_WORDS_FOOTER } from "../resting-thread";
import { FooterContext, ThreadContext, type Writing } from "../thread-context";
import { WritingBox } from "./WritingBox";

/** How long a preview's drag takes, before it lets go. */
const DRAG_MS = 700;

interface Footer {
  id: string;
  content: ReactNode;
}

interface ConversationProps {
  /** Names what is being said now; a new one takes the view. */
  stepKey: string;
  /** What the message box asks for when it is opened. */
  prompt: OwnWordsPrompt;
  reservedFooter: number;
  /** Lands a turn that is still arriving. */
  onTap: () => void;
  children: ReactNode;
}

/** One thread from edge to edge: everything said, and what the person can say next. */
export function Conversation({
  stepKey,
  prompt,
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
  const [writing, setWriting] = useState<Writing | null>(null);
  const input = useRef<TextInputRef>(null);
  const [footerPlace] = useState(() => ({
    show: (id: string, content: ReactNode) => {
      thread.float(id);
      setFooter({ id, content });
    },
    hide: (id: string) => {
      thread.unfloat(id);
      setFooter((current) => (current?.id === id ? null : current));
    },
    write: (next: Writing) => {
      thread.float(OWN_WORDS_FOOTER);
      setWriting(next);
    },
    stopWriting: () => {
      thread.unfloat(OWN_WORDS_FOOTER);
      setWriting(null);
    },
    bringKeyboard: () => input.current?.focus(),
  }));
  // The button is never up with the keyboard, so it stays where it is and is uncovered.
  const onGround = useSharedValue(0);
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

  const wayBack = isReading ? (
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
  ) : null;

  return (
    <FooterContext.Provider value={footerPlace}>
      <ThreadContext.Provider value={rowPlace}>
        <Animated.ScrollView
          ref={scrollRef}
          testID="onboarding-thread"
          style={styles.thread}
          contentContainerStyle={{ paddingTop: headerSpace }}
          keyboardShouldPersistTaps="handled"
          // Else a tap is lost whenever the thread moves under it: React Native gives the touch
          // to a scroll view that scrolls, also when the app scrolls it.
          disableScrollViewPanResponder
          // Else the end of a finger's own drag is a tap on what it started on.
          onMoveShouldSetResponder={thread.isBeingDragged}
          keyboardDismissMode="interactive"
          showsVerticalScrollIndicator={false}
          scrollEventThrottle={1}
          onLayout={({ nativeEvent }) =>
            thread.onViewport(nativeEvent.layout.height)
          }
          onScrollBeginDrag={thread.onDragStart}
          onScrollEndDrag={({ nativeEvent: { velocity } }) => {
            thread.onLetGo();
            if (Math.abs(velocity?.y ?? 0) < 0.1) thread.onDragEnd();
          }}
          onMomentumScrollEnd={thread.onDragEnd}
        >
          <Pressable
            accessible={false}
            onPress={() => {
              thread.putKeyboardAway();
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
      <FloatingFooter
        space={{ ...space, lift: onGround }}
        onResize={thread.onFooter}
      >
        {writing ? null : wayBack}
        {footer ? (
          <Animated.View
            key={footer.id}
            entering={appears(motion)}
            exiting={fadesOut(motion)}
          >
            {footer.content}
          </Animated.View>
        ) : null}
      </FloatingFooter>
      <WritingBox
        prompt={prompt}
        writing={writing}
        inputRef={input}
        space={space}
        onResize={thread.onBox}
        onPutAway={thread.putKeyboardAway}
        wasPutAway={thread.wasKeyboardPutAway}
      >
        {writing ? wayBack : null}
      </WritingBox>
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
