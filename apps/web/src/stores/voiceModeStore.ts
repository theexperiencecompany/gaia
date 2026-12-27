import { create } from "zustand";
import { devtools } from "zustand/middleware";
import { useShallow } from "zustand/react/shallow";
import type { CallPhase } from "@/features/chat/voice/callState";

/** What the call shows: where it is, and what is being said. */
export interface Call {
  phase: CallPhase;
  /** Your words so far, until they are a message in the chat. */
  heard: string;
  /** GAIA's words so far, while it talks. */
  saying: string;
  isMuted: boolean;
  /** GAIA has answered in this call. */
  hasAnswered: boolean;
}

/** What only the live session can do; null until it is there. */
export interface CallControls {
  toggleMute: () => void;
  /** Say something without a voice, like a suggestion that was pressed. */
  say: (text: string) => Promise<void>;
}

interface VoiceModeState {
  call: Call;
  controls: CallControls | null;
  discoveredConversationId: string | null;
  enterVoiceMode: (existingConversationId?: string) => void;
  exitVoiceMode: () => void;
  setDiscoveredConversationId: (id: string | null) => void;
  showCall: (call: Partial<Omit<Call, "hasAnswered">>) => void;
  setControls: (controls: CallControls | null) => void;
}

const NO_CALL: Call = {
  phase: "off",
  heard: "",
  saying: "",
  isMuted: false,
  hasAnswered: false,
};

const useVoiceModeStore = create<VoiceModeState>()(
  devtools(
    (set) => ({
      call: NO_CALL,
      controls: null,
      discoveredConversationId: null,

      // An existing chat's id comes from its address; a new one gets it from the voice worker.
      enterVoiceMode: (existingConversationId?: string) =>
        set(
          {
            call: { ...NO_CALL, phase: "connecting" },
            discoveredConversationId: existingConversationId ?? null,
          },
          false,
          "enterVoiceMode",
        ),

      exitVoiceMode: () =>
        set(
          { call: NO_CALL, controls: null, discoveredConversationId: null },
          false,
          "exitVoiceMode",
        ),

      setDiscoveredConversationId: (id) =>
        set({ discoveredConversationId: id }, false, "setDiscoveredConvoId"),

      // A call that has ended shows nothing more, whatever is still on its way.
      showCall: (next) =>
        set(
          ({ call }) =>
            call.phase === "off"
              ? {}
              : {
                  call: {
                    ...call,
                    ...next,
                    hasAnswered: call.hasAnswered || next.phase === "gaia",
                  },
                },
          false,
          "showCall",
        ),

      setControls: (controls) => set({ controls }, false, "setControls"),
    }),
    { name: "voiceModeStore" },
  ),
);

export const useCall = (): Call => useVoiceModeStore(useShallow((s) => s.call));

/** For what is drawn every frame, outside of React. */
export const currentCall = (): Call => useVoiceModeStore.getState().call;

export const useCallControls = (): CallControls | null =>
  useVoiceModeStore((s) => s.controls);

export const useVoiceModeActive = (): boolean =>
  useVoiceModeStore((s) => s.call.phase !== "off");

export const useDiscoveredConversationId = (): string | null =>
  useVoiceModeStore((s) => s.discoveredConversationId);

export const useVoiceModeActions = () =>
  useVoiceModeStore(
    useShallow((s) => ({
      enterVoiceMode: s.enterVoiceMode,
      exitVoiceMode: s.exitVoiceMode,
      setDiscoveredConversationId: s.setDiscoveredConversationId,
      showCall: s.showCall,
      setControls: s.setControls,
    })),
  );
