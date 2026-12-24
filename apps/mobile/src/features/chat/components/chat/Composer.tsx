import { type RefObject, useState } from "react";
import { Pressable, StyleSheet, type TextInput, View } from "react-native";
import { toast } from "sonner-native";
import { PlusSignIcon, StopIcon, ToolsIcon } from "@/components/icons";
import { pickFiles, pickPhotos, takePhoto } from "@/features/chat/attachments";
import { useDraftStore } from "@/features/chat/draft-store";
import { haptics } from "@/ui/haptics";
import { MessageBox, SendButton } from "@/ui/MessageBox";
import { useMessageBoxButton } from "@/ui/message-box-button";
import { SystemMenu } from "@/ui/SystemMenu";
import { useColors } from "@/ui/theme";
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
}: ComposerProps) {
  const messageBoxButton = useMessageBoxButton();
  const colors = useColors();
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
      <MessageBox
        inputRef={inputRef}
        testID="composer-input"
        accessibilityLabel="Message GAIA"
        value={value}
        onChangeText={onChangeText}
        placeholder="What can I do for you today?"
        above={
          <>
            {replyTo && (
              <ReplyStrip replyTo={replyTo} onClear={() => setReplyTo(null)} />
            )}
            <AttachmentStrip />
            {tool && (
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
});
