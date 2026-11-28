import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { getExploreWorkflowsServer, getPublicWorkflowServer } = vi.hoisted(
  () => ({
    getExploreWorkflowsServer: vi.fn(),
    getPublicWorkflowServer: vi.fn(),
  }),
);

vi.mock("@/app/[locale]/(landing)/use-cases/[slug]/client", () => ({
  default: () => null,
}));

vi.mock("@/features/workflows/lib/serverWorkflowsApi", () => ({
  getExploreWorkflowsServer,
  getPublicWorkflowServer,
  getAllCommunityWorkflowsServer: vi.fn(),
}));

vi.mock("@/components/effect/EffectMarketingBranch", () => ({
  EffectMarketingUseCaseDetailBranch: "EffectMarketingUseCaseDetailBranch",
}));

import UseCaseDetailPage from "@/app/[locale]/(landing)/use-cases/[slug]/page";

const exploreWorkflow = {
  id: "wf_morning",
  title: "Morning Briefing",
  description: "Wake up to your day.",
  icon: "Sun01Icon",
  icon_color: "#f68001",
  prompt: "Gather today's events.",
  categories: ["Home admin", "featured"],
  slug: "morning-briefing",
  steps: [
    {
      id: "s1",
      title: "Gather",
      description: "Collect.",
      category: "googlecalendar",
    },
    { id: "s2", title: "Compile", description: "Write.", category: "gaia" },
  ],
  creator: { id: "system", name: "GAIA Team", avatar: null },
  total_executions: 1234,
  source_integration: null,
  trigger_config: { type: "schedule", cron_expression: "30 7 * * *" },
};

describe("use-case effect branch", () => {
  beforeEach(() => {
    getExploreWorkflowsServer.mockReset().mockResolvedValue([exploreWorkflow]);
    getPublicWorkflowServer.mockReset();
  });

  it("renders the Effect branch with the derived detail", async () => {
    const page = (await UseCaseDetailPage({
      params: Promise.resolve({ slug: "morning-briefing" }),
      searchParams: Promise.resolve({ effect: "1" }),
    })) as ReactElement<{ children: ReactElement[] }>;

    const branch = page.props.children.find(
      (child) => child.type === "EffectMarketingUseCaseDetailBranch",
    ) as ReactElement<{ content: Record<string, unknown> }>;
    expect(branch).toBeDefined();
    const content = branch.props.content;
    expect(content.title).toBe("Morning Briefing");
    expect(content.slug).toBe("morning-briefing");
    expect(content.runCount).toBe("1.2k");
    expect(content.steps).toEqual([
      {
        id: "step-0",
        title: "Gather",
        description: "Collect.",
        category: "googlecalendar",
      },
      {
        id: "step-1",
        title: "Compile",
        description: "Write.",
        category: "gaia",
      },
    ]);
    expect(content.tools).toEqual([
      { category: "googlecalendar" },
      { category: "gaia" },
    ]);
    expect(content.creator).toEqual({
      name: "GAIA Team",
      avatar: "/brand/gaia_logo.svg",
    });
    expect(
      (content.breadcrumbs as Array<{ label: string; href: string | null }>)[2],
    ).toEqual({ label: "Home admin", href: null });
  });

  it("passes a community workflow's non-manual trigger", async () => {
    getExploreWorkflowsServer.mockResolvedValue([]);
    getPublicWorkflowServer.mockResolvedValue({
      ...exploreWorkflow,
      id: "wf_public",
      slug: "public-one",
      title: "Public one",
      description: "A published workflow.",
      icon: null,
      icon_color: null,
      categories: ["featured"],
      created_by: "user-1",
      creator: null,
      source_integration: "gmail",
      trigger_config: {
        type: "email",
        trigger_name: "gmail_new_message",
      },
    });

    const page = (await UseCaseDetailPage({
      params: Promise.resolve({ slug: "public-one" }),
      searchParams: Promise.resolve({ effect: "1" }),
    })) as ReactElement<{ children: ReactElement[] }>;

    const branch = page.props.children.find(
      (child) => child.type === "EffectMarketingUseCaseDetailBranch",
    ) as ReactElement<{ content: { trigger: unknown } }>;
    expect(branch.props.content.trigger).toEqual({
      type: "email",
      triggerName: "gmail_new_message",
      cronExpression: null,
    });
  });

  it("404s before either branch when the slug does not resolve", async () => {
    getExploreWorkflowsServer.mockResolvedValue([]);
    getPublicWorkflowServer.mockResolvedValue(null);

    const render = UseCaseDetailPage({
      params: Promise.resolve({ slug: "gone-404" }),
      searchParams: Promise.resolve({ effect: "1" }),
    });

    await expect(render).rejects.toMatchObject({
      digest: expect.stringMatching(/404|NOT_FOUND/),
    });
  });

  it("keeps the React branch when the flag is absent", async () => {
    const page = (await UseCaseDetailPage({
      params: Promise.resolve({ slug: "morning-briefing" }),
      searchParams: Promise.resolve({}),
    })) as ReactElement<{ children: ReactElement[] }>;

    expect(
      page.props.children.some(
        (child) => child.type === "EffectMarketingUseCaseDetailBranch",
      ),
    ).toBe(false);
  });
});
