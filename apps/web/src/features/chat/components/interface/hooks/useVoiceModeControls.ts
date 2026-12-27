"use client";

import { useRouter } from "next/navigation";

import { usePrefetchConnectionDetails } from "@/features/chat/components/voice-agent/hooks/useConnectionDetails";
import {
  temporaryChats,
  useTemporaryChatStore,
} from "@/features/chat/live/temporaryChat";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import { track } from "@/lib/analytics";
import { syncSingleConversation } from "@/services/syncService";
import { useChatStore } from "@/stores/chatStore";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";
import {
  useVoiceModeActions,
  useVoiceModeActive,
} from "@/stores/voiceModeStore";

interface UseVoiceModeControlsReturn {
  voiceModeActive: boolean;
  /** Warms the session token on hover so clicking starts ~instantly. */
  onVoiceModeHover: () => void;
  /** Enters voice mode, or shows the upgrade modal to a known-free user. */
  startVoiceMode: () => void;
  endVoiceCall: () => void;
}

/** The paid-only voice-mode gate plus the enter/leave transitions around it. */
export const useVoiceModeControls = (
  convoIdParam: string,
): UseVoiceModeControlsReturn => {
  const router = useRouter();
  const voiceModeActive = useVoiceModeActive();
  const { enterVoiceMode, exitVoiceMode } = useVoiceModeActions();
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);
  const { isPaid, isUnknown: isSubscriptionStatusUnknown } = useIsPaid();
  const temporaryId = useTemporaryChatStore((state) => state.chat?.id);
  const callsInto = convoIdParam || temporaryId;
  const prefetchConnectionDetails = usePrefetchConnectionDetails(callsInto);

  // Gated on subscription — /token is plan-limited, free users get the
  // modal. Only warms when we positively know paid; skipping while unknown
  // is harmless, unlike startVoiceMode below which must never block a paying user.
  const onVoiceModeHover = () => {
    if (isPaid) prefetchConnectionDetails();
  };

  const startVoiceMode = () => {
    // Voice mode is paid-only (server-enforced too); free users get the
    // upgrade modal. While subscription status is unknown, let the user
    // proceed — the backend's 402 is the real enforcement; wrongly paywalling a paying user is worse.
    if (!isSubscriptionStatusUnknown && !isPaid) {
      track("chat:voice_mode_toggled", {
        voice_mode_enabled: false,
        conversation_id: convoIdParam || undefined,
        blocked_reason: "upgrade_required",
      });
      openUpgradeModal(undefined, { dismissible: true, source: "voice_mode" });
      return;
    }
    track("chat:voice_mode_toggled", {
      voice_mode_enabled: true,
      conversation_id: convoIdParam || undefined,
    });
    enterVoiceMode(callsInto);
  };

  const endVoiceCall = () => {
    track("chat:voice_mode_toggled", {
      voice_mode_enabled: false,
      conversation_id: convoIdParam || undefined,
    });
    // Capture the active id BEFORE exiting (exitVoiceMode clears the store id).
    const activeId = useChatStore.getState().activeConversationId;
    exitVoiceMode();
    // A temporary chat has no address and no saved copy to bring up to date.
    if (activeId && !temporaryChats.isTemporary(activeId)) {
      // During voice the URL updated in-place via history.replaceState, so
      // the App Router segment is still /c (convoIdParam undefined for a
      // new chat) — a real navigation resolves the route so the finished chat renders without a reload.
      if (!convoIdParam) {
        router.replace(`/c/${activeId}`);
      }
      // Pull server canonical messages so the chat shows them without the
      // in-memory voice turns; prevents duplicate-after-refresh.
      syncSingleConversation(activeId).catch((err) =>
        console.error("[ChatPage] post-voice sync failed", err),
      );
    }
  };

  return { voiceModeActive, onVoiceModeHover, startVoiceMode, endVoiceCall };
};
