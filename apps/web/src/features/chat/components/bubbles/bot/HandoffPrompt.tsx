"use client";

import { Spinner } from "@heroui/react";
import {
  Alert01Icon,
  BubbleChatQuestionIcon,
  CheckmarkCircle02Icon,
  ComputerRemoveIcon,
  CreditCardIcon,
  CursorInWindowIcon,
  ShieldUserIcon,
  StopCircleIcon,
} from "@icons";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { browserApi } from "@/features/browser/api/browserApi";
import {
  type PostHandoffDecision,
  type SettledHandoffStatus,
  useHandoffDecision,
} from "@/features/browser/hooks/useHandoffDecision";
import { useLiveBrowser } from "@/features/browser/hooks/useLiveBrowser";
import { useLiveView } from "@/features/browser/hooks/useLiveView";
import type { LiveSurface } from "@/features/browser/types";
import { useIsMobile } from "@/hooks/ui/useMobile";
import type {
  BrowserHandoffDecision,
  BrowserHandoffSnapshot,
  BrowserSensitiveCategory,
} from "@/types/features/browserTaskTypes";
import { LiveKeyboard } from "./LiveKeyboard";
import { LiveScreen } from "./LiveScreen";

// Each sensitive category gets an icon, a title that says what the user does,
// and a call-to-action for the button that opens the live browser.
const HANDOFF_META: Record<
  BrowserSensitiveCategory,
  {
    icon: React.ComponentType<{ className?: string }>;
    title: string;
    cta: string;
  }
> = {
  none: {
    icon: CursorInWindowIcon,
    title: "Take over for a moment",
    cta: "Take over",
  },
  payment: {
    icon: CreditCardIcon,
    title: "Finish the payment yourself",
    cta: "Take over",
  },
  credentials: {
    icon: ShieldUserIcon,
    title: "Sign in to continue",
    cta: "Take over",
  },
  irreversible: {
    icon: Alert01Icon,
    title: "Confirm this step to continue",
    cta: "Take over",
  },
};

// A question the user answers by replying in chat: nothing to do in the browser.
const REPLY_META = {
  icon: BubbleChatQuestionIcon,
  title: "Reply in chat to continue",
};

// The server's answer to the user's own decision, shown until the run's
// resolved handoff snapshot replaces the prompt.
const RESOLVED_META: Record<
  SettledHandoffStatus,
  { icon: React.ComponentType<{ className?: string }>; label: string }
> = {
  completed: {
    icon: CheckmarkCircle02Icon,
    label: "Done, resuming the task.",
  },
  cancelled: { icon: StopCircleIcon, label: "Stopped." },
  timeout: { icon: StopCircleIcon, label: "Timed out, the task was stopped." },
  // The browser the user was sent to died while it waited on them.
  failed: { icon: ComputerRemoveIcon, label: "The browser closed." },
};

/**
 * The one ask when the browser run hands a step to the user, in the chat card
 * and in the action bar under the side panel's live screen. The run's own
 * handoff snapshot says when it resolved (here, in chat, or on another
 * device); the prompt is unmounted then.
 */
