// @vitest-environment jsdom
/** The card on the web: what each way in asks the API for, and where it leads. */

import { ApiError } from "@shared/api";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TRANSPORT_FAILURE_STATUS } from "@/lib/api/outcome";

const {
  sendEmailCode,
  signInWithEmailCode,
  fetchUserInfo,
  assign,
  replace,
  redirect,
  isElectron,
} = vi.hoisted(() => ({
  fetchUserInfo: vi.fn(),
  replace: vi.fn(),
  redirect: vi.fn(),
  isElectron: { value: false },
  sendEmailCode: vi.fn(),
  signInWithEmailCode: vi.fn(),
  assign: vi.fn(),
}));

vi.mock("@/features/auth/api/authApi", () => ({
  authApi: { sendEmailCode, signInWithEmailCode, fetchUserInfo },
}));
vi.mock("@/lib/api/baseUrl", () => ({ apiBaseUrl: "https://api.test/api/v1" }));
vi.mock("next/navigation", () => ({
  RedirectType: { replace: "replace" },
  redirect,
}));
vi.mock("@/hooks/useElectron", () => ({
  useElectron: () => ({ isElectron: isElectron.value }),
}));
vi.mock("next/image", () => ({ default: () => null }));
// jsdom draws nothing: the animation never arrives, and the card has to work without it.
vi.mock("@gaia/mascot-player", () => ({}));
vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("no animation")));

import Loading from "@/app/[locale]/(sign-in)/login/loading";
import { SignInCard } from "./SignInCard";

const LOGIN = "https://api.test/api/v1/oauth/login/workos";

function refusal(status: number, code: string, message: string): ApiError {
  return new ApiError(message, status, { envelope: { code, message } });
}

function askForCode(address: string): void {
  const email = screen.getByLabelText("Your email");
  fireEvent.input(email, { target: { value: address } });
  fireEvent.submit(email.closest("form") as HTMLFormElement);
}

async function typeCode(code: string): Promise<void> {
  const field = await screen.findByLabelText("Six digit code");
  fireEvent.input(field, { target: { value: code } });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(console, "error").mockReturnValue(undefined);
  vi.stubGlobal("location", { ...window.location, assign, replace });
  Element.prototype.animate = vi.fn(
    () => ({ finished: Promise.resolve() }) as unknown as Animation,
  );
});

describe("SignInCard", () => {
  it("shows GAIA's card, not a spinner, while the page is on its way", () => {
    const { container } = render(<Loading />);

    expect(container.querySelector(".gaia-sign-in .glass")).toBeTruthy();
    expect(container.querySelector(".animate-spin")).toBeNull();
  });

  it("signs in with an emailed code and goes on to where they were going", async () => {
    sendEmailCode.mockResolvedValue(undefined);
    signInWithEmailCode.mockResolvedValue({ is_new_user: false });
    render(<SignInCard returnUrl="/connect/abc" hasFailed={false} />);

    askForCode("ana@example.com");
    await typeCode("482913");

    await screen.findByText("Welcome back");
    expect(sendEmailCode).toHaveBeenCalledWith("ana@example.com");
    expect(signInWithEmailCode).toHaveBeenCalledWith(
      "ana@example.com",
      "482913",
    );
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/connect/abc"), {
      timeout: 3000,
    });
  });

  it("shows why a code was refused, and takes another", async () => {
    sendEmailCode.mockResolvedValue(undefined);
    signInWithEmailCode.mockRejectedValueOnce(
      refusal(400, "email_code_invalid", "That code did not work."),
    );
    render(<SignInCard hasFailed={false} />);

    askForCode("ana@example.com");
    await typeCode("111111");

    await screen.findByText("That code did not work.");
    expect(screen.getByLabelText("Six digit code")).toHaveProperty("value", "");
    expect(assign).not.toHaveBeenCalled();
  });

  it("says GAIA cannot be reached when no answer came at all", async () => {
    sendEmailCode.mockRejectedValue(
      new ApiError("Network Error", TRANSPORT_FAILURE_STATUS),
    );
    render(<SignInCard hasFailed={false} />);

    askForCode("ana@example.com");

    await screen.findByText(/I can’t reach GAIA/);
  });

  it("never shows a server's own error", async () => {
    sendEmailCode.mockRejectedValue(
      refusal(500, "internal_error", "KeyError: 'user'"),
    );
    render(<SignInCard hasFailed={false} />);

    askForCode("ana@example.com");

    await screen.findByText(/Something went wrong on my side/);
  });

  it.each([
    [
      "Continue with Google",
      `${LOGIN}?provider=google&return_url=%2Fconnect%2Fabc`,
    ],
    ["Trouble signing in?", `${LOGIN}?return_url=%2Fconnect%2Fabc`],
  ])("%s is a link that keeps where they were going", (name, url) => {
    render(<SignInCard returnUrl="/connect/abc" hasFailed={false} />);

    expect(screen.getByRole("link", { name }).getAttribute("href")).toBe(url);
  });

  it("is all there before any script has run", () => {
    const page = renderToString(<SignInCard hasFailed={false} />);

    expect(page).toContain("Hand me anything");
    expect(page).toContain(`href="${LOGIN}?provider=google"`);
    expect(page).toContain('aria-label="Your email"');
    // Sending the form without a script would only reload the page.
    expect(page).toMatch(/aria-label="Continue" disabled/);
  });

  it("draws GAIA behind the words, not over them", () => {
    const { container } = render(<SignInCard hasFailed={false} />);
    const layers = [
      ...(container.querySelector(".gaia-sign-in")?.children ?? []),
    ];

    expect(layers.map((layer) => layer.className)).toEqual([
      "still",
      "ink",
      "words",
    ]);
  });

  it("cannot be made to write a page's own markup", () => {
    const page = renderToString(
      <SignInCard returnUrl={'/a"><script>alert(1)</script>'} hasFailed />,
    );

    expect(page).not.toContain("<script>alert");
  });

  it("sends somebody already signed in on to where they were going", async () => {
    vi.spyOn(document, "cookie", "get").mockReturnValue("gaia_signed_in=1");
    fetchUserInfo.mockResolvedValue({ email: "ana@example.com" });
    render(<SignInCard returnUrl="/connect/abc" hasFailed={false} />);

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/connect/abc"));
  });

  it("keeps the card for somebody whose session ended", async () => {
    vi.spyOn(document, "cookie", "get").mockReturnValue("gaia_signed_in=1");
    fetchUserInfo.mockRejectedValue(refusal(401, "NOT_AUTHENTICATED", "no"));
    render(<SignInCard hasFailed={false} />);

    await waitFor(() => expect(fetchUserInfo).toHaveBeenCalled());
    expect(replace).not.toHaveBeenCalled();
  });

  it("says so when they are back from a sign-in that failed", () => {
    render(<SignInCard hasFailed />);

    expect(screen.getByText(/That didn’t go through/)).toBeTruthy();
  });

  it("sends the desktop app to its own page, where Google opens in a browser", () => {
    isElectron.value = true;
    render(<SignInCard hasFailed />);
    isElectron.value = false;

    expect(redirect).toHaveBeenCalledWith("/desktop-login?error=1", "replace");
  });
});
