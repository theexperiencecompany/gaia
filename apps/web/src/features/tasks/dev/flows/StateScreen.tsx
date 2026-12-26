"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";

import { taskKeys } from "@/features/tasks/api/queryKeys";
import { UndoPill } from "@/features/tasks/components/UndoBar";
import type { Shown } from "@/features/tasks/dev/flows/flow.types";
import { Screen } from "@/features/tasks/dev/flows/Screen";
import { keyOf } from "@/features/tasks/model/askEdits";
import { isAsking } from "@/features/tasks/model/askModel";
import { toTask } from "@/features/tasks/model/toTask";
import { useAskEditsStore } from "@/features/tasks/stores/askEditsStore";

/** A client that asks no server anything: it only knows what a state is given. */
function useSeeded(shows: Shown) {
  const [client] = useState(() => {
    const made = new QueryClient({
      defaultOptions: { queries: { enabled: false, staleTime: Infinity } },
    });
    if (shows.on === "message") return made;
    const { task, runs, edits } = shows;
    if (runs)
      made.setQueryData(taskKeys.runs(task.id), {
        pages: [{ runs, next_before: null }],
        pageParams: [undefined],
      });
    const ask = toTask(task);
    if (edits && isAsking(ask))
      useAskEditsStore.getState().change(keyOf(ask), () => edits);
    return made;
  });
  return client;
}

/** One of our screens in a state it otherwise only reaches while somebody uses it. */
export function StateScreen({ shows }: { shows: Shown }): ReactNode {
  const client = useSeeded(shows);
  const undo = shows.on === "message" ? undefined : shows.undo;
  return (
    <QueryClientProvider client={client}>
      <div className="relative">
        <Screen shows={shows} />
        {undo && (
          <div className="absolute inset-x-0 bottom-24 flex justify-center">
            <UndoPill message={undo} />
          </div>
        )}
      </div>
    </QueryClientProvider>
  );
}
