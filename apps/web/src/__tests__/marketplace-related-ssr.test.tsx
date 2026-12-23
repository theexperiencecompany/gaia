// @vitest-environment jsdom
/**
 * Related sections must render real crawlable anchors from server-provided
 * data without any client fetch — this is what lands in the SSR HTML.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { IntegrationRelatedIntegrations } from "@/features/integrations/components/IntegrationRelatedIntegrations";
import { IntegrationTemplates } from "@/features/integrations/components/IntegrationTemplates";
import type { CommunityIntegration } from "@/features/integrations/types";

import { template } from "./fixtures/template";

vi.mock("next/image", () => ({
  default: () => null,
}));

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children }: { href: string; children: ReactNode }) => (
    <a href={href}>{children}</a>
  ),
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

function Providers({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={new QueryClient()}>
      {children}
    </QueryClientProvider>
  );
}

const RELATED: CommunityIntegration[] = [
  {
    integrationId: "notion",
    slug: "notion",
    name: "Notion",
    description: "Notes and docs",
    category: "productivity",
    iconUrl: null,
    cloneCount: 10,
    toolCount: 5,
    tools: [],
    publishedAt: null,
    creator: null,
  },
  {
    integrationId: "todoist",
    slug: "todoist",
    name: "Todoist",
    description: "Tasks",
    category: "productivity",
    iconUrl: null,
    cloneCount: 4,
    toolCount: 3,
    tools: [],
    publishedAt: null,
    creator: null,
  },
];

describe("IntegrationRelatedIntegrations SSR", () => {
  it("renders real marketplace anchors from initial data with no fetch", () => {
    render(
      <Providers>
        <IntegrationRelatedIntegrations integrations={RELATED} />
      </Providers>,
    );
    const links = screen.getAllByRole("link");
    const hrefs = links.map((link) => link.getAttribute("href"));
    expect(hrefs).toContain("/marketplace/notion");
    expect(hrefs).toContain("/marketplace/todoist");
  });
});

describe("IntegrationTemplates SSR", () => {
  it("renders real use-case anchors from initial data with no fetch", () => {
    render(
      <Providers>
        <IntegrationTemplates
          integrationId="slack"
          variant="section"
          initialTemplates={[template({ slug: "morning-briefing" })]}
        />
      </Providers>,
    );
    const links = screen.getAllByRole("link");
    const hrefs = links.map((link) => link.getAttribute("href"));
    expect(hrefs).toContain("/use-cases/morning-briefing");
  });
});
