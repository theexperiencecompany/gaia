"use client";

import { WorkflowDetailPage } from "@heygaia/effect-ui/pages/workflows/WorkflowDetailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectWorkflowDetailPage({
  apiBaseUrl,
  workflowId,
}: {
  apiBaseUrl: string;
  workflowId: string;
}) {
  const props = useMemo(() => ({ id: workflowId }), [workflowId]);

  return (
    <EffectRoot
      component={WorkflowDetailPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
