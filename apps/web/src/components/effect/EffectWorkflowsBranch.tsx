"use client";

import dynamic from "next/dynamic";
import { useLayoutEffect, useMemo } from "react";
import WorkflowsHeader from "@/components/layout/headers/WorkflowsHeader";
import { useHeader } from "@/hooks/layout/useHeader";

const EffectWorkflowsPage = dynamic(
  () =>
    import("./pages/EffectWorkflowsPage").then(
      (module) => module.EffectWorkflowsPage,
    ),
  { ssr: false, loading: () => null },
);

/**
 * The React chrome around the ported body. WorkflowPage installs the same
 * header today; keeping it here means the `?effect=1` branch keeps the page
 * title and icon while Effect UI owns the list and cards.
 */
export function EffectWorkflowsBranch({ apiBaseUrl }: { apiBaseUrl: string }) {
  const { setHeader } = useHeader();
  const header = useMemo(() => <WorkflowsHeader />, []);

  useLayoutEffect(() => {
    setHeader(header);
    return () => setHeader(null);
  }, [header, setHeader]);

  return <EffectWorkflowsPage apiBaseUrl={apiBaseUrl} />;
}
