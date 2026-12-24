import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import IntegrationsRoute from "@/app/integrations";
import { SidebarLinks } from "@/features/chat/components/chat/SidebarLinks";
import { ApiError } from "@/lib/api";
import { useSessionStore } from "@/lib/session";
import { useRoute } from "../../../test/router";

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("@/lib/api", async (actual) => ({
  ...(await actual<object>()),
  api,
}));
vi.mock("sonner-native", () => ({
  toast: { success: () => undefined, error: () => undefined },
}));
vi.mock("./components/IntegrationIcon", () => ({
  IntegrationIcon: () => null,
}));

const item = (
  name: string,
  over: Partial<MyIntegrationItem> = {},
): MyIntegrationItem => ({
  id: name.toLowerCase(),
  name,
  description: `Work in ${name}`,
  category: "productivity",
  source: "platform",
  managedBy: "composio",
  status: "not_connected",
  available: true,
  ...over,
});

const CATALOG = [
  item("Asana"),
  item("Gmail", { status: "connected", category: "communication" }),
  item("Notion", { status: "expired" }),
  item("Slack", { category: "communication", isFeatured: true }),
];

const shownIds = () =>
  screen
    .getAllByTestId(/^integration-/)
    .map((row) => row.dataset.testid?.replace("integration-", ""));

function openPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  return render(
    <QueryClientProvider client={client}>
      <IntegrationsRoute />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.get.mockReset().mockResolvedValue({ integrations: CATALOG });
  api.post.mockReset().mockResolvedValue({
    status: "connected",
    redirectUrl: null,
    toolsCount: 3,
  });
  useSessionStore.getState().setSession({
    origin: "https://api.test",
    token: "gmd_ada",
    user: { id: "ada", email: "ada@example.test", name: "Ada" },
  });
});

it("opens from the chat drawer", () => {
  render(<SidebarLinks />);
  fireEvent.click(screen.getByTestId("sidebar-integrations"));
  expect(useRoute.getState().path).toBe("/integrations");
});

it("shows each integration once, the ones in use first and the broken one on top", async () => {
  openPage();
  await screen.findByTestId("integration-notion");
  expect(shownIds()).toEqual(["notion", "gmail", "slack", "asana"]);
  expect(screen.getByTestId("integration-notion").textContent).toContain(
    "Reconnect",
  );
});

it("finds an integration by name, and gets back from a search that finds nothing", async () => {
  openPage();
  const search = await screen.findByTestId("integrations-search");
  fireEvent.change(search, { target: { value: "slak" } });
  expect(shownIds()[0]).toBe("slack");
  fireEvent.change(search, { target: { value: "qqqqqqqq" } });
  expect(screen.queryAllByTestId(/^integration-/)).toHaveLength(0);
  fireEvent.click(screen.getByTestId("note-action"));
  expect(shownIds()).toHaveLength(4);
});

it("narrows to a category", async () => {
  openPage();
  fireEvent.click(await screen.findByTestId("category-communication"));
  expect(shownIds()).toEqual(["gmail", "slack"]);
});

it("connects the integration that was tapped and reads the list again", async () => {
  openPage();
  fireEvent.click(await screen.findByTestId("integration-asana"));
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  expect(api.post).toHaveBeenCalledWith(
    "/integrations/connect/asana",
    expect.objectContaining({ return_to: "phone" }),
  );
});

it("says it can't get through when offline, and loads once it can", async () => {
  api.get.mockRejectedValueOnce(new ApiError("offline", 0));
  openPage();
  expect(await screen.findByText("I can't get through")).toBeTruthy();
  fireEvent.click(screen.getByTestId("note-action"));
  expect(await screen.findByTestId("integration-gmail")).toBeTruthy();
});
