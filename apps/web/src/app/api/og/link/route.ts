import type { LinkPreviewMeta } from "@shared/api/generated";
import type { NextRequest } from "next/server";
import type { GaiaPose } from "@/config/gaiaPoses";
import { fetchLinkMeta } from "@/features/short-links/utils/linkServerApi";
import { cardResponse } from "../card";
import { createErrorResponse } from "../lib";

function linkPose({ live, target_type }: LinkPreviewMeta): GaiaPose {
  if (!live) return "dizzy";
  return target_type === "briefing" ? "coffee" : "folder";
}

/**
 * The generated preview card for a heygaia.link, from what /meta lets anyone
 * see: the real title and kind line for a live public or unlisted link, and
 * the generic "Shared from GAIA" or dead-link copy otherwise.
 */
export async function GET(request: NextRequest) {
  const slug = request.nextUrl.searchParams.get("slug");
  if (!slug) return new Response("Missing slug", { status: 400 });
  try {
    const reply = await fetchLinkMeta(slug, request.headers);
    if (!reply) {
      return new Response("Too many links opened from here", { status: 429 });
    }
    const { meta, cacheControl } = reply;
    return await cardResponse(request.url, {
      title: meta.title,
      subtitle: meta.description,
      pose: linkPose(meta),
      // The card shows what /meta shows, so it may be kept exactly as long.
      headers: { "Cache-Control": cacheControl ?? "no-store" },
    });
  } catch (error: unknown) {
    console.error("Link OG image generation failed:", error);
    return createErrorResponse();
  }
}
