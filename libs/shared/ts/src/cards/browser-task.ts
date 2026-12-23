import type {
  BrowserHandoffSnapshot,
  BrowserResultSnapshot,
  BrowserSessionSnapshot,
  BrowserSessionStatus,
  BrowserStepSnapshot,
  BrowserTaskSnapshot,
} from "../conversation/browser-cards.types";

/** Where a browser card's live browser is shown, and so what "open" does. */
export type LiveSurface =
  /** The side panel shows it: the card shows neither screen nor open action. */
  | { kind: "panel" }
  /** Desktop: inline in the card; "open" moves it into the side panel. */
  | { kind: "card"; openPanel: () => void }
  /** Inline in the card; "open" opens the live page in a new tab. */
  | { kind: "mobile" };

/** What every surface asks of a card's status. */
export interface BrowserCardPhase {
  /** The run's own status, or waiting on the user while a handoff is pending. */
  status: BrowserSessionStatus;
  /** The run is over: nothing left to watch or act on. */
  ended: boolean;
  /** The agent is driving (not ended, not waiting on the user). */
  working: boolean;
}

/** Machine states → plain language the user understands at a glance: one
 * table for the chat card, the side panel and the task history. `color` is the
 * chip's; `dot`/`text` are the history row's status line. */
export const BROWSER_STATUS_META: Record<
  BrowserSessionStatus,
  {
    label: string;
    color: "default" | "primary" | "success" | "danger" | "warning";
    dot: string;
    text: string;
  }
> = {
  running: {
    label: "Working",
    color: "primary",
    dot: "bg-[#00bbff]",
    text: "text-[#00bbff]",
  },
  awaiting_user: {
    label: "Action needed",
    color: "warning",
    dot: "bg-amber-500",
    text: "text-amber-400",
  },
  completed: {
    label: "Done",
    color: "success",
    dot: "bg-emerald-500",
    text: "text-emerald-400",
  },
  failed: {
    label: "Couldn't finish",
    color: "danger",
    dot: "bg-red-500",
    text: "text-red-400",
  },
  cancelled: {
    label: "Stopped",
    color: "default",
    dot: "bg-ink-faint",
    text: "text-ink-muted",
  },
};

const ENDED_STATUSES: ReadonlySet<BrowserSessionStatus> = new Set([
  "completed",
  "failed",
  "cancelled",
]);

/** The card's status, derived once from its folded snapshots: the result's
 * when the run ended, else waiting on the user, else the session's own. */
export function browserCardPhase({
  session,
  pendingHandoff,
  result,
}: FoldedBrowserTask): BrowserCardPhase {
  const status: BrowserSessionStatus =
    result?.status ??
    (pendingHandoff ? "awaiting_user" : (session?.status ?? "running"));
  return {
    status,
    ended: ENDED_STATUSES.has(status),
    working: status === "running",
  };
}

/** A browser card's state, folded from every snapshot its run sent. */
export interface FoldedBrowserTask {
  /** The card's identity: its first session, which a fallback to a new one never changes. */
  cardId?: string;
  /** Every browser session the run touched, in the order it first named them. */
  sessionIds: string[];
  session?: BrowserSessionSnapshot;
  steps: BrowserStepSnapshot[];
  /** The handoff waiting on the user, if one still is. */
  pendingHandoff?: BrowserHandoffSnapshot;
  result?: BrowserResultSnapshot;
}

/** Fold a card's snapshots, in the order they arrived, into what it shows. */
export function foldBrowserTask(
  snapshots: BrowserTaskSnapshot[],
): FoldedBrowserTask {
  let cardId: string | undefined;
  let session: BrowserSessionSnapshot | undefined;
  let result: BrowserResultSnapshot | undefined;
  const sessionIds = new Set<string>();
  const steps = new Map<number, BrowserStepSnapshot>();
  const handoffs = new Map<string, BrowserHandoffSnapshot>();

  for (const snap of snapshots) {
    if (snap.kind === "session") {
      session = snap;
      cardId ??= snap.session_id ?? undefined;
      if (snap.session_id) sessionIds.add(snap.session_id);
    } else if (snap.kind === "step") steps.set(snap.index, snap);
    else if (snap.kind === "handoff")
      handoffs.set(snap.handoff_id, snap); // last wins
    else if (snap.kind === "result") result = snap;
  }

  return {
    cardId,
    sessionIds: [...sessionIds],
    session,
    result,
    steps: [...steps.values()].sort((a, b) => a.index - b.index),
    // The run's end settles a handoff it never sent a resolved snapshot for.
    pendingHandoff: result
      ? undefined
      : [...handoffs.values()].find((h) => h.status === "pending"),
  };
}
