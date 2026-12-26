import type { NextRequest } from "next/server";
import { GAIA_POSES } from "@/config/gaiaPoses";
import { cardResponse } from "../card";
import { createErrorResponse } from "../lib";

/** The link preview of a public page: its heading beside the GAIA at its top. */
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const title = searchParams.get("title");
  const pose = GAIA_POSES.find((known) => known === searchParams.get("pose"));
  if (!title || !pose) {
    return new Response("Missing title or pose", { status: 400 });
  }
  try {
    return await cardResponse(request.url, { title, pose });
  } catch (error: unknown) {
    console.error("Page OG image generation failed:", error);
    return createErrorResponse();
  }
}
