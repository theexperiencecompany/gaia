import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import { integrationConnectionState } from "@gaia/shared/utils";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { Alert } from "react-native";
import { beforeEach, expect, it, vi } from "vitest";
import IntegrationsRoute from "@/app/integrations";
import { ActionSheetHost } from "@/components/card-kit/show-actions";
import { SidebarLinks } from "@/features/chat/components/chat/SidebarLinks";
import { ApiError } from "@/lib/api";
import { useSessionStore } from "@/lib/session";
import { useParams, useRoute } from "../../../test/router";

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  delete: vi.fn(),
}));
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
  connectionState: integrationConnectionState(over.status ?? "not_connected"),
  connectMethods: [],
  disconnectRemoves: false,
  available: true,
  ...over,
});

const CATALOG = [
  item("Asana"),
  item("Gmail", { status: "connected", category: "communication" }),
  item("Notion", { status: "expired" }),
  item("Slack", { category: "communication", isFeatured: true }),
];

const account = (id: string, over = {}) => ({
  id,
  displayName: `${id}@example.test`,
  label: `${id}@example.test`,
  nickname: null,
  isPrimary: false,
  status: "connected",
  ...over,
});
const ACCOUNTS = [
  account("work", { isPrimary: true }),
  account("home"),
  account("old", { status: "expired" }),
];

/** The person's answer to the system's question; returns what it asked. */
function answerConfirm(answer: "Cancel" | "Disconnect" | "Remove") {
  const asked: string[] = [];
  vi.spyOn(Alert, "alert").mockImplementation((_title, message, buttons) => {
    asked.push(message ?? "");
    buttons?.find(({ text }) => text === answer)?.onPress?.();
  });
  return asked;
}

/** The server: the list, and the tools of whichever one is opened. */
const serve = (integrations: MyIntegrationItem[]) =>
  api.get.mockImplementation(async (path: string) =>
    path.endsWith("/tools")
      ? { tools: [{ name: "ASANA_ADD_TASK", approval_key: "add" }] }
      : path.endsWith("/accounts")
        ? { accounts: ACCOUNTS, maxAccounts: 5 }
        : { integrations },
  );

const connectRequests = () =>
  api.post.mock.calls.map(([path]) => path as string);

const shownIds = () =>
  screen
    .getAllByTestId(/^integration-/)
    .map((row) => row.dataset.testid?.replace("integration-", ""));

function openPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: 0 } } });
  return render(
    <QueryClientProvider client={client}>
      <IntegrationsRoute />
      <ActionSheetHost />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useParams.setState({ id: undefined });
  api.get.mockReset();
  serve(CATALOG);
  api.patch.mockReset().mockResolvedValue({ accounts: ACCOUNTS });
  api.delete.mockReset().mockResolvedValue({});
  api.post.mockReset().mockResolvedValue({
    status: "connected",
    redirectUrl: null,
    toolsCount: 3,
    error: null,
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

it("finds an integration by name, and takes a search that finds nothing to the community", async () => {
  openPage();
  const search = await screen.findByTestId("integrations-search");
  fireEvent.change(search, { target: { value: "slak" } });
  expect(shownIds()[0]).toBe("slack");
  fireEvent.change(search, { target: { value: "qqqqqqqq" } });
  expect(screen.queryAllByTestId(/^integration-/)).toHaveLength(0);
  fireEvent.click(screen.getByTestId("note-action"));
  expect(useRoute.getState().path).toBe(
    "/integrations/community?search=qqqqqqqq",
  );
});

it("narrows to a category", async () => {
  openPage();
  fireEvent.click(await screen.findByTestId("category-communication"));
  expect(shownIds()).toEqual(["gmail", "slack"]);
});

it("opens what a row is about without connecting it", async () => {
  openPage();
  fireEvent.click(await screen.findByTestId("integration-asana"));
  expect(
    (await screen.findByTestId("integration-details")).textContent,
  ).toContain("Work in Asana");
  expect(await screen.findByText("Add Task")).toBeTruthy();
  expect(connectRequests()).toEqual([]);
});

it("opens the one a link names, and says so when it is gone", async () => {
  useParams.setState({ id: "slack" });
  openPage();
  expect(
    (await screen.findByTestId("integration-details")).textContent,
  ).toContain("Work in Slack");
  act(() => useParams.setState({ id: "gone" }));
  expect(screen.getByTestId("integration-missing")).toBeTruthy();
});

it("says why a connect failed where it was started", async () => {
  useParams.setState({ id: "asana" });
  api.post.mockResolvedValue({ status: "error", error: "Asana said no." });
  openPage();
  const details = await screen.findByTestId("integration-details");
  fireEvent.click(within(details).getByText("Connect"));
  expect(await screen.findByText("Asana said no.")).toBeTruthy();
});

it("connects from a row's button and reads the list again", async () => {
  openPage();
  fireEvent.click(await screen.findByLabelText("Connect Asana"));
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
  expect(screen.queryByTestId("integration-details")).toBeNull();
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

it("takes an integration's key in the app, and keeps the field when it is refused", async () => {
  serve([item("Linear", { authType: "bearer", requiresAuth: true })]);
  openPage();
  fireEvent.click(await screen.findByLabelText("Connect Linear"));
  const field = await screen.findByLabelText("API key or token");
  expect(connectRequests()).toEqual([]);

  const connect = () =>
    fireEvent.click(
      within(screen.getByTestId("integration-details")).getByText("Connect"),
    );
  fireEvent.change(field, { target: { value: " lin_1 " } });
  api.post.mockResolvedValueOnce({ status: "error", error: "Wrong key." });
  connect();
  expect(await screen.findByText("Wrong key.")).toBeTruthy();
  expect(api.post).toHaveBeenLastCalledWith(
    "/integrations/connect/linear",
    expect.objectContaining({ bearer_token: "lin_1" }),
  );

  serve([item("Linear", { authType: "bearer", status: "connected" })]);
  connect();
  await waitFor(() =>
    expect(screen.queryByLabelText("API key or token")).toBeNull(),
  );
});

it("asks for a key the server only turned out to need on connecting", async () => {
  useParams.setState({ id: "asana" });
  api.post.mockResolvedValue({ status: "error", error: "bearer_required" });
  openPage();
  const details = await screen.findByTestId("integration-details");
  fireEvent.click(within(details).getByText("Connect"));
  expect(await screen.findByLabelText("API key or token")).toBeTruthy();
  expect(screen.queryByText("bearer_required")).toBeNull();
});

it("disconnects only after a yes, then closes and reads the list again", async () => {
  useParams.setState({ id: "gmail" });
  openPage();
  const details = await screen.findByTestId("integration-details");
  const press = () => fireEvent.click(within(details).getByText("Disconnect"));

  const asked = answerConfirm("Cancel");
  press();
  await waitFor(() => expect(asked[0]).toContain("disconnect Gmail"));
  expect(api.delete).not.toHaveBeenCalled();

  answerConfirm("Disconnect");
  serve([item("Gmail")]);
  press();
  await waitFor(() =>
    expect(screen.queryByTestId("integration-details")).toBeNull(),
  );
  expect(api.delete).toHaveBeenCalledWith("/integrations/gmail");
  expect(await screen.findByLabelText("Connect Gmail")).toBeTruthy();
});

it("keeps the sheet open and says so when disconnecting fails", async () => {
  useParams.setState({ id: "gmail" });
  api.delete.mockRejectedValue(new ApiError("offline", 0));
  openPage();
  const details = await screen.findByTestId("integration-details");
  answerConfirm("Disconnect");
  fireEvent.click(within(details).getByText("Disconnect"));
  expect(
    await screen.findByText("Couldn't disconnect Gmail. Try again."),
  ).toBeTruthy();
});

it("warns that removing an integration the person made deletes it", async () => {
  serve([
    item("Docs", {
      source: "custom",
      managedBy: "mcp",
      createdBy: "ada",
      status: "connected",
    }),
  ]);
  useParams.setState({ id: "docs" });
  openPage();
  const details = await screen.findByTestId("integration-details");
  const asked = answerConfirm("Cancel");
  fireEvent.click(within(details).getByText("Remove"));
  await waitFor(() => expect(asked[0]).toContain("permanently deletes"));
});

it("signs an expired account back in, not a new one", async () => {
  useParams.setState({ id: "gmail" });
  openPage();
  fireEvent.click(await screen.findByTestId("account-old"));
  const menu = within(screen.getByLabelText("Close menu"));
  fireEvent.click(menu.getByText("Reconnect"));
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith(
      "/integrations/connect/gmail",
      expect.objectContaining({ account_id: "old" }),
    ),
  );
});

it("renames an account, and disconnects just that one", async () => {
  useParams.setState({ id: "gmail" });
  openPage();
  fireEvent.click(await screen.findByTestId("account-home"));
  fireEvent.click(screen.getByText("Rename"));
  fireEvent.change(screen.getByLabelText("Account name"), {
    target: { value: "Home " },
  });
  fireEvent.click(screen.getByText("Save"));
  await waitFor(() =>
    expect(api.patch).toHaveBeenCalledWith(
      "/integrations/gmail/accounts/home",
      { nickname: "Home" },
    ),
  );

  api.delete.mockResolvedValue({ accounts: ACCOUNTS.slice(0, 1) });
  const asked = answerConfirm("Disconnect");
  fireEvent.click(await screen.findByTestId("account-home"));
  fireEvent.click(
    within(screen.getByLabelText("Close menu")).getByText("Disconnect"),
  );
  await waitFor(() => expect(screen.queryByTestId("account-home")).toBeNull());
  expect(asked[0]).toContain("home@example.test");
  expect(api.delete).toHaveBeenCalledWith("/integrations/gmail/accounts/home");
});
