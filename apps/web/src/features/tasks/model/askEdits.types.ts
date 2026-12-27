import type {
  filesOf,
  ownWordsOf,
  ticksOf,
} from "@/features/tasks/model/askEdits";

export type Ticks = ReturnType<typeof ticksOf>;

/** Ticks as a list shows them; without the ways to change them, they can only be read. */
export type ShownTicks = Pick<Ticks, "ticked"> &
  Partial<Pick<Ticks, "toggle" | "setAll">> & {
    /** Unset where nobody chose, so there is no tick to show. */
    isTicked: (id: string) => boolean | undefined;
  };

export type OwnWords = ReturnType<typeof ownWordsOf>;

export type FileEdits = ReturnType<typeof filesOf>;
