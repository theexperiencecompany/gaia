// @vitest-environment jsdom
/**
 * Approving a device lets it act for the account, and the link that opens the
 * page can come from anyone. The page names the device and the account first,
 * and nothing is approved until that is on screen and the button is pressed.
 */

import { ApiError } from "@shared/api";
import { DeviceApprovalCard } from "@shared/cards/DeviceApprovalCard";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import {
  CURRENT_USER_QUERY_KEY,
  currentUserQueryOptions,
  patchCurrentUser,
} from "@/features/auth/hooks/useCurrentUser";
import { ApproveDeviceForm } from "@/features/devices/components/ApproveDeviceForm";

const LOOKUP = "/api/v1/device/pair/lookup";
const APPROVE = "/api/v1/device/pair/approve";
const CODE = "KQ7M-2XPD";

const mocks = vi.hoisted(() => ({
  post: vi.fn(),
  fetchUserInfo: vi.fn(),
  search: "",
  user: undefined as { email: string } | undefined,
  userUpdatedAt: 0,
}));

vi.mock("@/lib/api/typed", () => ({ api: { post: mocks.post } }));

vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(mocks.search),
}));

vi.mock("@/features/auth/api/authApi", () => ({
  authApi: { fetchUserInfo: mocks.fetchUserInfo },
}));

const requestedMinutesAgo = (minutes: number) =>
  new Date(Date.now() - minutes * 60_000).toISOString();

const laptop = {
  name: "Work laptop",
  platform: "darwin",
  requested_at: requestedMinutesAgo(3),
};

/** Answers the lookup with `lookup`, and any approval with a paired device. */
function apiAnswers(lookup: () => Promise<unknown>) {
  mocks.post.mockImplementation((path: string) =>
    path === LOOKUP ? lookup() : Promise.resolve({ name: "Work laptop" }),
  );
}

const callsTo = (path: string) =>
  mocks.post.mock.calls.filter(([called]) => called === path);

/** A page whose /me answered `userUpdatedAt`; without a user it is still waiting. */
const pageClient = () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  if (mocks.user) {
    client.setQueryData(CURRENT_USER_QUERY_KEY, mocks.user, {
      updatedAt: mocks.userUpdatedAt,
    });
  }
  return client;
};

const renderForm = (client = pageClient()) =>
  render(
    <QueryClientProvider client={client}>
      <ApproveDeviceForm />
    </QueryClientProvider>,
  );

const approveButton = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: "Approve device" });

beforeAll(() => {
  // jsdom has neither, and the code field measures itself with both.
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {
        // Nothing is laid out in jsdom.
      }
      unobserve() {
        // Nothing was observed.
      }
      disconnect() {
        // Nothing was observed.
      }
    },
  );
  document.elementFromPoint = () => null;
});

beforeEach(() => {
  vi.clearAllMocks();
  mocks.fetchUserInfo.mockReturnValue(new Promise(() => undefined));
  mocks.search = `code=${CODE}`;
  mocks.user = { email: "alex@example.com" };
  mocks.userUpdatedAt = Date.now();
  apiAnswers(() => Promise.resolve(laptop));
});

