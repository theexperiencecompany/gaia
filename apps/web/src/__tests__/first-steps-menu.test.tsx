// @vitest-environment jsdom
/** The checklist in the top bar: it says how far it is, opens to its steps, and leaves once they are done. */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchFirstSteps = vi.fn();
const push = vi.fn();
const appendToInput = vi.fn();
const track = vi.fn();
let pathname = "/todos";

vi.mock("@/features/first-steps/api/firstStepsApi", () => ({
  firstStepsApi: { fetch: () => fetchFirstSteps() },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push }),
  usePathname: () => pathname,
}));

vi.mock("@/i18n/navigation", () => ({ usePathname: () => pathname }));

vi.mock("@/stores/composerStore", () => ({
  useAppendToInput: () => appendToInput,
}));

vi.mock("@/lib/analytics", () => ({
  track: (...args: unknown[]) => track(...args),
}));

import { FirstStepsMenu } from "@/features/first-steps/components/FirstStepsMenu";
import type { FirstStepsResponse } from "@/types/features/firstStepsTypes";

const TWO_DONE: FirstStepsResponse = {
  steps: [
    { key: "hand_over_job", done: true },
    { key: "connect_gmail", done: true },
    { key: "connect_calendar", done: false },
    { key: "pick_brief_time", done: false },
  ],
};

describe("FirstStepsMenu", () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    vi.clearAllMocks();
    pathname = "/todos";
    fetchFirstSteps.mockResolvedValue(TWO_DONE);
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false },
        mutations: { retry: false },
      },
    });
  });

  const renderMenu = () =>
    render(
      <QueryClientProvider client={queryClient}>
        <FirstStepsMenu />
      </QueryClientProvider>,
    );
  const settled = () =>
    waitFor(() =>
      expect(queryClient.getQueryState(["first-steps"])?.status).toBe(
        "success",
      ),
    );

  it("says how far it is, and runs a step from its list, which closes", async () => {
    renderMenu();
    fireEvent.click(await screen.findByLabelText("First steps, 2 of 4 done"));
    fireEvent.click(await screen.findByText("Pick when your brief comes"));

    expect(push).toHaveBeenCalledWith("/settings/briefings");
    await waitFor(() =>
      expect(screen.queryByText("Pick when your brief comes")).toBeNull(),
    );
  });

  it("is gone once every step is done", async () => {
    fetchFirstSteps.mockResolvedValue({
      steps: TWO_DONE.steps.map((step) => ({ ...step, done: true })),
    });
    renderMenu();
    await settled();
    expect(screen.queryByLabelText(/First steps/)).toBeNull();
  });

  it("leaves the dashboard to its own card", async () => {
    pathname = "/dashboard";
    renderMenu();
    await settled();
    expect(screen.queryByLabelText(/First steps/)).toBeNull();
  });
});
