import { ApiError } from "@shared/api";
import type {
  ImportMemoriesRequest,
  MemoryImportResponse,
} from "@shared/api/generated";
import { SUBSCRIPTION_REQUIRED_CODE } from "@shared/types/subscription";
import { create } from "zustand";
import { devtools } from "zustand/middleware";
import { memoryApi } from "@/features/memory/api/memoryApi";
import { IMPORT_POLL_MS } from "@/features/memory/constants";
import { apiErrorMessage, isNotFound } from "@/lib/api/errorMessage";
import { toast } from "@/lib/toast";

/** What an import changed, in words: "12 memories added, 3 updated". */
function importedLabel({ added, updated }: MemoryImportResponse): string {
  const counts = [
    added > 0 && `${added} ${added === 1 ? "memory" : "memories"} added`,
    updated > 0 && `${updated} updated`,
  ].filter(Boolean);
  return counts.length > 0
    ? counts.join(", ")
    : "Nothing new there. GAIA already knew it all.";
}

const HTTP_UNAUTHORIZED = 401;

/** One toast for every import, so trying again replaces the failure it answers. */
const TOAST_ID = "memory-import";

/** Asking again gets the same answer: the result has expired, or the plan or the session has. */
const isFinal = (error: unknown) =>
  isNotFound(error) ||
  (error instanceof ApiError &&
    (error.status === HTTP_UNAUTHORIZED ||
      error.code === SUBSCRIPTION_REQUIRED_CODE));

/** Ask until the import has ended. A failed check may be a blip, so only a final one is thrown. */
async function importEnd(importId: string): Promise<MemoryImportResponse> {
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, IMPORT_POLL_MS));
    try {
      const progress = await memoryApi.getImport(importId);
      if (progress.status !== "running") return progress;
    } catch (error) {
      if (isFinal(error)) throw error;
    }
  }
}

interface MemoryImportState {
  isImporting: boolean;
  /** Goes up each time an import has worked. */
  importsDone: number;
  /** Goes up each time one has ended: a failed import may have saved some memories. */
  importsEnded: number;
  start: (request: ImportMemoriesRequest) => Promise<void>;
}

/** Runs one import at a time, outside any screen, so the user can go anywhere while a toast follows it. */
export const useMemoryImport = create<MemoryImportState>()(
  devtools(
    (set, get) => ({
      isImporting: false,
      importsDone: 0,
      importsEnded: 0,
      start: async (request) => {
        if (get().isImporting) return;
        set({ isImporting: true }, false, "memoryImport/start");
        const id = toast.loading("Importing your memories…", { id: TOAST_ID });
        const fail = (description: string | undefined) => {
          set(
            { isImporting: false, importsEnded: get().importsEnded + 1 },
            false,
            "memoryImport/failed",
          );
          toast.error("Couldn't import your memories", {
            id,
            description,
            // The user may be looking elsewhere, and the list is only kept here.
            duration: Infinity,
            action: {
              label: "Try again",
              onClick: () => void get().start(request),
            },
          });
        };
        try {
          const started = await memoryApi.startImport(request);
          const ended = await importEnd(started.import_id);
          if (ended.status !== "done") {
            fail("Try the same list again. Nothing gets saved twice.");
            return;
          }
          set(
            {
              isImporting: false,
              importsDone: get().importsDone + 1,
              importsEnded: get().importsEnded + 1,
            },
            false,
            "memoryImport/done",
          );
          toast.success(importedLabel(ended), { id });
        } catch (error) {
          fail(apiErrorMessage(error));
        }
      },
    }),
    { name: "memoryImport-store" },
  ),
);
