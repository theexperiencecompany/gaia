// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { MarketplaceBrowser } from "@/app/[locale]/(landing)/marketplace/client";
import type { CommunityIntegration } from "@/features/integrations/types";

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

const show = () => render(<MarketplaceBrowser integrations={APPS} />);
const panel = (title: string) => {
  const found = screen.getByText(title).closest("li");
  if (!found) throw new Error(`no panel ${title}`);
  return within(found);
};

beforeEach(() => {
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
