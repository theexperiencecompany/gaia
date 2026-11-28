import { EffectWorkflowsBranch } from "@/components/effect/EffectWorkflowsBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import WorkflowPage from "@/features/workflows/components/WorkflowPage";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface WorkflowsPageProps {
  searchParams: Promise<{ effect?: string }>;
}

export default async function Page({
  searchParams,
}: Readonly<WorkflowsPageProps>) {
  const { effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return <EffectWorkflowsBranch apiBaseUrl={API_BASE_URL} />;
  }

  return <WorkflowPage />;
}
