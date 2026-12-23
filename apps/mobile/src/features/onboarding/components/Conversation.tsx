import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Keyboard, Pressable, StyleSheet, View } from "react-native";
import Animated, { Keyframe, useAnimatedStyle } from "react-native-reanimated";
import { ArrowDown02Icon } from "@/components/icons";
import {
  FloatingFooter,
  FooterSpacer,
  useFooterSpace,
} from "@/ui/FloatingFooter";
import { useHeaderSpace } from "@/ui/FloatingHeader";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { useRestingThread } from "../hooks/useRestingThread";
import { EASE_OUT, SETTLE, useCue, useMotion } from "../motion";
import { CanStartContext, ThreadContext } from "./ThreadRow";

/** The glass of the message box is never drawn if it starts out invisible, so it only slides. */
const RISES = new Keyframe({
  0: { transform: [{ translateY: 140 }] },
  100: { transform: [{ translateY: 0 }], easing: SETTLE },
});
const SINKS = new Keyframe({
  0: { transform: [{ translateY: 0 }] },
  100: { transform: [{ translateY: 160 }], easing: EASE_OUT },
});

interface Footer {
  /** A different one leaves as this one arrives. */
  id: string;
  content: ReactNode;
}

type SetFooter = (change: (current: Footer | null) => Footer | null) => void;

export const OWN_WORDS_FOOTER = "own-words";

const FooterContext = createContext<SetFooter>(() => undefined);

/** What floats at the end of the conversation while this is part of it. */
export function ConversationFooter({
  id,
  children,
}: {
  id: string;
  children: ReactNode;
}) {
  const setFooter = useContext(FooterContext);
  // Before the thread hears its rows changed, so it knows why.
  useLayoutEffect(() => {
    setFooter(() => ({ id, content: children }));
  }, [id, children, setFooter]);
  useLayoutEffect(
    () => () => setFooter((current) => (current?.id === id ? null : current)),
    [id, setFooter],
  );
  return null;
}

interface ConversationProps {
  /** What was said before. */
  history: ReactNode;
  /** Names what is being said now; a new one takes the view. */
  stepKey: string;
  /** After the questions the thread reads as one, so the view may start anywhere in it. */
  mayStartInHistory: boolean;
  reservedFooter: number;
  /** Lands a turn that is still arriving. */
  onTap: () => void;
  children: ReactNode;
}

/** One thread from edge to edge: everything said, and what the person can say next. */
export function Conversation({
  history,
  stepKey,
  mayStartInHistory,
  reservedFooter,
  onTap,
  children,
}: ConversationProps) {
  const [footer, setFooterState] = useState<Footer | null>(null);
  const shown = useRef<Footer | null>(null);
  const isWriting = useRef(false);
  const setFooter = useCallback<SetFooter>((change) => {
    shown.current = change(shown.current);
    isWriting.current = shown.current?.id === OWN_WORDS_FOOTER;
    setFooterState(shown.current);
  }, []);
  const { isStill, slowness } = useMotion();
  const headerSpace = useHeaderSpace();
  const space = useFooterSpace();
  const thread = useRestingThread({
    stepKey,
    headerSpace,
    space,
    reservedFooter,
    isWriting,
  });
  const { tail, register, topOf, veilLine, scrollRef } = thread;
  const tailStyle = useAnimatedStyle(() => ({ height: tail.get() }));

  useCue("drag", (by) => {
    thread.onDragStart();
    scrollRef.current?.scrollTo({ y: Number(by), animated: true });
    setTimeout(thread.onDragEnd, 700);
  });
  useCue("return", thread.returnToRest);

  return (
    <FooterContext.Provider value={setFooter}>
      <ThreadContext.Provider value={{ register, topOf, veilLine }}>
        <Animated.ScrollView
          ref={scrollRef}
          testID="onboarding-thread"
          style={styles.thread}
          contentContainerStyle={{ paddingTop: headerSpace }}
          keyboardShouldPersistTaps="handled"
          keyboardDismissMode="interactive"
          showsVerticalScrollIndicator={false}
          scrollEventThrottle={16}
          onLayout={thread.onViewport}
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
            <View
              ref={thread.contentRef}
              collapsable={false}
              onLayout={thread.onContentResize}
            >
              <CanStartContext.Provider value={mayStartInHistory}>
                {history}
              </CanStartContext.Provider>
              {children}
            </View>
            <Animated.View style={tailStyle} />
            <FooterSpacer {...space} />
          </Pressable>
        </Animated.ScrollView>
      </ThreadContext.Provider>
      <FloatingFooter space={space} onResize={thread.onContentResize}>
        {thread.isReading ? (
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
            entering={isStill ? undefined : RISES.duration(300 * slowness)}
            exiting={isStill ? undefined : SINKS.duration(200 * slowness)}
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
