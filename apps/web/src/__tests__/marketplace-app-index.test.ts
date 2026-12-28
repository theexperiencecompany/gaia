/** Which marketplace app pages search engines may list. */
import { afterEach, describe, expect, it, vi } from "vitest";

import { generateMetadata } from "@/app/[locale]/(landing)/marketplace/[slug]/page";
import type { PublicIntegrationResponse } from "@/features/integrations/types";

const APP: PublicIntegrationResponse = {
  integrationId: "gmail",
  slug: "gmail",
  name: "Gmail",
  description: "Read and send mail.",
  category: "email-calendar",
  source: "platform",
  toolCount: 0,
  tools: [],
  connectMethods: [],
};
const PAGE = {
  headline: "Mail, handled",
  intro: "It reads your mail.",
} as PublicIntegrationResponse["content"];

async function isListed(
  app: Partial<PublicIntegrationResponse>,
): Promise<boolean> {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: Request) => {
      const { pathname } = new URL(input.url);
      if (pathname.endsWith("/integrations/public/gmail")) {
        return Response.json({ ...APP, ...app });
      }
      return Response.json({ integrations: [], total: 0, has_more: false });
    }),
  );
  const { robots } = await generateMetadata({
    params: Promise.resolve({ slug: "gmail" }),
  });
  return !(
    typeof robots === "object" &&
    robots !== null &&
    robots.index === false
  );
}

describe("an app's marketplace page in search", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is listed for a built-in app", async () => {
    expect(await isListed({ origin: "code" })).toBe(true);
  });

  it("is listed for a built-in app when the API is older than the build and sends no origin", async () => {
    expect(await isListed({})).toBe(true);
  });

  it("is listed for a long-tail app only once it has a written page", async () => {
    expect(await isListed({ origin: "user" })).toBe(false);
    expect(await isListed({ origin: "directory", content: PAGE })).toBe(true);
  });
});
