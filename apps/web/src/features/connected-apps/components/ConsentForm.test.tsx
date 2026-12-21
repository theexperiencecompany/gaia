// @vitest-environment jsdom
import { ApiError } from "@shared/api";
import type { ConsentPromptResponse } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { redirect } from "next/navigation";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "@/lib/api/typed";
import { ConsentForm } from "./ConsentForm";

vi.mock("@/lib/api/typed", () => ({
  api: { get: vi.fn(), post: vi.fn() },
}));

const session = vi.hoisted(() => ({
  isAuthenticated: true,
  isSignedOut: false,
  isPaid: true,
  bills: true,
}));

vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => ({ isAuthenticated: session.isAuthenticated }),
}));

vi.mock("@/features/auth/hooks/useCurrentUser", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useIsSignedOut: () => session.isSignedOut,
}));

vi.mock("@/features/settings/hooks/useSetupStatus", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useDeployment: () => ({ bills: session.bills, mcp_server_url: null }),
}));

vi.mock("@/features/pricing/hooks/useIsPaid", () => ({
  useIsPaid: () => ({
    isPaid: session.isPaid,
    isUnknown: false,
    hasEverSubscribed: session.isPaid,
  }),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams("request=req_1"),
  redirect: vi.fn(),
  RedirectType: { replace: "replace" },
}));

const CLAUDE_PROMPT = {
  app: {
    name: "Claude",
    identity_host: "claude.ai",
    verified: true,
    logo_uri: null,
    redirect_host: "claude.ai",
  },
  offered: "read_write",
  current_access: null,
  requires_upgrade: false,
  access_levels: [
    { access: "read", allows: ["Your todos", "Weather"] },
    { access: "read_write", allows: ["Your todos", "Support requests"] },
  ],
} satisfies ConsentPromptResponse;

const REDIRECT = { redirect_url: "https://claude.ai/callback?code=abc" };

const assign = vi.fn();

function renderWith(prompt: ConsentPromptResponse | Error) {
  vi.mocked(api.get).mockImplementation(() =>
    prompt instanceof Error ? Promise.reject(prompt) : Promise.resolve(prompt),
  );
  const client = new QueryClient();
  const tree = () => (
    <QueryClientProvider client={client}>
      <ConsentForm />
    </QueryClientProvider>
  );
  const { rerender } = render(tree());
  return { rerender: () => rerender(tree()) };
}

beforeEach(() => {
  Object.assign(session, {
    isAuthenticated: true,
    isSignedOut: false,
    isPaid: true,
    bills: true,
  });
  vi.mocked(redirect).mockReset();
  vi.mocked(api.get).mockReset();
  vi.mocked(api.post).mockReset().mockResolvedValue(REDIRECT);
  assign.mockReset();
  vi.stubGlobal("location", { ...window.location, assign });
});

