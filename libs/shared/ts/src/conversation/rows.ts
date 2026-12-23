import { REPLY_OUTCOME } from "./entries";
import { SCREEN_ITEM_KIND, WORK_STATUS } from "./kinds";
import { type ScreenRow, timelineShows } from "./selectors";
import type { ScreenItem, StreamDraft } from "./types";

/** A row of the chat: one the server's screen shows, or the first send of a conversation not created yet. */
export type ShownRow =
  | ScreenRow
  | { kind: "optimistic"; message: { id: string } };

export const STOPPED_WORK: ReadonlySet<string> = new Set([
  WORK_STATUS.CANCELLED,
  WORK_STATUS.LOST,
]);

const USER_SIDE: ReadonlySet<string> = new Set([
  SCREEN_ITEM_KIND.USER,
  SCREEN_ITEM_KIND.WORKFLOW_FIRED,
  SCREEN_ITEM_KIND.TODO_WOKE,
]);

/** The row's id: the server item's, the reply a draft writes, or the send's own. */
export function rowId(row: ShownRow): string {
  switch (row.kind) {
    case "item":
      return row.item.id;
    case "draft":
      return row.draft.replyId ?? `draft:${row.draft.attemptId}`;
    case "pending":
      return row.send.id;
    case "optimistic":
      return row.message.id;
    default: {
      const unhandled: never = row;
      return unhandled;
    }
  }
}

/** The screen item kind the row shows: a draft is a reply still streaming, a send is the user's message. */
export function rowKind(row: ShownRow): ScreenItem["kind"] {
  if (row.kind === "item") return row.item.kind;
  return row.kind === "draft" ? SCREEN_ITEM_KIND.REPLY : SCREEN_ITEM_KIND.USER;
}

const isUserSide = (row: ShownRow): boolean => USER_SIDE.has(rowKind(row));

/** When the row happened: its server item's time, or now for one not logged yet. */
const rowAt = (row: ShownRow, now: Date): Date =>
  row.kind === "item" ? new Date(row.item.at) : now;

const isSameDay = (a: Date, b: Date): boolean =>
  a.toDateString() === b.toDateString();

const hasText = (bubbles: readonly string[]) =>
  bubbles.some((bubble) => bubble.trim().length > 0);

function itemShows(item: ScreenItem, draft: StreamDraft | null): boolean {
  switch (item.kind) {
    case SCREEN_ITEM_KIND.REPLY:
      return (
        hasText(draft?.content.bubbles ?? item.bubbles) ||
        timelineShows(draft?.content.timeline ?? item.timeline) ||
        item.image !== null ||
        item.outcome === REPLY_OUTCOME.FAILED ||
        item.outcome === REPLY_OUTCOME.STOPPED
      );
    case SCREEN_ITEM_KIND.WORK:
      return (
        item.handoff !== null ||
        timelineShows(item.timeline) ||
        item.approvals.length > 0 ||
        item.image !== null ||
        STOPPED_WORK.has(item.status)
      );
    case SCREEN_ITEM_KIND.NOTICE:
      return hasText(item.bubbles) || timelineShows(item.timeline);
    default:
      return true;
  }
}

/**
 * Whether the row draws anything: a GAIA row with no text, cards, image or
 * ending yet renders nothing, so grouping looks past it. An email-processing
 * conversation always draws its GAIA rows.
 */
export function rowShows(row: ShownRow, alwaysShowsGaia: boolean): boolean {
  if (alwaysShowsGaia && !isUserSide(row)) return true;
  switch (row.kind) {
    case "item":
      return itemShows(row.item, row.draft);
    case "draft":
      return (
        hasText(row.draft.content.bubbles) ||
        timelineShows(row.draft.content.timeline)
      );
    default:
      return true;
  }
}

/** A row and where it sits: consecutive rows of one side read as one run. */
export interface LaidOutRow<Row extends ShownRow> {
  row: Row;
  isUserSide: boolean;
  /** The day it opens, when it is the first of its calendar day. */
  day: Date | null;
  isGroupedWithPrev: boolean;
  isGroupedWithNext: boolean;
}

interface LayoutOptions {
  now: Date;
  /** An email-processing conversation draws its GAIA rows even when empty. */
  alwaysShowsGaia?: boolean;
  /** Off in a view that names no days, whose rows then group across them. */
  namesDays?: boolean;
}

/** The rows that draw something, grouped by side; a new day ends the run before it. */
export function layOutRows<Row extends ShownRow>(
  rows: readonly Row[],
  { now, alwaysShowsGaia = false, namesDays = true }: LayoutOptions,
): LaidOutRow<Row>[] {
  const shown = rows.filter((row) => rowShows(row, alwaysShowsGaia));
  const days = shown.map((row, index) => {
    if (!namesDays) return null;
    const at = rowAt(row, now);
    const opens = index === 0 || !isSameDay(at, rowAt(shown[index - 1], now));
    return opens ? at : null;
  });
  const joins = shown.map(
    (row, index) =>
      index > 0 &&
      !days[index] &&
      isUserSide(shown[index - 1]) === isUserSide(row),
  );
  return shown.map((row, index) => ({
    row,
    isUserSide: isUserSide(row),
    day: days[index],
    isGroupedWithPrev: joins[index],
    isGroupedWithNext: joins[index + 1] ?? false,
  }));
}
