import { Box, Button, LinkButton, Paragraph, Spinner } from "@card-kit";
import { browserApi, useHandoffView } from "@card-kit/app";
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
import type { ComponentType, ReactNode } from "react";
import {
  type BrowserHandoffSnapshot,
  type BrowserSensitiveCategory,
  HANDOFF_TAKE_OVER,
} from "../conversation/browser-cards.types";
import type { LiveSurface } from "./browser-task";
import { surfaceVariants } from "./surface";
import {
  type PostHandoffDecision,
  type SettledHandoffStatus,
  useHandoffDecision,
} from "./useHandoffDecision";

// Each sensitive category gets an icon, a title that says what the user does,
// and a call-to-action for the button that opens the live browser.
const HANDOFF_META: Record<
  BrowserSensitiveCategory,
  {
    icon: ComponentType<{ className?: string }>;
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
  { icon: ComponentType<{ className?: string }>; label: string }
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
}: Readonly<{
  handoff: BrowserHandoffSnapshot;
  surface: LiveSurface;
}>) {
  const takesOver = handoff.mode === HANDOFF_TAKE_OVER;
  const takeOver = HANDOFF_META[handoff.category];
  const { icon: Icon, title } = takesOver ? takeOver : REPLY_META;
  const { screen, pageUrl } = useHandoffView(handoff, surface);

  return (
    <Box className={surfaceVariants({ tone: "inset", size: "sm" })}>
      <Box className="flex items-center gap-2">
        <Icon className="size-4 shrink-0 text-accent" />
        <Paragraph className="text-sm font-semibold text-ink">
          {title}
        </Paragraph>
      </Box>
      <Paragraph className="mt-1 line-clamp-2 text-sm leading-relaxed text-ink-muted">
        {handoff.reason}
      </Paragraph>

      {/* Only when the run will really keep the sign-in. */}
      {handoff.saves_login && (
        <Paragraph className="mt-1 text-xs text-ink-faint">
          Saved encrypted so next time skips the login.
        </Paragraph>
      )}

      {screen}

      <Box className="mt-3">
        <HandoffDecision
          post={(decision) =>
            browserApi.postHandoffDecision(handoff.handoff_id, decision)
          }
          resumable={takesOver}
          primary={
            takesOver && (
              <TakeOverButton
                cta={takeOver.cta}
                surface={surface}
                pageUrl={pageUrl}
              />
            )
          }
        />
      </Box>
    </Box>
  );
}

/**
 * Three choices, in order of intent: an optional primary (take over), I'm done
 * (resume), stop the task. Once the user has chosen, the server's answer
 * replaces them. Shared with the live screen's control pill (the side panel,
 * and the full-page live view a bot link opens, whose code authorizes `post`).
 * A question is answered only by a chat reply, so it is not `resumable`.
 */
export function HandoffDecision({
  post,
  primary,
  resumable = true,
  closed = false,
}: Readonly<{
  post: PostHandoffDecision;
  primary?: ReactNode;
  resumable?: boolean;
  /** The live view ended: an undecided ask is withdrawn, a decision's result stays. */
  closed?: boolean;
}>) {
  const { decide, decided, settled } = useHandoffDecision(post);
  if (settled) {
    const resolved = RESOLVED_META[settled];
    const ResolvedIcon = resolved.icon;
    return (
      <Box className="flex items-center gap-2 px-0.5 text-xs text-ink-body">
        <ResolvedIcon className="size-4" />
        {resolved.label}
      </Box>
    );
  }
  if (decided) {
    return (
      <Box className="flex items-center gap-2 px-0.5 text-xs text-ink-body">
        <Spinner size="sm" color="current" />
        {decided === "continue" ? "Continuing…" : "Stopping…"}
      </Box>
    );
  }
  if (closed) return null;
  return (
    <Box className="flex items-center gap-2">
      {primary}
      {resumable && (
        <Button
          variant={primary ? "default-soft" : "primary"}
          tone={primary ? "ink" : "default"}
          className="flex-1 font-semibold"
          onPress={() => decide("continue")}
        >
          I&rsquo;m done
        </Button>
      )}
      <Button
        variant="ghost"
        tone="faint"
        className="shrink-0 px-3"
        onPress={() => decide("cancel")}
      >
        Stop task
      </Button>
    </Box>
  );
}

interface TakeOverButtonProps {
  cta: string;
  surface: LiveSurface;
  pageUrl: string | null;
}

/** Opens the live browser: the side panel on desktop, its own page on a phone. */
function TakeOverButton({
  cta,
  surface,
  pageUrl,
}: Readonly<TakeOverButtonProps>) {
  const className = "flex-1 font-semibold";
  if (surface.kind === "card")
    return (
      <Button className={className} onPress={surface.openPanel}>
        {cta}
      </Button>
    );
  if (surface.kind === "mobile" && pageUrl)
    return (
      <LinkButton
        href={pageUrl}
        target="_blank"
        rel="noopener noreferrer"
        variant="primary"
        className={className}
      >
        {cta}
      </LinkButton>
    );
  return null;
}
