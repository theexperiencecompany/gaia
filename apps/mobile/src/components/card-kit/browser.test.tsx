import type { BrowserHandoffSnapshot } from "@gaia/shared/conversation/browser-cards.types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useBrowserSurface, useHandoffView } from "./browser";

const { signInToSite, post, toastError } = vi.hoisted(() => ({
  signInToSite: vi.fn(),
  post: vi.fn(),
  toastError: vi.fn(),
}));

vi.mock("../../../modules/site-sign-in", () => ({
  canSignInToSites: true,
  signInToSite,
}));
vi.mock("@/lib/api", () => ({
  api: { post, get: vi.fn(async () => ({ token: "t", expires_in: 600 })) },
  fileSource: (uri: string) => ({ uri }),
}));
vi.mock("expo-image", () => ({
  Image: ({ accessibilityLabel }: { accessibilityLabel: string }) =>
    accessibilityLabel,
}));
vi.mock("sonner-native", () => ({ toast: { error: toastError } }));

const SIGN_IN: BrowserHandoffSnapshot = {
  kind: "handoff",
  handoff_id: "h1",
  category: "credentials",
  mode: "take_over",
  reason: "Sign in to your shop",
  session_id: "s1",
  status: "pending",
  saves_login: true,
  live_view_url: null,
  sign_in_url: "https://shop.com/login",
};
const LOGIN = { url: "https://shop.com/", cookies: [], origins: [] };

function Ask({ handoff }: { handoff: BrowserHandoffSnapshot }) {
  return useHandoffView(handoff, { kind: "mobile" }).signIn || "no sign-in";
}

type Surface = Parameters<typeof useBrowserSurface>[0];

function Screen({ state }: { state: Partial<Surface> }) {
  return useBrowserSurface(state as Surface).preview || "no picture";
}

const show = (node: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      {node}
    </QueryClientProvider>,
  );

const pressSignIn = () => fireEvent.click(screen.getByText("Sign in"));

describe("signing in to a site on the phone", () => {
  beforeEach(() => vi.clearAllMocks());

  // The button once greyed out for good when the sheet was closed without signing in.
  it("can be opened again after it was closed without signing in", async () => {
    signInToSite.mockResolvedValueOnce(null).mockResolvedValueOnce(LOGIN);
    show(<Ask handoff={SIGN_IN} />);

    pressSignIn();
    await waitFor(() => expect(signInToSite).toHaveBeenCalledTimes(1));
    await waitFor(() => {
      pressSignIn();
      expect(signInToSite).toHaveBeenCalledTimes(2);
    });

    await waitFor(() =>
      expect(post).toHaveBeenCalledWith("/browser/handoffs/h1/login", LOGIN),
    );
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("says why GAIA could not use the sign-in, and lets the user try again", async () => {
    signInToSite.mockResolvedValue(LOGIN);
    post.mockRejectedValueOnce(new Error("Your sign-in is saved"));
    show(<Ask handoff={SIGN_IN} />);

    pressSignIn();

    await waitFor(() =>
      expect(toastError).toHaveBeenCalledWith(
        "GAIA could not use this sign-in",
        {
          description: "Your sign-in is saved",
        },
      ),
    );
    await waitFor(() => {
      pressSignIn();
      expect(signInToSite).toHaveBeenCalledTimes(2);
    });
  });

  it("is not offered for a step that is not a sign-in", () => {
    show(<Ask handoff={{ ...SIGN_IN, sign_in_url: null }} />);

    expect(screen.getByText("no sign-in")).toBeTruthy();
  });
});

describe("the browser's latest picture on the card", () => {
  const phase = { status: "running", ended: false, working: true } as const;
  const step = (index: number, screenshot: string | null) => ({
    kind: "step" as const,
    index,
    goal: `Step ${index}`,
    screenshot,
  });

  it("is the newest step that has one", () => {
    show(
      <Screen
        state={{
          phase,
          steps: [step(1, "a.jpg"), step(2, "b.jpg"), step(3, null)],
        }}
      />,
    );

    expect(screen.getByText("Step 2")).toBeTruthy();
  });

  it("is gone once the run ended", () => {
    show(
      <Screen
        state={{ phase: { ...phase, ended: true }, steps: [step(1, "a.jpg")] }}
      />,
    );

    expect(screen.getByText("no picture")).toBeTruthy();
  });
});
