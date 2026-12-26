/**
 * Signing in from the first launch: a right answer stores the session, and every wrong one
 * leaves the person signed out with words they can act on.
 */

import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { electron, fetch, setCookie } = vi.hoisted(() => {
  const fetch = vi.fn<(url: string, init: RequestInit) => Promise<Response>>();
  const setCookie = vi.fn(
    async (_cookie: Record<string, unknown>) => undefined,
  );
  const electron = { userData: "" };
  return { electron, fetch, setCookie };
});

vi.mock("electron", () => ({
  app: { getPath: () => electron.userData, isPackaged: true },
  net: { fetch },
  session: { defaultSession: { cookies: { set: setCookie } } },
}));

import { takeSignIn } from "../src/main/deep-link";
import { checkCode, sendCode } from "../src/main/first-launch/email-sign-in";
import { startSignIn } from "../src/main/sign-in-nonce";

const SIGN_IN_LINK =
  "https://api.heygaia.io/api/v1/oauth/login/workos/desktop?provider=google";

function refuse(status: number, code: string, message: string): void {
  fetch.mockResolvedValue(Response.json({ code, message }, { status }));
}

beforeEach(() => {
  electron.userData = mkdtempSync(join(tmpdir(), "gaia-first-launch-"));
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(() => {
  rmSync(electron.userData, { recursive: true, force: true });
  vi.restoreAllMocks();
  fetch.mockReset();
  setCookie.mockClear();
});

describe("an emailed code", () => {
  it("signs in with the session a right code gives", async () => {
    fetch.mockResolvedValue(
      Response.json({ token: "sealed-session", is_new_user: true }),
    );

    expect(await checkCode("ana@example.com", "482913")).toEqual({
      ok: true,
      isNewUser: true,
    });
    expect(JSON.parse(String(fetch.mock.calls[0]?.[1].body))).toEqual({
      email: "ana@example.com",
      code: "482913",
    });
    expect(setCookie).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "wos_session",
        value: "sealed-session",
        httpOnly: true,
      }),
    );
  });

  it("passes on what the API says about a wrong code, and stays signed out", async () => {
    refuse(400, "email_code_invalid", "That code did not work.");

    expect(await checkCode("ana@example.com", "111111")).toEqual({
      ok: false,
      message: "That code did not work.",
    });
    expect(setCookie).not.toHaveBeenCalled();
  });

  it.each([
    [429, "email_code_limit", "Too many codes sent.", "Too many codes sent."],
    [429, "rate_limited", "10 per 1 hour", "Too many tries."],
    [422, "validation_error", "value is not a valid email", "That email"],
    [500, "internal_error", "KeyError: 'user'", "Something went wrong"],
  ])("answers a %i (%s) in plain words", async (status, code, raw, said) => {
    refuse(status, code, raw);

    const sent = await sendCode("ana@example.com");

    expect(sent).toEqual({ ok: false, message: expect.stringContaining(said) });
    if (raw !== said) expect(sent).not.toHaveProperty("message", raw);
  });

  it("says so when there is no internet", async () => {
    fetch.mockRejectedValue(new Error("net::ERR_INTERNET_DISCONNECTED"));

    expect(await sendCode("ana@example.com")).toEqual({
      ok: false,
      message: expect.stringContaining("internet"),
    });
  });
});

describe("coming back from Google", () => {
  it("signs in with the answer to the sign-in this app started", async () => {
    const nonce = new URL(startSignIn(SIGN_IN_LINK)).searchParams.get("nonce");

    expect(
      await takeSignIn(`gaia://auth/callback?token=sealed&nonce=${nonce}`),
    ).toBe(true);
    expect(setCookie).toHaveBeenCalledWith(
      expect.objectContaining({ value: "sealed" }),
    );
  });

  it.each([
    [
      "a token nobody asked for",
      "gaia://auth/callback?token=theirs&nonce=guess",
    ],
    ["a token with no nonce", "gaia://auth/callback?token=theirs"],
    [
      "a sign-in that was cancelled",
      "gaia://auth/callback?error=access_denied",
    ],
    ["some other link", "gaia://chat/123?token=theirs"],
  ])("stays signed out on %s", async (_what, link) => {
    startSignIn(SIGN_IN_LINK);

    expect(await takeSignIn(link)).toBe(false);
    expect(setCookie).not.toHaveBeenCalled();
  });
});
