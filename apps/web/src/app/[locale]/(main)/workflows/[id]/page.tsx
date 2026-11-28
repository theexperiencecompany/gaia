import { permanentRedirect } from "next/navigation";
import { EffectWorkflowDetailBranch } from "@/components/effect/EffectWorkflowDetailBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface WorkflowPageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ effect?: string }>;
}

/**
 * User workflow detail page. The React route redirects to the workflows page
 * with the edit modal open; `?effect=1` previews the Effect UI detail body
 * instead, under the React Workflows header. Edit still opens the React modal
 * at `/workflows?id=<id>`.
 * Note: Community workflows should navigate to /use-cases/[slug] instead.
 */
export default async function WorkflowPage({
  params,
  searchParams,
}: WorkflowPageProps) {
  const [{ id }, { effect }] = await Promise.all([params, searchParams]);

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectWorkflowDetailBranch apiBaseUrl={API_BASE_URL} workflowId={id} />
    );
  }

  permanentRedirect(`/workflows?id=${id}`);
}
