// @vitest-environment jsdom
/** The card on the web: what each way in asks the API for, and where it leads. */

import { ApiError } from "@shared/api";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { sendEmailCode, signInWithEmailCode, assign } = vi.hoisted(() => ({
  sendEmailCode: vi.fn(),
  signInWithEmailCode: vi.fn(),
  assign: vi.fn(),
}));

vi.mock("@/features/auth/api/authApi", () => ({
  authApi: { sendEmailCode, signInWithEmailCode },
}));
vi.mock("@/lib/api/client", () => ({ apiBaseUrl: "https://api.test/api/v1" }));
vi.mock("next/image", () => ({ default: () => null }));
// jsdom draws nothing: the animation never arrives, and the card has to work without it.
vi.mock("@rive-app/webgl2", () => ({}));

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
  vi.stubGlobal("location", { ...window.location, assign });
  Element.prototype.animate = vi.fn(
    () => ({ finished: Promise.resolve() }) as unknown as Animation,
  );
});

describe("SignInCard", () => {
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
  ])("%s keeps where they were going", (name, url) => {
    render(<SignInCard returnUrl="/connect/abc" hasFailed={false} />);

    fireEvent.click(screen.getByRole("button", { name }));

    expect(assign).toHaveBeenCalledWith(url);
  });

  it("says so when they are back from a sign-in that failed", () => {
    render(<SignInCard hasFailed />);

    expect(screen.getByText(/That didn’t go through/)).toBeTruthy();
  });
});
