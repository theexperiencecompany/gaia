import { create } from "zustand";
import { persist } from "zustand/middleware";

/** The test page's own server, beside the API. */
const NOTES_URL = new URL("/try/note", process.env.NEXT_PUBLIC_API_BASE_URL);

interface FlowNotes {
  /** What was written or chosen, by what it is about. */
  notes: Readonly<Record<string, string>>;
  /** Keeps it in this browser and sends it to the notes file; false when only the browser has it. */
  write: (id: string, words: string) => Promise<boolean>;
}

/** Everything said about the boards, shared by the board and the list beside it. */
export const useFlowNotes = create<FlowNotes>()(
  persist(
    (set) => ({
      notes: {},
      write: async (id, words) => {
        set(({ notes }) => ({ notes: { ...notes, [id]: words } }));
        const { ok } = await fetch(NOTES_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ about: id, text: words || "(taken back)" }),
        });
        return ok;
      },
    }),
    { name: "tasks:flow-notes" },
  ),
);
