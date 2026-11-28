"use client";

import { WorkflowsPage } from "@heygaia/effect-ui/pages/workflows/WorkflowsPage";
import { EffectRoot } from "@/components/effect/EffectRoot";

const WORKFLOWS_PROPS = {};

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectWorkflowsPage({ apiBaseUrl }: { apiBaseUrl: string }) {
  return (
    <EffectRoot
      component={WorkflowsPage}
      props={WORKFLOWS_PROPS}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
