import type { PublicIntegrationDetailResponse } from "@shared/api/generated";
import type { NextRequest } from "next/server";
import { internalApiHeaders } from "@/lib/internalApiHeaders";
import { cardResponse, loadAppIcon } from "../card";
import {
  createErrorResponse,
  getApiBaseUrl,
  getBaseUrl,
  pathSegment,
} from "../lib";

async function fetchIntegration(
  apiBaseUrl: string,
  segment: string,
): Promise<PublicIntegrationDetailResponse | null> {
  try {
    const response = await fetch(
      `${apiBaseUrl}/integrations/public/${segment}`,
      { cache: "no-store", headers: internalApiHeaders() },
    );
    if (response.ok) {
      return await response.json();
    }
  } catch (e) {
    console.error("[OG Image] Fetch failed:", e);
  }
  return null;
}

/** The link preview of an app's page: its icon, name and what it connects. */
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const identifier = searchParams.get("slug") ?? searchParams.get("id");
  if (!identifier) return new Response("Missing slug", { status: 400 });
  const segment = pathSegment(identifier);
  if (!segment) return new Response("Invalid slug", { status: 400 });
  try {
    const integration = await fetchIntegration(getApiBaseUrl(), segment);
    const icon = await loadAppIcon(
      getBaseUrl(request.url),
      integration?.integrationId ?? identifier,
      integration?.iconUrl,
    );
    return await cardResponse(request.url, {
      title: integration?.name ?? identifier,
      subtitle: integration?.description ?? "MCP Integration for GAIA",
      pose: "plug",
      icons: [icon],
    });
  } catch (error: unknown) {
    console.error("OG Image generation failed:", error);
    return createErrorResponse();
  }
}
