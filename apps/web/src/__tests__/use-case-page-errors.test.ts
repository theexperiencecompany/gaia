/** A use-case page reports missing only when the API says the template does not exist; a failure throws so ISR keeps the last good page. */
import { ApiError } from "@shared/api";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { template } from "./fixtures/template";

const {
  getFeaturedTemplatesServer,
  getCommunityTemplatesServer,
  getTemplateServer,
} = vi.hoisted(() => ({
  getFeaturedTemplatesServer: vi.fn(),
  getCommunityTemplatesServer: vi.fn(),
  getTemplateServer: vi.fn(),
}));

vi.mock("@/app/[locale]/(landing)/use-cases/[slug]/client", () => ({
  default: () => null,
}));

vi.mock("@/features/use-cases/lib/serverTemplatesApi", () => ({
  getFeaturedTemplatesServer,
  getCommunityTemplatesServer,
  getTemplateServer,
}));

import UseCaseDetailPage, {
  generateMetadata,
} from "@/app/[locale]/(landing)/use-cases/[slug]/page";

const params = (slug: string) => ({ params: Promise.resolve({ slug }) });

beforeEach(() => {
  getFeaturedTemplatesServer.mockReset().mockResolvedValue([]);
  getCommunityTemplatesServer.mockReset().mockResolvedValue([]);
  getTemplateServer.mockReset();
});

describe("use-case page resolution", () => {
  it("treats a template the API does not have as a missing use case", async () => {
    getTemplateServer.mockResolvedValue(null);

    await expect(generateMetadata(params("gone-404"))).resolves.toEqual({});
    await expect(UseCaseDetailPage(params("gone-404"))).rejects.toThrow(
      "NEXT_HTTP_ERROR_FALLBACK;404",
    );
  });

  it("throws on a backend failure instead of rendering a not-found page", async () => {
    getTemplateServer.mockRejectedValue(new ApiError("boom", 500));

    await expect(generateMetadata(params("flaky-500"))).rejects.toThrow("boom");
  });

  it("renders the page for a template linked by its slug", async () => {
    getTemplateServer.mockResolvedValue(template({ slug: "inbox-triage" }));

    const page = await UseCaseDetailPage(params("inbox-triage"));

    expect(JSON.stringify(page)).toContain('"slug":"inbox-triage"');
  });

  it("moves an old link made of the template's id to its slug", async () => {
    getTemplateServer.mockResolvedValue(
      template({ id: "wf_1", slug: "inbox-triage" }),
    );

    await expect(UseCaseDetailPage(params("wf_1"))).rejects.toMatchObject({
      digest: expect.stringContaining("/use-cases/inbox-triage"),
    });
  });

  it("throws when the templates beside it cannot load", async () => {
    getTemplateServer.mockResolvedValue(template({ slug: "any-503" }));
    getFeaturedTemplatesServer.mockRejectedValue(new ApiError("down", 503));

    await expect(UseCaseDetailPage(params("any-503"))).rejects.toThrow("down");
  });
});
