import { Redirect, useLocalSearchParams } from "expo-router";
import { useRef, useState } from "react";
import { StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { ChatHeader } from "@/features/chat/components/chat/ChatHeader";
import { ChatThread } from "@/features/chat/components/chat/ChatThread";
import type { ChatListRow } from "@/features/chat/components/chat/chat-rows";
import type { TextInputRef } from "@/ui/SearchField";
import { colors } from "@/ui/theme";

const AT = "2026-12-24T09:30:00Z";
const EXCHANGES = [
  [
    "What's on today?",
    "Three meetings. Standup at 10, a call with Priya at 1, and the board at 4.",
  ],
  [
    "Move the board to tomorrow",
    "Done. It's tomorrow at 4 now, and I told everyone why.",
  ],
  [
    "Draft a note to Priya about the launch",
    "Here's a start:\n\nHi Priya, the launch is on track for Friday. Two things need you before then: the pricing page, and a yes on the email.\n\nWant me to send it?",
  ],
  ["Yes, send it", "Sent. I'll tell you when Priya answers."],
  [
    "Anything I'm forgetting?",
    "Your passport runs out in March, and the renewal takes about six weeks. I can fill in the form tonight if you like.",
  ],
] as const;

const ROWS = EXCHANGES.flatMap(([asked, answered], index): ChatListRow[] => [
  {
    type: "pending",
    id: `asked-${index}`,
    text: asked,
    files: [],
    tool: null,
    failed: false,
    at: AT,
    withPrev: false,
    withNext: false,
  },
  {
    type: "ai",
    id: `answered-${index}`,
    bubbles: [answered],
    timeline: { steps: [], cards: [], progress: null },
    followUps: [],
    streaming: false,
    stopped: false,
    failureLine: null,
    canRetry: false,
    imageUrl: null,
    quote: null,
    pinned: false,
    at: AT,
    isWork: false,
    withPrev: false,
    withNext: false,
  },
]);

const nothing = () => undefined;

/** The chat's thread, header and message box on made-up messages. `?screen=new` shows an empty one. */
export default function ChatPreview() {
  const { screen } = useLocalSearchParams<{ screen?: string }>();
  const [draft, setDraft] = useState("");
  const insets = useSafeAreaInsets();
  const inputRef = useRef<TextInputRef>(null);
  if (!__DEV__) return <Redirect href="/" />;
  return (
    <View style={styles.root}>
      <ChatThread
        rows={screen === "new" ? [] : ROWS}
        topInset={insets.top}
        bottomInset={insets.bottom}
        emptyMode="new"
        draft={draft}
        onChangeDraft={setDraft}
        onSend={() => setDraft("")}
        onStop={nothing}
        onRetry={nothing}
        onFollowUp={setDraft}
        onSuggestion={setDraft}
        busy={false}
        inputRef={inputRef}
      />
      <ChatHeader title="Today" onOpenSidebar={nothing} onNewChat={nothing} />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
});
