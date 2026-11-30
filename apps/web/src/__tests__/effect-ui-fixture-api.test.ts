import type { Server } from "node:http";
import { afterEach, describe, expect, it } from "vitest";
import {
  createFixtureApi,
  FIXTURE_CARD_ID,
  FIXTURE_EMAIL,
  FIXTURE_PASSWORD,
  FIXTURE_SESSION_COOKIE,
  FIXTURE_USER_ID,
} from "../../scripts/effect-ui/fixture-api.mjs";

/**
 * The fixture API is what paints `/login`, `/signup`, `/desktop-login`,
 * `/onboarding` and `/profile/[id]` in the signed-out / unseeded states, so its
 * contract is pinned here: an auth-mode change or a dropped route would make
 * the visual gate compare the wrong page.
 */

let server: Server | undefined;
let baseUrl = "";

const start = async (
  options: Parameters<typeof createFixtureApi>[0] = {},
): Promise<void> => {
  server = createFixtureApi({ log: false, ...options });
  await new Promise<void>((resolve) => {
    server?.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  if (address === null || typeof address === "string") {
    throw new Error("fixture api did not bind a port");
  }
  baseUrl = `http://127.0.0.1:${address.port}`;
};

afterEach(async () => {
  await new Promise<void>((resolve) => {
    if (!server) return resolve();
    server.close(() => resolve());
  });
  server = undefined;
});

describe("fixture API", () => {
  it("reports a self-host instance whose admin exists and accepts members", async () => {
    await start();
    const response = await fetch(`${baseUrl}/api/v1/setup/status`);
    expect(response.status).toBe(200);
    const status = (await response.json()) as Record<string, unknown>;
    expect(status.auth_mode).toBe("local");
    expect(status.has_admin_account).toBe(true);
    expect(status.registration_policy).toBe("open");
    // /login paints only when the route's auth mode is local; /signup's mode
    // comes from these two fields.
    expect(status.deployment).toMatchObject({ kind: "selfhost" });
  });

  it("answers /user/me with an unseeded user by default", async () => {
    await start();
    const response = await fetch(`${baseUrl}/api/v1/user/me`);
    expect(response.status).toBe(200);
    const user = (await response.json()) as {
      email: string;
      onboarding: { completed: boolean; preferences: { profession: null } };
    };
    expect(user.email).toBe("fixture@gaia.local");
    // completed=false keeps the onboarding guard from redirecting to /c;
    // a null profession keeps the wizard out of its resumed state.
    expect(user.onboarding.completed).toBe(false);
    expect(user.onboarding.preferences.profession).toBeNull();
  });

  it("answers /user/me with 401 in the signed-out identity", async () => {
    await start({ identity: "signed_out" });
    const response = await fetch(`${baseUrl}/api/v1/user/me`);
    expect(response.status).toBe(401);
    expect(await response.json()).toMatchObject({
      code: "NOT_AUTHENTICATED",
    });
  });

  it("serves the deterministic public card and 404s any other id", async () => {
    await start();
    const card = await fetch(
      `${baseUrl}/api/v1/user/holo-card/${FIXTURE_CARD_ID}`,
    );
    expect(card.status).toBe(200);
    expect(await card.json()).toMatchObject({
      name: "Fixture User",
      house: "bluehaven",
      account_number: 101,
      member_since: "Jan 01, 2026",
    });

    const missing = await fetch(
      `${baseUrl}/api/v1/user/holo-card/0effec7a00000000000000ff`,
    );
    expect(missing.status).toBe(404);
  });

  it("answers the shell's reads so no error toast lands in a screenshot", async () => {
    await start();
    const notifications = await fetch(
      `${baseUrl}/api/v1/notifications?limit=100`,
    );
    expect(notifications.status).toBe(200);
    expect(await notifications.json()).toMatchObject({
      notifications: [],
      total: 0,
    });

    const subscription = await fetch(
      `${baseUrl}/api/v1/payments/subscription-status`,
    );
    expect(subscription.status).toBe(200);
    expect(await subscription.json()).toMatchObject({
      is_subscribed: false,
      plan_type: "free",
    });
  });

  it("404s an unimplemented route while signed in, so the login modal stays shut", async () => {
    await start();
    const response = await fetch(`${baseUrl}/api/v1/not-a-route`);
    expect(response.status).toBe(404);
    expect(await response.json()).toMatchObject({ code: "NOT_FOUND" });
  });

  it("401s an unimplemented route when signed out", async () => {
    await start({ identity: "signed_out" });
    const response = await fetch(`${baseUrl}/api/v1/not-a-route`);
    expect(response.status).toBe(401);
    expect(await response.json()).toMatchObject({
      code: "NOT_AUTHENTICATED",
    });
  });

  it("echoes the web origin on preflight so the browser can call it", async () => {
    await start();
    const response = await fetch(`${baseUrl}/api/v1/setup/status`, {
      method: "OPTIONS",
      headers: {
        origin: "http://localhost:4740",
        "access-control-request-headers": "content-type",
      },
    });
    expect(response.status).toBe(204);
    expect(response.headers.get("access-control-allow-origin")).toBe(
      "http://localhost:4740",
    );
    expect(response.headers.get("access-control-allow-credentials")).toBe(
      "true",
    );
  });

  it("keeps the fixed IDs the visual route table links to", async () => {
    await start();
    expect(FIXTURE_USER_ID).toMatch(/^[0-9a-f]{24}$/);
    expect(FIXTURE_CARD_ID).toMatch(/^[0-9a-f]{24}$/);
    const me = await fetch(`${baseUrl}/api/v1/user/me`);
    expect((await me.json()) as { user_id: string }).toMatchObject({
      user_id: FIXTURE_USER_ID,
    });
  });

  it("logs in with the one fixture credential and sets a session cookie", async () => {
    await start({ identity: "signed_out" });
    const response = await fetch(`${baseUrl}/api/v1/auth/login`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        email: FIXTURE_EMAIL,
        password: FIXTURE_PASSWORD,
      }),
    });

    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({
      user: { email: FIXTURE_EMAIL, user_id: FIXTURE_USER_ID },
    });
    const cookie = response.headers.get("set-cookie") ?? "";
    expect(cookie).toContain(`${FIXTURE_SESSION_COOKIE}=`);
    expect(cookie.toLowerCase()).toContain("httponly");

    // The cookie is the session: the same identity that 401s without it now
    // answers the user the login page would land on.
    const me = await fetch(`${baseUrl}/api/v1/user/me`, {
      headers: { cookie: `${FIXTURE_SESSION_COOKIE}=fixture-session` },
    });
    expect(me.status).toBe(200);
    expect(await me.json()).toMatchObject({ user_id: FIXTURE_USER_ID });
  });

  it("rejects a wrong password with the envelope login narrows on", async () => {
    await start();
    const response = await fetch(`${baseUrl}/api/v1/auth/login`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        email: FIXTURE_EMAIL,
        password: "wrong-password",
      }),
    });

    expect(response.status).toBe(401);
    expect(await response.json()).toMatchObject({
      code: "invalid_credentials",
    });
  });

  it("signs up with the request body the page sends", async () => {
    await start();
    const response = await fetch(`${baseUrl}/api/v1/auth/signup`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        name: "Ada Lovelace",
        email: "ada@heygaia.io",
        password: "correct-horse",
        invite: "invite-token",
      }),
    });

    expect(response.status).toBe(201);
    expect(await response.json()).toMatchObject({
      user: { user_id: FIXTURE_USER_ID },
    });
    expect(response.headers.get("set-cookie")).toContain(
      `${FIXTURE_SESSION_COOKIE}=`,
    );
  });

  it("answers the signup page's two 403 codes", async () => {
    await start();
    const closed = await fetch(`${baseUrl}/api/v1/auth/signup`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        email: "ada@closed.test",
        password: "correct-horse",
      }),
    });
    expect(closed.status).toBe(403);
    expect(await closed.json()).toMatchObject({
      code: "registration_closed",
    });

    const invite = await fetch(`${baseUrl}/api/v1/auth/signup`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        email: "ada@heygaia.io",
        password: "correct-horse",
        invite: "expired",
      }),
    });
    expect(invite.status).toBe(403);
    expect(await invite.json()).toMatchObject({ code: "invite_invalid" });
  });

  it("rejects a short password before any account is created", async () => {
    await start();
    const response = await fetch(`${baseUrl}/api/v1/auth/signup`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ email: "ada@heygaia.io", password: "short" }),
    });

    expect(response.status).toBe(422);
    expect(response.headers.get("set-cookie")).toBeNull();
  });
});
