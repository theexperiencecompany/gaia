// @vitest-environment jsdom
/** The integrations page lists what the user has added; the marketplace inside the app lists everything. */
import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import {
  IntegrationsList,
  type IntegrationsView,
} from "@/features/integrations/components/IntegrationsList";
import { makeMyIntegration } from "./fixtures/integration";

const catalog = vi.hoisted(() => ({ items: [] as unknown[] }));
vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({
    integrations: catalog.items,
    isPending: false,
    connectIntegration: vi.fn(),
  }),
}));
vi.mock("@/features/integrations/hooks/useComposioApps", () => ({
  useComposioApps: () => ({
    apps: [],
    total: 0,
    categories: [],
    isSearching: false,
  }),
}));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => ({ user_id: "ada", role: "member" }),
}));
vi.mock("@/features/integrations/components/IntegrationsBanner", () => ({
  IntegrationsBanner: () => <p>banner</p>,
}));

const GMAIL = makeMyIntegration("gmail", {
  name: "Gmail",
  category: "email-calendar",
  status: "connected",
  connectionState: "connected",
});
const NOTION = makeMyIntegration("notion", {
  name: "Notion",
  category: "files-notes",
  status: "expired",
  connectionState: "expired",
});
const INSTAGRAM = makeMyIntegration("instagram", {
  name: "Instagram",
  category: "social",
  isFeatured: true,
  available: true,
});

const show = (view: IntegrationsView) =>
  render(
    <IntegrationsList
      view={view}
      searchQuery=""
      selectedCategory="all"
      setSelectedCategory={() => undefined}
      clearFilters={() => undefined}
    />,
  );

beforeEach(() => {
  catalog.items = [GMAIL, NOTION, INSTAGRAM];
});

it("lists only what is connected or needs reconnecting on the integrations page", () => {
  show("mine");

  expect(screen.getByText("Gmail")).toBeTruthy();
  expect(screen.getByText("Notion")).toBeTruthy();
  expect(screen.queryByText("Instagram")).toBeNull();
  // What needs the user comes first.
  expect(
    screen
      .getByText("Notion")
      .compareDocumentPosition(screen.getByText("Gmail")),
  ).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(screen.queryByText("Social media")).toBeNull();
});

it("lists every app, by category, in the marketplace", () => {
  show("marketplace");

  expect(screen.getAllByText("Instagram").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Social media").length).toBeGreaterThan(0);
  expect(screen.getByText("Featured")).toBeTruthy();
});

it("leads to the marketplace when nothing is connected, with no filter or banner above it", () => {
  catalog.items = [INSTAGRAM];
  show("mine");

  expect(screen.getByText("Nothing connected yet")).toBeTruthy();
  expect(
    screen.getByText("Browse marketplace").closest("a")?.getAttribute("href"),
  ).toBe("/integrations/marketplace");
  expect(screen.queryByText("banner")).toBeNull();
  expect(screen.queryByText("All")).toBeNull();
});
