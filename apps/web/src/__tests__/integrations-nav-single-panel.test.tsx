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
});
