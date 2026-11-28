"use client";

import dynamic from "next/dynamic";
import { useLayoutEffect, useMemo } from "react";
import WorkflowsHeader from "@/components/layout/headers/WorkflowsHeader";
import { useHeader } from "@/hooks/layout/useHeader";

const EffectWorkflowDetailPage = dynamic(
  () =>
    import("./pages/EffectWorkflowDetailPage").then(
      (module) => module.EffectWorkflowDetailPage,
    ),
  { ssr: false, loading: () => null },
);

/**
 * The React chrome around the ported detail body. The redirecting React route
 * installs no header, but the route lives under /workflows, so the preview
 * keeps the Workflows title and icon the list page shows while Effect UI owns
 * the detail content.
 */
export function EffectWorkflowDetailBranch({
  apiBaseUrl,
  workflowId,
}: {
  apiBaseUrl: string;
  workflowId: string;
}) {
  const { setHeader } = useHeader();
  const header = useMemo(() => <WorkflowsHeader />, []);

  useLayoutEffect(() => {
    setHeader(header);
    return () => setHeader(null);
  }, [header, setHeader]);

  return (
    <EffectWorkflowDetailPage apiBaseUrl={apiBaseUrl} workflowId={workflowId} />
  );
}
