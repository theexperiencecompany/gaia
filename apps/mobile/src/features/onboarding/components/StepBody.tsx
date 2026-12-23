import {
  selectPaceDone,
  usePaceStore,
} from "@gaia/shared/onboarding/state/paceStore";
import { type ReactNode, useRef } from "react";
import { Keyboard, Pressable, ScrollView, StyleSheet } from "react-native";

interface StepBodyProps {
  /** Names GAIA's latest turn, which lands before the tray shows. A tap lands it at once. */
  revealKey: string;
  children: ReactNode;
  tray: ReactNode;
}

/** One step: GAIA's side above, the person's below. */
export function StepBody({ revealKey, children, tray }: StepBodyProps) {
  const hasLanded = usePaceStore(selectPaceDone(revealKey));
  const scroll = useRef<ScrollView>(null);
  return (
    <>
      <ScrollView
        ref={scroll}
        style={styles.thread}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        showsVerticalScrollIndicator={false}
        onContentSizeChange={() => scroll.current?.scrollToEnd()}
        onLayout={() => scroll.current?.scrollToEnd({ animated: false })}
      >
        <Pressable
          accessible={false}
          style={styles.turns}
          onPress={() => {
            Keyboard.dismiss();
            usePaceStore.getState().markDone(revealKey);
          }}
        >
          {children}
        </Pressable>
      </ScrollView>
      {hasLanded ? tray : null}
    </>
  );
}

const styles = StyleSheet.create({
  thread: { flex: 1 },
  content: { flexGrow: 1 },
  turns: { flexGrow: 1, gap: 12, paddingVertical: 16 },
});
