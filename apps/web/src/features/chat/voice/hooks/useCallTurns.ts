import {
  useIsSpeaking,
  useLocalParticipant,
  useTranscriptions,
  useVoiceAssistant,
} from "@livekit/components-react";
import { SCREEN_ITEM_KIND, sendingLoadingRow } from "@shared/conversation";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useLiveConversation } from "@/features/chat/live/liveConversationStore";
import {
  type CallPhase,
  phaseOf,
  turnsOf,
} from "@/features/chat/voice/callState";
import { landInChat } from "@/features/chat/voice/landInChat";
import { LK_SEGMENT_ID } from "@/features/chat/voice/topics";
import { track } from "@/lib/analytics";
import {
  useDiscoveredConversationId,
  useVoiceModeActions,
} from "@/stores/voiceModeStore";

/** An answer with no words in it is only shown; the call moves on this long after the work for it. */
const SILENT_ANSWER_MS = 4000;
/** An answer with words is spoken; past this its voice is not coming any more. */
const LATE_VOICE_MS = 15_000;

/** Whether your last words are still to be answered aloud: from when they are sent until GAIA's voice is heard. */
function useAnswerDue(
  sentId: string | null,
  isGaiaTalking: boolean,
  isAtWork: boolean,
  hasWords: boolean,
): boolean {
  const [answeredId, setAnsweredId] = useState<string | null>(null);
  const isDue = sentId !== null && sentId !== answeredId;
  useEffect(() => {
    if (isDue && isGaiaTalking) setAnsweredId(sentId);
  }, [isDue, isGaiaTalking, sentId]);
  useEffect(() => {
    if (!isDue || isAtWork) return;
    const timer = setTimeout(
      () => setAnsweredId(sentId),
      hasWords ? LATE_VOICE_MS : SILENT_ANSWER_MS,
    );
    return () => clearTimeout(timer);
  }, [isDue, isAtWork, hasWords, sentId]);
  return isDue && !isGaiaTalking;
}

/** Whether you talked GAIA silent and go on talking: your turn already, though no word of it is known yet. */
function useCuttingIn(isGaiaTalking: boolean, isTalking: boolean): boolean {
  const [wasGaiaTalking, setWasGaiaTalking] = useState(false);
  const [isCut, setIsCut] = useState(false);
  if (wasGaiaTalking !== isGaiaTalking) {
    setWasGaiaTalking(isGaiaTalking);
    setIsCut(wasGaiaTalking && isTalking);
  }
  return isCut && isTalking;
}

/** What you say is measured where it stands, and leaves from there once it is a message. */
function useLanding(heard: string, sentId: string | null): void {
  const stood = useRef<DOMRect | null>(null);
  const landed = useRef<string | null>(null);
  useLayoutEffect(() => {
    if (sentId && sentId !== landed.current) {
      landed.current = sentId;
      if (stood.current) landInChat(stood.current, sentId);
      stood.current = null;
    }
    const words = heard && document.querySelector("[data-voice-words]");
    if (words) stood.current = words.getBoundingClientRect();
  }, [heard, sentId]);
}

/** Whose turn it is, and what is being said: read from the room and the chat together, and shown to the page. */
export function useCallTurns(canHear: boolean, isMuted: boolean): void {
  const { showCall } = useVoiceModeActions();
  const { localParticipant } = useLocalParticipant();
  const isTalking = useIsSpeaking(localParticipant);
  const { state } = useVoiceAssistant();
  const transcriptions = useTranscriptions();
  const conversationId = useDiscoveredConversationId();
  const { view, sends } = useLiveConversation(conversationId);

  const { yours, saying } = useMemo(() => {
    const isYours = ({ participantInfo }: (typeof transcriptions)[number]) =>
      participantInfo.identity === localParticipant.identity;
    return {
      yours: transcriptions.flatMap((one) =>
        isYours(one)
          ? [
              {
                id:
                  one.streamInfo.attributes?.[LK_SEGMENT_ID] ??
                  one.streamInfo.id,
                text: one.text,
              },
            ]
          : [],
      ),
      saying: transcriptions.findLast((one) => !isYours(one))?.text ?? "",
    };
  }, [transcriptions, localParticipant.identity]);
  // What was said before the call is not from it, even where the words are the same.
  const [before] = useState(() => view.items.at(-1)?.seq ?? 0);
  const { heard, sent } = useMemo(() => {
    const messages = view.items.flatMap((item) =>
      item.kind === SCREEN_ITEM_KIND.USER && item.seq > before
        ? [{ id: item.id, text: item.message.text }]
        : [],
    );
    return turnsOf(yours, messages);
  }, [yours, view.items, before]);

  const sentId = sent?.id ?? null;
  const isGaiaTalking = state === "speaking";
  const isAtWork = sendingLoadingRow(view, sends).visible;
  const newest = view.items.at(-1);
  const hasWords =
    newest?.kind === SCREEN_ITEM_KIND.REPLY && newest.bubbles.some(Boolean);
  const isAnswerDue = useAnswerDue(sentId, isGaiaTalking, isAtWork, hasWords);
  const isCuttingIn = useCuttingIn(isGaiaTalking, isTalking);
  const phase: CallPhase = phaseOf({
    canHear,
    heard,
    isCuttingIn,
    isGaiaTalking,
    isAtWork,
    isAnswerDue,
  });
  useLanding(heard, sentId);

  // Before the page is painted, so words never show in the box and in the chat at once.
  useLayoutEffect(() => {
    showCall({ phase, heard, saying, isMuted });
  }, [showCall, phase, heard, saying, isMuted]);

  const segmentCount = yours.length;
  useEffect(() => {
    if (segmentCount)
      track("voice:transcription_received", {
        conversation_id: conversationId ?? undefined,
      });
  }, [segmentCount, conversationId]);
}
