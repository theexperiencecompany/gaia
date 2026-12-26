import type { TaskTemplateResponse } from "@shared/api/generated";
import type { NextRequest } from "next/server";
import { internalApiHeaders } from "@/lib/internalApiHeaders";
import { cardResponse, loadAppIcon } from "../card";
import { createErrorResponse, getApiBaseUrl, getBaseUrl } from "../lib";

const MAX_ICONS = 6;

async function fetchTemplate(
  apiBaseUrl: string,
  slug: string,
): Promise<TaskTemplateResponse | null> {
  try {
    const response = await fetch(
      `${apiBaseUrl}/task-templates/${encodeURIComponent(slug)}`,
      { cache: "no-store", headers: internalApiHeaders() },
    );
    if (response.ok) return (await response.json()) as TaskTemplateResponse;
  } catch (e) {
    console.error("[OG Image] Fetch failed:", e);
  }
  return null;
}

/** The link preview of a use case: its title under the apps it uses. */
export async function GET(request: NextRequest) {
  const slug = request.nextUrl.searchParams.get("slug");
  if (!slug) return new Response("Missing slug", { status: 400 });
  try {
    const template = await fetchTemplate(getApiBaseUrl(), slug);
    const baseUrl = getBaseUrl(request.url);
    return await cardResponse(request.url, {
      title: template?.title ?? "GAIA task",
      pose: "list",
      icons: await Promise.all(
        (template?.apps ?? [])
          .slice(0, MAX_ICONS)
          .map((app) => loadAppIcon(baseUrl, app.id)),
      ),
    });
  } catch (error: unknown) {
    console.error("OG Image generation failed:", error);
    return createErrorResponse();
  }
}
