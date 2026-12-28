// @vitest-environment jsdom

import type { MyIntegrationItem } from "@shared/api/generated";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const GMAIL = {
  id: "gmail",
  name: "Gmail",
  status: "connected",
} as MyIntegrationItem;

vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({ integrations: [GMAIL] }),
}));

const path = vi.hoisted(() => ({ current: "/integrations" }));
vi.mock("@/i18n/navigation", () => ({ usePathname: () => path.current }));
vi.mock("@/features/integrations/hooks/useMarketplaceCategories", () => ({
  useMarketplaceCategories: () => ["sales", "design"],
}));

vi.mock("@/features/integrations/components/IntegrationIcon", () => ({
  IntegrationIcon: () => null,
}));

import RightSidebarSlot, {
  RightSidebarSlotProvider,
} from "@/components/layout/sidebar/RightSidebarSlot";
import IntegrationsSidebar from "@/components/layout/sidebar/variants/IntegrationsSidebar";
import { useLayoutStore } from "@/stores/layoutStore";

describe("the integrations nav list", () => {
  it("opens an integration through the page's link, never a right panel of its own", () => {
    render(
      <RightSidebarSlotProvider>
        <RightSidebarSlot />
        <IntegrationsSidebar />
      </RightSidebarSlotProvider>,
    );

    const item = screen.getByRole("link", { name: /Gmail/ });
    expect(item.getAttribute("href")).toBe("/integrations?id=gmail");

    fireEvent.click(item);

    expect(useLayoutStore.getState().rightSidebar.isOpen).toBe(false);
  });

  it("gives its place to the categories in the marketplace, and folds into the way back", () => {
    path.current = "/integrations/marketplace";
    window.history.replaceState(null, "", path.current);
    render(<IntegrationsSidebar />);

    expect(screen.queryByText("Gmail")).toBeNull();
    const back = screen.getByRole("link", { name: /My integrations/ });
    expect(back.getAttribute("href")).toBe("/integrations");
    expect(back.textContent).toContain("1");
    const current = () =>
      screen
        .getAllByRole("button")
        .filter((button) => button.getAttribute("aria-current"))
        .map((button) => button.textContent);
    expect(current()).toEqual(["All apps"]);

    fireEvent.click(screen.getByRole("button", { name: "Sales" }));

    expect(current()).toEqual(["Sales"]);
    expect(window.location.search).toBe("?category=sales");
  });
});
