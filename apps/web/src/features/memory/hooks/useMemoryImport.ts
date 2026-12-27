"use client";

import { ApiError } from "@shared/api";
import type {
  ImportMemoriesRequest,
  MemoryImportResponse,
} from "@shared/api/generated";
import { SUBSCRIPTION_REQUIRED_CODE } from "@shared/types/subscription";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useEffectEvent } from "react";
import { memoryApi } from "@/features/memory/api/memoryApi";
import { IMPORT_POLL_MS } from "@/features/memory/constants";
import { apiErrorMessage, isNotFound } from "@/lib/api/errorMessage";
import { toast } from "@/lib/toast";

const FAILED_TITLE = "Couldn't import your memories";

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

/** Asking again gets the same answer: the result has expired, or the plan has. Any other failure may be a blip. */
const isFinal = (error: unknown) =>
  isNotFound(error) ||
  (error instanceof ApiError && error.code === SUBSCRIPTION_REQUIRED_CODE);

/**
 * Runs one import at a time and says how it ended. It lives with the page, not
 * the pop-up, so closing the pop-up leaves the import running and still reported.
 */
export function useMemoryImport({
  onSaved,
  onImported,
}: {
  /** Memories may have changed: a failed import keeps the parts it had read. */
  onSaved: () => void;
  onImported: () => void;
}) {
  const starting = useMutation({
    mutationFn: (request: ImportMemoriesRequest) =>
      memoryApi.startImport(request),
    onError: (error) =>
      toast.error(FAILED_TITLE, { description: apiErrorMessage(error) }),
  });
  const importId = starting.data?.import_id;

  const { data, error } = useQuery({
    queryKey: ["memory", "import", importId],
    queryFn: () => memoryApi.getImport(importId as string),
    enabled: importId !== undefined,
    refetchInterval: ({ state }) =>
      isFinal(state.error) || (state.data && state.data.status !== "running")
        ? false
        : IMPORT_POLL_MS,
    staleTime: 0,
  });

  const isLost = isFinal(error);
  const ended = isLost ? "lost" : data?.status;
  const announce = useEffectEvent(() => {
    if (!isLost && data?.status === "done") {
      toast.success(importedLabel(data));
      onImported();
    } else {
      toast.error(FAILED_TITLE, {
        description: isLost
          ? apiErrorMessage(error)
          : "Try again with the same list. Nothing gets saved twice.",
      });
    }
    onSaved();
    starting.reset();
  });
  // The import ends on the server, so its end is news, not a press.
  useEffect(() => {
    if (ended && ended !== "running") announce();
  }, [ended]);

  return {
    isImporting: starting.isPending || importId !== undefined,
    start: starting.mutate,
  };
}
