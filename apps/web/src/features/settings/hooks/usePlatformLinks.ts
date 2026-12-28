"use client";

import {
  BOT_AUTH_COMMAND,
  connectStep,
  disconnectPlatformMutation,
  imessageHandoffLink,
  imessageHandoffQr,
  LINKED_PLATFORM_DETAILS,
  readPlatformLink,
} from "@shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type ComponentProps,
  useCallback,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
} from "react";
import type { PhoneLinkModal } from "@/components/shared/PhoneLinkModal";
import { BOT_PLATFORM_LABELS, type BotPlatform } from "@/config/botPlatforms";
import { useIsPaid } from "@/features/pricing/hooks/useIsPaid";
import {
  platformLinksApi,
  platformLinksQuery,
} from "@/features/settings/api/platformLinksApi";
import { preferenceKeys } from "@/features/settings/api/queryKeys";
import type { ConnectChatAppModalProps } from "@/features/settings/components/ConnectChatAppModal";
import { PLATFORM_LINK_POLL_MS } from "@/features/settings/constants";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { apiErrorMessage } from "@/lib/api/errorMessage";
import { toast } from "@/lib/toast";
import { requireSafeUrl } from "@/lib/url-safety";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";
import type { PlatformLinks } from "@/types/platform";

const POPUP_WIDTH = 600;
const POPUP_HEIGHT = 700;
const POPUP_POLL_MS = 500;
const MS_PER_SECOND = 1_000;

interface ScanTarget {
  platform: BotPlatform;
  instructions: string;
  /** The bot's chat with no code in it, for when no code could be made. */
  plainLink: string | undefined;
}

/** The number Photon assigned, and its own link to it. */
interface TextTarget {
  contactNumber: string;
  plainLink: string | undefined;
}

interface UsePlatformLinks {
  /** Null until the first load succeeds: an empty map would read as "nothing linked". */
  links: PlatformLinks | null;
  isLoading: boolean;
  loadFailed: boolean;
  refetch: () => void;
  isLinked: (platform: BotPlatform) => boolean;
  /** "Name (@handle)", "@handle", or undefined when the link carries neither. */
  linkedAs: (platform: BotPlatform) => string | undefined;
  isLockedBehindPro: (platform: BotPlatform) => boolean;
  connectingPlatform: BotPlatform | null;
  connect: (platform: BotPlatform) => void;
  disconnect: (platform: BotPlatform) => void;
  phoneLinkModal: ComponentProps<typeof PhoneLinkModal>;
  /** Null until a chat app that links by QR code has been picked. */
  chatAppModal: ConnectChatAppModalProps | null;
}

