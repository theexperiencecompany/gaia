// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { MarketplaceBrowser } from "@/app/[locale]/(landing)/marketplace/client";
import type { CommunityIntegration } from "@/features/integrations/types";
import { makeMyIntegration } from "./fixtures/integration";

const get = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/typed", () => ({ api: { get } }));
vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => ({ isAuthenticated: false }),
}));

/** The apps beyond the built-in ones, as the server answers a visitor. */
function serve(apps: ReturnType<typeof makeMyIntegration>[]) {
  get.mockImplementation(
    (path: string, { query }: { query: { q?: string; category?: string } }) => {
      if (path.endsWith("/categories")) {
        const names = [...new Set(apps.map(({ category }) => category))];
        return Promise.resolve({
          categories: names.map((category) => {
            const first = apps.filter((item) => item.category === category);
            return { category, total: first.length, first };
          }),
        });
      }
      const items = apps.filter(
        (item) =>
          item.name.toLowerCase().includes(query.q ?? "") &&
          (!query.category || item.category === query.category),
      );
      return Promise.resolve({ items, total: items.length });
    },
  );
}

const app = (
  integrationId: string,
  name: string,
  category: string,
): CommunityIntegration => ({
  integrationId,
  slug: integrationId,
  name,
  description: `${name} description`,
  category,
  iconUrl: null,
  cloneCount: 0,
  toolCount: 0,
  tools: [],
  publishedAt: null,
  creator: null,
  source: "platform",
});

const FINANCE = ["Mercury", "Brex", "Wise", "Paddle", "Ramp"].map((name) =>
  app(name.toLowerCase(), name, "finance"),
);
const APPS = [
  app("fastmail", "Fastmail", "email-calendar"),
  app("gmail", "Gmail", "email-calendar"),
  ...FINANCE,
];

const show = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MarketplaceBrowser integrations={APPS} />
    </QueryClientProvider>,
  );
const panel = (title: string) => {
  const found = screen.getByText(title).closest("li");
  if (!found) throw new Error(`no panel ${title}`);
  return within(found);
};

/** Lay the categories out as a browser would, a set number to a line. */
function wrapAfter(perLine: number) {
  vi.spyOn(HTMLElement.prototype, "offsetTop", "get").mockImplementation(
    function (this: HTMLElement) {
      const at = [...(this.parentElement?.children ?? [])].indexOf(this);
      return this.dataset.category ? Math.floor(at / perLine) * 40 : 0;
    },
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  serve([]);
  window.history.replaceState(null, "", "/marketplace");
  // jsdom has no layout, so it leaves this out.
  Element.prototype.scrollIntoView = vi.fn();
});

it("shows a panel for each category, its best-known app first", () => {
  show();

  const names = panel("Mail and meetings.")
    .getAllByRole("link")
    .map((link) => link.getAttribute("href"));
  expect(names).toEqual(["/marketplace/gmail", "/marketplace/fastmail"]);
});

it("opens a whole category from its panel, and All brings the panels back", () => {
  show();
  expect(panel("Finance.").queryByText("Ramp")).toBeNull();

  fireEvent.click(
    panel("Finance.").getByRole("button", { name: "Show all 5" }),
  );

  expect(screen.getByText("Ramp")).toBeTruthy();
  expect(screen.queryByText("Gmail")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "All" }));

  expect(screen.getByText("Mail and meetings.")).toBeTruthy();
  expect(screen.getByText("Finance.")).toBeTruthy();
});

it("comes back to the category in the address", () => {
  const { unmount } = show();
  fireEvent.click(screen.getByRole("button", { name: "Finance" }));
  expect(window.location.search).toBe("?category=finance");
  unmount();

  show();

  expect(screen.getByText("Ramp")).toBeTruthy();
  expect(screen.queryByText("Gmail")).toBeNull();
});

it("keeps the categories to one row, and More opens the rest", () => {
  wrapAfter(2);
  show();
  const cell = (name: string) =>
    screen.getByText(name, { selector: "button" }).closest("[data-category]");
  expect(cell("Finance")?.className).toContain("invisible");

  fireEvent.click(screen.getByRole("button", { name: "More" }));

  expect(cell("Finance")?.className).not.toContain("invisible");
  expect(screen.getByRole("button", { name: "Less" })).toBeTruthy();
});

it("shows the picked category in the closed row even when it sits below it", () => {
  wrapAfter(2);
  window.history.replaceState(null, "", "/marketplace?category=finance");
  show();

  expect(
    screen
      .getAllByRole("button")
      .slice(0, 2)
      .map((button) => button.textContent),
  ).toEqual(["All", "Finance"]);
});

it("shows a signed-out visitor the apps beyond the built-in ones, in panels and in a search", async () => {
  serve([
    makeMyIntegration("kiwi-com-mcp", { name: "Kiwi.com", category: "travel" }),
  ]);
  show();

  const kiwi = await screen.findByText("Kiwi.com");
  expect(kiwi.closest("a")?.getAttribute("href")).toBe(
    "/marketplace/kiwi-com-mcp",
  );
  expect(screen.getByPlaceholderText("Search 8 integrations")).toBeTruthy();

  fireEvent.change(screen.getByRole("searchbox"), {
    target: { value: "kiwi" },
  });

  await waitFor(() => expect(screen.queryByText("Gmail")).toBeNull());
  expect(await screen.findByText("Kiwi.com")).toBeTruthy();
  expect(get.mock.calls.at(-1)?.[1].query).toMatchObject({
    q: "kiwi",
    everything: true,
  });
});

it("lists a published app with its maker, and links to its own page", async () => {
  serve([
    makeMyIntegration("3f2a", {
      name: "Ledger",
      slug: "ledger-mcp-finance",
      category: "finance",
      source: "custom",
      isPublic: true,
      creator: { name: "Ada" },
    }),
  ]);
  show();
  fireEvent.change(screen.getByLabelText("Search integrations"), {
    target: { value: "ledger" },
  });

  const card = (await screen.findByText("Ledger")).closest("a");
  expect(card?.getAttribute("href")).toBe("/marketplace/ledger-mcp-finance");
  expect(card?.textContent).toContain("Ada");
});
