import {
  Redirect,
  useIsFocused,
  useLocalSearchParams,
  useRouter,
} from "expo-router";
import { useRef, useState } from "react";
import { FlatList, Pressable, Text } from "react-native";
import { SafeAreaView } from "@/components/safe-area-view";
import { ChatStage } from "@/features/chat/components/chat/ChatStage";
import { withWorkingLine } from "@/features/chat/components/chat/chat-rows";
import {
  CHAT_STATES,
  type ChatStateName,
  isChatState,
} from "@/features/chat/dev/chat-states";
import {
  isNewChatState,
  madeUpNewChat,
  NEW_CHAT_STATES,
  type NewChatStateName,
} from "@/features/chat/dev/new-chat-states";
import { useMadeUpChat } from "@/features/chat/dev/useMadeUpChat";
import { tapOnFirstChip } from "@/features/chat/gaia/first-chat";
import { useMyMascot } from "@/features/mascot/hooks/useMyMascot";
import { takeLeftPlace } from "@/features/mascot/left-place";
import { DEV_SCREENS } from "@/lib/constants";
import type { TextInputRef } from "@/ui/SearchField";
import { fonts, themedStyles } from "@/ui/theme";

type StateName = ChatStateName | NewChatStateName;

function MadeUpChat({ state }: { state: StateName }) {
  const router = useRouter();
  const mascot = useMyMascot();
  const [gaiaFrom] = useState(takeLeftPlace);
  const isInFront = useIsFocused();
  const [draft, setDraft] = useState("");
  const inputRef = useRef<TextInputRef>(null);
  const { moment, isBusy, send, stop, decide } = useMadeUpChat(
    isNewChatState(state) ? undefined : state,
  );
  // Picked once: the suggestions are shuffled anew each time.
  const [newChat] = useState(() =>
    madeUpNewChat(isNewChatState(state) ? state : undefined, (key) => {
      if (key === "set_up_gaia") router.push("/wardrobe");
      else inputRef.current?.focus();
    }),
  );
  return (
    <ChatStage
      rows={withWorkingLine([...moment.rows], moment.working ?? null)}
      emptyMode="new"
      draft={draft}
      onChangeDraft={setDraft}
      onSend={() => {
        send(draft.trim());
        setDraft("");
      }}
      onStop={stop}
      onReload={() => undefined}
      onRetry={() => send("Try again")}
      onFollowUp={(action) => {
        if (tapOnFirstChip(action, moment.rows) === "send") send(action);
        else inputRef.current?.focus();
      }}
      onSuggestion={setDraft}
      busy={isBusy}
      inputRef={inputRef}
      asks={moment.asks ?? []}
      onDecide={decide}
      newChat={newChat}
      mascot={mascot}
      activity={moment.activity}
      gaiaFrom={gaiaFrom}
      isGaiaAlive={isInFront}
      onOpenWardrobe={() => router.push("/wardrobe")}
      onOpenSidebar={() => router.replace("/dev/chat")}
      onNewChat={() => router.replace("/dev/chat?state=new-day")}
    />
  );
}

/** The chat on made-up messages, one state at a time: `?state=turn`, or a list of them all. The chats button goes back to it. */
export default function ChatPreview() {
  const styles = useStyles();
  const router = useRouter();
  const { state } = useLocalSearchParams<{ state?: string }>();
  if (!DEV_SCREENS) return <Redirect href="/" />;
  if (isChatState(state) || isNewChatState(state))
    return <MadeUpChat key={state} state={state} />;
  return (
    <SafeAreaView style={styles.page}>
      <FlatList
        contentContainerStyle={styles.list}
        data={[...Object.keys(CHAT_STATES), ...Object.keys(NEW_CHAT_STATES)]}
        keyExtractor={(name) => name}
        renderItem={({ item }) => (
          <Pressable
            accessibilityRole="link"
            onPress={() => router.replace(`/dev/chat?state=${item}`)}
            style={styles.row}
          >
            <Text style={styles.name}>{item}</Text>
          </Pressable>
        )}
      />
    </SafeAreaView>
  );
}

const useStyles = themedStyles((colors) => ({
  page: { flex: 1, backgroundColor: colors.bg },
  list: { padding: 16, gap: 8 },
  row: { padding: 14, borderRadius: 14, backgroundColor: colors.surface },
  name: { color: colors.text, fontFamily: fonts.medium, fontSize: 16 },
}));
