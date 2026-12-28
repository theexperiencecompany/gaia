// @vitest-environment jsdom
/** The first account on a self-hosted server sends its setup token, from the link or typed in. */

import type { ErrorEnvelope } from "@shared/api/generated";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const post = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/typed", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/typed")>()),
  api: { post },
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

/** Opens the page at a URL and mounts the form, as a fresh load does. */
async function openSignup(url: string, needsSetupToken = true) {
  vi.resetModules();
  window.history.replaceState(null, "", url);
  const { takeSetupLinkToken } = await import("@/lib/setupLinkToken");
  takeSetupLinkToken();
  const { SignupForm } = await import("@/features/auth/components/SignupForm");
  render(<SignupForm needsSetupToken={needsSetupToken} onCreated={vi.fn()} />);
}

function submit() {
  fireEvent.change(screen.getByLabelText(/^Email/), {
    target: { value: "ada@example.com" },
  });
  fireEvent.change(screen.getByLabelText(/^Password/), {
    target: { value: "long-enough-password" },
  });
  const button = screen.getByRole("button", { name: "Create account" });
  fireEvent.submit(button.closest("form") as HTMLFormElement);
}

const sentToken = () => post.mock.lastCall?.[1].body.setup_token;

beforeEach(() => {
  post.mockReset().mockResolvedValue({});
});

describe("SignupForm setup token", () => {
  it("sends the link's token without asking, and takes it out of the address bar", async () => {
    await openSignup("/setup?x=1#setup_token=ab12");

    expect(window.location.href).toMatch(/\/setup\?x=1$/);
    expect(screen.queryByLabelText(/^Setup token/)).toBeNull();
    submit();
    await waitFor(() => expect(sentToken()).toBe("ab12"));
  });

  it("asks for the token when the link had none", async () => {
    await openSignup("/setup");

    fireEvent.change(screen.getByLabelText(/^Setup token/), {
      target: { value: " cd34 " },
    });
    submit();
    await waitFor(() => expect(sentToken()).toBe("cd34"));
  });

  it("asks for the token when the server refuses the link's", async () => {
    await openSignup("/setup#setup_token=old");
    // After the module reset, so the form's instanceof check knows the class.
    const { ApiError } = await import("@shared/api");
    const envelope = {
      code: "setup_token_invalid",
      message: "That setup token doesn't match",
    } as ErrorEnvelope;
    post.mockRejectedValueOnce(new ApiError("no", 403, { envelope }));

    submit();

    expect(await screen.findByLabelText(/^Setup token/)).toBeTruthy();
    expect(screen.getByText("That setup token doesn't match")).toBeTruthy();
  });

  it("neither asks a member for one nor sends an old link's", async () => {
    await openSignup("/signup#setup_token=old", false);

    expect(screen.queryByLabelText(/^Setup token/)).toBeNull();
    submit();
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(sentToken()).toBeUndefined();
  });
});
