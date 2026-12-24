import type { ApprovalRequestData } from "@gaia/shared/chat/approvals";
import { type RefObject, useState } from "react";
import { Pressable, StyleSheet, type TextInput, View } from "react-native";
import { toast } from "sonner-native";
import { PlusSignIcon, StopIcon, ToolsIcon } from "@/components/icons";
import { pickFiles, pickPhotos, takePhoto } from "@/features/chat/attachments";
import { useDraftStore } from "@/features/chat/draft-store";
import { AskPanel } from "@/features/chat/gaia/AskPanel";
import { type Decide, useAnswer } from "@/features/chat/gaia/asks";
import { GaiaSlot, SLOT_SIZES } from "@/features/chat/gaia/slots";
import { haptics } from "@/ui/haptics";
import { MessageBox, SendButton } from "@/ui/MessageBox";
import { messageBoxButton } from "@/ui/message-box-button";
import { SystemMenu } from "@/ui/SystemMenu";
import { colors } from "@/ui/theme";
import { Unfold } from "@/ui/Unfold";
import { AttachmentStrip } from "./AttachmentStrip";
import { ReplyStrip } from "./ReplyStrip";
import { ToolChip } from "./ToolChip";
import { ToolPicker } from "./ToolPicker";

export interface ComposerProps {
  value: string;
  onChangeText: (text: string) => void;
  onSend: () => void;
  onStop: () => void;
  busy: boolean;
  inputRef?: RefObject<TextInput | null>;
  /** The approvals GAIA waits for; the box asks the first of them instead. */
  /** Where the caret is in the message. */
  onCaretAt?: (index: number) => void;
  asks: readonly ApprovalRequestData[];
  onDecide: Decide;
}

const orSay = (pick: () => Promise<void>) => () =>
  void pick().catch(() => toast.error("Couldn't open that"));

const ATTACH = [
  {
    id: "attach",
    items: [
      {
        label: "Photos",
        icon: "Image02Icon",
        onPress: orSay(pickPhotos),
      },
      { label: "Camera", icon: "Camera01Icon", onPress: orSay(takePhoto) },
      { label: "Files", icon: "Folder02Icon", onPress: orSay(pickFiles) },
    ],
  },
] as const;

/** Web's composer in glass: the message over a row of controls. */
export function Composer({
  value,
  onChangeText,
  onSend,
  onStop,
  busy,
  inputRef,
  onCaretAt,
  asks,
  onDecide,
}: ComposerProps) {
  const ask = asks.at(0);
  const answer = useAnswer(ask, onDecide);
  const replyTo = useDraftStore((state) => state.replyTo);
  const setReplyTo = useDraftStore((state) => state.setReplyTo);
  const attachments = useDraftStore((state) => state.attachments);
  const tool = useDraftStore((state) => state.tool);
  const setTool = useDraftStore((state) => state.setTool);
  const [isPickingTool, setIsPickingTool] = useState(false);
  const hasContent =
    value.trim().length > 0 || attachments.length > 0 || tool !== null;
  const canSend =
    hasContent && attachments.every(({ uploaded }) => uploaded !== null);
  const showStop = busy && !hasContent;

  return (
    <>
      <Unfold isOpen={ask !== undefined}>
        <View style={styles.leaning} />
      </Unfold>
      {ask ? (
        <View pointerEvents="none" style={styles.gaia}>
          <GaiaSlot name="ask" />
        </View>
      ) : null}
      <MessageBox
        inputRef={inputRef}
        testID="composer-input"
        accessibilityLabel="Message GAIA"
        value={ask ? answer.change : value}
        onChangeText={ask ? answer.write : onChangeText}
        onSelectionChange={({ nativeEvent }) =>
          onCaretAt?.(nativeEvent.selection.start)
        }
        placeholder={
          ask ? "Or tell me what to change" : "What can I do for you today?"
        }
        above={
          <>
            <Unfold isOpen={answer.words !== undefined}>
              {answer.words ? (
                <AskPanel
                  words={answer.words}
                  more={asks.length - 1}
                  isSending={answer.isSending}
                  onYes={answer.sayYes}
                  onNo={answer.sayNo}
                />
              ) : null}
            </Unfold>
            {replyTo && !ask && (
              <ReplyStrip replyTo={replyTo} onClear={() => setReplyTo(null)} />
            )}
            {ask ? null : <AttachmentStrip />}
            {tool && !ask && (
              <View style={styles.tool}>
                <ToolChip
                  name={tool.name}
                  category={tool.category}
                  onRemove={() => setTool(null)}
                />
              </View>
            )}
          </>
        }
        controls={
          ask ? (
            <>
              <View style={styles.spacer} />
              <SendButton
                testID="ask-change-button"
                isReady={answer.change.trim().length > 0 && !answer.isSending}
                onPress={answer.sendChange}
              />
            </>
          ) : (
            <>
              <SystemMenu
                accessibilityLabel="Attach"
                trigger={
                  <View style={messageBoxButton.round}>
                    <PlusSignIcon size={20} color={colors.textSecondary} />
                  </View>
                }
                sections={ATTACH}
              />
              <Pressable
                testID="composer-tools-button"
                accessibilityRole="button"
                accessibilityLabel="Choose a tool"
                onPress={() => {
                  haptics.tap();
                  setIsPickingTool(true);
                }}
                style={({ pressed }) => [
                  messageBoxButton.round,
                  pressed && messageBoxButton.pressed,
                ]}
              >
                <ToolsIcon size={20} color={colors.textSecondary} />
              </Pressable>
              <View style={styles.spacer} />
              {showStop ? (
                <Pressable
                  testID="composer-stop-button"
                  accessibilityRole="button"
                  accessibilityLabel="Stop generating"
                  onPress={() => {
                    haptics.medium();
                    onStop();
                  }}
                  style={({ pressed }) => [
                    messageBoxButton.round,
                    pressed && messageBoxButton.pressed,
                  ]}
                >
                  <StopIcon size={16} color={colors.text} />
                </Pressable>
              ) : (
                <SendButton
                  testID="composer-send-button"
                  isReady={canSend}
                  onPress={onSend}
                />
              )}
            </>
          )
        }
      />
      <ToolPicker
        isOpen={isPickingTool}
        onClose={() => setIsPickingTool(false)}
        onPick={setTool}
      />
    </>
  );
}

const styles = StyleSheet.create({
  tool: { paddingHorizontal: 14, paddingTop: 14 },
  spacer: { flex: 1 },
  // GAIA leans over the box's edge by half; the thread keeps clear of it.
  leaning: { height: SLOT_SIZES.ask / 2 },
  gaia: { alignItems: "center", height: 0, top: -SLOT_SIZES.ask / 2 },
});
