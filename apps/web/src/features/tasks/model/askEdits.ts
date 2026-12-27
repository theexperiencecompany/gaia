import type { Kept } from "@/features/tasks/hooks/useKeptEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** What an ask's edits are kept under: its task, and the mail or question they were made to. */
export const keyOf = ({ id, ask }: AskingTask) =>
  `${id}\n${ask.draft?.body ?? ask.prompt}`;

/** Which of several things an answer is for: all of them, until some are unticked. */
export function ticksOf(ids: string[], { edits: { leftOut }, change }: Kept) {
  return {
    ticked: ids.filter((id) => !leftOut.includes(id)),
    isTicked: (id: string) => !leftOut.includes(id),
    toggle: (id: string) =>
      change(({ leftOut: now }) => ({
        leftOut: now.includes(id)
          ? now.filter((each) => each !== id)
          : [...now, id],
      })),
    setAll: (isTicked: boolean) =>
      change(() => ({ leftOut: isTicked ? [] : ids })),
  };
}

export type Ticks = ReturnType<typeof ticksOf>;

/** Ticks as a list shows them; without the ways to change them, they can only be read. */
export type ShownTicks = Pick<Ticks, "ticked"> &
  Partial<Pick<Ticks, "toggle" | "setAll">> & {
    /** Unset where nobody chose, so there is no tick to show. */
    isTicked: (id: string) => boolean | undefined;
  };

/** What you changed in each of several texts, by the id of what sends it; one you left alone is not there. */
export function ownWordsOf({ edits: { own }, change }: Kept) {
  return {
    all: own,
    of: (id: string): string | undefined => own[id],
    set: (id: string, words: string | undefined) =>
      change(({ own: { [id]: _dropped, ...rest } }) => ({
        own: words === undefined ? rest : { ...rest, [id]: words },
      })),
    clear: () => change(() => ({ own: {}, shared: undefined })),
  };
}

export type OwnWords = ReturnType<typeof ownWordsOf>;

/** Which files of an ask go along: all of them, until you leave some out. */
export function filesOf({ edits: { filesOut = [] }, change }: Kept) {
  return {
    isOut: (id: string) => filesOut.includes(id),
    leaveOut: (id: string) =>
      change(({ filesOut: now = [] }) => ({ filesOut: [...now, id] })),
    putBack: (id: string) =>
      change(({ filesOut: now = [] }) => ({
        filesOut: now.filter((each) => each !== id),
      })),
  };
}

export type FileEdits = ReturnType<typeof filesOf>;

/** Counts a change GAIA makes as under way until it is there or has failed, wherever you look meanwhile. */
export async function during<T>({ change }: Kept, work: Promise<T>) {
  change(({ underWay }) => ({ underWay: underWay + 1 }));
  try {
    return await work;
  } finally {
    change(({ underWay }) => ({ underWay: underWay - 1 }));
  }
}

/** Keeps what you asked in sight until it is answered, wherever you look meanwhile. */
export async function asking<T>(
  { change }: Kept,
  words: string,
  work: Promise<T>,
) {
  change(() => ({ asking: words }));
  try {
    return await work;
  } finally {
    change(() => ({ asking: undefined }));
  }
}
