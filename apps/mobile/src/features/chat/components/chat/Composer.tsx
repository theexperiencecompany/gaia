import { type RefObject, useState } from "react";
import { Pressable, TextInput, View } from "react-native";
import { toast } from "sonner-native";
import {
  ArrowUp02Icon,
  PlusSignIcon,
  StopIcon,
  ToolsIcon,
} from "@/components/icons";
import { pickFiles, pickPhotos, takePhoto } from "@/features/chat/attachments";
import { useDraftStore } from "@/features/chat/draft-store";
import { GlassSurface } from "@/ui/glass";
import { haptics } from "@/ui/haptics";
import { SystemMenu } from "@/ui/SystemMenu";
import { fonts, themedStyles, useColors, useThemeName } from "@/ui/theme";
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

const MIN_INPUT = 44;
const MAX_INPUT = 160;
const BUTTON = 36;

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
  const colors = useColors();
  const styles = useStyles();
  const theme = useThemeName();
  const [inputHeight, setInputHeight] = useState(MIN_INPUT);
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
      <GlassSurface
        style={styles.glass}
        // Clear glass over a white page is white: light tints it the message box's grey.
        tintColor={theme === "light" ? colors.bubble : undefined}
        fallbackColor={theme === "light" ? colors.bubble : undefined}
      >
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
        <TextInput
          ref={inputRef}
          testID="composer-input"
          accessibilityLabel="Message GAIA"
          value={value}
          onChangeText={onChangeText}
          placeholder="What can I do for you today?"
          placeholderTextColor={colors.textMuted}
          multiline
          selectionColor={colors.accent}
          cursorColor={colors.accent}
          onContentSizeChange={({ nativeEvent }) =>
            setInputHeight(
              Math.min(
                MAX_INPUT,
                Math.max(MIN_INPUT, nativeEvent.contentSize.height + 4),
              ),
            )
          }
          style={[styles.input, { height: inputHeight }]}
        />
        <View style={styles.controls}>
          <SystemMenu
            accessibilityLabel="Attach"
            trigger={
              <View style={styles.button}>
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
            style={({ pressed }) => [styles.button, pressed && styles.pressed]}
          >
            <ToolsIcon size={20} color={colors.textSecondary} />
          </Pressable>
          <View style={styles.spacer} />
          <Pressable
            testID={showStop ? "composer-stop-button" : "composer-send-button"}
            accessibilityRole="button"
            accessibilityLabel={showStop ? "Stop generating" : "Send message"}
            accessibilityState={{ disabled: !showStop && !canSend }}
            disabled={!showStop && !canSend}
            onPress={() => {
              if (showStop) {
                haptics.medium();
                onStop();
                return;
              }
              haptics.tap();
              onSend();
            }}
            style={({ pressed }) => [
              styles.button,
              !showStop && canSend && styles.ready,
              pressed && styles.pressed,
            ]}
          >
            {showStop ? (
              <StopIcon size={16} color={colors.text} />
            ) : (
              <ArrowUp02Icon
                size={20}
                color={canSend ? colors.onAccent : colors.textMuted}
              />
            )}
          </Pressable>
        </View>
      </GlassSurface>
      <ToolPicker
        isOpen={isPickingTool}
        onClose={() => setIsPickingTool(false)}
        onPick={setTool}
      />
    </>
  );
}

const useStyles = themedStyles((colors) => ({
  glass: { borderRadius: 28, borderCurve: "continuous", overflow: "hidden" },
  input: {
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 17,
    lineHeight: 23,
    paddingHorizontal: 18,
    paddingTop: 14,
    paddingBottom: 4,
    margin: 0,
  },
  tool: { paddingHorizontal: 14, paddingTop: 14 },
  spacer: { flex: 1 },
  controls: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    paddingHorizontal: 10,
    paddingTop: 4,
    paddingBottom: 10,
  },
  button: {
    width: BUTTON,
    height: BUTTON,
    borderRadius: BUTTON / 2,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.surfaceStrong,
  },
  ready: { backgroundColor: colors.accent },
  pressed: { opacity: 0.8, transform: [{ scale: 0.95 }] },
}));
