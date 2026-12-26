"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";

import { AskFiles } from "@/features/tasks/components/asks/files/AskFiles";
import { EVERY_KIND, PICTURES, WHOLE } from "@/features/tasks/dev/flows/files";
import { seedFiles } from "@/features/tasks/dev/flows/StateScreen";
import { AskFilesContext } from "@/features/tasks/hooks/useAskFiles";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import { filesOf } from "@/features/tasks/model/askEdits";

const TASK = "dev-files";

/** Every kind of file an ask can carry, to press, open and cross out without a server. */
export function AskFilesShowcase() {
  const edits = filesOf(useKeptEdits(TASK));
  const [client] = useState(() => {
    const made = new QueryClient({
      defaultOptions: { queries: { enabled: false, staleTime: Infinity } },
    });
    seedFiles(made, TASK, { pictures: PICTURES, whole: WHOLE });
    return made;
  });
  return (
    <QueryClientProvider client={client}>
      <AskFilesContext value={{ taskId: TASK, edits }}>
        <div className={surfaceVariants({ className: "max-w-3xl" })}>
          <AskFiles files={EVERY_KIND} />
        </div>
      </AskFilesContext>
    </QueryClientProvider>
  );
}