export function HandoffPrompt({
  handoff,
  surface,
}: {
  handoff: BrowserHandoffSnapshot;
  surface: LiveSurface;
}) {
  const takesOver = handoff.mode === "take_over";
  // A category this bundle predates still asks the user to take over.
  const takeOver = HANDOFF_META[handoff.category] ?? HANDOFF_META.none;
  const { icon: Icon, title } = takesOver ? takeOver : REPLY_META;
  const inline = surface.kind !== "panel";
  const isMobile = useIsMobile();
  // A question opens no live view: the answer is typed in chat.
  const view = useLiveView(takesOver ? handoff.session_id : null);
  // The side panel already streams this session: no second socket here.
  const live = useLiveBrowser(inline ? view.socketUrl : null, true, view.renew);
  const post = (decision: BrowserHandoffDecision) =>
    browserApi.postHandoffDecision(handoff.handoff_id, decision);

  return (
    <div className="rounded-2xl bg-zinc-900 p-3.5">
      <div className="flex items-center gap-2">
        <Icon className="size-4 shrink-0 text-[#00bbff]" />
        <p className="text-sm font-semibold text-zinc-100">{title}</p>
      </div>
      <p className="mt-1 line-clamp-2 text-[13px] leading-relaxed text-zinc-400">
        {handoff.reason}
      </p>

      {/* Reassure the user a sign-in isn't wasted, only when the run will
          really keep it: never for payments/confirmations, never with login
          persistence off. */}
      {handoff.saves_login && (
        <p className="mt-1 text-[12px] text-zinc-500">
          Saved encrypted so next time skips the login.
        </p>
      )}

      {/* The canvas is the instruction — it says "you're in control" better than
          a label above it ever did. */}
      {inline && view.socketUrl && (
        <div className="mt-3 overflow-hidden rounded-xl bg-zinc-900">
          <LiveScreen live={live} interactive />
          {isMobile && live.status === "live" && (
            <div className="px-3 py-2">
              <LiveKeyboard live={live} />
            </div>
          )}
        </div>
      )}

      <div className="mt-3">
        <HandoffDecision
          post={post}
          resumable={takesOver}
          primary={
            !takesOver ? null : surface.kind === "card" ? (
              <TakeOverButton cta={takeOver.cta} onPress={surface.openPanel} />
            ) : surface.kind === "mobile" && view.pageUrl ? (
              <TakeOverButton cta={takeOver.cta} href={view.pageUrl} />
            ) : null
          }
        />
      </div>
    </div>
  );
}

/**
 * Three choices, in order of intent: an optional primary (take over), I'm done
 * (resume), stop the task. Once the user has chosen, the server's answer
 * replaces them. Shared with the full-page live view a bot link opens, whose
 * code authorizes `post` and whose `trailing` slot carries the phone keyboard;
 * there the choice is withdrawn (`canDecide`) once the link's session is gone.
 * A question is answered only by a chat reply, so it is not `resumable`.
 */
export function HandoffDecision({
  post,
  primary,
  trailing,
  canDecide = true,
  resumable = true,
}: {
  post: PostHandoffDecision;
  primary?: React.ReactNode;
  trailing?: React.ReactNode;
  canDecide?: boolean;
  resumable?: boolean;
}) {
  const { decide, decided, settled } = useHandoffDecision(post);
  if (settled) {
    const resolved = RESOLVED_META[settled];
    const ResolvedIcon = resolved.icon;
    return (
      <div className="flex items-center gap-2 px-0.5 text-xs text-zinc-300">
        <ResolvedIcon className="size-4" />
        {resolved.label}
      </div>
    );
  }
  if (decided) {
    return (
      <div className="flex items-center gap-2 px-0.5 text-xs text-zinc-300">
        <Spinner size="sm" color="current" />
        {decided === "continue" ? "Continuing…" : "Stopping…"}
      </div>
    );
  }
  if (!canDecide) return trailing ?? null;
  return (
    <div className="flex items-center gap-2">
      {primary}
      {resumable && (
        <GaiaButton
          variant={primary ? "tertiary" : "primary"}
          tone={primary ? "strong" : "default"}
          className="flex-1 font-semibold"
          onPress={() => decide("continue")}
        >
          I&rsquo;m done
        </GaiaButton>
      )}
      <GaiaButton
        variant="ghost"
        tone="faint"
        className="shrink-0 px-3"
        onPress={() => decide("cancel")}
      >
        Stop task
      </GaiaButton>
      {trailing}
    </div>
  );
}

// "Take over": open the live browser — the side panel on desktop, the tokened
// page in a new tab on mobile.
function TakeOverButton({
  cta,
  onPress,
  href,
}: {
  cta: string;
  onPress?: () => void;
  href?: string;
}) {
  const className = "flex-1 font-semibold";
  if (href) {
    return (
      <LinkButton
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        variant="primary"
        className={className}
      >
        {cta}
      </LinkButton>
    );
  }
  return (
    <GaiaButton className={className} onPress={onPress}>
      {cta}
    </GaiaButton>
  );
}
