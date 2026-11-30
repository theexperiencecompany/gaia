#!/usr/bin/env node
/**
 * Deterministic stand-in for a self-hosted GAIA API, the API half of the
 * Effect UI auth/onboarding/profile fixture.
 *
 * Why it exists: the dev stack authenticates every request as
 * `DEV_AUTH_BYPASS_EMAIL`, so `/login` and `/signup` only ever paint the
 * WorkOS redirect, `/profile/[id]` needs a card the bypass user does not have,
 * and `/onboarding` is redirected away by the guard. This server answers like
 * a real `AUTH_MODE=local` instance wearing one fixed identity, so the React
 * route and its `?effect=1` branch render the same signed-out/signed-in state.
 * Dev tooling only; no product code imports it.
 *
 * `identity`:
 *   - `unseeded` (default) — `GET /user/me` returns a user whose onboarding
 *     subdocument is absent (completed=false). `/onboarding` paints the
 *     wizard instead of redirecting, and every auth page still paints its
 *     form because none of them redirect a signed-in user.
 *   - `signed_out` — `GET /user/me` is 401, the true logged-out state.
 *
 * Only the routes the five fixture pages read are implemented, plus the two
 * local-auth writes they submit (`POST /auth/login` and `/auth/signup`) so the
 * Effect pages can be driven for real. A successful write sets one fixed
 * session cookie, which is what lifts a `signed_out` `/user/me` to 200; no
 * request without the cookie changes identity. Everything else answers 404 so
 * a failing shell query never opens the login modal. The card document mirrors
 * `GET /user/holo-card/{card_id}` and the user document mirrors `GET /user/me`
 * in apps/api/app/api/v1/endpoints/user.py.
 *
 * The write endpoints accept exactly `FIXTURE_EMAIL`/`FIXTURE_PASSWORD`, and
 * reject `@closed.test` as `registration_closed` and `invite: "expired"` as
 * `invite_invalid`, the two codes the signup page narrows on.
 *
 * Usage: node scripts/effect-ui/fixture-api.mjs
 * Env: FIXTURE_API_PORT (default 9740), FIXTURE_AUTH_MODE (local|workos),
 *      FIXTURE_IDENTITY (unseeded|signed_out)
 */
import { createServer } from "node:http";
import { pathToFileURL } from "node:url";

/** ObjectId-shaped so the same URL also resolves against a real self-host API. */
export const FIXTURE_CARD_ID = "0effec7a0000000000000001";
export const FIXTURE_USER_ID = "0effec7a00000000000000a1";

/**
 * The one credential pair the fixture accepts. A successful login or signup
 * sets `FIXTURE_SESSION_COOKIE`, so `/user/me` answers as that session even in
 * the `signed_out` identity: a real session, without a database.
 */
export const FIXTURE_EMAIL = "fixture@gaia.local";
export const FIXTURE_PASSWORD = "fixture-password";
export const FIXTURE_SESSION_COOKIE = "gaia_session";
export const FIXTURE_SESSION_TOKEN = "fixture-session";

const FIXTURE_CARD = {
  house: "bluehaven",
  personality_phrase: "Quietly relentless.",
  user_bio: "Deterministic fixture card for signed-out visual parity.",
  account_number: 101,
  member_since: "Jan 01, 2026",
  name: "Fixture User",
  overlay_color: "rgba(0,0,0,0)",
  overlay_opacity: 40,
};

