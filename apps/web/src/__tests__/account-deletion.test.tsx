// @vitest-environment jsdom
import { ApiError } from "@shared/api";
import type { AccountDeletionStatus } from "@shared/api/generated";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  renderWithQueryClient,
  testQueryClient,
} from "@/__tests__/helpers/queryClient";
import { AccountLockedScreen } from "@/features/auth/components/AccountLockedScreen";
import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { DeleteAccountRow } from "@/features/settings/components/DeleteAccountRow";
import { api } from "@/lib/api/typed";

vi.mock("@/lib/api/typed", () => ({
  api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));

const logout = vi.fn();
vi.mock("@/features/auth/hooks/useLogout", () => ({
  useLogout: () => ({ logout }),
}));

const ERASE_AFTER = "2027-01-07T12:00:00Z";
const OFFERED: AccountDeletionStatus = {
  available: true,
  grace_days: 14,
  ends: {
    subscription: true,
    pro_until: "2027-01-20T12:00:00Z",
    apps: false,
    apple_subscription: true,
  },
  erase_after: null,
};

const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.get).mockResolvedValue(OFFERED);
});

describe("DeleteAccountRow", () => {
  it("offers nothing while deletion is switched off", async () => {
    vi.mocked(api.get).mockResolvedValue({ ...OFFERED, available: false });
    const { container } = renderWithQueryClient(<DeleteAccountRow />);

    await waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });

  it("deletes only once confirmed, and locks the app with the API's date", async () => {
    vi.mocked(api.post).mockResolvedValue({ erase_after: ERASE_AFTER });
    const client = testQueryClient();
    client.setQueryData(CURRENT_USER_QUERY_KEY, { user_id: "u1" });
    renderWithQueryClient(<DeleteAccountRow />, client);

    fireEvent.click(
      await screen.findByRole("button", { name: "Delete account" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("In 14 days");
    expect(dialog.textContent).toMatch(
      /keep Pro until January 20, 2027.*Apple subscription keeps/,
    );
    expect(api.post).not.toHaveBeenCalled();

    press("Delete account");

    await waitFor(() =>
      expect(client.getQueryData(CURRENT_USER_QUERY_KEY)).toEqual({
        user_id: "u1",
        deletion: { erase_after: ERASE_AFTER },
      }),
    );
    expect(api.post).toHaveBeenCalledWith(
      "/api/v1/user/deletion",
      expect.objectContaining({ body: { confirm: "DELETE" } }),
    );
  });

  it("says nothing changed when the request fails, and leaves the app open", async () => {
    vi.mocked(api.post).mockRejectedValue(new Error("offline"));
    renderWithQueryClient(<DeleteAccountRow />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete account" }),
    );
    await screen.findByRole("dialog");

    press("Delete account");

    await screen.findByText(/Nothing has changed/);
  });
});

describe("AccountLockedScreen", () => {
  it("names the date, and restoring opens the account with nothing stale", async () => {
    vi.mocked(api.delete).mockResolvedValue(undefined);
    const client = testQueryClient();
    client.setQueryData(CURRENT_USER_QUERY_KEY, {
      user_id: "u1",
      deletion: { erase_after: ERASE_AFTER },
    });
    client.setQueryData(["integrations"], ["gmail"]);
    renderWithQueryClient(
      <AccountLockedScreen eraseAfter={ERASE_AFTER} />,
      client,
    );

    expect(screen.getByText(/January 7, 2027/)).toBeTruthy();
    expect(
      await screen.findByText(/have Pro until January 20, 2027/),
    ).toBeTruthy();
    press("Restore account");

    await waitFor(() =>
      expect(client.getQueryData(CURRENT_USER_QUERY_KEY)).toEqual({
        user_id: "u1",
        deletion: null,
      }),
    );
    expect(client.getQueryData(["integrations"])).toBeUndefined();
  });

  it("shows why a restore was refused", async () => {
    vi.mocked(api.delete).mockRejectedValue(
      ApiError.fromBody(409, {
        code: "account_erasure_started",
        message: "It's too late to restore this account",
      }),
    );
    renderWithQueryClient(<AccountLockedScreen eraseAfter={ERASE_AFTER} />);

    press("Restore account");

    await screen.findByText("It's too late to restore this account");
  });

  it("lets a person leave", () => {
    renderWithQueryClient(<AccountLockedScreen eraseAfter={ERASE_AFTER} />);
    press("Sign out");
    expect(logout).toHaveBeenCalledTimes(1);
  });
});
