import type { TaskDetailResponse } from "@shared/api/generated";
import { create } from "zustand";
import { devtools } from "zustand/middleware";

/** Something you just did that can still be taken back. */
export interface Offered {
  /** One for each thing done, so the time to take it back starts anew. */
  id: number;
  message: string;
  takeBack: () => Promise<TaskDetailResponse[]>;
}

interface UndoState {
  offered?: Offered;
  /** How many bars are there to show it; with none, a toast does. */
  bars: number;
  offer: (offered: Omit<Offered, "id">) => void;
  forget: (id: number) => void;
  addBar: () => () => void;
}

let last = 0;

export const useUndoStore = create<UndoState>()(
  devtools(
    (set) => ({
      bars: 0,
      offer: (offered) => {
        last += 1;
        set({ offered: { ...offered, id: last } }, false, "offer");
      },
      forget: (id) =>
        set(
          ({ offered }) => (offered?.id === id ? { offered: undefined } : {}),
          false,
          "forget",
        ),
      addBar: () => {
        set(({ bars }) => ({ bars: bars + 1 }), false, "addBar");
        return () =>
          set(({ bars }) => ({ bars: bars - 1 }), false, "removeBar");
      },
    }),
    { name: "undo-store" },
  ),
);