describe("ConsentForm", () => {
  it("approves read and change access, then sends the browser to the app", async () => {
    renderWith(CLAUDE_PROMPT);

    fireEvent.click(await screen.findByRole("button", { name: "Allow" }));

    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith(REDIRECT.redirect_url),
    );
    expect(api.post).toHaveBeenCalledWith(
      "/api/v1/connected-apps/approve",
      expect.objectContaining({
        body: { request_id: "req_1", access: "read_write" },
      }),
    );
  });

  it("lists what the app can see, and separately what it can change", async () => {
    renderWith(CLAUDE_PROMPT);

    expect(await screen.findByText("Weather")).toBeTruthy();
    expect(screen.getAllByText("Your todos")).toHaveLength(2);
    expect(screen.getByText("Support requests")).toBeTruthy();
  });

  it("shows no change list when the app asked only to read", async () => {
    renderWith({ ...CLAUDE_PROMPT, offered: "read" });

    expect(await screen.findByText("Weather")).toBeTruthy();
    expect(screen.getAllByText("Your todos")).toHaveLength(1);
    expect(screen.queryByText("Support requests")).toBeNull();
  });

  it("approves read only once changes are unchecked", async () => {
    renderWith(CLAUDE_PROMPT);

    fireEvent.click(
      await screen.findByRole("checkbox", { name: "Allow changes" }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Allow" }));

    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        "/api/v1/connected-apps/approve",
        expect.objectContaining({
          body: { request_id: "req_1", access: "read" },
        }),
      ),
    );
  });

  it("offers no changes when the app asked only to read", async () => {
    renderWith({ ...CLAUDE_PROMPT, offered: "read" });

    fireEvent.click(await screen.findByRole("button", { name: "Allow" }));

    expect(
      screen.queryByRole("checkbox", { name: "Allow changes" }),
    ).toBeNull();
    await waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        "/api/v1/connected-apps/approve",
        expect.objectContaining({
          body: { request_id: "req_1", access: "read" },
        }),
      ),
    );
  });

  it("declines, then sends the browser back to the app", async () => {
    renderWith(CLAUDE_PROMPT);

    fireEvent.click(await screen.findByRole("button", { name: "Deny" }));

    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith(REDIRECT.redirect_url),
    );
    expect(api.post).toHaveBeenCalledWith(
      "/api/v1/connected-apps/consent/{request_id}/decline",
      expect.objectContaining({ path: { request_id: "req_1" } }),
    );
  });

  it("blocks approval until a free account upgrades", async () => {
    renderWith({ ...CLAUDE_PROMPT, requires_upgrade: true });

    const allow = await screen.findByRole("button", { name: "Allow" });

    expect(
      allow.hasAttribute("disabled") ||
        allow.getAttribute("aria-disabled") === "true",
    ).toBe(true);
    expect(screen.getByRole("button", { name: "Upgrade" })).toBeTruthy();
  });

  it("says an expired request has expired", async () => {
    renderWith(new ApiError("This connection request has expired", 410));

    expect(await screen.findByText("This request has expired")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Allow" })).toBeNull();
  });

  it("offers a retry when the request fails to load for another reason", async () => {
    renderWith(new ApiError("Server error", 500));

    expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.queryByText("This request has expired")).toBeNull();
  });

  it("waits for the session check instead of sending a signed-in person to login", async () => {
    session.isAuthenticated = false;
    renderWith(CLAUDE_PROMPT);

    await waitFor(() => expect(api.get).not.toHaveBeenCalled());
    expect(redirect).not.toHaveBeenCalled();
  });

  it("sends a signed-out visitor to login, and back to this request", () => {
    Object.assign(session, { isAuthenticated: false, isSignedOut: true });
    renderWith(CLAUDE_PROMPT);

    expect(redirect).toHaveBeenCalledWith(
      "/login?return_url=%2Fconnected-apps%2Fconsent%3Frequest%3Dreq_1",
      "replace",
    );
  });

  it("shows the expired state when the request expires before Allow", async () => {
    renderWith(CLAUDE_PROMPT);
    vi.mocked(api.post).mockRejectedValue(
      new ApiError("This connection request has expired", 410),
    );

    fireEvent.click(await screen.findByRole("button", { name: "Allow" }));

    expect(await screen.findByText("This request has expired")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Allow" })).toBeNull();
  });

  it("never sends the browser to a script URL", async () => {
    renderWith(CLAUDE_PROMPT);
    vi.mocked(api.post).mockResolvedValue({
      redirect_url: "javascript:alert(document.domain)//?error=access_denied",
    });

    fireEvent.click(await screen.findByRole("button", { name: "Deny" }));

    expect(await screen.findByText(/return address isn.t safe/)).toBeTruthy();
    expect(assign).not.toHaveBeenCalled();
  });

  it("tells the person to go back to the app once it has the answer", async () => {
    renderWith(CLAUDE_PROMPT);

    fireEvent.click(await screen.findByRole("button", { name: "Allow" }));

    expect(await screen.findByText(/go back to Claude/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Allow" })).toBeNull();
  });

  it("asks again whether an upgrade is needed once the plan turns Pro", async () => {
    session.isPaid = false;
    const { rerender } = renderWith({
      ...CLAUDE_PROMPT,
      requires_upgrade: true,
    });
    await screen.findByRole("button", { name: "Upgrade" });
    vi.mocked(api.get).mockResolvedValue(CLAUDE_PROMPT);

    session.isPaid = true;
    rerender();

    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Upgrade" })).toBeNull(),
    );
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it("says connected apps are Pro only where GAIA bills", async () => {
    renderWith(CLAUDE_PROMPT);
    expect(await screen.findByText(/part of GAIA Pro/)).toBeTruthy();
  });

  it("does not mention Pro on an instance that does not bill", async () => {
    session.bills = false;
    renderWith(CLAUDE_PROMPT);

    await screen.findByRole("button", { name: "Allow" });
    expect(screen.queryByText(/part of GAIA Pro/)).toBeNull();
  });
});
