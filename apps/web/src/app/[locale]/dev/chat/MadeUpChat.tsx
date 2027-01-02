"use client";

import { TextArea } from "@heroui/react";
import {
  DEFAULT_MASCOT,
  type MascotLook,
  OUTFITS,
} from "@shared/mascot/options";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { MessageScrollerProvider } from "@/components/ui/message-scroller";
import type { UserInfo } from "@/features/auth/api/authApi";
import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { ChatLayout } from "@/features/chat/components/interface/layouts/ChatLayout";
import { ChatTranscript } from "@/features/chat/components/interface/layouts/ChatTranscript";
import { GaiaStage } from "@/features/chat/gaia/GaiaStage";
import { useLiveConversationStore } from "@/features/chat/live/liveConversationStore";
import { useTemporaryChatStore } from "@/features/chat/live/temporaryChat";
import DummyComposer from "@/features/landing/components/demo/DummyComposer";
import { useIsMobile } from "@/hooks/ui/useMobile";
import { setThemePreference, useTheme } from "@/lib/theme/theme";
import { useChatStore } from "@/stores/chatStore";
import { useComposerTextActions, useInputText } from "@/stores/composerStore";
import { CHAT_STATES, type ChatMoment, type ChatState } from "./states";
import { usePlay } from "./usePlay";

const CONVERSATION = "made-up-chat";
const nothing = () => undefined;
const NO_DROPS = {
  onDragEnter: nothing,
  onDragOver: nothing,
  onDragLeave: nothing,
  onDrop: nothing,
};
const GROUPS = ["Reply", "Layout", "Tools", "New chat", "Temporary"] as const;

interface NamedLook {
  label: string;
  look: MascotLook;
}
const LOOKS: readonly NamedLook[] = [
  { label: "Plain", look: DEFAULT_MASCOT },
  { label: "Pixel eyes", look: { ...DEFAULT_MASCOT, eye_style: "pixel" } },
  ...["Cosy", "Festival", "Forest spirit", "Angel", "Undercover"].flatMap(
    (name) =>
      OUTFITS.flatMap(({ label, ...outfit }) =>
        label === name
          ? [{ label, look: { ...DEFAULT_MASCOT, ...outfit } }]
          : [],
      ),
  ),
];

/** A client no request goes through, with a made-up user signed in. */
const madeUpClient = () =>
  new QueryClient({
    defaultOptions: { queries: { enabled: false, retry: false } },
  });

const wear = (client: QueryClient, look: MascotLook) =>
  client.setQueryData(CURRENT_USER_QUERY_KEY, {
    name: "Ada Lovelace",
    email: "ada@example.com",
    picture: "",
    mascot: look,
  } as UserInfo);

/** Put the moment where the chat reads it: the stores the server's events fill. */
function useMoment({ view, draft, temporary }: ChatMoment) {
  const { setInputText } = useComposerTextActions();
  useLayoutEffect(() => {
    useChatStore.getState().setActiveConversationId(view ? CONVERSATION : null);
    if (view)
      useLiveConversationStore
        .getState()
        .mirror(CONVERSATION, { view, sends: {}, olderBefore: null });
  }, [view]);
  useLayoutEffect(() => {
    useTemporaryChatStore.setState({
      chat:
        temporary && view
          ? {
              id: CONVERSATION,
              kind: temporary,
              isOnServer: true,
              isOver: false,
            }
          : null,
      next: temporary && !view ? temporary : null,
    });
    return () => useTemporaryChatStore.setState({ chat: null, next: null });
  }, [temporary, view]);
  useEffect(() => {
    if (draft !== undefined) setInputText(draft);
  }, [draft, setInputText]);
}

function NewChat({
  opening,
  temporary,
}: Readonly<
  Pick<ChatMoment, "temporary"> & {
    opening: NonNullable<ChatMoment["opening"]>;
  }
>) {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const text = useInputText();
  // The switch on the page changes it.
  const chosen = useTemporaryChatStore((state) => state.next);
  const { setInputText } = useComposerTextActions();
  useEffect(() => () => setInputText(""), [setInputText]);
  return (
    <ChatLayout
      transcript={null}
      opening={opening}
      temporary={temporary ? (chosen ?? temporary) : null}
      inputRef={inputRef}
      dragHandlers={NO_DROPS}
      messageBox={
        <TextArea
          ref={inputRef}
          aria-label="Message"
          placeholder="What can I do for you today?"
          value={text}
          onChange={(event) => setInputText(event.target.value)}
          className={inputVariants({
            className: "mx-auto block w-full max-w-xl",
          })}
        />
      }
    />
  );
}