describe("approve device page", () => {
  it("shows the device, when it asked, the account and a warning", async () => {
    renderForm();

    expect(await screen.findByText("Work laptop")).toBeTruthy();
    expect(screen.getByText("macOS")).toBeTruthy();
    expect(screen.getByText("3 minutes ago")).toBeTruthy();
    expect(screen.getByText("alex@example.com")).toBeTruthy();
    expect(
      screen.getByText(/Only approve a device you are setting up right now/),
    ).toBeTruthy();
    expect(callsTo(LOOKUP)).toEqual([
      [LOOKUP, { body: { user_code: CODE }, silent: true }],
    ]);
  });

  it("keeps approval off until the device is on screen", async () => {
    let answer: (device: typeof laptop) => void = () => undefined;
    apiAnswers(
      () =>
        new Promise((resolve) => {
          answer = resolve;
        }),
    );
    renderForm();

    await waitFor(() => expect(callsTo(LOOKUP)).toHaveLength(1));
    expect(approveButton().disabled).toBe(true);

    answer(laptop);
    await screen.findByText("Work laptop");
    expect(approveButton().disabled).toBe(false);
  });

  it("keeps approval off until the account is known", async () => {
    mocks.user = undefined;
    renderForm();

    await waitFor(() => expect(callsTo(LOOKUP)).toHaveLength(1));
    await Promise.resolve();
    expect(approveButton().disabled).toBe(true);
    expect(screen.queryByText("Work laptop")).toBeNull();
  });

  it("neither shows nor uses an account remembered from an earlier visit", async () => {
    mocks.userUpdatedAt = 1;
    renderForm();

    await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(1));
    await Promise.resolve();
    expect(screen.queryByText("alex@example.com")).toBeNull();
    expect(approveButton().disabled).toBe(true);
  });

  it("still waits for /me when another change patches the remembered account", async () => {
    mocks.userUpdatedAt = 1;
    let answerMe: (user: { email: string }) => void = () => undefined;
    mocks.fetchUserInfo.mockReturnValue(
      new Promise((resolve) => {
        answerMe = resolve;
      }),
    );
    const client = pageClient();
    renderForm(client);
    const me = client.fetchQuery({ ...currentUserQueryOptions, staleTime: 0 });
    await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(mocks.fetchUserInfo).toHaveBeenCalledTimes(1));

    await act(async () => {
      patchCurrentUser(client, { name: "Alex" });
      // The query cache tells its readers in a later task.
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(client.getQueryData(CURRENT_USER_QUERY_KEY)).toMatchObject({
      name: "Alex",
    });
    expect(screen.queryByText("alex@example.com")).toBeNull();
    expect(approveButton().disabled).toBe(true);

    await act(async () => {
      answerMe({ email: "sam@example.com" });
      await me;
    });
    expect(await screen.findByText("sam@example.com")).toBeTruthy();
    expect(screen.queryByText("alex@example.com")).toBeNull();
    expect(approveButton().disabled).toBe(false);
  });

  it("shows a long account email whole", async () => {
    const email = `${"x".repeat(80)}@example.com`;
    mocks.user = { email };
    renderForm();

    expect(await screen.findByText(email)).toBeTruthy();
  });

  it("turns approval off again when a later lookup fails", async () => {
    const client = pageClient();
    renderForm(client);
    await screen.findByText("Work laptop");

    apiAnswers(() => Promise.reject(ApiError.fromBody(400, {})));
    await client.refetchQueries({ queryKey: ["pending-device"] });

    expect((await screen.findByRole("alert")).textContent).toContain(
      "This code is wrong or has expired.",
    );
    expect(approveButton().disabled).toBe(true);
  });

  it("does not approve when the last character of the code goes in", async () => {
    mocks.search = "";
    renderForm();

    expect(callsTo(LOOKUP)).toHaveLength(0);
    fireEvent.change(screen.getByLabelText("Pairing code"), {
      target: { value: "KQ7M2XPD" },
    });

    await screen.findByText("Work laptop");
    expect(callsTo(APPROVE)).toHaveLength(0);
  });

  it("approves the device shown when the button is pressed", async () => {
    renderForm();
    await screen.findByText("Work laptop");

    fireEvent.click(approveButton());

    expect(await screen.findByText("Device paired")).toBeTruthy();
    expect(callsTo(APPROVE)[0]?.[1]).toMatchObject({
      body: { user_code: CODE },
    });
  });

  it("cuts a long device name and shows markup in it as text", async () => {
    const name = `<b>${"x".repeat(200)}`;
    apiAnswers(() => Promise.resolve({ ...laptop, name }));
    renderForm();

    expect(await screen.findByText(`${name.slice(0, 64)}…`)).toBeTruthy();
    expect(document.querySelector("b")).toBeNull();
  });

  it.each([
    ["linux", "Linux"],
    ["win32", "Windows"],
    ["haiku", "haiku"],
    [null, "Not given"],
  ])("names the platform %s as %s", async (platform, label) => {
    apiAnswers(() => Promise.resolve({ ...laptop, platform }));
    renderForm();

    expect(await screen.findByText(label)).toBeTruthy();
  });

  it("says when the code is unknown or expired, and keeps approval off", async () => {
    apiAnswers(() => Promise.reject(ApiError.fromBody(400, {})));
    renderForm();

    expect((await screen.findByRole("alert")).textContent).toContain(
      "This code is wrong or has expired.",
    );
    expect(approveButton().disabled).toBe(true);
  });

  it("offers another try when the device could not be loaded", async () => {
    apiAnswers(() => Promise.reject(ApiError.fromBody(503, {})));
    renderForm();

    expect(await screen.findByText("Could not load this device")).toBeTruthy();
    expect(approveButton().disabled).toBe(true);

    apiAnswers(() => Promise.resolve(laptop));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Work laptop")).toBeTruthy();
  });
});

describe("device approval chat card", () => {
  it("leads to the page that shows the device instead of approving here", () => {
    const approveUrl = `https://gaia.test/settings/devices/approve?code=${CODE}`;
    render(
      <DeviceApprovalCard
        device_approval_required={{
          approve_url: approveUrl,
          code: CODE,
          message: "Review and approve linking this device to your account.",
        }}
      />,
    );

    expect(
      screen.getByRole("link", { name: "Review device" }).getAttribute("href"),
    ).toBe(approveUrl);
    expect(screen.queryByRole("button")).toBeNull();
  });
});
