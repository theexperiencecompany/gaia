"use client";

import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";
import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";
import { ExecutionStatusBadge } from "@/features/short-links/components/ExecutionStatusBadge";
import type { PublicWorkflowRun } from "@/types/features/shortLinkTypes";

import { useReaderDateLabel } from "../hooks/useReaderDateLabel";

export function PublicWorkflowRunView({
  view,
}: Readonly<{ view: PublicWorkflowRun }>) {
  const startedLabel = useReaderDateLabel(view.started_at);

  let runSummary: ReactNode;
  if (view.status === "running") {
    runSummary = (
      <p className="text-sm text-ink-muted">
        This run is still finishing. Check back in a moment.
      </p>
    );
  } else if (view.summary) {
    runSummary = (
      <RichContentRenderer content={view.summary} className="text-base" />
    );
  } else {
    runSummary = (
      <p className="text-sm text-ink-faint">
        This run didn't record a summary.
      </p>
    );
  }

  return (
    <article className="flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        <div className="flex items-center gap-2">
          <ExecutionStatusBadge status={view.status} />
          <time dateTime={view.started_at} className="text-xs text-ink-faint">
            {startedLabel}
          </time>
        </div>
        <h1 className="text-2xl font-medium text-ink-strong">
          {view.workflow_title}
        </h1>
      </div>
      <div className={surfaceVariants()}>{runSummary}</div>
    </article>
  );
}
