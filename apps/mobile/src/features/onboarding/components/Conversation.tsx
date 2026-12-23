import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  Keyboard,
  Pressable,
  StyleSheet,
  useWindowDimensions,
  View,
} from "react-native";
import Animated, {
  FadeInDown,
  FadeOutDown,
  useReducedMotion,
} from "react-native-reanimated";
import {
  FloatingFooter,
  FooterSpacer,
  useFooterSpace,
} from "@/ui/FloatingFooter";
import { useHeaderSpace } from "@/ui/FloatingHeader";
import { useRehearsal } from "../motion";

interface Footer {
  /** A different one leaves as this one arrives. */
  id: string;
  content: ReactNode;
}

type SetFooter = (change: (current: Footer | null) => Footer | null) => void;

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
  useEffect(() => {
    setFooter(() => ({ id, content: children }));
  }, [id, children, setFooter]);
  useEffect(
    () => () => setFooter((current) => (current?.id === id ? null : current)),
    [id, setFooter],
  );
  return null;
}

interface ConversationProps {
  /** What was said before; scrolls up out of the way, and back. */
  history: ReactNode;
  /** Names what is being said now, so the thread settles on it once. */
  stepKey: string;
  /**
   * A question settles under the header with its answers below it. Anything else is the
   * end of the thread, right above what floats there.
   */
  settlesAt: "top" | "end";
  /** Lands a turn that is still arriving. */
  onTap: () => void;
  children: ReactNode;
}

/** One thread from edge to edge: everything said, and what the person can say next. */
export function Conversation({
  history,
  stepKey,
  settlesAt,
  onTap,
  children,
}: ConversationProps) {
  const [footer, setFooter] = useState<Footer | null>(null);
  const isStill = useReducedMotion();
  const { slowness } = useRehearsal();
  const { height } = useWindowDimensions();
  const headerSpace = useHeaderSpace();
  const space = useFooterSpace();
  const scroll = useRef<Animated.ScrollView>(null);
  const settledOn = useRef<string | null>(null);

  const settleAtTop = (y: number) => {
    if (settlesAt !== "top" || settledOn.current === stepKey) return;
    const isFirst = settledOn.current === null;
    settledOn.current = stepKey;
    // The room under the question is only there to scroll into from the next frame.
    requestAnimationFrame(() =>
      scroll.current?.scrollTo({
        y: Math.max(0, y - headerSpace),
        animated: !isFirst && !isStill,
      }),
    );
  };
  const settleAtEnd = () => {
    if (settlesAt !== "end") return;
    const isFirst = settledOn.current === null;
    settledOn.current = stepKey;
    scroll.current?.scrollToEnd({ animated: !isFirst && !isStill });
  };

  return (
    <FooterContext.Provider value={setFooter}>
      <Animated.ScrollView
        ref={scroll}
        testID="onboarding-thread"
        style={styles.thread}
        contentContainerStyle={{ paddingTop: headerSpace }}
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="interactive"
        showsVerticalScrollIndicator={false}
        onContentSizeChange={settleAtEnd}
      >
        <Pressable
          accessible={false}
          onPress={() => {
            Keyboard.dismiss();
            onTap();
          }}
        >
          {history}
          <View
            style={settlesAt === "top" && { minHeight: height - headerSpace }}
            onLayout={({ nativeEvent }) =>
              settleAtTop(nativeEvent.layout.y + headerSpace)
            }
          >
            {children}
            <FooterSpacer {...space} />
          </View>
        </Pressable>
      </Animated.ScrollView>
      <FloatingFooter space={space}>
        {footer ? (
          <Animated.View
            key={footer.id}
            entering={isStill ? undefined : FadeInDown.duration(260 * slowness)}
            exiting={isStill ? undefined : FadeOutDown.duration(160 * slowness)}
          >
            {footer.content}
          </Animated.View>
        ) : null}
      </FloatingFooter>
    </FooterContext.Provider>
  );
}

const styles = StyleSheet.create({ thread: { flex: 1 } });