/** `GET /user/me` for a user who has not started onboarding. */
const FIXTURE_USER = {
  message: "User retrieved successfully",
  user_id: FIXTURE_USER_ID,
  auth_provider: "email",
  onboarding: {
    completed: false,
    phase: "initial",
    preferences: {
      profession: null,
      needs: null,
      other_need: null,
      response_style: null,
    },
    first_message_conversation_id: null,
    getting_started_conversation_id: null,
  },
  email: "fixture@gaia.local",
  name: "Fixture User",
  picture: "",
  timezone: "UTC",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

/** `GET /ping` — the status banner probes it; a failure paints "API unreachable". */
const HEALTH = {
  status: "online",
  message: "Welcome to the GAIA API!",
  name: "gaia",
  version: "fixture",
  description: "Fixture API for Effect UI route parity",
  environment: "development",
  commit: "fixture",
  event_loop_lag_ms: 0,
};

const SETUP_CATALOG = {
  providers: {},
  custom_presets: {},
  llm_provider_keys: [],
  features: {},
};

/** `GET /setup/status` for an instance whose admin exists and accepts members. */
const setupStatus = (authMode) => ({
  auth_mode: authMode,
  has_admin_account: true,
  registration_policy: "open",
  needs_setup: false,
  wizard_dismissed: true,
  deployment: {
    kind: authMode === "local" ? "selfhost" : "production",
    bills: authMode !== "local",
    local_code_sandbox: false,
    blob_store: authMode === "local" ? "local" : "cloudinary",
    gaia_support: authMode !== "local",
    instance_toolkits: authMode === "local",
    private_network_endpoints: authMode === "local",
  },
  providers: {},
  features: {},
  plans_seeded: false,
  bots: {
    telegram_username: null,
    discord_client_id: null,
    slack_workspace_url: null,
  },
});

const SUBSCRIPTION_STATUS = {
  user_id: FIXTURE_USER_ID,
  current_plan: null,
  subscription: null,
  is_subscribed: false,
  days_remaining: null,
  can_upgrade: true,
  can_downgrade: true,
  has_ever_subscribed: false,
  has_subscription: false,
  plan_type: "free",
  status: null,
};

/** The error envelope in apps/api/app/schemas/errors.py. */
const unauthenticated = () => ({
  message: "Not authenticated",
  code: "NOT_AUTHENTICATED",
});

const notFound = () => ({ message: "Not Found", code: "NOT_FOUND" });

const SESSION_COOKIE = `${FIXTURE_SESSION_COOKIE}=${FIXTURE_SESSION_TOKEN}`;

const hasSession = (request) => {
  const header = request.headers.cookie;
  return (
    typeof header === "string" &&
    header
      .split(";")
      .some((part) => part.trim() === SESSION_COOKIE)
  );
};

/** The session cookie a real login/signup response sets. */
const sessionCookie = {
  "set-cookie": `${SESSION_COOKIE}; Path=/; HttpOnly; SameSite=Lax`,
};

const readJson = (request) =>
  new Promise((resolve) => {
    let data = "";
    request.on("data", (chunk) => {
      data += chunk;
    });
    request.on("end", () => {
      try {
        const parsed = JSON.parse(data);
        resolve(parsed !== null && typeof parsed === "object" ? parsed : {});
      } catch {
        resolve({});
      }
    });
    request.on("error", () => resolve({}));
  });

function corsHeaders(request) {
  const origin = request.headers.origin;
  if (!origin) return {};
  return {
    "access-control-allow-origin": origin,
    "access-control-allow-credentials": "true",
    "access-control-allow-methods": "GET,POST,PATCH,PUT,DELETE,OPTIONS",
    "access-control-allow-headers":
      request.headers["access-control-request-headers"] ?? "content-type",
    vary: "origin",
  };
}

/**
 * The fixture's HTTP surface. Exported so the contract test can listen on an
 * ephemeral port without spawning the stack.
 */
export function createFixtureApi({
  identity = "unseeded",
  authMode = "local",
  log = true,
} = {}) {
  if (identity !== "unseeded" && identity !== "signed_out") {
    throw new Error(
      `identity must be "unseeded" or "signed_out", got ${identity}`,
    );
  }
  const setup = setupStatus(authMode);

  function send(request, response, status, body, headers = {}) {
    const payload = body === undefined ? "" : JSON.stringify(body);
    response.writeHead(status, {
      "content-type": "application/json",
      "content-length": Buffer.byteLength(payload),
      "cache-control": "no-store",
      ...corsHeaders(request),
      ...headers,
    });
    response.end(payload);
    if (log) {
      process.stderr.write(
        `[fixture-api] ${request.method} ${request.url} -> ${status}\n`,
      );
    }
  }

  return createServer(async (request, response) => {
    if (request.method === "OPTIONS") {
      response.writeHead(204, {
        "content-length": "0",
        ...corsHeaders(request),
      });
      response.end();
      return;
    }

    const { pathname } = new URL(request.url ?? "/", "http://localhost");

    if (request.method === "GET" && pathname === "/health") {
      return send(request, response, 200, { status: "ok" });
    }
    if (
      request.method === "POST" &&
      pathname === "/api/v1/auth/login"
    ) {
      const body = await readJson(request);
      if (body.email !== FIXTURE_EMAIL || body.password !== FIXTURE_PASSWORD) {
        return send(request, response, 401, {
          message: "Invalid email or password",
          code: "invalid_credentials",
        });
      }
      return send(request, response, 200, { user: FIXTURE_USER }, sessionCookie);
    }
    if (
      request.method === "POST" &&
      pathname === "/api/v1/auth/signup"
    ) {
      const body = await readJson(request);
      if (
        typeof body.email !== "string" ||
        body.email === "" ||
        typeof body.password !== "string" ||
        body.password.length < 8
      ) {
        return send(request, response, 422, {
          message: "Invalid body",
          code: "validation_error",
        });
      }
      // The same precedence the API uses: an existing admin (the fixture has
      // one) needs an invite or open registration, and a spent invite reads as
      // spent rather than as closed.
      if (body.email.endsWith("@closed.test")) {
        return send(request, response, 403, {
          message: "Signing up here needs an invite from this instance's administrator",
          code: "registration_closed",
        });
      }
      if (body.invite === "expired") {
        return send(request, response, 403, {
          message: "This invite link was already used or has expired",
          code: "invite_invalid",
        });
      }
      return send(request, response, 201, { user: FIXTURE_USER }, sessionCookie);
    }
    if (
      request.method === "GET" &&
      (pathname === "/ping" ||
        pathname === "/api/v1/ping" ||
        pathname === "/api/v1/")
    ) {
      return send(request, response, 200, HEALTH);
    }
    if (request.method === "GET" && pathname === "/api/v1/setup/status") {
      return send(request, response, 200, setup);
    }
    if (request.method === "GET" && pathname === "/api/v1/setup/catalog") {
      return send(request, response, 200, SETUP_CATALOG);
    }

    const card = pathname.match(/^\/api\/v1\/user\/holo-card\/([^/]+)$/);
    if (request.method === "GET" && card) {
      return card[1] === FIXTURE_CARD_ID
        ? send(request, response, 200, FIXTURE_CARD)
        : send(request, response, 404, notFound());
    }

    if (request.method === "GET" && pathname === "/api/v1/user/me") {
      return identity === "unseeded" || hasSession(request)
        ? send(request, response, 200, FIXTURE_USER)
        : send(request, response, 401, unauthenticated());
    }

    // Non-silent shell query: a 404 here toasts "Not Found" over the page.
    if (
      request.method === "GET" &&
      pathname === "/api/v1/payments/subscription-status"
    ) {
      return send(request, response, 200, SUBSCRIPTION_STATUS);
    }

    // The app shell's own reads. Empty, not 404: a failing non-silent query
    // paints an error toast that would land in every screenshot.
    if (request.method === "GET" && pathname === "/api/v1/notifications") {
      return send(request, response, 200, {
        notifications: [],
        total: 0,
        limit: 100,
        offset: 0,
      });
    }
    if (
      request.method === "GET" &&
      pathname === "/api/v1/integrations/me/snapshot"
    ) {
      return send(request, response, 200, { integrations: [] });
    }
    if (request.method === "GET" && pathname === "/api/v1/integrations/status") {
      return send(request, response, 200, {});
    }
    if (request.method === "GET" && pathname === "/api/v1/user/first-steps") {
      return send(request, response, 200, { steps: [], collapsed: true });
    }
    if (request.method === "GET" && pathname === "/api/v1/payments/plans") {
      return send(request, response, 200, []);
    }
    if (request.method === "GET" && pathname === "/api/v1/conversations") {
      return send(request, response, 200, {
        conversations: [],
        total: 0,
        page: 1,
        limit: 100,
        total_pages: 0,
      });
    }

    // A failing shell query must not look like an expired session, or the
    // React interceptor opens the login modal over the page under test. A
    // signed-out fixture is the one identity that SHOULD answer 401.
    if (pathname.startsWith("/api/")) {
      return identity === "signed_out"
        ? send(request, response, 401, unauthenticated())
        : send(request, response, 404, notFound());
    }

    return send(request, response, 404, notFound());
  });
}

const runDirectly =
  process.argv[1] !== undefined &&
  import.meta.url === pathToFileURL(process.argv[1]).href;

if (runDirectly) {
  const port = Number(process.env.FIXTURE_API_PORT ?? "9740");
  const identity = process.env.FIXTURE_IDENTITY ?? "unseeded";
  const authMode = process.env.FIXTURE_AUTH_MODE ?? "local";
  const server = createFixtureApi({ identity, authMode });
  server.listen(port, "127.0.0.1", () => {
    process.stderr.write(
      `[fixture-api] ${identity} ${authMode} fixture on http://127.0.0.1:${port} (card ${FIXTURE_CARD_ID})\n`,
    );
  });
  const shutdown = () => {
    server.close(() => process.exit(0));
  };
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}
