import type {
  PublicWorkflowCard,
  PublicWorkflowsResponse,
  WorkflowResponse,
  WorkflowWithIntegrations,
} from "@shared/api/generated";
import type { NextRequest } from "next/server";
import { internalApiHeaders } from "@/lib/internalApiHeaders";
import { cardResponse, loadAppIcon } from "../card";
import {
  createErrorResponse,
  getApiBaseUrl,
  getBaseUrl,
  pathSegment,
} from "../lib";

const MAX_ICONS = 6;

async function fetchWorkflow(
  apiBaseUrl: string,
  slug: string,
  segment: string,
): Promise<PublicWorkflowCard | WorkflowWithIntegrations | null> {
  try {
    const [exploreResponse, communityResponse] = await Promise.all([
      fetch(`${apiBaseUrl}/workflows/explore`, {
        cache: "no-store",
        headers: internalApiHeaders(),
      }),
      fetch(`${apiBaseUrl}/workflows/community?limit=100`, {
        cache: "no-store",
        headers: internalApiHeaders(),
      }),
    ]);

    if (exploreResponse.ok) {
      const data = (await exploreResponse.json()) as PublicWorkflowsResponse;
      const found = data.workflows.find((w) => w.id === slug);
      if (found) return found;
    }

    if (communityResponse.ok) {
      const data = (await communityResponse.json()) as PublicWorkflowsResponse;
      const found = data.workflows.find((w) => w.id === slug);
      if (found) return found;
    }

    const publicResponse = await fetch(
      `${apiBaseUrl}/workflows/public/${segment}`,
      { cache: "no-store" },
    );
    if (publicResponse.ok) {
      const data = (await publicResponse.json()) as WorkflowResponse;
      return data.workflow;
    }
  } catch (e) {
    console.error("[OG Image] Fetch failed:", e);
  }
  return null;
}

/** The link preview of a use case: its title under the tools it runs. */
export async function GET(request: NextRequest) {
  const slug = request.nextUrl.searchParams.get("slug");
  if (!slug) return new Response("Missing slug", { status: 400 });
  const segment = pathSegment(slug);
  if (!segment) return new Response("Invalid slug", { status: 400 });
  try {
    const workflow = await fetchWorkflow(getApiBaseUrl(), slug, segment);
    const categories = [
      ...new Set(
        (workflow?.steps ?? []).map((step: { category: string }) =>
          step.category.toLowerCase(),
        ),
      ),
    ].slice(0, MAX_ICONS);
    const baseUrl = getBaseUrl(request.url);
    return await cardResponse(request.url, {
      title: workflow?.title ?? "GAIA Workflow",
      pose: "list",
      icons: await Promise.all(
        categories.map((id) => loadAppIcon(baseUrl, id)),
      ),
    });
  } catch (error: unknown) {
    console.error("OG Image generation failed:", error);
    return createErrorResponse();
  }
}
