// @vitest-environment jsdom
import type { MyIntegrationItem } from "@shared/api/generated";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => null,
}));

import { IntegrationSection } from "@/features/integrations/components/IntegrationSection";

const NOTE = "No longer published by its creator";

function connector(noLongerPublished: boolean): MyIntegrationItem {
  return {
    id: "cal-com",
    name: "Cal.com",
    description: "Read your bookings",
    category: "developer",
    status: "connected",
    connectionState: "connected",
    disconnectRemoves: noLongerPublished,
    connectMethods: [],
    managedBy: "connector",
    source: "custom",
    noLongerPublished,
  };
}

describe("a connector its creator withdrew", () => {
  it("says so in one line on the integrations row", () => {
    render(
      <IntegrationSection
        title="Connected"
        integrations={[connector(true)]}
        onConnect={vi.fn()}
      />,
    );

    expect(screen.getByText(NOTE)).toBeTruthy();
  });

  it("says nothing while its creator still publishes it", () => {
    render(
      <IntegrationSection
        title="Connected"
        integrations={[connector(false)]}
        onConnect={vi.fn()}
      />,
    );

    expect(screen.queryByText(NOTE)).toBeNull();
  });
});
