import { QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import CommunityRoute from "@/app/integrations/community";
import IntegrationsRoute from "@/app/integrations/index";
import OnboardingRoute from "@/app/onboarding";
import PlansRoute from "@/app/plans";
import WardrobeRoute from "@/app/wardrobe";
import { queryClient } from "@/lib/query-client";
import { useSessionStore } from "@/lib/session";
import { useRoute } from "../../../test/router";

vi.mock("@/features/app-icon/icon-changer", () => ({ iconChanger: null }));

it.each([
  ["integrations", IntegrationsRoute],
  ["community integrations", CommunityRoute],
  ["onboarding", OnboardingRoute],
  ["the plans", PlansRoute],
  ["the wardrobe", WardrobeRoute],
])(
  "sends someone whose account waits to be erased from %s to the way back",
  (_page, Page) => {
    vi.stubGlobal("fetch", async () => Response.json({}));
    useSessionStore.getState().setSession({
      origin: "https://api.test",
      token: "gmd_ada",
      user: {
        id: "ada",
        email: "ada@example.test",
        name: "Ada",
        eraseAfter: "2027-01-08T00:00:00Z",
      },
    });
    useRoute.getState().go("/here");
    render(
      <QueryClientProvider client={queryClient}>
        <Page />
      </QueryClientProvider>,
    );
    expect(useRoute.getState().path).toBe("/");
  },
);