function Stage({ moment, run }: Readonly<{ moment: ChatMoment; run: number }>) {
  const chatRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  return (
    <MessageScrollerProvider autoScroll defaultScrollPosition="end">
      <GaiaStage>
        {moment.opening ? (
          <NewChat
            key={run}
            opening={moment.opening}
            temporary={moment.temporary}
          />
        ) : (
          <ChatLayout
            transcript={
              <ChatTranscript chatRef={chatRef} dragHandlers={NO_DROPS} />
            }
            opening={null}
            temporary={null}
            inputRef={inputRef}
            dragHandlers={NO_DROPS}
            messageBox={
              <div className="mx-auto w-full max-w-3xl px-6">
                <DummyComposer hideIntegrationBanner />
              </div>
            }
          />
        )}
      </GaiaStage>
    </MessageScrollerProvider>
  );
}

function StateList({
  current,
  onOpen,
}: Readonly<{ current: ChatState; onOpen: (state: ChatState) => void }>) {
  return (
    <nav aria-label="States" className="min-h-0 flex-1 overflow-y-auto">
      {GROUPS.map((group) => (
        <section key={group} className="mb-5">
          <h2 className="mb-1 px-3 text-xs text-ink-faint">{group}</h2>
          {CHAT_STATES.map(
            (state) =>
              state.group === group && (
                <GaiaButton
                  key={state.id}
                  fullWidth
                  size="sm"
                  variant={state === current ? "default-soft" : "ghost"}
                  className="justify-start"
                  onPress={() => onOpen(state)}
                >
                  {state.name}
                </GaiaButton>
              ),
          )}
        </section>
      ))}
    </nav>
  );
}

/** Two chats playing over and over: one under way, and a new one through the day. Nothing to operate. */
function Playing() {
  const chat = usePlay({ loops: true });
  const fresh = usePlay({ loops: true, group: "New chat" });
  useMoment(chat.moment);
  const { draft } = fresh.moment;
  const { setInputText } = useComposerTextActions();
  useEffect(() => setInputText(draft ?? ""), [draft, setInputText]);
  const [client] = useState(madeUpClient);
  useLayoutEffect(() => {
    wear(client, DEFAULT_MASCOT);
  }, [client]);
  return (
    <QueryClientProvider client={client}>
      {/* Next's own badge would sit on top of GAIA. */}
      <style>{"nextjs-portal { display: none }"}</style>
      <div className="flex h-dvh bg-page text-ink">
        {[fresh, chat].map(({ moment, run }, side) => (
          <div key={side === 0 ? "new" : "chat"} className="min-w-0 flex-1">
            <Stage moment={moment} run={run} />
          </div>
        ))}
      </div>
    </QueryClientProvider>
  );
}

/** The chats by themselves; with a state named in the address, every state and control. */
export default function MadeUpChat() {
  const [isPlain] = useState(() => {
    return !new URLSearchParams(location.search).has("state");
  });
  return isPlain ? <Playing /> : <Workbench />;
}

/** The real chat with no server behind it: pick a state, or play them all. */
function Workbench() {
  const play = usePlay();
  useMoment(play.moment);
  const theme = useTheme();
  const isPhone = useIsMobile();
  const [worn, setWorn] = useState(LOOKS[0]);
  const [client] = useState(madeUpClient);
  useLayoutEffect(() => {
    wear(client, worn.look);
  }, [client, worn]);
  return (
    <QueryClientProvider client={client}>
      <div className="flex h-dvh bg-page text-ink">
        {!isPhone && (
          <aside
            className="flex shrink-0 flex-col bg-card p-3"
            style={{ width: 232 }}
          >
            <StateList current={play.state} onOpen={play.open} />
          </aside>
        )}
        <div className="flex min-w-0 flex-1 flex-col">
          <div className="flex flex-wrap items-center gap-2 p-3">
            <GaiaButton size="sm" variant="default-soft" onPress={play.replay}>
              Replay
            </GaiaButton>
            <GaiaButton
              size="sm"
              variant="default-soft"
              onPress={() => play.step(-1)}
            >
              Previous
            </GaiaButton>
            <GaiaButton
              size="sm"
              variant="default-soft"
              onPress={() => play.step(1)}
            >
              Next
            </GaiaButton>
            <GaiaButton
              size="sm"
              variant={play.playsAll ? "primary" : "default-soft"}
              onPress={() => play.setPlaysAll(!play.playsAll)}
            >
              {play.playsAll ? "Stop" : "Play all"}
            </GaiaButton>
            <GaiaButton
              size="sm"
              variant="default-soft"
              onPress={() =>
                setThemePreference(theme === "light" ? "dark" : "light")
              }
            >
              {theme === "light" ? "Dark" : "Light"}
            </GaiaButton>
            <div className="ml-auto flex flex-wrap gap-1">
              {LOOKS.map((one) => (
                <GaiaButton
                  key={one.label}
                  size="sm"
                  variant={one === worn ? "default-soft" : "ghost"}
                  onPress={() => setWorn(one)}
                >
                  {one.label}
                </GaiaButton>
              ))}
            </div>
          </div>
          <div className="min-h-0 flex-1">
            <Stage moment={play.moment} run={play.run} />
          </div>
        </div>
      </div>
    </QueryClientProvider>
  );
}
