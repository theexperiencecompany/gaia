import { SymbolView } from "expo-symbols";
import type { RefObject } from "react";
import { useState } from "react";
import { Pressable, StyleSheet, TextInput, View } from "react-native";
import { useDraftStore } from "@/features/chat/draft-store";
import { GlassSurface } from "@/ui/glass";
import { haptics } from "@/ui/haptics";
import { colors, fonts, radii } from "@/ui/theme";
import { ReplyStrip } from "./ReplyStrip";

export interface ComposerProps {
  value: string;
  onChangeText: (text: string) => void;
  onSend: () => void;
  onStop: () => void;
  busy: boolean;
  inputRef?: RefObject<TextInput | null>;
}

/**
 * Floating Liquid Glass composer: growing multiline input plus a round
 * send / stop control docked at the bottom of the chat.
 */
export function Composer({
  value,
  onChangeText,
  onSend,
  onStop,
  busy,
  inputRef,
}: ComposerProps) {
  const [inputHeight, setInputHeight] = useState(40);
  const replyTo = useDraftStore((state) => state.replyTo);
  const setReplyTo = useDraftStore((state) => state.setReplyTo);
  const canSend = value.trim().length > 0;
  const showStop = busy && !canSend;

  return (
    <GlassSurface
      glassStyle="regular"
      style={styles.glass}
      fallbackColor="rgba(39,39,42,0.9)"
    >
      {replyTo && (
        <ReplyStrip replyTo={replyTo} onClear={() => setReplyTo(null)} />
      )}
      <View style={styles.row}>
        <TextInput
          ref={inputRef}
          testID="composer-input"
          accessibilityLabel="Message GAIA"
          value={value}
          onChangeText={onChangeText}
          placeholder="Message GAIA"
          placeholderTextColor={colors.textMuted}
          multiline
          selectionColor={colors.accent}
          cursorColor={colors.accent}
          onContentSizeChange={(event) => {
            const next = Math.min(
              118,
              Math.max(40, event.nativeEvent.contentSize.height + 4),
            );
            setInputHeight(next);
          }}
          style={[styles.input, { height: inputHeight }]}
        />
        {showStop ? (
          <Pressable
            testID="composer-stop-button"
            accessibilityRole="button"
            accessibilityLabel="Stop generating"
            onPress={() => {
              haptics.medium();
              onStop();
            }}
            style={({ pressed }) => [pressed && styles.pressed]}
          >
            <GlassSurface
              glassStyle="clear"
              interactive
              style={styles.stopButton}
              fallbackColor="rgba(255,255,255,0.14)"
            >
              <SymbolView name="stop.fill" size={13} tintColor={colors.text} />
            </GlassSurface>
          </Pressable>
        ) : (
          <Pressable
            testID="composer-send-button"
            accessibilityRole="button"
            accessibilityLabel="Send message"
            accessibilityState={{ disabled: !canSend }}
            disabled={!canSend}
            onPress={() => {
              if (!canSend) return;
              haptics.tap();
              onSend();
            }}
            style={({ pressed }) => [pressed && styles.pressed]}
          >
            <View
              style={[styles.sendButton, canSend && styles.sendButtonActive]}
            >
              <SymbolView
                name="arrow.up"
                size={17}
                tintColor={canSend ? "#02060c" : colors.textMuted}
                weight="bold"
              />
            </View>
          </Pressable>
        )}
      </View>
    </GlassSurface>
  );
}

const styles = StyleSheet.create({
  glass: {
    borderRadius: 28,
    overflow: "hidden",
  },
  row: {
    flexDirection: "row",
    alignItems: "flex-end",
    gap: 6,
    paddingLeft: 18,
    paddingRight: 8,
    paddingVertical: 8,
  },
  input: {
    flex: 1,
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 22,
    paddingTop: 9,
    paddingBottom: 9,
    paddingRight: 4,
    margin: 0,
  },
  sendButton: {
    width: 38,
    height: 38,
    borderRadius: 19,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: "rgba(255,255,255,0.08)",
    marginBottom: 1,
  },
  sendButtonActive: {
    backgroundColor: colors.accent,
  },
  stopButton: {
    width: 38,
    height: 38,
    borderRadius: 19,
    alignItems: "center",
    justifyContent: "center",
    overflow: "hidden",
    marginBottom: 1,
  },
  pressed: { opacity: 0.8, transform: [{ scale: 0.95 }] },
  // Extra bottom margin keeps the composer off the home indicator on devices.
  root: { borderRadius: radii.pill },
});