/** The user's bot platform links and the real connect / disconnect flows for them. */
export function usePlatformLinks(): UsePlatformLinks {
  const queryClient = useQueryClient();
  const [connectingPlatform, setConnectingPlatform] =
    useState<BotPlatform | null>(null);
  const [phoneModalPlatform, setPhoneModalPlatform] =
    useState<BotPlatform | null>(null);
  const [textTarget, setTextTarget] = useState<TextTarget | null>(null);
  const [scanTarget, setScanTarget] = useState<ScanTarget | null>(null);
  const [isScanOpen, setIsScanOpen] = useState(false);
  // One code per opening: a code is spent once it links.
  const [opening, setOpening] = useState(0);

  let awaited: BotPlatform | null = null;
  if (isScanOpen && scanTarget) awaited = scanTarget.platform;
  else if (textTarget) awaited = phoneModalPlatform;

  // The link lands on the phone, so the open pop-up keeps asking for it.
  const { data, isLoading, isError, refetch } = useQuery({
    ...platformLinksQuery(),
    refetchInterval: awaited ? PLATFORM_LINK_POLL_MS : false,
  });
  const links = data?.platform_links ?? null;

  const { data: mintedCode, isError: hasNoCode } = useQuery({
    queryKey: ["settings", "platform-link-code", opening],
    queryFn: platformLinksApi.mintCode,
    enabled: isScanOpen || phoneModalPlatform !== null,
    // Replaced as it expires, so the code on screen always works.
    refetchInterval: ({ state }) =>
      state.data ? state.data.expires_in * MS_PER_SECOND : false,
    refetchIntervalInBackground: true,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 0,
  });
  // A code is renewed as it expires, so one whose renewal failed no longer works.
  const linkCode = hasNoCode ? undefined : mintedCode;
  const pollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  // Registering a number takes a round trip to Photon. Closing the modal (or
  // starting over) invalidates that request, so a late reply cannot drop the
  // previous attempt's number into the session the user is now in.
  const connectAttemptRef = useRef(0);
  const { isPaid, isUnknown } = useIsPaid();
  const billingEnabled = useDeployment().bills;
  const openUpgradeModal = useUpgradeModalStore((s) => s.openModal);

  // Unknown status stays permissive: the backend enforces the gate, and
  // blocking a paying customer is worse than a brief open window.
  const isLockedBehindPro = (platform: BotPlatform) =>
    billingEnabled &&
    !!LINKED_PLATFORM_DETAILS[platform].premium &&
    !isUnknown &&
    !isPaid;

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const reloadLinks = () =>
    queryClient.invalidateQueries({ queryKey: preferenceKeys.platformLinks });

  useEffect(() => clearPollTimer, [clearPollTimer]);

  const openAuthPopup = (platform: BotPlatform, authUrl: string) => {
    const left = window.screen.width / 2 - POPUP_WIDTH / 2;
    const top = window.screen.height / 2 - POPUP_HEIGHT / 2;
    const popup = window.open(
      requireSafeUrl(authUrl),
      `Connect ${platform}`,
      `width=${POPUP_WIDTH},height=${POPUP_HEIGHT},left=${left},top=${top}`,
    );
    clearPollTimer();
    pollTimerRef.current = setInterval(() => {
      if (popup?.closed) {
        clearPollTimer();
        void reloadLinks().then(() => {
          setConnectingPlatform(null);
        });
      }
    }, POPUP_POLL_MS);
  };

  const requestConnect = async (platform: BotPlatform, phone?: string) => {
    const attempt = ++connectAttemptRef.current;
    try {
      setConnectingPlatform(platform);
      const response = await platformLinksApi.connect(platform, phone);
      if (attempt !== connectAttemptRef.current) return;

      const step = connectStep(response);
      if (step.kind === "oauth") {
        openAuthPopup(platform, step.url);
        return;
      }
      if (step.kind === "text") {
        setTextTarget({
          contactNumber: step.contactNumber,
          plainLink: step.actionLink,
        });
      } else if (step.kind === "instructions") {
        setScanTarget({
          platform,
          instructions: step.instructions,
          plainLink: step.actionLink,
        });
        setOpening((count) => count + 1);
        setIsScanOpen(true);
      }
      setConnectingPlatform(null);
    } catch (error) {
      if (attempt !== connectAttemptRef.current) return;
      toast.error(`Couldn't connect ${BOT_PLATFORM_LABELS[platform]}`, {
        description: apiErrorMessage(error),
      });
      setConnectingPlatform(null);
    }
  };

  const connect = (platform: BotPlatform) => {
    if (isLockedBehindPro(platform)) {
      openUpgradeModal(undefined, {
        dismissible: true,
        source: "settings_linked_accounts",
      });
      return;
    }
    if (LINKED_PLATFORM_DETAILS[platform].requiresPhone) {
      setTextTarget(null);
      setOpening((count) => count + 1);
      setPhoneModalPlatform(platform);
      return;
    }
    void requestConnect(platform);
  };

  const disconnection = useMutation(
    disconnectPlatformMutation({
      api: platformLinksApi,
      cache: queryClient,
      onSuccess: (message) => toast.success(message),
      onError: (message, error) =>
        toast.error(message, { description: apiErrorMessage(error) }),
    }),
  );

  const isLinked = (platform: BotPlatform) =>
    readPlatformLink(links, platform).isLinked;

  const linkedAs = (platform: BotPlatform) =>
    readPlatformLink(links, platform).linkedAs;

  const closePhoneModal = () => {
    connectAttemptRef.current += 1;
    setConnectingPlatform(null);
    setPhoneModalPlatform(null);
    setTextTarget(null);
    void reloadLinks();
  };

  const announceLinked = useEffectEvent((platform: BotPlatform) => {
    toast.success(`${BOT_PLATFORM_LABELS[platform]} connected`);
    setIsScanOpen(false);
    closePhoneModal();
  });
  const landed = awaited && isLinked(awaited) ? awaited : null;
  // The link is made in the chat app, so it is news here, not a press.
  useEffect(() => {
    if (landed) announceLinked(landed);
  }, [landed]);

  // No code: the plain chat still links with /auth.
  const codeLink = scanTarget && linkCode?.links[scanTarget.platform];
  const isCodePending = !linkCode && !hasNoCode;

  return {
    links,
    isLoading,
    loadFailed: isError,
    refetch: () => void refetch(),
    isLinked,
    linkedAs,
    isLockedBehindPro,
    connectingPlatform,
    connect,
    disconnect: (platform) => disconnection.mutate(platform),
    phoneLinkModal: {
      isOpen: phoneModalPlatform != null,
      platformName: phoneModalPlatform
        ? BOT_PLATFORM_LABELS[phoneModalPlatform]
        : BOT_PLATFORM_LABELS.imessage,
      isSubmitting:
        phoneModalPlatform != null && connectingPlatform === phoneModalPlatform,
      // An sms: link resolves on Apple devices only, so any other gets the number
      // and /auth, which is short enough to type on the phone.
      target: textTarget && {
        contactNumber: textTarget.contactNumber,
        command: BOT_AUTH_COMMAND,
        actionLink: linkCode
          ? imessageHandoffLink(textTarget.contactNumber, linkCode.handoff_text)
          : textTarget.plainLink,
        qrValue: isCodePending
          ? null
          : imessageHandoffQr(
              textTarget.contactNumber,
              linkCode?.handoff_text ?? BOT_AUTH_COMMAND,
            ),
      },
      onSubmit: (phone) => {
        if (phoneModalPlatform) void requestConnect(phoneModalPlatform, phone);
      },
      onClose: closePhoneModal,
    },
    chatAppModal: scanTarget && {
      isOpen: isScanOpen,
      platform: scanTarget.platform,
      link: isCodePending ? null : (codeLink ?? scanTarget.plainLink),
      isOneTap: isCodePending || !!codeLink,
      instructions: scanTarget.instructions,
      onClose: () => setIsScanOpen(false),
    },
  };
}
